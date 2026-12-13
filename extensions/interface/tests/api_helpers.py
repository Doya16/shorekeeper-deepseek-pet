"""Shared fixtures for the 外部程序接口 tests: an offscreen, muted pet with its server on a free port, a fake voice that
'plays' for a set time without sound, and helpers that run blocking clients in a thread while Qt keeps working."""
import json,os,pathlib,socket,sys,tempfile,threading,time,unittest,wave
from unittest.mock import patch
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

HERE=pathlib.Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parents[2]/'tests'))
import ext_helpers  # noqa: E402  (package sources on sys.path, pet_host alias)
if str(HERE.parent/'examples') not in sys.path: sys.path.insert(0,str(HERE.parent/'examples'))
from shorekeeper_pet import pet as module, ext_host
from pet_ext_interface import pet_interface as api, pet_api
from shorekeeper_pet.config_io import save_atomic
import pet_api_client as client


def wav(path,seconds=.2):
    with wave.open(str(path),'wb') as w: w.setparams((1,2,16000,0,'NONE','not compressed')); w.writeframes(b'\0\0'*int(16000*seconds))
    return pathlib.Path(path)


class PetCase(unittest.TestCase):
    """A pet whose interface can be turned on; audio is never really played (静音预演)."""
    audio_seconds=.15

    @classmethod
    def setUpClass(cls): cls.app=QApplication.instance() or QApplication([]); cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.root=pathlib.Path(self.temp.name); path=self.root/'settings.json'
        save_atomic(path,dict(appearance=dict(audio_muted=True)))
        self.folder=self.root/'interface'
        self.patches=[patch.object(module,'SETTINGS',path),patch.object(api,'FOLDER',self.folder),patch.object(api,'DEFAULT_PORT',0),
                      patch.object(ext_host,'TEXT_SECONDS',(.2,.4,40.0))]
        for p in self.patches: p.start()
        ext_helpers.use(self); self.pet=p=ext_helpers.with_extensions(module.Pet(offline=True)); p.timer.stop(); p.slow_timer.stop()
        p.voice_listener.find_runner=lambda:None  # never the real listener (model, microphone)
        self.asked=[]; self.answer=True
        p.ask_permission=lambda app,done:(self.asked.append(app),QTimer.singleShot(0,lambda:done(self.answer)))
        self.played=[]; self.play=True; self.how='播完'
        self.voice_patch=patch.object(p.voice,'trigger',side_effect=self.fake_trigger); self.voice_patch.start()
        self.sockets=[]
        self.app.processEvents()

    def fake_trigger(self,state,binding,options,**kw):
        """Her voice player, minus the sound: busy for audio_seconds, then reports how it ended."""
        clip=(binding.get('audio_clips') or [{}])[0]; self.played.append((state,clip.get('file',''),kw))
        if not self.play: return False
        voice=self.pet.voice; voice.busy=True
        def end():
            voice.busy=False; voice.finished.emit(self.how); voice.changed.emit()
        QTimer.singleShot(int(self.audio_seconds*1000),end); return True

    def tearDown(self):
        for c in self.sockets:
            try: c.sock.close()
            except OSError: pass
        self.voice_patch.stop()
        p=self.pet
        if p.api: p.api.stop()
        for w in (p.chat_input,p.preferences,p.doc_viewer):
            if w: w.hide(); w.deleteLater()
        p.request_timer.stop(); p.voice_listener.stop(); p.extensions.shutdown(); p.voice.stop(); p.hide()
        for x in self.patches: x.stop()
        self.app.processEvents(); self.temp.cleanup()

    # Helpers.
    def enable(self):
        self.assertTrue(self.pet.set_interface(True)); self.assertTrue(self.pet.api.listening(),self.pet.interface_status)
        return self.pet.api.port

    def wait(self,condition,timeout=10.0):
        end=time.monotonic()+timeout
        while time.monotonic()<end:
            self.app.processEvents()
            if condition(): return True
            time.sleep(.005)
        return condition()

    def in_thread(self,fn,timeout=30.0):
        """Run a blocking client function in a thread while Qt serves it; returns its result or raises its error."""
        box={}
        def run():
            try: box['value']=fn()
            except BaseException as error: box['error']=error
        thread=threading.Thread(target=run,daemon=True); thread.start()
        self.assertTrue(self.wait(lambda:not thread.is_alive(),timeout),'client thread did not finish')
        if 'error' in box: raise box['error']
        return box.get('value')

    def connect(self,app='测试程序',token_file=None):
        port=self.pet.api.port; token_file=token_file or self.root/f'token-{app}'
        c=self.in_thread(lambda:client.PetClient(app,port=port,token_file=token_file,timeout=15)); self.sockets.append(c); return c

    def raw(self):
        """A WebSocket without hello, for protocol tests."""
        port=self.pet.api.port
        def open_():
            c=client.PetClient.__new__(client.PetClient); c.port=port; c.buffer=b''; c.events_waiting=[]; c.counter=0
            c.sock=socket.create_connection(('127.0.0.1',port),timeout=10); c.handshake(); return c
        c=self.in_thread(open_); self.sockets.append(c); return c

    def send_raw(self,c,text):
        return self.in_thread(lambda:(c.send_frame(0x1,text.encode('utf-8')),c.receive())[1])

    def collect(self,c,until,timeout=20.0):
        """Events on connection c until one satisfies until(event); returns them all."""
        def run():
            seen=[]
            for event in c.events(timeout=timeout):
                seen.append(event)
                if until(event): return seen
        return self.in_thread(run,timeout+5)

    def log(self):
        path=self.folder/'requests.jsonl'
        return [json.loads(l) for l in path.read_text('utf-8').splitlines()] if path.is_file() else []

    def http(self,method,path,body=None,headers=None):
        """A raw HTTP exchange: (status, parsed body)."""
        port=self.pet.api.port
        def run():
            import http.client
            conn=http.client.HTTPConnection('127.0.0.1',port,timeout=15)
            data=body if isinstance(body,(bytes,type(None))) else json.dumps(body,ensure_ascii=False).encode('utf-8')
            conn.request(method,path,body=data,headers=headers or {}); response=conn.getresponse(); raw=response.read(); conn.close()
            return response.status,(json.loads(raw.decode('utf-8')) if raw else {})
        return self.in_thread(run)
