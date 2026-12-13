"""对话模型: settings, the request, reply parsing, errors, the encrypted key, the history, and the pet answering typed
messages through a fake OpenAI-compatible server on 127.0.0.1 (no real service, no cost)."""
import pathlib as _p,sys as _s; _s.path.insert(0,str(_p.Path(__file__).resolve().parents[3]/'tests'))
import ext_helpers  # noqa: E402,F401  (package sources on sys.path, pet_host alias)
import http.server,json,pathlib,tempfile,threading,time,unittest
from unittest.mock import patch
from PySide6.QtWidgets import QApplication,QScrollArea
from pet_ext_chat_model import chat_model
from pet_ext_interface import pet_interface as api
from shorekeeper_pet import pet as module
from shorekeeper_pet.config_io import save_atomic,bundle_payload

KEY='sk-test-1234567890abcdef'


class FakeService:
    """A tiny OpenAI-compatible server. behaviour: status, body (dict or bytes), delay; requests are recorded."""
    def __init__(self):
        self.requests=[]; self.behaviour=dict(status=200,body=self.reply('你好呀，我在呢。'),delay=0.0); service=self
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def answer(self):
                length=int(self.headers.get('Content-Length') or 0)
                raw=self.rfile.read(length) if length else b''
                service.requests.append(dict(method=self.command,path=self.path,headers=dict(self.headers),body=json.loads(raw) if raw else None))
                b=service.behaviour; time.sleep(b.get('delay',0))
                body=b['body'] if isinstance(b['body'],bytes) else json.dumps(b['body'],ensure_ascii=False).encode('utf8')
                try:
                    self.send_response(b['status']); self.send_header('Content-Type','application/json'); self.send_header('Content-Length',str(len(body))); self.end_headers(); self.wfile.write(body)
                except OSError: pass  # the client gave up (timeout test)
            do_GET=answer; do_POST=answer
        self.server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler); self.server.daemon_threads=True
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
        self.url=f'http://127.0.0.1:{self.server.server_address[1]}'

    @staticmethod
    def reply(content,finish='stop',usage=True):
        body=dict(id='x',model='fake-model',choices=[dict(index=0,message=dict(role='assistant',content=content),finish_reason=finish)])
        if usage: body['usage']=dict(prompt_tokens=120,completion_tokens=12,total_tokens=132)
        return body

    def close(self): self.server.shutdown(); self.server.server_close()


def opts(**changes):
    o=dict(chat_model.DEFAULTS); o.update(changes); return o


class OptionTests(unittest.TestCase):
    def test_defaults_are_off_and_values_are_limited(self):
        o=chat_model.options({}); self.assertFalse(o['enabled']); self.assertFalse(o['include_tasks']); self.assertEqual(o['provider'],'deepseek')
        o=chat_model.options(dict(chat_model=dict(enabled=1,provider='other',memory_rounds=500,max_tokens=1,timeout='slow',persona='   ',base_url=' https://x.example/v1 ')))
        self.assertFalse(o['enabled']); self.assertEqual(o['provider'],'deepseek'); self.assertEqual((o['memory_rounds'],o['max_tokens'],o['timeout']),(50,50,60))
        self.assertEqual(o['persona'],chat_model.DEFAULT_PERSONA); self.assertEqual(o['base_url'],'https://x.example/v1')

    def test_endpoint(self):
        self.assertEqual(chat_model.endpoint('https://api.deepseek.com','chat/completions'),'https://api.deepseek.com/chat/completions')
        self.assertEqual(chat_model.endpoint('https://g.example/v1beta/openai/','models'),'https://g.example/v1beta/openai/models')
        self.assertEqual(chat_model.endpoint('https://x.example/v1/chat/completions','chat/completions'),'https://x.example/v1/chat/completions')
        for bad in ('','api.deepseek.com','ftp://x'):
            with self.assertRaises(chat_model.ChatError) as caught: chat_model.endpoint(bad,'models')
            self.assertEqual(caught.exception.code,'bad_settings')


