"""Voice and typed commands: settings, matching, the model download, and listen.js driven end to end with stand-ins."""
import pathlib as _p,sys as _s; _s.path.insert(0,str(_p.Path(__file__).resolve().parents[3]/'tests'))
import ext_helpers  # noqa: E402,F401  (package sources on sys.path, pet_host alias)
import hashlib,io,json,os,pathlib,shutil,subprocess,tempfile,time,unittest
from unittest.mock import patch
from PySide6.QtCore import QEventLoop,QTimer
from PySide6.QtWidgets import QApplication
from pet_ext_voice import voice_commands as vc
from pet_host.ext_host import PROFILE
# Some cases use the first pet's own command table (the others ship the generic one); told apart by its content.
SHOREKEEPER=any('康神开播了' in c['phrases'] for c in PROFILE['commands'])
ROWS=len(PROFILE['commands']); WAKE=PROFILE['wake_words'][0]
READ=next(c['phrases'][0] for c in PROFILE['commands'] if c['state']=='reading')
from shorekeeper_pet import pet as module
from shorekeeper_pet.config_io import save_atomic

HERE=pathlib.Path(__file__).resolve().parent/'voice-listener'
NODE=shutil.which('node')


def wait_for(condition,seconds=15):
    loop=QEventLoop(); deadline=time.monotonic()+seconds
    while not condition() and time.monotonic()<deadline:
        QTimer.singleShot(50,loop.quit); loop.exec()
    return condition()


class OptionTests(unittest.TestCase):
    def test_off_by_default_with_the_prototype_table(self):
        o=vc.options({})
        self.assertFalse(o['enabled']);self.assertTrue(o['require_wake_word']);self.assertEqual(o['wake_words'],list(PROFILE['wake_words']))
        self.assertEqual(len(o['commands']),ROWS);self.assertEqual({c['state'] for c in o['commands']}-set(vc.STATES),set())

    def test_saved_values_are_cleaned(self):
        o=vc.options(dict(voice_commands=dict(enabled=True,wake_words='小爱、 守岸人,,',require_wake_word=False,vad_threshold=5,
            cooldown=float('nan'),commands=[dict(phrases='拍拍、拍拍 抱抱',state='pet'),dict(phrases=['x'],state='nope'),dict(phrases=[],state='feed'),'bad'])))
        self.assertTrue(o['enabled']);self.assertFalse(o['require_wake_word']);self.assertEqual(o['wake_words'],['小爱','守岸人'])
        self.assertEqual(o['commands'],[dict(phrases=['拍拍','抱抱'],state='pet')]);self.assertEqual(o['vad_threshold'],.9);self.assertEqual(o['cooldown'],2.0)
        self.assertEqual(vc.options(dict(voice_commands=dict(wake_words='')))['wake_words'],vc.DEFAULT_WAKE_WORDS)

    def test_the_listener_gets_labels_and_detector_settings(self):
        config=vc.listener_config(vc.options({}),{'pet':'摸摸头'})
        self.assertEqual(config['commands'][0],dict(phrases=['摸摸头','摸摸','抱抱','摸一下','拍拍'],state='pet',label='摸摸头'))
        for key in ('wakeWords','requireWakeWord','cooldownSeconds','vadThreshold','minSilenceSeconds','threads'):self.assertIn(key,config)


class TypedTests(unittest.TestCase):
    def setUp(self):self.o=vc.options({})

    def test_typed_lines(self):
        for text,state in (('摸摸头','pet'),('守岸人，摸摸头！','pet'),('休息一下','feed'),('摸摸投','pet'),
                           ('今天天气不错',None),('',None),('守岸人',None)):
            self.assertEqual(vc.match_typed(text,self.o),state,text)

    @unittest.skipUnless(SHOREKEEPER,"Shorekeeper's own table")
    def test_typed_lines_of_her_own_table(self):
        for text,state in (('小爱 晚安','unknown'),('康神开播啦','writing'),('同意不同意','paused')):
            self.assertEqual(vc.match_typed(text,self.o),state,text)

    def test_every_shipped_phrase_reaches_its_state(self):
        for row in PROFILE['commands']:
            for phrase in row['phrases']:
                self.assertEqual(vc.match_typed(phrase,self.o),row['state'],phrase)
                self.assertEqual(vc.match_typed(f'{WAKE}，{phrase}',self.o),row['state'],phrase)

    def test_the_users_own_phrases_count(self):
        o=vc.options(dict(voice_commands=dict(commands=[dict(phrases=['举高高'],state='drag')])))
        self.assertEqual(vc.match_typed('举高高',o),'drag');self.assertIsNone(vc.match_typed('摸摸头',o))


class ModelTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=pathlib.Path(self.temp.name)
        self.files=[(name,f'x/{name}',len(body),hashlib.sha256(body).hexdigest(),body) for name,body in (('model.int8.onnx',b'm'*300000),('tokens.txt',b't'*5000),('silero_vad.onnx',b'v'*7000))]
        self.patches=[patch.object(vc,'MODEL_FILES',tuple(f[:4] for f in self.files)),patch.object(vc,'MODEL_BYTES',sum(f[2] for f in self.files)),
                      patch.object(vc,'MODEL_HOME',self.root/'own'),patch.object(vc,'HARNESS_MODEL',self.root/'harness')]
        for p in self.patches:p.start()
    def tearDown(self):
        for p in self.patches:p.stop()
        self.temp.cleanup()

    def opener(self,fail_once=(),corrupt=()):
        bodies={f[1]:f[4] for f in self.files};calls=[];failed=set()
        class Response(io.BytesIO):
            status=206
            def __enter__(self):return self
            def __exit__(self,*a):self.close()
        def open_(request,timeout=30):
            path=request.full_url.split('/',3)[3];calls.append((request.full_url,request.get_header('Range')))
            if path in fail_once and path not in failed:failed.add(path);raise OSError('reset by peer')
            start=int(request.get_header('Range').split('=')[1].rstrip('-'))
            body=bodies[path] if path not in corrupt else b'z'*len(bodies[path])
            response=Response(body[start:]);response.status=206 if start else 200;return response
        return open_,calls

    def test_downloads_verifies_and_finds_the_model(self):
        self.assertIsNone(vc.model_dir())
        opener,calls=self.opener(fail_once={'x/tokens.txt'});d=vc.ModelDownload(origins=('https://a','https://b'),opener=opener)
        results=[];d.finished.connect(lambda ok,text:results.append(ok))
        with patch.object(vc.time,'sleep'):d.run()
        self.assertEqual(results,[True]);self.assertEqual(vc.model_dir(),self.root/'own')
        self.assertFalse(list((self.root/'own').glob('*.part')))

    def test_resumes_a_partial_file_and_rejects_a_bad_checksum(self):
        (self.root/'own').mkdir();(self.root/'own'/'model.int8.onnx.part').write_bytes(self.files[0][4][:1000])
        opener,calls=self.opener();d=vc.ModelDownload(origins=('https://a',),opener=opener);d.run()
        self.assertIn(('https://a/x/model.int8.onnx','bytes=1000-'),calls);self.assertEqual(vc.model_dir(),self.root/'own')
        for f in (self.root/'own').iterdir():f.unlink()
        opener,_=self.opener(corrupt={'x/tokens.txt'});d=vc.ModelDownload(origins=('https://a',),opener=opener)
        results=[];d.finished.connect(lambda ok,text:results.append((ok,text)))
        with patch.object(vc.time,'sleep'):d.run()
        self.assertFalse(results[0][0]);self.assertIn('tokens.txt',results[0][1]);self.assertIsNone(vc.model_dir())

    def test_harness_speech_model_is_reused(self):
        (self.root/'harness').mkdir(parents=True)
        for f in self.files:(self.root/'harness'/f[0]).write_bytes(b'other revision')
        self.assertEqual(vc.model_dir(),self.root/'harness')


