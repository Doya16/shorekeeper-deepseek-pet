"""拓展功能中心: the catalog, dependencies (asking before switching on what a feature needs, and before switching off
what another feature relies on), install / update / uninstall of the separately downloaded packages, and the page.
PackageTests build real packages and a signed list with a test key and install them from a local source."""
import json,os,pathlib,shutil,sys,tempfile,time,unittest,zipfile
from unittest.mock import patch
from PySide6.QtCore import QEventLoop,QTimer
from PySide6.QtWidgets import QApplication,QScrollArea,QLabel
HERE=pathlib.Path(__file__).resolve().parent
if str(HERE) not in sys.path: sys.path.insert(0,str(HERE))
import ext_helpers  # noqa: E402
from shorekeeper_pet import extensions,ext_store,update_signature  # noqa: E402
from shorekeeper_pet import pet as module  # noqa: E402
from shorekeeper_pet.config_io import save_atomic  # noqa: E402

METAPHORS=('弹药','扳机','开火','装填')


def wait_for(condition,seconds=20):
    loop=QEventLoop(); deadline=time.monotonic()+seconds
    while not condition() and time.monotonic()<deadline:
        QTimer.singleShot(30,loop.quit); loop.exec()
    return condition()


class RuleTests(unittest.TestCase):
    def test_switches_live_in_each_features_own_settings(self):
        self.assertFalse(any(extensions.enabled({},i) for i in extensions.IDS))
        self.assertTrue(extensions.enabled(dict(external_interface=dict(enabled=True)),'interface'))
        self.assertTrue(extensions.enabled(dict(voice_commands=dict(enabled=True)),'voice'))

    def test_dependencies(self):
        s=dict(chat_input=dict(enabled=True),chat_model=dict(enabled=True))
        self.assertEqual(extensions.dependents(s,'typing'),['chat_model'])
        s['voice_commands']=dict(enabled=True); self.assertEqual(extensions.dependents(s,'typing'),[])  # voice still reaches the model
        self.assertEqual(extensions.dependents(dict(chat_input=dict(enabled=True)),'typing'),[])
        self.assertEqual(extensions.choices({},'chat_model'),['typing','voice']); self.assertEqual(extensions.choices({},'interface'),[])
        self.assertEqual(extensions.choices(dict(chat_input=dict(enabled=True)),'chat_model'),[])
        self.assertEqual(extensions.choices({},'typing'),['chat_model','interface','voice'])
        self.assertEqual(extensions.choices({},'chat_model',ready=lambda n:n!='typing'),['voice','typing'])

    def test_nothing_of_the_features_ships_with_the_program(self):
        program=module.ROOT/'shorekeeper_pet'
        for name in ('voice_commands','pet_api','pet_interface','chat_model','chat_input','voice_page','interface_page','typing_page','chat_model_page','chat_service'):
            self.assertFalse((program/f'{name}.py').exists(),name)
        self.assertFalse((module.ROOT/'resources'/'voice-listener').exists())
        for ext_id in extensions.IDS: self.assertTrue((module.ROOT/'extensions'/ext_id/'extension.json').is_file(),ext_id)


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app=QApplication.instance() or QApplication([]); cls.app.setQuitOnLastWindowClosed(False)

    def make_pet(self):
        # Installing, updating and removing packages re-imports their modules; other test modules hold the ones from
        # the source tree, so put those back afterwards.
        saved={k:v for k,v in sys.modules.items() if k.startswith('pet_ext_')}; saved_path=list(sys.path)
        def restore():
            for k in [k for k in sys.modules if k.startswith('pet_ext_')]: del sys.modules[k]
            sys.modules.update(saved); sys.path[:]=saved_path
        self.addCleanup(restore)
        self.temp=tempfile.TemporaryDirectory(); self.root=pathlib.Path(self.temp.name); path=self.root/'settings.json'
        save_atomic(path,dict(appearance=dict(audio_muted=True)))
        self.patches=[patch.object(module,'SETTINGS',path),patch.object(ext_store,'PACKAGES',self.root/'packages')]
        for p in self.patches: p.start()
        self.pet=p=module.Pet(offline=True); p.timer.stop(); p.slow_timer.stop()
        self.voice=patch.object(p.voice,'trigger',return_value=True); self.voice.start()
        p.open_preferences('拓展功能'); self.app.processEvents(); self.d=p.preferences; self.c=self.d.extensions
        self.questions=[]; self.answers=[]
        self.c.ask=lambda title,text,buttons:(self.questions.append((title,text,[b[0] for b in buttons])),self.answers.pop(0))[1]

    def tearDown(self):
        self.voice.stop(); p=self.pet
        p.extensions.shutdown()
        for w in (p.chat_input,p.preferences,p.doc_viewer):
            if w: w.hide(); w.deleteLater()
        p.voice.stop(); p.hide()
        for x in self.patches: x.stop()
        self.app.processEvents(); self.temp.cleanup()

    def on(self,ext_id): return extensions.enabled(self.pet.settings,ext_id)

    def labels(self): return [self.c.list.item(i).text().split('\n') for i in range(self.c.list.count())]


