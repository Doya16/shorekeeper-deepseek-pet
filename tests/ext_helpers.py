"""Test helpers for the 拓展功能 packages in extensions/<id>/: run them straight from the source tree.

use(case): for one test, every package counts as installed from its source folder (no download).
with_extensions(pet, *ids): load those packages into the pet and return a view on the pet that also answers with the
packages' own attributes (pet.set_voice_options(...) reaches the voice package), so a test can be written against
"the pet with these features" as the user sees it. The view is for tests only; the program never mixes them.
"""
import json,pathlib,sys
from unittest.mock import patch

ROOT=pathlib.Path(__file__).resolve().parents[1]
SOURCE=ROOT/'extensions'
for folder in [str(ROOT)]+[str(p) for p in sorted(SOURCE.iterdir()) if (p/'extension.json').is_file()]:
    if folder not in sys.path: sys.path.insert(0,folder)
from shorekeeper_pet import ext_store,ext_host  # noqa: E402
ext_host.alias()
IDS=('voice','chat_model','interface','typing')


def source_installed(ext_id,folder=None):
    path=SOURCE/ext_id
    if not (path/'extension.json').is_file(): return None
    data=json.loads((path/'extension.json').read_text(encoding='utf-8'))
    return dict(version=data['version'],host_api=data['host_api'],sha256='',path=path)


def use(case):
    """Every package counts as installed (from its source folder) until the test ends."""
    patcher=patch.object(ext_store,'installed',source_installed); patcher.start(); case.addCleanup(patcher.stop)


class PetWithExtensions:
    def __init__(self,pet): object.__setattr__(self,'_pet',pet)

    def _owner(self,name):
        pet=object.__getattribute__(self,'_pet')
        if name in pet.__dict__ or hasattr(type(pet),name): return pet
        for ext in pet.extensions.loaded.values():
            if name in ext.__dict__ or hasattr(type(ext),name): return ext
        return pet

    def __getattr__(self,name): return getattr(self._owner(name),name)

    def __setattr__(self,name,value): setattr(self._owner(name),name,value)

    @property
    def real(self): return object.__getattribute__(self,'_pet')


def with_extensions(pet,*ids):
    for ext_id in ids or IDS:
        if pet.extensions.load(ext_id) is None: raise AssertionError(f'{ext_id}: {pet.extensions.errors.get(ext_id)}')
    return PetWithExtensions(pet)