class MessageTests(unittest.TestCase):
    def history(self,rounds):
        rows=[]
        for i in range(rounds): rows+=[dict(role='user',content=f'问{i}'),dict(role='assistant',content=f'答{i}')]
        return rows

    def test_persona_actions_memory_and_task_note(self):
        m=chat_model.build_messages(opts(memory_rounds=2),self.history(5),'现在呢')
        self.assertEqual(m[0]['role'],'system'); self.assertIn('守岸人',m[0]['content']); self.assertIn('[动作:名称]',m[0]['content'])
        self.assertEqual([x['content'] for x in m[1:]],['问3','答3','问4','答4','现在呢'])
        m=chat_model.build_messages(opts(memory_rounds=0,actions=False,persona='你是测试'),self.history(3),'嗨','任务动态')
        self.assertEqual(len(m),2); self.assertNotIn('动作',m[0]['content']); self.assertTrue(m[0]['content'].startswith('你是测试')); self.assertIn('任务动态',m[0]['content'])
        # A cut that would start with her reply drops it, so every reply keeps its question.
        rows=[dict(role='assistant',content='孤立的回答')]+self.history(1)
        self.assertEqual([x['content'] for x in chat_model.build_messages(opts(memory_rounds=1),rows,'x')[1:]],['问0','答0','x'])

    def test_task_note(self):
        note=chat_model.task_note(dict(state='working',active=True,title='重构接口'),[dict(state='done',title='写测试',time=0),dict(state='error',title='打包',time=0)])
        self.assertIn('正在执行任务「重构接口」',note); self.assertIn('「写测试」已完成',note); self.assertIn('「打包」出错了',note)
        self.assertIn('没有在执行任务',chat_model.task_note(dict(state='idle'),[]))

    def test_reply_parsing(self):
        self.assertEqual(chat_model.parse_reply('[动作:点头] 好呀，我们开始吧。'),('好呀，我们开始吧。','done'))
        self.assertEqual(chat_model.parse_reply('【动作：贴贴】嘿嘿'),('嘿嘿','drop'))
        self.assertEqual(chat_model.parse_reply('[动作:跳舞] 不认识的动作'),('不认识的动作',''))
        self.assertEqual(chat_model.parse_reply('<think>先想想</think>好的[动作:摇头]'),('好的',''))
        text,_=chat_model.parse_reply('啊'*400); self.assertEqual(len(text),chat_model.MAX_REPLY); self.assertTrue(text.endswith('…'))


class ServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.fake=FakeService()

    @classmethod
    def tearDownClass(cls): cls.fake.close()

    def setUp(self): self.fake.requests.clear(); self.fake.behaviour=dict(status=200,body=FakeService.reply('你好呀'),delay=0.0)

    def o(self,**changes): return opts(**dict(dict(base_url=self.fake.url,model='fake-model'),**changes))

    def test_success_sends_bearer_key_model_and_limit(self):
        result=chat_model.complete(self.o(max_tokens=123),KEY,[dict(role='user',content='嗨')])
        self.assertEqual(result['content'],'你好呀'); self.assertEqual(result['usage'],dict(prompt_tokens=120,completion_tokens=12,total_tokens=132))
        request=self.fake.requests[-1]
        self.assertEqual((request['method'],request['path']),('POST','/chat/completions'))
        self.assertEqual(request['headers']['Authorization'],'Bearer '+KEY); self.assertNotIn(KEY,request['path'])
        self.assertEqual((request['body']['model'],request['body']['max_tokens'],request['body']['stream']),('fake-model',123,False))

    def test_errors_are_explained(self):
        cases={401:'auth',403:'auth',402:'balance',429:'rate_limit',404:'not_found',400:'bad_request',503:'server'}
        for status,code in cases.items():
            self.fake.behaviour=dict(status=status,body=dict(error=dict(message='detail from service')),delay=0)
            with self.assertRaises(chat_model.ChatError) as caught: chat_model.complete(self.o(),KEY,[dict(role='user',content='x')])
            self.assertEqual(caught.exception.code,code,status); self.assertIn('detail from service',caught.exception.message); self.assertNotIn(KEY,caught.exception.message)
        self.fake.behaviour=dict(status=200,body=b'<html>not json</html>',delay=0)
        with self.assertRaises(chat_model.ChatError) as caught: chat_model.complete(self.o(),KEY,[])
        self.assertEqual(caught.exception.code,'bad_response')
        self.fake.behaviour=dict(status=200,body=FakeService.reply('',finish='length'),delay=0)
        with self.assertRaises(chat_model.ChatError) as caught: chat_model.complete(self.o(),KEY,[])
        self.assertEqual(caught.exception.code,'empty'); self.assertIn('回复长度上限',caught.exception.message)
        with self.assertRaises(chat_model.ChatError) as caught: chat_model.complete(self.o(),'',[])
        self.assertEqual(caught.exception.code,'no_key')
        with self.assertRaises(chat_model.ChatError) as caught: chat_model.complete(self.o(model=''),KEY,[])
        self.assertEqual(caught.exception.code,'bad_settings')

    def test_timeout_and_unreachable(self):
        self.fake.behaviour=dict(status=200,body=FakeService.reply('迟到'),delay=1.5)
        with self.assertRaises(chat_model.ChatError) as caught: chat_model.complete(self.o(timeout=.5),KEY,[])
        self.assertEqual(caught.exception.code,'timeout')
        import socket
        s=socket.socket(); s.bind(('127.0.0.1',0)); port=s.getsockname()[1]; s.close()
        with self.assertRaises(chat_model.ChatError) as caught: chat_model.complete(opts(base_url=f'http://127.0.0.1:{port}',model='m',timeout=5),KEY,[])
        self.assertEqual(caught.exception.code,'network')

    def test_model_list(self):
        self.fake.behaviour=dict(status=200,body=dict(object='list',data=[dict(id='models/gemini-b'),dict(id='a-model'),dict(id='a-model'),dict(x=1)]),delay=0)
        self.assertEqual(chat_model.list_models(self.o(),KEY),['a-model','gemini-b'])
        self.assertEqual((self.fake.requests[-1]['method'],self.fake.requests[-1]['path']),('GET','/models'))