class CenterTests(Base):
    """The center's rules, with packages 'installed' straight from the source tree when asked for."""
    def setUp(self):
        self.installed=set(); self.model=False; self.started=[]
        def installed(ext_id,folder=None): return ext_helpers.source_installed(ext_id) if ext_id in self.installed else None
        self.store=patch.object(ext_store,'installed',installed); self.store.start(); self.addCleanup(self.store.stop)
        self.make_pet()
        # The package download, done at once; the voice model download, under the test's control.
        def install(ext_id,source='auto'):
            self.installed.add(ext_id); QTimer.singleShot(0,lambda:self.c.package_finished(ext_id,True,'1.0.0')); return True
        self.c.jobs.install=install
        host=self.pet.extensions; load=host.load
        def loaded(ext_id):
            ext=load(ext_id)
            if ext is not None and ext_id=='voice' and not getattr(ext,'faked',False): self.fake_voice(ext)
            if ext is not None and ext_id=='interface':  # never the real port 47920
                module_=sys.modules[type(ext).__module__.rsplit('.',1)[0]+'.pet_interface']
                patcher=patch.object(module_,'DEFAULT_PORT',0); patcher.start(); self.addCleanup(patcher.stop)
                folder=patch.object(module_,'FOLDER',self.root/'interface'); folder.start(); self.addCleanup(folder.stop)
            return ext
        host.load=loaded

    def fake_voice(self,voice):
        # Never the real model on this computer: the test decides whether it is there.
        voice.faked=True; voice.needs_download=lambda:not self.model
        voice.start_download=lambda:self.started.append('voice') or True; voice.downloading=lambda:False; voice.apply=lambda:None

    def settle(self):
        for _ in range(10): self.app.processEvents()

    def install(self,ext_id):
        ok=self.c.install(ext_id); self.settle(); return ok

    def test_the_page_lists_every_feature_with_four_tabs(self):
        d=self.d; c=self.c
        self.assertIs(d.tabs.currentWidget(),c)
        for title in ('语音指令','外部程序接口','打字输入框','对话模型'): self.assertNotIn(title,[d.tabs.tabText(i) for i in range(d.tabs.count())])
        self.assertEqual(self.labels(),[['语音指令','未安装'],['对话模型','未安装'],['外部程序接口','未安装'],['打字输入框','未安装']])
        self.assertEqual([c.tabs.tabText(i) for i in range(c.tabs.count())],['介绍','演示','设置','开发文档'])
        for row,ext in enumerate(extensions.CATALOG):
            c.list.setCurrentRow(row); self.app.processEvents()
            self.assertEqual(c.title.text(),ext['name']); self.assertFalse(c.install_button.isHidden()); self.assertTrue(c.enable.isHidden())
            self.assertIsNone(c.settings_page())  # settings come with the package
            self.assertIn('安装后',c.settings_stack.currentWidget().text())
            # The intro lives in the program package, so a one-click update (program files only) carries it.
            name=f"{module.__package__}/extension_docs/{ext['intro']}"
            self.assertTrue(__import__(module.__package__+'.update_package',fromlist=['x']).program_file(name),name)
            intro=(module.ROOT/name).read_text('utf8'); self.assertIn(intro.splitlines()[0][2:],c.intro.toPlainText())
            self.assertFalse([w for w in METAPHORS if w in intro],ext['intro'])
            self.assertIn('安装后在这里阅读',c.dev.toPlainText()); self.assertIn(f"extensions/{ext['id']}/docs/",c.dev.toPlainText())
            self.assertIn('演示视频还在制作中',c.demo_text.text()); self.assertFalse(c.demo_button.isVisible())
            self.assertIn('功能包',c.size.text())
        d.select_page('打字输入框'); self.assertEqual(c.current,'typing'); self.assertEqual(c.tabs.currentIndex(),2)
        d.select_page('字体与大小'); self.assertEqual(d.tabs.tabText(d.tabs.currentIndex()),'字体与大小')

    def test_installing_the_chat_model_switches_on_the_typing_bar(self):
        c=self.c; c.select('chat_model'); self.answers=['typing','yes']
        self.assertTrue(self.install('chat_model'))
        self.assertEqual(self.questions[0][2],['typing','voice',None])  # no 'only this one': the model needs a way in
        self.assertIn('功能包',self.questions[1][1])
        self.assertTrue(self.on('typing') and self.on('chat_model')); self.assertEqual(self.installed,{'typing','chat_model'})
        self.assertEqual(dict(self.labels())['对话模型'],'已启用'); self.assertTrue(c.enable.isChecked()); self.assertTrue(c.settings_page().isEnabled())
        self.assertFalse(c.settings_page('chat_model').findChild(QLabel) is None)
        self.assertFalse(self.pet.extensions.get('chat_model').page.enabled.isVisible())  # the center's switch is the only one
        self.assertIn('对话模型',c.dev.toPlainText())  # the package's own document

    def test_choosing_voice_waits_for_the_model_and_switches_on_after_it(self):
        c=self.c; self.answers=['voice','yes']
        self.assertTrue(self.install('chat_model'))
        self.assertEqual(self.started,['voice']); self.assertIn('voice',c.pending)
        self.assertFalse(self.on('voice')); self.assertTrue(self.on('chat_model'))
        self.model=True; c.extra_finished('voice',True,'完成'); self.assertTrue(self.on('voice')); self.assertFalse(c.pending)
        # A model download that fails leaves the feature installed but off.
        c.set_enabled('voice',False); self.model=False; self.answers=['yes']
        c.toggle('voice',True); self.settle(); c.extra_finished('voice',False,'网络错误')
        self.assertFalse(self.on('voice')); self.assertIn('网络错误',self.d.status.text())

    def test_cancel_and_declining_the_download_change_nothing(self):
        c=self.c; self.answers=[None]; self.assertFalse(self.install('chat_model'))
        self.answers=['voice',None]; self.assertFalse(self.install('chat_model'))
        self.assertFalse(any(self.on(i) for i in extensions.IDS)); self.assertEqual(self.installed,set())

    def test_the_typing_bar_may_go_alone_or_with_a_helper(self):
        c=self.c; self.answers=['','yes']; self.assertTrue(self.install('typing'))
        self.assertEqual(self.questions[0][2],['chat_model','interface','voice','',None])
        self.assertTrue(self.on('typing')); self.assertFalse(self.on('chat_model'))
        c.switch_off('typing'); self.answers=['interface','yes']; c.toggle('typing',True); self.settle()
        self.assertTrue(self.on('typing') and self.on('interface')); self.assertTrue(self.pet.extensions.get('interface').api.listening())
        # An installed feature with its needs met is switched on without a question.
        asked=len(self.questions); c.toggle('interface',False); c.toggle('interface',True); self.assertEqual(len(self.questions),asked)

    def test_switching_off_what_another_feature_needs(self):
        c=self.c; self.answers=['typing','yes']; self.install('chat_model')
        self.answers=[None]; self.assertFalse(c.toggle('typing',False)); self.assertTrue(self.on('typing'))
        self.assertIn('「对话模型」',self.questions[-1][1])
        self.answers=['one']; self.assertTrue(c.toggle('typing',False)); self.assertFalse(self.on('typing')); self.assertTrue(self.on('chat_model'))
        c.set_enabled('typing',True); self.answers=['all']
        self.assertTrue(c.toggle('typing',False)); self.assertFalse(self.on('typing') or self.on('chat_model'))
        asked=len(self.questions); c.set_enabled('chat_model',True); c.toggle('chat_model',False); self.assertEqual(len(self.questions),asked)

    def test_uninstall_removes_the_package_and_keeps_the_settings(self):
        c=self.c; self.model=True; self.answers=['yes']; self.install('voice'); self.assertTrue(self.on('voice'))
        voice=self.pet.extensions.get('voice'); removed=[]
        voice.own_download=lambda:True; voice.remove_download=lambda:removed.append(1) or True
        with patch.object(ext_store,'remove',lambda ext_id,folder=None:self.installed.discard(ext_id) or True):
            self.answers=[None]; self.assertFalse(c.uninstall('voice')); self.assertIn('voice',self.installed)
            self.answers=['yes']; self.assertTrue(c.uninstall('voice'))
        self.assertEqual(removed,[]); self.assertNotIn('voice',self.installed); self.assertIsNone(self.pet.extensions.get('voice'))
        self.assertEqual(self.questions[-1][2],['all','yes',None]); self.assertIn('识别模型',self.questions[-1][1]+str(self.questions[-1]))
        self.assertIn('voice_commands',module.load_settings())  # its settings stay for a later install
        self.assertEqual(dict(self.labels())['语音指令'],'未安装'); self.assertIsNone(c.settings_page('voice'))

    def test_an_update_on_the_list_replaces_the_package(self):
        c=self.c; self.answers=['typing','yes']; self.install('chat_model'); c.select('chat_model')
        self.assertFalse(c.update_button.isVisible())
        c.index_arrived({'chat_model':dict(id='chat_model',version='1.1.0',file='x',sha256='0'*64,bytes=10,host_api=1,notes='支持配音',download_bytes=0)},'')
        self.assertEqual(dict(self.labels())['对话模型'],'有更新'); self.assertEqual(dict(self.labels())['打字输入框'],'已启用')
        self.assertFalse(c.update_button.isHidden()); self.assertIn('v1.1.0',c.update_button.text()); self.assertIn('支持配音',c.update_note.text())
        before=self.pet.extensions.get('chat_model'); c.update_button.click(); self.settle()
        after=self.pet.extensions.get('chat_model'); self.assertIsNotNone(after); self.assertIsNot(before,after)
        self.assertTrue(self.on('chat_model')); self.assertIsNotNone(c.settings_page('chat_model'))

    def test_a_broken_package_is_reported_and_never_stops_the_pet(self):
        self.installed.add('interface')
        with patch.object(self.pet.extensions,'guard',wraps=self.pet.extensions.guard):
            with patch('importlib.import_module',side_effect=ImportError('坏掉的包')):
                self.assertIsNone(self.c.load('interface'))
        self.c.refresh(); self.assertEqual(dict(self.labels())['外部程序接口'],'无法加载')
        self.c.select('interface'); self.assertIn('坏掉的包',self.c.size.text())
        self.pet.on_typed('你好'); self.pet.tick()  # the pet goes on

    def test_no_sideways_scrolling_at_the_smallest_window(self):
        self.answers=['interface','yes']; self.install('typing'); self.answers=['yes']; self.install('chat_model')
        self.model=True; self.answers=['yes']; self.install('voice')
        d=self.d; d.resize(d.minimumWidth(),d.minimumHeight()); d.show(); self.app.processEvents()
        for ext in extensions.CATALOG:
            d.select_page(ext['name']); self.app.processEvents(); page=d.current_page()
            self.assertIsInstance(page,QScrollArea,ext['name']); self.assertEqual(page.horizontalScrollBar().maximum(),0,ext['name'])
            words=' '.join(label.text() for label in page.findChildren(QLabel)); self.assertFalse([w for w in METAPHORS if w in words],ext['name'])


