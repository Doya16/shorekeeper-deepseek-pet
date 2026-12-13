"""拓展功能的宿主：加载已安装的拓展功能包，并在桌宠和各个包之间传递事件。

拓展功能（语音指令、外部程序接口、对话模型、打字输入框）不随程序发布。用户在 设置 → 拓展功能 里点「安装」后，
ext_store.py 下载经过签名校验的功能包，解压到 <桌宠文件夹>/extension-packages/<id>/<版本>/；本模块把它导入并交给桌宠。

一个功能包是一个 Python 包 pet_ext_<id>，里面的 Extension 类继承 ExtensionBase。包内代码通过别名 pet_host 使用
桌宠自己的模块（例如 from pet_host.appearance import font），所以同一份代码适用于各个桌宠；桌宠之间不同的内容
（名字、唤醒词、默认指令表、对话人设）在 PROFILE 里。

接口约定见 docs/extensions/README.md。
"""
import datetime,importlib,json,sys,traceback,uuid
# Standard modules the packages use. Imported here so that the frozen program carries them (PyInstaller only bundles
# what the program itself imports); see also the hidden imports in tools/build_portable.py.
import base64,binascii,hashlib,hmac,itertools,math,os,re,secrets,shutil,threading,time,unicodedata,urllib.error,urllib.parse,urllib.request,zipfile  # noqa: F401
if sys.platform=='win32':
    import ctypes,ctypes.wintypes  # noqa: F401
from PySide6.QtCore import QObject,Signal
from .paths import ROOT
from . import ext_store

HOST_API=1
LOG=ROOT/'extension-packages'/'extensions-log.txt'

# What differs between the pets. The packages read it through host.profile.
PROFILE=dict(
    id='shorekeeper',name='守岸人',program='shorekeeper-deepseek-pet',data_dirname='shorekeeper-pet',user_agent='shorekeeper-pet',
    asset_prefix='Shorekeeper-DeepSeek-',  # release file names: <prefix>Ext-<id>-<version>.zip
    source_prefix='',                  # where extensions/ sits in the GitHub repository (market edition: desktop/)
    key_entropy=b'shorekeeper-pet chat-model key v1',
    wake_words=['守岸人', '手岸人', '首岸人', '守安人', '守按人', '受岸人', '守岸'],
    wake_hint='守岸人',
    # The shipped voice-command table: the interactions by name (her pictures are chosen per preset).
    commands=[
        {'phrases': ['摸摸头', '摸摸', '抱抱', '摸一下', '拍拍'], 'state': 'pet'},
        {'phrases': ['奶茶', '递奶茶', '休息一下', '喝杯奶茶'], 'state': 'feed'},
        {'phrases': ['贴贴'], 'state': 'drop'},
        {'phrases': ['陪着我', '陪我一会儿', '待机'], 'state': 'idle'},
        {'phrases': ['想一想', '思考一下'], 'state': 'thinking'},
        {'phrases': ['看书去', '查资料'], 'state': 'reading'},
        {'phrases': ['写点东西', '记下来'], 'state': 'writing'},
        {'phrases': ['开工', '干活'], 'state': 'working'},
        {'phrases': ['等等我', '等一下'], 'state': 'waiting'},
        {'phrases': ['点头', '同意吗', '对不对'], 'state': 'done'},
        {'phrases': ['道歉', '错了没'], 'state': 'error'},
        {'phrases': ['摇头', '先停一下'], 'state': 'paused'},
        {'phrases': ['晚安', '睡觉去'], 'state': 'unknown'},
    ],
    # Expressions the chat model may ask for.
    actions=(('点头', 'done'), ('摇头', 'paused'), ('等你回应', 'waiting'), ('道歉', 'error'), ('被摸头', 'pet'), ('喝奶茶', 'feed'), ('贴贴', 'drop'), ('思考', 'thinking'), ('看书', 'reading'), ('晚安', 'unknown')),
    persona='你是「守岸人」，住在用户电脑桌面上的桌宠，平时陪用户写代码、做事情。\n说话平静、温和，带着关心，像可靠的朋友；用简体中文口语回答，一般一到三句话，不超过 80 个字。\n不要使用 Markdown、列表、代码块或表情符号。不知道的事情直接说不知道，不要编造。\n你看不到用户的屏幕和文件，也不能替用户执行任何操作；需要写代码、改文件或查资料时，建议用户交给 DeepSeek Harness。',
)