class StoreTests(unittest.TestCase):
    def setUp(self): self.temp=tempfile.TemporaryDirectory(); self.folder=pathlib.Path(self.temp.name)/'chat'

    def tearDown(self): self.temp.cleanup()

    def test_key_is_encrypted_and_can_be_removed(self):
        self.assertFalse(chat_model.has_key(self.folder)); self.assertEqual(chat_model.load_key(self.folder),'')
        chat_model.save_key('  '+KEY+'\n',self.folder)
        raw=(self.folder/chat_model.KEY_FILE).read_bytes(); self.assertNotIn(KEY.encode(),raw); self.assertNotIn(KEY[-8:].encode(),raw)
        self.assertEqual(chat_model.load_key(self.folder),KEY); self.assertEqual(chat_model.mask(KEY),'sk-…cdef')
        for bad in ('','sk with space'):
            with self.assertRaises(chat_model.ChatError): chat_model.save_key(bad,self.folder)
        (self.folder/chat_model.KEY_FILE).write_bytes(b'not protected data'); self.assertEqual(chat_model.load_key(self.folder),'')
        chat_model.clear_key(self.folder); self.assertFalse(chat_model.has_key(self.folder)); chat_model.clear_key(self.folder)

    def test_history(self):
        self.assertEqual(chat_model.load_history(self.folder),[])
        rows=[dict(role='user' if i%2==0 else 'assistant',content=str(i)) for i in range(chat_model.MAX_HISTORY+10)]
        chat_model.save_history(rows,self.folder); kept=chat_model.load_history(self.folder)
        self.assertEqual(len(kept),chat_model.MAX_HISTORY); self.assertEqual(kept[-1]['content'],str(chat_model.MAX_HISTORY+9))
        (self.folder/chat_model.HISTORY).write_text('{broken','utf8'); self.assertEqual(chat_model.load_history(self.folder),[])
        chat_model.clear_history(self.folder); chat_model.clear_history(self.folder); self.assertFalse((self.folder/chat_model.HISTORY).exists())


