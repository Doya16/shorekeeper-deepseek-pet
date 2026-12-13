"""Maintainer tool: build the 拓展功能 packages from extensions/<id>/ and the signed package list.

usage: package_extensions.py --out DIR [--key KEY.pem] [--test-key KEY.pem] [ids...]

Writes, for the release page's `extensions` pre-release (see shorekeeper_pet/ext_store.py):
  <prefix>Ext-<id>-<version>.zip   one per package: extension.json, the pet_ext_<id> package, its docs and resources;
  extensions-index.json            every package's version, file, size and SHA-256;
  extensions-index.json.sig        signed with --key, which must be the key this program trusts (update_signature.py).
--test-key signs with any key (for tests: the pet then only accepts it with that key patched in).
The 语音指令 microphone helper (listener/mic-capture.exe) is compiled from source here, never taken prebuilt.
"""
import argparse,base64,hashlib,json,os,pathlib,subprocess,sys,tempfile,zipfile
root=pathlib.Path(__file__).resolve().parents[1]; sys.path.insert(0,str(root))
from shorekeeper_pet.paths import UPDATE_REPOSITORY
from shorekeeper_pet.ext_host import PROFILE,HOST_API
from shorekeeper_pet.ext_store import INDEX,FORMAT

SOURCE=root/'extensions'
SKIP_DIRS={'__pycache__','tests','tools'}
STAMP=(2026,1,1,0,0,0)  # fixed timestamps: the same sources give the same package bytes


def compiler():
    windows=pathlib.Path(os.environ.get('SystemRoot','C:/Windows'))
    for folder in ('Framework64','Framework'):
        path=windows/'Microsoft.NET'/folder/'v4.0.30319'/'csc.exe'
        if path.is_file(): return path
    raise SystemExit('csc.exe (.NET Framework 4) not found')


def build_mic_capture(out,version):
    """Windows lists it as 「<name> · 语音指令麦克风」 under microphone privacy."""
    numbers='.'.join((version.split('.')+['0'])[:4]); name=PROFILE['name']
    info=('using System.Reflection;\n'
          f'[assembly: AssemblyTitle("{name} · 语音指令麦克风")]\n[assembly: AssemblyDescription("{name} · 语音指令麦克风")]\n'
          f'[assembly: AssemblyProduct("{name}桌宠 · 语音指令")]\n[assembly: AssemblyCompany("Doya16")]\n'
          f'[assembly: AssemblyVersion("{numbers}")]\n[assembly: AssemblyFileVersion("{numbers}")]\n')
    with tempfile.TemporaryDirectory() as temp:
        info_path=pathlib.Path(temp)/'AssemblyInfo.cs'; info_path.write_text(info,'utf-8-sig')
        subprocess.run([str(compiler()),'/nologo','/optimize+','/target:exe','/platform:anycpu','/codepage:65001',
                        f'/out:{out}',str(SOURCE/'voice'/'tools'/'mic-capture'/'MicCapture.cs'),str(info_path)],check=True)
    return out


def files_of(folder):
    for path in sorted(folder.rglob('*')):
        rel=path.relative_to(folder)
        if path.is_dir() or any(part in SKIP_DIRS for part in rel.parts[:-1]) or path.suffix in ('.pyc',) or path.name.startswith('.token-'): continue
        yield rel.as_posix(),path


def build(ext_id,out):
    folder=SOURCE/ext_id; manifest=json.loads((folder/'extension.json').read_text(encoding='utf-8'))
    assert manifest['id']==ext_id and manifest['host_api']==HOST_API,(ext_id,manifest)
    version=manifest['version']; name=f"{PROFILE['asset_prefix']}Ext-{ext_id}-{version}.zip"; target=out/name
    entries=dict(files_of(folder))
    with tempfile.TemporaryDirectory() as temp:
        if ext_id=='voice': entries['listener/mic-capture.exe']=build_mic_capture(pathlib.Path(temp)/'mic-capture.exe',version)
        with zipfile.ZipFile(target,'w',zipfile.ZIP_DEFLATED,compresslevel=9) as archive:
            for arcname,path in sorted(entries.items()):
                info=zipfile.ZipInfo(arcname,STAMP); info.compress_type=zipfile.ZIP_DEFLATED; info.flag_bits|=0x800
                info.external_attr=0o644<<16; archive.writestr(info,path.read_bytes())
    data=target.read_bytes()
    return dict(id=ext_id,name=manifest['name'],version=version,file=name,sha256=hashlib.sha256(data).hexdigest(),bytes=len(data),
                host_api=HOST_API,notes=manifest.get('notes',''))


def sign(key_path,index,trusted=True):
    from cryptography.hazmat.primitives import serialization
    key=serialization.load_pem_private_key(pathlib.Path(key_path).read_bytes(),None)
    raw=index.read_bytes(); text=base64.b64encode(key.sign(raw)).decode('ascii')
    if trusted:
        from shorekeeper_pet.update_signature import verify_manifest
        verify_manifest(raw,text)  # refuses a key this program does not trust
    index.with_name(index.name+'.sig').write_text(text+'\n',encoding='ascii',newline='\n')


def main(argv=None):
    parser=argparse.ArgumentParser(); parser.add_argument('--out',required=True); parser.add_argument('--key'); parser.add_argument('--test-key')
    parser.add_argument('ids',nargs='*'); args=parser.parse_args(argv)
    out=pathlib.Path(args.out); out.mkdir(parents=True,exist_ok=True)
    ids=args.ids or sorted(p.name for p in SOURCE.iterdir() if (p/'extension.json').is_file())
    packages=[build(ext_id,out) for ext_id in ids]
    index=out/INDEX
    index.write_text(json.dumps(dict(format=FORMAT,repository=UPDATE_REPOSITORY,packages=packages),ensure_ascii=False,indent=1)+'\n',encoding='utf-8',newline='\n')
    if args.key: sign(args.key,index)
    elif args.test_key: sign(args.test_key,index,trusted=False)
    for p in packages: print(f"{p['file']}  {p['bytes']} bytes  {p['sha256']}")
    return packages


if __name__=='__main__': main()
