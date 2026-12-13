"""拓展功能包的下载、校验和安装。

功能包发布在本项目 GitHub 仓库的预发布版本 `extensions` 里（它不是程序版本，桌宠的一键更新不会把它当成新版）：
  extensions-index.json       各功能包的最新版本、文件名、大小和 SHA-256；
  extensions-index.json.sig   用发布者私钥对上面文件的 Ed25519 签名，程序内置的公钥校验（与一键更新相同）；
  <前缀>-Ext-<id>-<版本>.zip   功能包本身。
下载源与一键更新相同：GitHub 官方源或镜像；镜像只能转发，签名和 SHA-256 不对就不会安装。

安装位置：<桌宠文件夹>/extension-packages/<id>/<版本>/，当前版本记在 <id>/current.json。卸载删除整个 <id> 文件夹，
功能自己的数据（例如语音识别模型、外部程序接口的日志、对话记录和 API Key）不在这里，按各功能的规则处理。

测试或离线安装：环境变量 PET_EXTENSION_SOURCE 指向一个包含上述文件的本地文件夹时，从那里读取（同样校验签名）。
"""
import hashlib,json,os,pathlib,shutil,threading,urllib.error,urllib.request,zipfile
from PySide6.QtCore import QObject,Signal
from .paths import ROOT,VERSION,UPDATE_REPOSITORY
from .updates import MIRROR
from . import update_signature

PACKAGES=ROOT/'extension-packages'
TAG='extensions'
INDEX='extensions-index.json'
FORMAT=1
MAX_INDEX=256*1024
MAX_PACKAGE=64*1024*1024
MAX_UNPACKED=160*1024*1024
SOURCE_ENV='PET_EXTENSION_SOURCE'


class StoreError(Exception):
    pass


def asset_prefix():
    """Package file names start with the program's release prefix, e.g. Shorekeeper-DeepSeek-Ext-voice-1.0.0.zip."""
    from .ext_host import PROFILE
    return PROFILE['asset_prefix']


def version_tuple(text):
    try: return tuple(int(x) for x in str(text).removeprefix('v').split('.'))
    except ValueError: return (0,)


def local_source():
    folder=os.environ.get(SOURCE_ENV,'').strip()
    return pathlib.Path(folder) if folder else None


def asset_url(name,route):
    url=f'https://github.com/{UPDATE_REPOSITORY}/releases/download/{TAG}/{name}'
    return MIRROR+url if route=='mirror' else url


def routes(source):
    return ('github','mirror') if source not in ('github','mirror') else (source,)


def fetch(name,source='auto',limit=MAX_INDEX,opener=None,progress=None,cancelled=None):
    """The bytes of one release file, from the local folder or the first route that answers."""
    folder=local_source()
    if folder is not None:
        path=folder/name
        if not path.is_file(): raise StoreError(f'本地安装源里没有 {name}')
        if path.stat().st_size>limit: raise StoreError(f'{name} 太大')
        return path.read_bytes()
    opener=opener or urllib.request.urlopen; last=''
    for route in routes(source):
        request=urllib.request.Request(asset_url(name,route),headers={'User-Agent':f'pet-extensions/{VERSION}'})
        try:
            with opener(request,timeout=20) as response:
                chunks=[]; total=0; size=int(response.headers.get('Content-Length') or 0)
                while True:
                    if cancelled and cancelled(): raise StoreError('已取消')
                    chunk=response.read(256*1024)
                    if not chunk: break
                    total+=len(chunk)
                    if total>limit: raise StoreError(f'{name} 太大')
                    chunks.append(chunk)
                    if progress: progress(total,size)
                return b''.join(chunks)
        except StoreError: raise
        except (urllib.error.URLError,OSError,ValueError) as error:
            last=str(getattr(error,'reason',error))
    raise StoreError(f'无法下载 {name}：{last or "网络不可用"}。可以在「版本与更新」里切换下载源后重试。')


def parse_index(raw,signature):
    try: update_signature.verify_manifest(raw,signature.decode('ascii','replace') if isinstance(signature,bytes) else signature)
    except ValueError: raise StoreError('功能包清单的签名校验失败，没有安装任何内容。')
    try: data=json.loads(raw.decode('utf-8'))
    except (UnicodeDecodeError,ValueError): raise StoreError('功能包清单格式不对。')
    if not isinstance(data,dict) or data.get('format')!=FORMAT or data.get('repository')!=UPDATE_REPOSITORY:
        raise StoreError('功能包清单不属于这个桌宠。')
    packages={}
    for item in data.get('packages',[]) if isinstance(data.get('packages'),list) else []:
        if not isinstance(item,dict): continue
        ext_id=item.get('id'); name=item.get('file')
        if not (isinstance(ext_id,str) and isinstance(name,str) and name==f"{asset_prefix()}Ext-{ext_id}-{item.get('version')}.zip"): continue
        if not (isinstance(item.get('sha256'),str) and len(item['sha256'])==64 and isinstance(item.get('bytes'),int) and 0<item['bytes']<=MAX_PACKAGE): continue
        if version_tuple(item.get('version'))==(0,): continue
        packages[ext_id]=dict(id=ext_id,version=str(item['version']),file=name,sha256=item['sha256'].lower(),bytes=item['bytes'],
                              host_api=item.get('host_api'),notes=str(item.get('notes') or '')[:2000],download_bytes=item.get('download_bytes',0))
    return packages


def fetch_index(source='auto',opener=None):
    """{id: package} from the signed index."""
    raw=fetch(INDEX,source,opener=opener); signature=fetch(INDEX+'.sig',source,limit=4096,opener=opener)
    return parse_index(raw,signature)