class PetTests(unittest.TestCase):
    """The pet answering typed messages with the fake service; muted and offscreen."""
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([]); cls.app.setQuitOnLastWindowClosed(False); cls.fake=FakeService()

    @classmethod
    def tearDownClass(cls): cls.fake.close()

    def setUp(self):
        self.fake.requests.clear(); self.fake.behaviour=dict(status=200,body=FakeService.reply('[动作:点头] 收到，我们继续吧。'),delay=0.0)
        self.temp=tempfile.TemporaryDirectory(); self.root=pathlib.Path(self.temp.name); path=self.root/'settings.json'
        save_atomic(path,dict(appearance=dict(audio_muted=True))); self.settings_path=path
        self.folder=self.root/'chat'
        self.patches=[patch.object(module,'SETTINGS',path),patch.object(api,'FOLDER',self.root/'interface'),patch.object(api,'DEFAULT_PORT',0),
                      patch.object(chat_model,'FOLDER',self.folder)]
        for p in self.patches: p.start()
        ext_helpers.use(self); self.pet=p=ext_helpers.with_extensions(module.Pet(offline=True)); p.timer.stop(); p.slow_timer.stop(); p.request_timer.stop()
        p.voice_listener.find_runner=lambda:None
        self.voice=patch.object(p.voice,'trigger',return_value=True); self.voice.start()
        self.events=[]
        p.show(); self.app.processEvents()

    def tearDown(self):
        self.voice.stop(); p=self.pet
        if p.chat_service: p.chat_service.cancel()
        if p.api: p.api.stop()
        for w in (p.chat_input,p.preferences,p.doc_viewer):
            if w: w.hide(); w.deleteLater()
        p.voice_listener.stop(); p.extensions.shutdown(); p.voice.stop(); p.hide()
        for x in self.patches: x.stop()
        self.app.processEvents(); self.temp.cleanup()

    def wait(self,condition,timeout=10.0):
        end=time.monotonic()+timeout
        while time.monotonic()<end:
            self.app.processEvents()
            if condition(): return True
            time.sleep(.01)
        return condition()

    def turn_on(self,**changes):
        chat_model.save_key(KEY)
        self.assertTrue(self.pet.set_chat_model_options(enabled=True,base_url=self.fake.url,model='fake-model',**changes))

    def test_typed_message_gets_her_reply_with_an_action(self):
        p=self.pet; self.turn_on(); p.set_typing(True); p.open_chat(); bar=p.chat_input
        bar.edit.setPlainText('今天写到哪了？'); bar.send()
        self.assertEqual(p.said_text,'……'); self.assertTrue(bar.cooling()); self.assertEqual(bar.mode,'reply')
        self.assertTrue(self.wait(lambda:p.said_text=='收到，我们继续吧。'),p.chat_status)
        self.assertFalse(bar.cooling()); self.assertEqual(p.controller.state,'done')
        sent=self.fake.requests[-1]['body']['messages']; self.assertEqual(sent[-1],dict(role='user',content='今天写到哪了？'))
        self.assertNotIn('DeepSeek Harness 现在',sent[0]['content'])  # task progress is off by default
        history=chat_model.load_history(); self.assertEqual([m['role'] for m in history],['user','assistant']); self.assertEqual(history[0]['content'],'今天写到哪了？')
        self.assertIn('120 + 12 = 132 tokens',p.chat_status)
        # The next message carries the previous round.
        p.on_typed('那继续'); self.assertTrue(self.wait(lambda:not p.chat_service.busy))
        self.assertEqual([m['content'] for m in self.fake.requests[-1]['body']['messages'][1:]],['今天写到哪了？','[动作:点头] 收到，我们继续吧。','那继续'])

    def test_key_never_reaches_settings_or_exports(self):
        p=self.pet; self.turn_on(persona=chat_model.DEFAULT_PERSONA); p.on_typed('嗨'); self.assertTrue(self.wait(lambda:not p.chat_service.busy))
        text=self.settings_path.read_text('utf8'); self.assertNotIn(KEY,text); self.assertNotIn(KEY[-8:],text)
        saved=json.loads(text)['chat_model']; self.assertTrue(saved['enabled']); self.assertNotIn('persona',saved)  # the shipped persona is not copied
        cfg,files,_=bundle_payload(p.settings,self.root,portable=False)
        self.assertFalse([name for name in files if name.startswith('chat/')]); self.assertNotIn(KEY,json.dumps(cfg,ensure_ascii=False))

    def test_without_key_busy_and_errors(self):
        p=self.pet; p.set_chat_model_options(enabled=True,base_url=self.fake.url,model='fake-model')
        p.on_typed('嗨'); self.assertIn('API Key',p.said_text); self.assertEqual(self.fake.requests,[])
        chat_model.save_key(KEY); self.fake.behaviour=dict(status=200,body=FakeService.reply('慢慢来'),delay=.6)
        p.on_typed('第一句'); p.on_typed('第二句'); self.assertIn('上一句我还在想',p.said_text)
        self.assertTrue(self.wait(lambda:p.said_text=='慢慢来')); self.assertEqual(len(self.fake.requests),1)
        self.fake.behaviour=dict(status=401,body=dict(error=dict(message='bad key')),delay=0)
        p.set_typing(True); p.open_chat(); p.chat_input.edit.setPlainText('再来'); p.chat_input.send()
        self.assertTrue(self.wait(lambda:'对话模型出错了' in p.said_text)); self.assertIn('API Key 无效',p.said_text)
        self.assertFalse(p.chat_input.cooling()); self.assertIn('出错',p.chat_status)
        self.assertEqual(len(chat_model.load_history()),2)  # only the round that succeeded

    def test_turning_off_drops_the_waiting_reply(self):
        p=self.pet; self.turn_on(); self.fake.behaviour=dict(status=200,body=FakeService.reply('太晚了'),delay=.5)
        p.on_typed('在吗'); self.assertTrue(p.chat_service.busy)
        p.set_chat_model_options(enabled=False); self.assertFalse(p.chat_service.busy); self.assertNotEqual(p.said_text,'……')
        time.sleep(.8); self.wait(lambda:False,.3)
        self.assertNotEqual(p.said_text,'太晚了'); self.assertEqual(chat_model.load_history(),[])
        p.on_typed('关了以后'); self.assertIn('请先在「设置 → 拓展功能」里启用',p.said_text)

    def test_commands_come_first_and_task_progress_is_optional(self):
        p=self.pet; self.turn_on(); p.set_voice_options(enabled=True)
        p.on_typed('摸摸头'); self.assertEqual(self.fake.requests,[]); self.assertEqual(p.controller.state,'pet')
        p.on_status(dict(state='done',events=[dict(state='done',thread_id='t1',title='整理接口文档',ended=1.0)]))
        self.assertEqual(list(p.chat_tasks)[-1]['title'],'整理接口文档')
        p.on_typed('刚才做完了什么？'); self.assertTrue(self.wait(lambda:not p.chat_service.busy))
        self.assertNotIn('整理接口文档',json.dumps(self.fake.requests[-1]['body'],ensure_ascii=False))
        p.set_chat_model_options(include_tasks=True); p.on_typed('现在呢？'); self.assertTrue(self.wait(lambda:not p.chat_service.busy))
        self.assertIn('「整理接口文档」已完成',self.fake.requests[-1]['body']['messages'][0]['content'])

    def test_interface_events_mark_the_message_and_carry_the_reply(self):
        p=self.pet; self.turn_on(); self.assertTrue(p.set_interface(True))
        sent=[]; real=p.api.broadcast; p.api.broadcast=lambda name,data:(sent.append((name,data)),real(name,data))
        p.on_typed('你好'); self.assertTrue(self.wait(lambda:any(n=='chat.reply' for n,_ in sent)))
        message=next(d for n,d in sent if n=='message'); reply=next(d for n,d in sent if n=='chat.reply')
        self.assertEqual(message['answered_by'],'chat_model'); self.assertEqual(reply['reply_to'],message['id'])
        self.assertEqual((reply['text'],reply['action']),('收到，我们继续吧。','done'))
        logged=[json.loads(l) for l in (api.FOLDER/api.MESSAGES).read_text('utf8').splitlines()]; self.assertEqual(logged[-1]['answered_by'],'chat_model')
        self.fake.behaviour=dict(status=500,body=b'oops',delay=0); p.on_typed('再说一句')
        self.assertTrue(self.wait(lambda:any(n=='chat.failed' for n,_ in sent)))
        self.assertEqual(next(d for n,d in sent if n=='chat.failed')['code'],'server')

    def test_settings_page(self):
        p=self.pet; p.open_preferences(); self.app.processEvents(); d=p.preferences
        d.select_page('对话模型'); self.assertEqual(d.extensions.current,'chat_model')
        page=p.extensions.get('chat_model').page; self.assertFalse(page.enabled.isChecked()); self.assertIn('还没有保存',page.key_state.text())
        page.key.setText(KEY); page.save_key(); self.assertEqual(page.key.text(),''); self.assertIn('sk-…cdef',page.key_state.text())
        page.base_url.setText(self.fake.url); page.base_url.editingFinished.emit(); page.model.setEditText('fake-model'); page.save_model()
        self.assertEqual((p.chat_model_options()['base_url'],p.chat_model_options()['model']),(self.fake.url,'fake-model'))
        page.run_test(); self.assertTrue(self.wait(lambda:page.result.text().startswith('连接成功')),page.result.text())
        self.assertEqual(chat_model.load_history(),[])  # a test is not part of her conversation
        self.fake.behaviour=dict(status=200,body=dict(data=[dict(id='m-1'),dict(id='m-2')]),delay=0)
        page.fetch_models(); self.assertTrue(self.wait(lambda:page.model.count()==2)); self.assertEqual(page.model.currentText(),'fake-model')
        page.provider.setCurrentIndex(page.provider.findData('gemini'))
        self.assertEqual(p.chat_model_options()['base_url'],chat_model.PROVIDERS['gemini'][1])
        page.persona.setPlainText('你是测试人设'); page.save_persona(); self.assertEqual(p.chat_model_options()['persona'],'你是测试人设')
        page.reset_persona(); self.assertNotIn('persona',p.settings['chat_model'])
        page.clear_key(); self.assertFalse(chat_model.has_key())
        scroll=d.current_page(); self.assertIs(scroll,d.extensions.settings_page('chat_model')); self.assertIsInstance(scroll,QScrollArea)


if __name__=='__main__': unittest.main()
