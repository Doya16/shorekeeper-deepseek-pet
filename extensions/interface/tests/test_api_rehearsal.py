"""多场景预演（静音、离屏）：按真实用法把外部程序接口从头跑到尾。

1. Claude Code hook 连续发来一段段回复（SoCh鱼 的用法）：HTTP 高频请求、队列满时 429 再重试、插队、base64 音频清理。
2. 聊天桥（海瑟音没喝醉 的用法）：打字输入框 + 语音指令 + 复读机程序，发送冷却等回复。
3. DeepSeek 任务进行中：任务状态事件照常推送，她自己的台词说完前外部请求不开口。
4. 异常：客户端中途断开、坏消息、超大消息、只发半个请求头。
5. 生命周期：换端口、关掉再打开。
"""
import base64,json,os,socket,sys,threading,time,unittest
from unittest.mock import patch
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
from api_helpers import PetCase,api,client,pet_api,wav
from PySide6.QtNetwork import QTcpServer,QHostAddress

JSON={'Content-Type':'application/json'}


def statuses(log,request_id): return [x['status'] for x in log if x['request_id']==request_id]


class Rehearsal(PetCase):
    audio_seconds=.08

    def token_for(self,app):
        status,body=self.http('POST','/v1/hello',dict(app=app),JSON); self.assertEqual(status,200,body); return body['data']['token']

    def test_1_claude_code_hook_burst(self):
        p=self.pet; self.enable(); p.api_queue.limit=8
        listener=self.connect('事件监听'); auth=dict(JSON,Authorization='Bearer '+self.token_for('cc-hook'))
        line=wav(self.root/'line.wav'); encoded=base64.b64encode(line.read_bytes()).decode('ascii')
        def body(i):
            kind=i%3
            if kind==0: return dict(audio_path=str(line),subtitle=f'第{i}段回复',action='writing' if i%2 else '')
            if kind==1: return dict(audio_base64=encoded,audio_format='wav',subtitle=f'第{i}段回复')
            return dict(text=f'第{i}段文字')
        p.voice.busy=True  # her own line is still being said: nothing starts, the queue fills up
        accepted=[]; refused=[]
        for i in range(12):
            data=dict(body(i),priority='next' if i in (5,9) else 'queue')
            status,reply=self.http('POST','/v1/say',data,auth)
            (accepted.append((i,reply['data']['request_id'])) if status==200 else refused.append(i))
            if status!=200: self.assertEqual((status,reply['code']),(429,'queue_full'))
        self.assertEqual((len(accepted),refused),(8,[8,9,10,11]))
        p.voice.busy=False  # her line ends: the queue drains, the refused ones are sent again as space appears
        for i in refused:
            self.assertTrue(self.wait(lambda:len(p.api_queue)<p.api_queue.limit))
            status,reply=self.http('POST','/v1/say',dict(body(i),priority='next' if i==9 else 'queue'),auth); self.assertEqual(status,200,reply)
            accepted.append((i,reply['data']['request_id']))
        ids={rid for _,rid in accepted}; done=set()
        def finished(event):
            if event['name'] in ('speech.finished','speech.failed') and event['data']['request_id'] in ids: done.add(event['data']['request_id'])
            return done==ids
        events=self.collect(listener,finished,40)
        started=[e['data']['request_id'] for e in events if e['name']=='speech.started']
        self.assertEqual(sorted(started),sorted(ids)); self.assertEqual(len(started),len(set(started)))  # each once, none twice
        self.assertFalse([e for e in events if e['name']=='speech.failed'])
        self.assertEqual(started[0],dict(accepted)[5])  # the first 'next' request went before everything already waiting
        log=self.log()
        for rid in ids: self.assertEqual(statuses(log,rid),['accepted','started','finished'],rid)
        self.assertEqual(list((self.folder/'cache').iterdir()),[])
        self.assertEqual(self.in_thread(listener.status)['queue'],0)

    def test_2_chat_bridge_with_typing_and_voice_commands(self):
        import echo_bridge
        p=self.pet; self.enable(); p.set_voice_options(enabled=True)
        p.set_chat_options(enabled=True,cooldown='reply',reply_timeout=30); p.open_chat(); self.app.processEvents(); bar=p.chat_input
        bridge=self.connect('复读机示例'); replies=[]
        def run_bridge():
            for event in bridge.events(timeout=20):
                if event['name']=='message' and not event['data']['command']:
                    replies.append(bridge.say(**echo_bridge.answer(event['data'])))
                    if len(replies)==2: return
        thread=threading.Thread(target=run_bridge,daemon=True); thread.start()
        bar.edit.setPlainText('今天好累'); bar.send(); self.assertTrue(bar.cooling())
        self.assertTrue(self.wait(lambda:not bar.cooling(),10))  # the bridge's reply ended the wait
        bar.edit.setPlainText('摸摸头'); bar.send(); self.assertFalse(bar.cooling()); self.assertEqual(p.state,'pet')  # the command table answered
        self.assertTrue(self.wait(lambda:p.api_current is None and not p.api_queue,10))
        bar.edit.setPlainText('你在干嘛'); bar.send(); self.assertTrue(self.wait(lambda:not thread.is_alive(),15))
        self.assertTrue(self.wait(lambda:'你说的是：你在干嘛' in p.bubble_text(),10))
        messages=[json.loads(l) for l in (self.folder/'messages.jsonl').read_text('utf-8').splitlines()]
        self.assertEqual([(m['text'],m['command']) for m in messages],[('今天好累',''),('摸摸头','pet'),('你在干嘛','')])
        self.assertEqual(len(replies),2)

    def test_3_task_states_and_her_own_lines_come_first(self):
        p=self.pet; self.enable(); listener=self.connect('状态监听')
        p.voice.busy=True  # she is saying her own line
        request=self.in_thread(lambda:listener.say(text='等她说完再说'))
        for state in ('thinking','reading','writing'): p.on_status(dict(state=state,active=True,title='写周报',events=[]))
        self.wait(lambda:False,.4); self.assertIsNone(p.api_current)
        states=[e['data']['state'] for e in self.collect(listener,lambda e:e['name']=='task.state' and e['data']['state']=='writing')
                if e['name']=='task.state']
        self.assertEqual(states,['thinking','reading','writing'])
        p.voice.busy=False
        events=self.collect(listener,lambda e:e['name']=='speech.finished')
        self.assertEqual([e['data']['request_id'] for e in events if e['name']=='speech.started'],[request['request_id']])

    def test_4_robustness(self):
        p=self.pet; self.enable(); self.audio_seconds=.15; line=str(wav(self.root/'r.wav'))
        a=self.connect('断线测试',self.root/'tok')
        ids=[self.in_thread(lambda i=i:a.say(audio_path=line,subtitle=str(i)))['request_id'] for i in range(3)]
        a.sock.close()  # gone without a goodbye
        self.assertTrue(self.wait(lambda:all(statuses(self.log(),rid)[-1:]==['finished'] for rid in ids),10))
        again=self.connect('断线测试',self.root/'tok'); self.assertEqual(self.asked,['断线测试'])  # its token still works
        raw=self.raw()
        self.assertEqual(self.send_raw(raw,'{not json')['code'],'bad_json')
        binary=self.in_thread(lambda:(raw.send_frame(0x2,b'\x00\x01'),raw.receive())[1]); self.assertEqual(binary['code'],'bad_json')
        with patch.object(pet_api,'MAX_BODY',2000):
            big=self.raw()
        with self.assertRaises((ConnectionError,OSError)):
            self.in_thread(lambda:(big.send_frame(0x1,json.dumps(dict(type='say',data=dict(text='字'*3000))).encode('utf-8')),big.receive()))
        port=p.api.port
        with patch.object(pet_api,'SOCKET_TIMEOUT',300):
            def half_header():
                s=socket.create_connection(('127.0.0.1',port),timeout=5); s.sendall(b'POST /v1/say HTTP/1.1\r\nHost: 127.0.0.1')
                try: return s.recv(100)
                finally: s.close()
            self.assertEqual(self.in_thread(half_header),b'')  # dropped after the timeout, nothing left hanging
        self.assertEqual(self.in_thread(again.status)['queue'],0)  # still serving everyone else

    def test_5_lifecycle(self):
        p=self.pet; first=self.enable(); self.audio_seconds=.3; line=str(wav(self.root/'l.wav'))
        a=self.connect('生命周期',self.root/'tok')
        ids=[self.in_thread(lambda i=i:a.say(audio_path=line,subtitle=str(i)))['request_id'] for i in range(2)]
        spare=QTcpServer(); spare.listen(QHostAddress.SpecialAddress.LocalHost,0); new_port=spare.serverPort(); spare.close()
        p.set_interface_port(new_port); self.assertEqual(p.api.port,new_port)
        with self.assertRaises((ConnectionError,OSError)): self.in_thread(lambda:a.status())  # old connection closed
        self.assertTrue(self.wait(lambda:all(statuses(self.log(),rid)[-1:]==['finished'] for rid in ids),10))  # the queue went on
        b=self.connect('生命周期',self.root/'tok'); self.assertEqual(self.asked,['生命周期'])
        for i in range(3): self.in_thread(lambda i=i:b.say(audio_path=line,subtitle=f'关前{i}'))
        p.set_interface(False); self.assertFalse(p.api.listening())
        dropped=[x for x in self.log() if x['status']=='dropped']; self.assertEqual(len(dropped),2)
        p.set_interface(True); self.assertTrue(p.api.listening()); c=self.connect('生命周期',self.root/'tok')
        self.assertEqual(self.in_thread(c.status)['queue'],0); self.assertEqual(self.asked,['生命周期'])


if __name__=='__main__': unittest.main()