def safe_members(archive):
    total=0
    for info in archive.infolist():
        name=info.filename.replace('\\','/')
        parts=[p for p in name.split('/') if p]
        if name.startswith('/') or ':' in name or '..' in parts or not parts: raise StoreError(f'功能包里有不安全的路径：{info.filename}')
        total+=info.file_size
        if total>MAX_UNPACKED: raise StoreError('功能包解压后太大')
        yield info


def unpack(data,package,folder=None):
    """Check and unpack one downloaded package; returns its folder. The previous version is removed afterwards."""
    folder=PACKAGES if folder is None else folder
    if len(data)!=package['bytes'] or hashlib.sha256(data).hexdigest()!=package['sha256']:
        raise StoreError('下载的功能包与清单不一致（大小或 SHA-256 不对），没有安装。')
    import io
    home=pathlib.Path(folder)/package['id']; target=home/package['version']; temp=home/(package['version']+'.part')
    shutil.rmtree(temp,ignore_errors=True); temp.mkdir(parents=True)
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            for info in safe_members(archive):
                destination=temp.joinpath(*[p for p in info.filename.replace('\\','/').split('/') if p])
                if info.is_dir(): destination.mkdir(parents=True,exist_ok=True); continue
                destination.parent.mkdir(parents=True,exist_ok=True)
                with archive.open(info) as source,open(destination,'wb') as out: shutil.copyfileobj(source,out)
        manifest=json.loads((temp/'extension.json').read_text(encoding='utf-8'))
        if manifest.get('id')!=package['id'] or str(manifest.get('version'))!=package['version']:
            raise StoreError('功能包内容与清单不一致，没有安装。')
    except (zipfile.BadZipFile,OSError,ValueError,KeyError) as error:
        shutil.rmtree(temp,ignore_errors=True); raise StoreError(f'功能包无法解压：{error}')
    except StoreError:
        shutil.rmtree(temp,ignore_errors=True); raise
    if target.exists(): shutil.rmtree(target,ignore_errors=True)
    temp.rename(target)
    old=current(package['id'],folder)
    write_current(package['id'],dict(version=package['version'],sha256=package['sha256'],host_api=manifest.get('host_api')),folder)
    if old and old.get('version')!=package['version']: shutil.rmtree(home/old['version'],ignore_errors=True)
    return target


def current(ext_id,folder=None):
    folder=PACKAGES if folder is None else folder
    path=pathlib.Path(folder)/ext_id/'current.json'
    try: data=json.loads(path.read_text(encoding='utf-8'))
    except (OSError,ValueError): return None
    return data if isinstance(data,dict) and isinstance(data.get('version'),str) else None


def write_current(ext_id,data,folder=None):
    folder=PACKAGES if folder is None else folder
    path=pathlib.Path(folder)/ext_id/'current.json'; temp=path.with_suffix('.tmp')
    temp.write_text(json.dumps(data,ensure_ascii=False,indent=1),encoding='utf-8'); os.replace(temp,path)


def installed(ext_id,folder=None):
    """dict(version, host_api, path) of the installed package, or None."""
    folder=PACKAGES if folder is None else folder
    data=current(ext_id,folder)
    if not data: return None
    path=pathlib.Path(folder)/ext_id/data['version']
    if not (path/'extension.json').is_file(): return None
    return dict(data,path=path)


def installed_dir(ext_id,folder=None):
    folder=PACKAGES if folder is None else folder
    info=installed(ext_id,folder); return info['path'] if info else None


def remove(ext_id,folder=None):
    folder=PACKAGES if folder is None else folder
    home=pathlib.Path(folder)/ext_id
    if not home.is_dir(): return True
    shutil.rmtree(home,ignore_errors=True); return not home.exists()


def emit(signal,*args):
    """A worker thread reporting back; the page may have been closed meanwhile."""
    try: signal.emit(*args)
    except RuntimeError: pass


class PackageJob(QObject):
    """Fetch the index and one package in a worker thread; signals come back on the GUI thread."""
    progress=Signal(str,int,int)     # ext_id, bytes so far, total
    finished=Signal(str,bool,str)    # ext_id, ok, message
    index_ready=Signal(object,str)   # {id: package} or None, error text

    def __init__(self,parent=None):
        super().__init__(parent); self.running=set(); self.cancelled=set(); self.index=None

    def check(self,source='auto'):
        def run():
            try: self.index=fetch_index(source); emit(self.index_ready,self.index,'')
            except StoreError as error: emit(self.index_ready,None,str(error))
        threading.Thread(target=run,daemon=True).start()

    def install(self,ext_id,source='auto'):
        if ext_id in self.running: return False
        self.running.add(ext_id); self.cancelled.discard(ext_id)
        def run():
            try:
                index=fetch_index(source); self.index=index
                package=index.get(ext_id)
                if package is None: raise StoreError('发布页上还没有这个功能包。')
                data=fetch(package['file'],source,limit=MAX_PACKAGE,progress=lambda done,total:emit(self.progress,ext_id,done,total or package['bytes']),
                           cancelled=lambda:ext_id in self.cancelled)
                unpack(data,package)
                emit(self.finished,ext_id,True,package['version'])
            except StoreError as error: emit(self.finished,ext_id,False,str(error))
            except Exception as error: emit(self.finished,ext_id,False,f'安装出错：{error}')
            finally: self.running.discard(ext_id)
        threading.Thread(target=run,daemon=True).start(); return True

    def cancel(self,ext_id): self.cancelled.add(ext_id)
