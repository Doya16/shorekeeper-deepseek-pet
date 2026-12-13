"""外部程序接口: validation, the queue, the local WebSocket/HTTP server, permission, events and the settings page."""
import base64,json,os,pathlib,sys,tempfile,unittest
from unittest.mock import patch
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
from api_helpers import PetCase,api,client,module,pet_api,wav
from PySide6.QtNetwork import QTcpServer,QHostAddress


def b64(path): return base64.b64encode(pathlib.Path(path).read_bytes()).decode('ascii')


class DataTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup); self.root=pathlib.Path(self.temp.name)

    def test_options_defaults_and_limits(self):
        o=api.options({}); self.assertEqual((o['enabled'],o['port'],o['queue_limit'],o['clients']),(False,api.DEFAULT_PORT,api.DEFAULT_QUEUE,[]))
        o=api.options(dict(external_interface=dict(enabled=True,port=80,queue_limit=9999,clients=[dict(app='a',token_sha256='x'),'bad',dict(app=1)])))
        self.assertEqual((o['enabled'],o['port'],o['queue_limit'],len(o['clients'])),(True,api.DEFAULT_PORT,api.DEFAULT_QUEUE,1))
        self.assertEqual(api.options(dict(external_interface=dict(port=50000,queue_limit=5)))['port'],50000)

    def test_say_fields(self):
        audio=wav(self.root/'reply.wav'); states=module.STATES
        r=api.validate_say(dict(audio_path='reply.wav',action='feed',subtitle='喝口奶茶吧',reply_to='m1',extra=1),self.root,states)
        self.assertEqual((r['audio'],r['cached'],r['action'],r['subtitle'],r['reply_to'],r['priority']),(str(audio.resolve()),False,'feed','喝口奶茶吧','m1','queue'))
        r=api.validate_say(dict(audio_base64=b64(audio),audio_format='WAV',priority='next'),self.root,states)
        self.assertTrue(r['cached']);self.assertEqual(pathlib.Path(r['audio']).read_bytes(),audio.read_bytes());self.assertEqual(r['priority'],'next')
        api.discard(r);self.assertFalse(pathlib.Path(r['audio']).exists())
        self.assertEqual(api.validate_say(dict(text='  你好  '),self.root,states)['text'],'你好')

    def test_say_rejections_say_why(self):
        audio=wav(self.root/'a.wav')
        cases=[({},'请求为空'),(dict(action='dance'),'未知的动作'),(dict(text=5),'必须是字符串'),(dict(reply_to='x'*65),'超过 64'),
               (dict(priority='now',text='a'),'priority'),(dict(audio_path='missing.wav'),'不存在'),(dict(audio_path='a.exe'),'只支持'),
               (dict(audio_path=str(audio),audio_base64=b64(audio),audio_format='wav'),'只能提供一个'),(dict(audio_base64=b64(audio)),'audio_format'),
               (dict(audio_base64='!!!',audio_format='wav'),'base64'),(dict(audio_base64=b64(audio),audio_format='exe'),'只支持'),(dict(text='字'*1001),'超过 1000')]
        for data,word in cases:
            with self.assertRaises(api.ApiError) as caught: api.validate_say(data,self.root,module.STATES)
            self.assertIn(word,caught.exception.message,data); self.assertEqual(caught.exception.code,'bad_request',data)
        with patch.object(api,'MAX_AUDIO',10),self.assertRaises(api.ApiError) as caught:
            api.validate_say(dict(audio_base64=b64(audio),audio_format='wav'),self.root,module.STATES)
        self.assertEqual(caught.exception.code,'too_large')
        with self.assertRaises(api.ApiError): api.validate_say(['x'],self.root,module.STATES)

    def test_queue_order_limit_and_clear(self):
        q=api.RequestQueue(4); item=lambda name,priority='queue':dict(request_id=name,priority=priority)
        self.assertEqual([q.add(item('a')),q.add(item('b')),q.add(item('n1','next')),q.add(item('n2','next'))],[1,2,1,2])
        self.assertEqual([r['request_id'] for r in q.items],['n1','n2','a','b'])
        with self.assertRaises(api.ApiError) as caught: q.add(item('c'))
        self.assertEqual(caught.exception.code,'queue_full')
        self.assertEqual(q.pop()['request_id'],'n1');self.assertEqual([r['request_id'] for r in q.clear()],['n2','a','b']);self.assertEqual(len(q),0)

    def test_messages_log_rotates(self):
        a=api.record_message(self.root,'typed','今天好累');b=api.record_message(self.root,'voice','学习去','reading')
        lines=[json.loads(l) for l in (self.root/'messages.jsonl').read_text('utf-8').splitlines()]
        self.assertEqual(lines,[a,b]);self.assertRegex(a['id'],r'^[0-9a-f]{32}$');self.assertRegex(a['time'],r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d$')
        with patch.object(api,'LOG_LIMIT',100):
            for i in range(5): api.record_message(self.root,'typed',f'第{i}句')
        self.assertTrue((self.root/'messages.1.jsonl').is_file())


class ServerTests(PetCase):
    def test_off_by_default(self):
        p=self.pet;self.assertFalse((p.extensions.active('interface') is not None));self.assertTrue(p.api is None or not p.api.listening())
        p.on_typed('今天好累');self.assertFalse((self.folder/'messages.jsonl').exists())

    def test_first_hello_asks_and_the_token_is_reused(self):
        self.enable(); c=self.connect('我的程序',self.root/'token')
        self.assertEqual(self.asked,['我的程序']);self.assertEqual(c.info['app'],'我的程序');self.assertIn('say',c.info['requests'])
        token=(self.root/'token').read_text();saved=module.load_settings()['external_interface']['clients']
        self.assertEqual([x['app'] for x in saved],['我的程序']);self.assertNotIn(token,json.dumps(saved));self.assertEqual(saved[0]['token_sha256'],pet_api.token_hash(token))
        c2=self.connect('我的程序',self.root/'token');self.assertEqual(self.asked,['我的程序']);self.assertNotIn('token',c2.info)
        c.close();c2.close()

    def test_a_refusal_closes_and_blocks_the_program_for_a_while(self):
        self.enable();self.answer=False
        with self.assertRaises(client.ApiError) as caught: self.connect('坏程序')
        self.assertEqual(caught.exception.code,'denied')
        with self.assertRaises(client.ApiError): self.connect('坏程序')
        self.assertEqual(self.asked,['坏程序'])  # the second attempt is refused without asking again

    def test_protocol_errors(self):
        self.enable(); c=self.raw()
        self.assertEqual(self.send_raw(c,'{"type":"ping","id":"p"}')['ok'],True)
        before=self.send_raw(c,json.dumps(dict(type='say',id='s',data=dict(text='x'))));self.assertEqual((before['id'],before['code']),('s','not_authenticated'))
        self.assertEqual(self.send_raw(c,'{oops')['code'],'bad_json')
        self.assertEqual(self.send_raw(c,'[1,2]')['code'],'bad_request')
        hello=self.send_raw(c,json.dumps(dict(type='hello',data=dict(app=''))));self.assertEqual(hello['code'],'bad_request')
        hello=self.send_raw(c,json.dumps(dict(type='hello',data=dict(app='协议测试'))));self.assertTrue(hello['ok'])
        self.assertEqual(self.send_raw(c,'{"type":"dance"}')['code'],'unknown_type')
        bad=self.send_raw(c,json.dumps(dict(type='say',data=dict(action='dance'))));self.assertEqual(bad['code'],'bad_request');self.assertIn('未知的动作',bad['message'])

    def test_say_events_log_and_status(self):
        self.enable(); c=self.connect()
        result=self.in_thread(lambda:c.say(text='你好呀',action='pet'))
        events=self.collect(c,lambda e:e['name']=='speech.finished')
        self.assertEqual([e['name'] for e in events],['speech.started','speech.finished'])
        self.assertEqual({e['data']['request_id'] for e in events},{result['request_id']});self.assertFalse(events[0]['data']['audio'])
        self.assertEqual([x['status'] for x in self.log()],['accepted','started','finished'])
        status=self.in_thread(c.status);self.assertEqual((status['queue'],status['current'],status['connected']),(0,None,['测试程序']))
        self.assertEqual(self.pet.state,'pet')

    def test_audio_by_path_and_by_base64_and_the_cache_is_cleaned(self):
        self.enable(); c=self.connect(); audio=wav(self.root/'r.wav')
        self.in_thread(lambda:c.say(audio_path=str(audio),subtitle='辛苦啦',action='feed'))
        self.in_thread(lambda:c.say(audio_base64=b64(audio),audio_format='wav',subtitle='第二句'))
        events=self.collect(c,lambda e:e['name']=='speech.finished' and e['data']['queue']==0)
        self.assertEqual([e['name'] for e in events],['speech.started','speech.finished','speech.started','speech.finished'])
        self.assertTrue(all(e['data']['audio'] for e in events))
        self.assertEqual(self.played[0][1],str(audio.resolve()));self.assertTrue(self.played[1][1].startswith(str(self.folder/'cache')))
        self.assertEqual(list((self.folder/'cache').iterdir()),[]);self.assertTrue(audio.exists())  # the caller's file is left alone

    def test_a_failed_line_is_reported(self):
        self.enable(); c=self.connect(); self.how='无法解码'
        self.in_thread(lambda:c.say(audio_path=str(wav(self.root/'bad.wav')),subtitle='说不出来'))
        events=self.collect(c,lambda e:e['name']=='speech.failed')
        self.assertEqual(events[-1]['data']['reason'],'音频无法解码');self.assertEqual(self.log()[-1]['status'],'failed')

    def test_muted_audio_still_shows_the_words(self):
        self.enable(); c=self.connect(); self.play=False
        self.in_thread(lambda:c.say(audio_path=str(wav(self.root/'m.wav')),subtitle='静音也看得到'))
        self.assertTrue(self.wait(lambda:self.pet.bubble_text()=='静音也看得到'))
        events=self.collect(c,lambda e:e['name']=='speech.finished');self.assertFalse(events[-1]['data']['audio'])

    def test_queue_full_and_next_goes_first(self):
        self.enable(); self.pet.api_queue.limit=4; c=self.connect(); self.audio_seconds=.4
        audio=str(wav(self.root/'q.wav'))
        ids=[self.in_thread(lambda i=i:c.say(audio_path=audio,subtitle=f'第{i}句'))['request_id'] for i in range(3)]  # the first starts at once, two wait
        self.assertTrue(self.wait(lambda:self.pet.api_current is not None))
        urgent=self.in_thread(lambda:c.say(text='插队',priority='next'))
        self.assertEqual(urgent['position'],1)
        self.in_thread(lambda:c.say(text='第四句'))
        with self.assertRaises(client.ApiError) as caught: self.in_thread(lambda:c.say(text='第五句'))
        self.assertEqual(caught.exception.code,'queue_full')
        events=self.collect(c,lambda e:e['name']=='speech.finished' and e['data']['queue']==0,30)
        started=[e['data']['request_id'] for e in events if e['name']=='speech.started']
        self.assertEqual(started[:3],[ids[0],urgent['request_id'],ids[1]])

    def test_clear_drops_what_is_waiting(self):
        self.enable(); c=self.connect(); self.audio_seconds=.5; audio=str(wav(self.root/'c.wav'))
        for i in range(3): self.in_thread(lambda i=i:c.say(audio_path=audio,subtitle=str(i)))
        self.assertTrue(self.wait(lambda:self.pet.api_current is not None))
        self.assertEqual(self.in_thread(c.clear)['dropped'],2)
        events=self.collect(c,lambda e:e['name']=='speech.finished')
        self.assertEqual(sum(e['name']=='speech.dropped' for e in events),2)

    def test_messages_reach_programs(self):
        p=self.pet; self.enable(); c=self.connect(); p.set_voice_options(enabled=True)
        p.on_typed('摸摸头'); p.on_typed('今天好累')
        p.on_voice_heard(dict(text='守岸人今天吃什么',match='no-command',label='',body='今天吃什么'))
        events=self.collect(c,lambda e:e['name']=='message' and e['data']['source']=='voice')
        got=[(e['data']['source'],e['data']['text'],e['data']['command']) for e in events if e['name']=='message']
        self.assertEqual(got,[('typed','摸摸头','pet'),('typed','今天好累',''),('voice','今天吃什么','')])
        logged=[json.loads(l)['text'] for l in (self.folder/'messages.jsonl').read_text('utf-8').splitlines()]
        self.assertEqual(logged,['摸摸头','今天好累','今天吃什么'])

    def test_task_state_reaches_programs(self):
        p=self.pet; self.enable(); c=self.connect(); p.show_notes=False
        p.on_status(dict(state='reading',active=True,title='写周报',message='正在读需求文档',events=[]))
        e=self.collect(c,lambda e:e['name']=='task.state')[-1]['data']
        self.assertEqual((e['state'],e['title'],e['active'],e['message']),('reading','写周报',True,''))
        p.show_notes=True; p.on_status(dict(state='done',active=False,title='写周报',message='完成了',events=[]))
        self.assertEqual(self.collect(c,lambda e:e['name']=='task.state')[-1]['data']['message'],'完成了')

    def test_http(self):
        self.enable(); json_header={'Content-Type':'application/json'}
        status,body=self.http('POST','/v1/hello',dict(app='脚本'),json_header);self.assertEqual((status,body['ok']),(200,True))
        auth=dict(json_header,Authorization='Bearer '+body['data']['token'])
        status,body=self.http('POST','/v1/say',dict(text='HTTP 你好'),auth);self.assertEqual(status,200);self.assertIn('request_id',body['data'])
        status,body=self.http('GET','/v1/status',None,{'Authorization':auth['Authorization']});self.assertEqual(status,200);self.assertIn('queue',body['data'])
        self.assertEqual(self.http('POST','/v1/clear',{},auth)[0],200)
        self.assertEqual(self.http('POST','/v1/say',dict(text='x'),json_header)[0],401)
        self.assertEqual(self.http('POST','/v1/say',dict(text='x'),dict(json_header,Authorization='Bearer nope'))[0],401)
        self.assertEqual(self.http('POST','/v1/say',dict(text='x'),dict(auth,**{'Content-Type':'text/plain'}))[0],415)
        self.assertEqual(self.http('POST','/v1/say',b'{oops',auth)[0],400)
        self.assertEqual(self.http('POST','/v1/say',dict(action='dance'),auth)[0],400)
        self.assertEqual(self.http('GET','/v1/nothing',None,auth)[0],404)
        self.assertEqual(self.http('GET','/v1/status',None,dict(auth,Origin='https://evil.example'))[0],403)
        self.assertEqual(self.http('GET','/v1/status',None,dict(auth,Host='evil.example'))[0],403)
        self.answer=False;self.assertEqual(self.http('POST','/v1/hello',dict(app='另一个脚本'),json_header)[0],403)

    def test_a_web_page_cannot_open_the_websocket(self):
        self.enable(); port=self.pet.api.port
        def attempt():
            import socket
            s=socket.create_connection(('127.0.0.1',port),timeout=5)
            s.sendall(f'GET /v1 HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nOrigin: https://evil.example\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n'.encode())
            return s.recv(200)
        self.assertIn(b' 403 ',self.in_thread(attempt))

    def test_turning_it_off_drops_the_queue_and_disconnects(self):
        p=self.pet; self.enable(); c=self.connect(); self.audio_seconds=1.0; audio=str(wav(self.root/'o.wav'))
        for i in range(3): self.in_thread(lambda i=i:c.say(audio_path=audio,subtitle=str(i)))
        self.assertTrue(self.wait(lambda:p.api_current is not None))
        p.set_interface(False); self.assertFalse(p.api.listening())
        def drain():
            names=[]
            try:
                for event in c.events(timeout=5): names.append(event['name'])
            except (ConnectionError,OSError): pass
            return names
        self.assertEqual(self.in_thread(drain).count('speech.dropped'),2)

    def test_port_in_use_is_reported(self):
        busy=QTcpServer(); self.assertTrue(busy.listen(QHostAddress.SpecialAddress.LocalHost,0)); port=busy.serverPort()
        p=self.pet; p.update_interface_settings(port=port); p.set_interface(True)
        self.assertFalse(p.api.listening()); self.assertIn(str(port),p.interface_status); busy.close()
        p.set_interface_port(port); self.assertTrue(p.api.listening())

    def test_revoking_disconnects_and_asks_again(self):
        p=self.pet; self.enable(); c=self.connect('可撤销',self.root/'tok')
        p.api_revoke('可撤销')
        with self.assertRaises((ConnectionError,OSError)): self.in_thread(lambda:c.status())
        self.connect('可撤销',self.root/'tok'); self.assertEqual(self.asked,['可撤销','可撤销'])

    def test_the_typing_cooldown_ends_when_the_reply_is_accepted(self):
        p=self.pet; self.enable(); c=self.connect(); p.set_chat_options(enabled=True,cooldown='reply',reply_timeout=60); p.open_chat(); self.app.processEvents()
        bar=p.chat_input; bar.edit.setPlainText('在吗'); bar.send(); self.assertTrue(bar.cooling())
        message=self.collect(c,lambda e:e['name']=='message')[-1]['data']
        self.in_thread(lambda:c.say(text='别的回复',reply_to='someone-else')); self.assertTrue(bar.cooling())
        self.in_thread(lambda:c.say(text='在的',reply_to=message['id'])); self.assertTrue(self.wait(lambda:not bar.cooling()))

    def test_the_settings_page(self):
        p=self.pet; p.open_preferences('外部程序接口'); d=p.preferences; page=p.extensions.get('interface').page
        self.assertIs(d.tabs.currentWidget(),d.extensions);self.assertFalse(page.enabled.isChecked());self.assertIn('未启用',page.state.text())
        self.assertFalse(page.test.isEnabled())
        page.enabled.setChecked(True);self.assertTrue(p.api.listening());page.show_status()
        self.assertIn(f'ws://127.0.0.1:{p.api.port}/v1',page.address.text());self.assertIn('正在监听',page.state.text())
        c=self.connect('页面测试');page.show_status();self.assertEqual(page.clients.count(),1);self.assertIn('已连接',page.clients.item(0).text())
        page.test.click();self.assertTrue(self.wait(lambda:p.api_current is not None or '测试请求' in p.bubble_text()))
        page.clients.setCurrentRow(0);page.revoke();self.assertEqual(p.api_clients(),[])
        self.assertFalse(p.voice_options()['enabled']);self.assertFalse(p.typing_on())


class ExampleTests(PetCase):
    def test_echo_bridge_replies_with_reply_to(self):
        import echo_bridge
        message=dict(id='m1',text='今天好累',command='',source='typed')
        self.assertEqual(echo_bridge.answer(message),dict(reply_to='m1',text='你说的是：今天好累',action='feed'))

    def test_say_script_asks_once_then_uses_its_token(self):
        import say
        port=self.enable(); token=self.root/'say-token'
        import contextlib,io
        with patch.object(say,'default_token_file',lambda app:token),contextlib.redirect_stdout(io.StringIO()),contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.in_thread(lambda:say.main(['你好','--action','pet','--port',str(port)])),0)
            self.assertEqual(self.in_thread(lambda:say.main(['再说一句','--next','--port',str(port)])),0)
            self.assertEqual(self.in_thread(lambda:say.main(['--action','dance','--port',str(port)])),1)
        self.assertEqual(self.asked,['say.py']);self.assertTrue(token.read_text())


if __name__=='__main__': unittest.main()