@unittest.skipUnless(NODE,'needs Node to run listen.js')
class ListenerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([]);cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=pathlib.Path(self.temp.name)
        self.env=patch.dict(os.environ,dict(PET_VOICE_ENGINE=str(HERE/'stub_engine.js'),PET_VOICE_MIC_OVERRIDE=str(HERE/'fake_mic.js'),
                                            PET_VOICE_STUB_TEXTS=json.dumps(['今天天气不错','守岸人，摸摸头','守岸人','晚安'])))
        self.env.start();self.addCleanup(self.temp.cleanup);self.addCleanup(self.env.stop)

    def listener(self,**kw):
        l=vc.VoiceListener(None,find_runner=lambda:NODE,voice_home=self.root/'voice',find_model=lambda:self.root,**kw)
        self.addCleanup(l.stop);return l

    @unittest.skipUnless(SHOREKEEPER,"engine_check.js lists Shorekeeper's own table and its homophones")
    def test_engine_matching_with_the_default_table(self):
        path=self.root/'config.json';path.write_text(json.dumps(vc.listener_config(vc.options({}),{})),'utf-8')
        result=subprocess.run([NODE,str(HERE/'engine_check.js'),str(path)],capture_output=True,text=True,encoding='utf-8')
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)

    def test_commands_reach_the_pet_and_chatter_stays_in_memory_only(self):
        l=self.listener();commands=[];heard=[];states=[]
        l.command.connect(commands.append);l.heard.connect(heard.append);l.status.connect(lambda s,e:states.append(s))
        o=vc.options({});o['cooldown']=0;l.start(vc.listener_config(o,{'pet':'摸摸头','unknown':'等待更新'}))
        self.assertTrue(wait_for(lambda:len(commands)>=2),(states,heard))
        self.assertEqual([c['state'] for c in commands],['pet','unknown']);self.assertIn('listening',states)
        self.assertEqual(heard[0],dict(text='今天天气不错',match='no-wake-word',label='',body=''))
        self.assertEqual(heard[2]['match'],'wake-word-only')  # the name alone, then 「晚安」 within a few seconds
        l.stop();self.assertFalse(l.running);self.assertEqual(l.state,'off')
        log=(self.root/'voice'/'logs'/'listen.log').read_text('utf-8')
        self.assertIn('摸摸头',log);self.assertNotIn('今天天气',log)

    def test_settings_changes_reach_a_running_listener(self):
        os.environ['PET_VOICE_STUB_TEXTS']=json.dumps(['摸摸头','摸摸头'])
        l=self.listener();commands=[];heard=[];l.command.connect(commands.append);l.heard.connect(heard.append)
        o=vc.options({});l.start(vc.listener_config(o,{}))
        self.assertTrue(wait_for(lambda:len(heard)>=1));self.assertEqual(heard[0]['match'],'no-wake-word')
        o['require_wake_word']=False;o['cooldown']=0;l.start(vc.listener_config(o,{}))
        self.assertTrue(wait_for(lambda:len(commands)>=1));l.stop()

    def test_through_deepseek_harness_itself(self):
        from shorekeeper_pet.bridge import discover_deepseek
        harness=discover_deepseek('')
        if not harness:self.skipTest('DeepSeek Harness is not installed')
        l=self.listener();l.find_runner=lambda:harness;commands=[];l.command.connect(commands.append)
        l.start(vc.listener_config(vc.options({}),{}))
        self.assertTrue(wait_for(lambda:len(commands)>=1,30),l.state+' '+l.error);self.assertEqual(commands[0]['state'],'pet')

    def test_missing_pieces_are_reported_not_retried(self):
        for kw,state in ((dict(find_runner=lambda:None),'no-harness'),(dict(find_model=lambda:None),'no-model'),(dict(listener_dir=self.root),'engine-missing')):
            args=dict(find_runner=lambda:NODE,voice_home=self.root/'voice',find_model=lambda:self.root);args.update(kw)
            l=vc.VoiceListener(None,**args);l.start({});self.assertEqual(l.state,state);self.assertFalse(l.running);l.stop()


@unittest.skipUnless(shutil.which('ffmpeg'),'needs ffmpeg to decode her voice lines')
class RealRecognizerTests(unittest.TestCase):
    """listen.js under DeepSeek Harness with the real SenseVoice model, hearing her own recorded lines (no microphone)."""
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([]);cls.app.setQuitOnLastWindowClosed(False)
        from shorekeeper_pet.bridge import discover_deepseek
        cls.harness=discover_deepseek('');cls.model=vc.model_dir()
        if not cls.harness or not cls.model:raise unittest.SkipTest('needs DeepSeek Harness and the downloaded model')

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=pathlib.Path(self.temp.name);self.addCleanup(self.temp.cleanup)

    def hear(self,line,opts):
        pcm=self.root/'line.pcm';source=module.ROOT/'defaults'/'audio'/'守岸人语音'/line
        subprocess.run(['ffmpeg','-v','error','-y','-i',str(source),'-ac','1','-ar','16000','-f','s16le',str(pcm)],check=True)
        l=vc.VoiceListener(None,find_runner=lambda:self.harness,voice_home=self.root/'voice',find_model=lambda:self.model);self.addCleanup(l.stop)
        heard=[];commands=[];l.heard.connect(heard.append);l.command.connect(commands.append)
        with patch.dict(os.environ,dict(PET_VOICE_MIC_OVERRIDE=str(HERE/'file_mic.js'),PET_VOICE_MIC_FILE=str(pcm))):
            l.start(vc.listener_config(opts,{}))
            self.assertTrue(wait_for(lambda:heard,60),l.state+' '+l.error)
        wait_for(lambda:False,1.5);l.stop();return heard,commands

    def test_her_name_and_a_command_in_one_breath(self):
        o=vc.options({});o['commands'].append(dict(phrases=['变身'],state='pet'))
        heard,commands=self.hear('061-待机陪伴6.ogg',o)
        self.assertEqual([c['state'] for c in commands],['pet'],heard);self.assertIn('变身',commands[0]['text'])

    def test_her_name_without_a_command_does_nothing(self):
        heard,commands=self.hear('006-单击6.ogg',vc.options({}))
        self.assertEqual(commands,[],heard);self.assertTrue(any(h['match'] in ('no-command','wake-word-only') for h in heard),heard)

    def test_speech_without_her_name_does_nothing(self):
        heard,commands=self.hear('001-单击1.ogg',vc.options({}))
        self.assertEqual(commands,[],heard)


class PetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([]);cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=pathlib.Path(self.temp.name);self.path=self.root/'settings.json'
        save_atomic(self.path,dict(appearance=dict(audio_muted=True)))
        self.patch=patch.object(module,'SETTINGS',self.path);self.patch.start()
        ext_helpers.use(self);self.pet=ext_helpers.with_extensions(module.Pet(offline=True));self.pet.timer.stop();self.pet.slow_timer.stop()
        # Never the real listener in tests: it would load the model and could open the microphone.
        self.pet.voice_listener.find_runner=lambda:None
    def tearDown(self):
        self.pet.voice_listener.stop();self.pet.extensions.shutdown()
        for w in (self.pet.chat_input,self.pet.preferences):
            if w:w.hide();w.deleteLater()
        self.pet.voice.stop();self.pet.hide();self.patch.stop();self.app.processEvents();self.temp.cleanup()

    def long_ago(self):self.pet.controller.started=time.monotonic()-600

    def test_a_command_plays_her_reaction_and_ends_by_itself_even_when_locked(self):
        p=self.pet;p.set_option('interaction_locked',True)
        for state in ('pet','reading','drag','idle'):
            p.command_react(state);self.assertEqual(p.state,state);self.assertTrue(p.controller.bounded)
            self.long_ago();p.tick();self.assertNotEqual((p.state,p.controller.owner),(state,'interaction'),state)

    def test_typed_lines_react_or_say_she_does_not_know_yet(self):
        p=self.pet;p.on_typed('摸摸头');self.assertNotEqual(p.state,'pet')  # 语音指令 off: the table is not used
        p.set_voice_options(enabled=True);p.on_typed('守岸人，递奶茶');self.assertEqual(p.state,'feed')
        p.on_typed('帮我写个作业');self.assertIn('还不会',p.bubble_text())
        p.said_until=time.monotonic()-1;p.slow_tick();self.assertNotIn('还不会',p.bubble_text())

    def test_voice_settings_are_saved_and_off_stops_listening(self):
        p=self.pet;self.assertFalse(p.voice_options()['enabled'])
        self.assertTrue(p.set_voice_options(enabled=True,commands=[dict(phrases=['举高高'],state='drag')]))
        saved=module.load_settings()['voice_commands'];self.assertTrue(saved['enabled']);self.assertEqual(saved['commands'],[dict(phrases=['举高高'],state='drag')])
        p.on_typed('举高高');self.assertEqual(p.state,'drag')
        p.set_voice_options(enabled=False);self.assertEqual(p.voice_listener.state,'off')

    @unittest.skipUnless(NODE,'needs Node to run listen.js')
    def test_a_spoken_command_moves_the_pet(self):
        p=self.pet;l=p.voice_listener;l.find_runner=lambda:NODE;l.find_model=lambda:self.root;l.voice_home=self.root/'voice'
        with patch.dict(os.environ,dict(PET_VOICE_ENGINE=str(HERE/'stub_engine.js'),PET_VOICE_MIC_OVERRIDE=str(HERE/'fake_mic.js'),
                                        PET_VOICE_STUB_TEXTS=json.dumps([f'{WAKE}，{READ}']))):
            p.set_voice_options(enabled=True)
            self.assertTrue(wait_for(lambda:p.state=='reading'),l.state+' '+l.error)
        self.assertEqual(p.voice_heard['match'],'command')

    def test_the_settings_page_edits_the_table(self):
        p=self.pet;p.open_preferences('语音指令');page=p.extensions.get('voice').page
        self.assertEqual(page.table.rowCount(),ROWS);self.assertIn('未启用',page.status.text())
        page.table.item(0,0).setText('摸摸头、举高高');self.assertEqual(p.voice_options()['commands'][0]['phrases'],['摸摸头','举高高'])
        page.table.selectRow(ROWS-1);page.remove_rows();self.assertEqual(len(p.voice_options()['commands']),ROWS-1)
        page.reset_table();self.assertEqual(len(p.voice_options()['commands']),ROWS)


if __name__=='__main__':unittest.main()