class PackageTests(Base):
    """Real packages, a signed list and the download path, from a local source folder."""
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        cls.work=tempfile.TemporaryDirectory(); work=pathlib.Path(cls.work.name)
        key=Ed25519PrivateKey.generate(); cls.public=key.public_key().public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw)
        (work/'key.pem').write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
        sys.path.insert(0,str(module.ROOT/'tools')); import package_extensions
        cls.source=work/'release'; cls.packages=package_extensions.main(['--out',str(cls.source),'--test-key',str(work/'key.pem'),'interface','typing','voice'])
        cls.package_tool=package_extensions; cls.key=work/'key.pem'

    @classmethod
    def tearDownClass(cls): cls.work.cleanup()

    def setUp(self):
        self.keys=patch.object(update_signature,'PUBLIC_KEYS',(self.public,)); self.keys.start(); self.addCleanup(self.keys.stop)
        self.env=patch.dict(os.environ,{ext_store.SOURCE_ENV:str(self.source)}); self.env.start(); self.addCleanup(self.env.stop)
        self.make_pet()

    def install(self,ext_id):
        self.c.install(ext_id)
        self.assertTrue(wait_for(lambda:ext_id not in self.c.jobs.running and self.pet.extensions.get(ext_id) is not None),self.d.status.text())
        for _ in range(5): self.app.processEvents()

    def test_the_packages_carry_only_what_they_need(self):
        names={p['id']:p['file'] for p in self.packages}
        from shorekeeper_pet.ext_host import PROFILE
        self.assertEqual(names['voice'],PROFILE['asset_prefix']+'Ext-voice-'+__import__('json').loads((pathlib.Path(__file__).resolve().parents[1]/'extensions/voice/extension.json').read_text('utf8'))['version']+'.zip')
        with zipfile.ZipFile(self.source/names['voice']) as z: voice=set(z.namelist())
        for need in ('extension.json','pet_ext_voice/extension.py','pet_ext_voice/voice_commands.py','listener/listen.js','listener/engine.js',
                     'listener/mic-capture.exe','listener/vendor/pinyin-pro/LICENSE','docs/voice-commands.md'): self.assertIn(need,voice)
        self.assertFalse([n for n in voice if n.startswith('tests/') or '__pycache__' in n or n.startswith('tools/')])
        with zipfile.ZipFile(self.source/names['interface']) as z: self.assertIn('examples/pet_api_client.py',z.namelist())
        from shorekeeper_pet.paths import UPDATE_REPOSITORY
        index=json.loads((self.source/ext_store.INDEX).read_text('utf-8')); self.assertEqual(index['repository'],UPDATE_REPOSITORY)
        # The same sources make the same bytes.
        again=pathlib.Path(self.root)/'again'; self.package_tool.main(['--out',str(again),'interface'])
        self.assertEqual((again/names['interface']).read_bytes(),(self.source/names['interface']).read_bytes())

    def test_install_load_switch_on_and_uninstall(self):
        c=self.c; self.answers=['','yes']; self.install('typing')
        self.assertTrue(self.on('typing')); self.assertEqual(dict(self.labels())['打字输入框'],'已启用')
        folder=self.root/'packages'/'typing'/'1.0.0'; self.assertTrue((folder/'pet_ext_typing'/'chat_input.py').is_file())
        self.assertEqual(ext_store.current('typing',self.root/'packages')['version'],'1.0.0')
        menu=self.pet.context_menu(); self.assertIn('和守岸人说句话…',[a.text() for a in menu.actions()]); menu.deleteLater()
        self.answers=['yes']; self.assertTrue(c.uninstall('typing'))
        self.assertFalse((self.root/'packages'/'typing').exists()); self.assertIsNone(self.pet.extensions.get('typing'))
        menu=self.pet.context_menu(); self.assertNotIn('和守岸人说句话…',[a.text() for a in menu.actions()]); menu.deleteLater()

    def test_a_package_that_does_not_match_the_list_is_refused(self):
        bad=pathlib.Path(self.root)/'bad'; shutil.copytree(self.source,bad)
        name=next(p['file'] for p in self.packages if p['id']=='interface')
        with zipfile.ZipFile(bad/name,'a') as z: z.writestr('extra.txt','x')
        with patch.dict(os.environ,{ext_store.SOURCE_ENV:str(bad)}):
            self.answers=['yes']; self.c.install('interface')
            self.assertTrue(wait_for(lambda:'interface' not in self.c.jobs.running))
            for _ in range(5): self.app.processEvents()
        self.assertIn('不一致',self.d.status.text()); self.assertIsNone(self.pet.extensions.get('interface'))
        self.assertFalse((self.root/'packages'/'interface').exists())

    def test_a_list_signed_with_another_key_is_refused(self):
        with patch.object(update_signature,'PUBLIC_KEYS',(b'\x01'*32,)):
            with self.assertRaises(ext_store.StoreError) as caught: ext_store.fetch_index()
        self.assertIn('签名',str(caught.exception))
        index=self.source/ext_store.INDEX
        with self.assertRaises(ext_store.StoreError): ext_store.parse_index(index.read_bytes()+b' ',(self.source/(ext_store.INDEX+'.sig')).read_bytes())

    def test_unsafe_paths_in_a_package_are_refused(self):
        import hashlib,io
        data=io.BytesIO()
        with zipfile.ZipFile(data,'w') as z: z.writestr('extension.json','{}'); z.writestr('../evil.txt','x')
        raw=data.getvalue(); package=dict(id='typing',version='9.0.0',sha256=hashlib.sha256(raw).hexdigest(),bytes=len(raw))
        with self.assertRaises(ext_store.StoreError): ext_store.unpack(raw,package,self.root/'packages')
        self.assertFalse((self.root/'evil.txt').exists())

    def test_an_update_replaces_the_running_package(self):
        self.answers=['','yes']; self.install('typing'); old=self.pet.extensions.get('typing')
        newer=pathlib.Path(self.root)/'newer'; shutil.copytree(module.ROOT/'extensions'/'typing',newer/'typing')
        manifest=json.loads((newer/'typing'/'extension.json').read_text('utf-8')); manifest['version']='1.0.1'
        (newer/'typing'/'extension.json').write_text(json.dumps(manifest),encoding='utf-8')
        out=pathlib.Path(self.root)/'release2'
        with patch.object(self.package_tool,'SOURCE',newer): self.package_tool.main(['--out',str(out),'--test-key',str(self.key),'typing'])
        with patch.dict(os.environ,{ext_store.SOURCE_ENV:str(out)}):
            self.c.check(); self.assertTrue(wait_for(lambda:self.c.index is not None and self.c.has_update('typing')))
            self.c.select('typing'); self.assertIn('v1.0.1',self.c.update_button.text())
            self.c.update_package('typing')
            self.assertTrue(wait_for(lambda:'typing' not in self.c.jobs.running and self.pet.extensions.get('typing') not in (None,old)))
            for _ in range(5): self.app.processEvents()
        self.assertEqual(ext_store.current('typing',self.root/'packages')['version'],'1.0.1')
        self.assertFalse((self.root/'packages'/'typing'/'1.0.0').exists()); self.assertTrue(self.on('typing'))
        self.assertIn('已更新到 v1.0.1',self.d.status.text())

    def test_installed_packages_start_with_the_pet(self):
        self.answers=['','yes']; self.install('typing')
        self.pet.extensions.shutdown(); self.assertIsNone(self.pet.extensions.get('typing'))
        self.pet.start_extensions(); self.assertIsNotNone(self.pet.extensions.active('typing'))


if __name__=='__main__': unittest.main()