# User messages (typed, or spoken after her name) as every package sees them.
MESSAGE_VERSION=1
MAX_TEXT=1000
TEXT_SECONDS=(3.0,30.0,4.0)  # words alone stay min..max seconds, chars per second in between


def now():
    return datetime.datetime.now().astimezone().isoformat(timespec='seconds')


def make_message(source,text,command=''):
    """One user message: what interface/messages.jsonl records and the 'message' event carries."""
    return dict(version=MESSAGE_VERSION,id=uuid.uuid4().hex,time=now(),source=source,text=str(text)[:MAX_TEXT],command=command or '')


def text_seconds(text):
    low,high,rate=TEXT_SECONDS
    return min(high,max(low,len(str(text))/rate))


class _HostAlias:
    """Import hook: pet_host and pet_host.<module> are the pet's own package and modules (the same module objects,
    never second copies), so `from pet_host.appearance import font` works in every pet."""
    NAME='pet_host'

    def find_spec(self,name,path=None,target=None):
        if name==self.NAME or name.startswith(self.NAME+'.'):
            import importlib.util
            return importlib.util.spec_from_loader(name,self)
        return None

    def create_module(self,spec):
        return importlib.import_module(__package__+spec.name[len(self.NAME):])

    def exec_module(self,module):
        pass


def alias():
    """Let the packages import the pet's own modules as pet_host."""
    if not any(isinstance(f,_HostAlias) for f in sys.meta_path): sys.meta_path.insert(0,_HostAlias())
    package=sys.modules[__package__]
    sys.modules.setdefault(_HostAlias.NAME,package)
    for name,module in list(sys.modules.items()):
        if name.startswith(__package__+'.'): sys.modules.setdefault(_HostAlias.NAME+name[len(__package__):],module)


def log(line):
    try:
        LOG.parent.mkdir(parents=True,exist_ok=True)
        if LOG.is_file() and LOG.stat().st_size>512*1024: LOG.replace(LOG.with_suffix('.1.txt'))
        with open(LOG,'a',encoding='utf-8',newline='\n') as f: f.write(f'{now()} {line}\n')
    except OSError: pass


class ExtensionBase(QObject):
    """What every package's Extension class starts from. Anything it does not define itself is looked up on the pet,
    so the settings pages can treat it like the pet (ext.save_settings(), ext.show_doc(...), ext.options …)."""
    ID=''
    SETTINGS_KEY=''   # the settings.json section holding its options, with an 'enabled' switch

    def __init__(self,host):
        super().__init__(host); self.host=host; self.pet=host.pet; self.page=None

    def __getattr__(self,name):
        if name.startswith('__') or name in ('host','pet','page'): raise AttributeError(name)
        return getattr(self.__dict__['pet'] if 'pet' in self.__dict__ else None,name)

    @property
    def profile(self): return PROFILE

    def package_dir(self): return ext_store.installed_dir(self.ID)

    # Switch and lifetime.
    def enabled(self):
        item=self.pet.settings.get(self.SETTINGS_KEY)
        return isinstance(item,dict) and item.get('enabled') is True

    def set_enabled(self,on):
        raise NotImplementedError

    def apply(self):
        """Start or stop whatever runs in the background to match the switch."""

    def shutdown(self):
        """The pet closes, or the package is about to be removed or replaced."""

    # What 安装 downloads besides the package (语音指令: the recognition model).
    def needs_download(self): return False
    def start_download(self): return False
    def cancel_download(self): pass
    def downloading(self): return False
    def own_download(self): return False
    def remove_download(self): return False
    download_finished=Signal(bool,str)

    # The settings page (设置 tab in the extension center): build(prefs, page) returns an object with refresh().
    def build_page(self,prefs,page): return None

    def refresh_page(self):
        if self.page is not None: self.page.refresh()


class ExtensionHost(QObject):
    """Loads installed packages and passes the pet's events to them. Every call into a package is guarded: a broken
    package is reported in the extension center and never stops the pet."""
    changed=Signal()

    def __init__(self,pet):
        super().__init__(pet); self.pet=pet; self.loaded={}; self.errors={}
        alias()

    @property
    def profile(self): return PROFILE

    def load(self,ext_id):
        if ext_id in self.loaded: return self.loaded[ext_id]
        info=ext_store.installed(ext_id)
        if info is None: return None
        if info.get('host_api')!=HOST_API:
            self.errors[ext_id]=f"这个功能包需要较新的桌宠程序（接口版本 {info.get('host_api')}，本程序为 {HOST_API}），请先更新桌宠。"
            return None
        folder=str(info['path']); name='pet_ext_'+ext_id
        try:
            # Always this installed copy, never one of the same name already imported from somewhere else.
            loaded=sys.modules.get(name)
            if loaded is not None and not str(getattr(loaded,'__file__','') or '').startswith(folder): self.forget_modules(name,'')
            if folder in sys.path: sys.path.remove(folder)
            sys.path.insert(0,folder)
            module=importlib.import_module(name)
            ext=module.Extension(self)
        except Exception as error:
            self.errors[ext_id]=f'功能包无法加载：{error}'; log(f'load {ext_id} failed\n'+traceback.format_exc())
            self.forget_modules(name,folder); return None
        self.errors.pop(ext_id,None); self.loaded[ext_id]=ext; log(f"loaded {ext_id} {info.get('version')}")
        return ext

    def forget_modules(self,name,folder):
        for key in [k for k in sys.modules if k==name or k.startswith(name+'.')]: del sys.modules[key]
        while folder and folder in sys.path: sys.path.remove(folder)
        importlib.invalidate_caches()

    def unload(self,ext_id):
        ext=self.loaded.pop(ext_id,None)
        if ext is None: return
        self.guard(ext_id,'shutdown',ext.shutdown)
        if ext.page is not None:
            try: ext.page.deleteLater() if hasattr(ext.page,'deleteLater') else None
            except RuntimeError: pass
        folder=str(ext_store.installed_dir(ext_id) or '')
        self.forget_modules('pet_ext_'+ext_id,folder)
        try: ext.deleteLater()
        except RuntimeError: pass
        log(f'unloaded {ext_id}')

    def get(self,ext_id): return self.loaded.get(ext_id)

    def active(self,ext_id):
        """The package, if it is installed, loaded and switched on."""
        ext=self.loaded.get(ext_id)
        return ext if ext is not None and self.guard(ext_id,'enabled',ext.enabled,default=False) else None

    def guard(self,ext_id,what,fn,*args,default=None):
        try: return fn(*args)
        except Exception as error:
            self.errors[ext_id]=f'{what} 出错：{error}'; log(f'{ext_id}.{what} failed\n'+traceback.format_exc()); return default

    def start(self,catalog_ids):
        """At start-up: load every installed package and start the ones switched on."""
        for ext_id in catalog_ids:
            ext=self.load(ext_id)
            if ext is not None: self.guard(ext_id,'apply',ext.apply)
        self.changed.emit()

    def emit(self,event,*args):
        """Pass a pet event to every loaded package that handles it (method on_<event>)."""
        for ext_id,ext in list(self.loaded.items()):
            fn=getattr(type(ext),'on_'+event,None)
            if fn is not None: self.guard(ext_id,'on_'+event,fn,ext,*args)

    def ask(self,event,*args):
        """The first loaded package's non-empty answer to a question (method answer_<event>), else None."""
        for ext_id,ext in list(self.loaded.items()):
            fn=getattr(type(ext),'answer_'+event,None)
            if fn is not None:
                value=self.guard(ext_id,'answer_'+event,fn,ext,*args)
                if value: return value
        return None

    def shutdown(self):
        """The pet closes: every package stops what it runs (its modules stay imported; the process ends anyway)."""
        for ext_id,ext in list(self.loaded.items()): self.guard(ext_id,'shutdown',ext.shutdown)
        self.loaded.clear()
