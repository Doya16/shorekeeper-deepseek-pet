"""外部程序接口 as a package: the local WebSocket/HTTP server (pet_api.py), the request queue and the settings page.
Requests are said one at a time through the pet's own voice player, never over a line she is still saying."""
import time
from PySide6.QtCore import QTimer,Qt
from pet_host.ext_host import ExtensionBase,PROFILE,text_seconds
from . import pet_interface

FAILED={'停止':'被停止（静音、停止当前声音、试听或全屏隐藏）','出错':'音频播放出错','无法解码':'音频无法解码','超时跳过':'音频没有按时播完'}


class Extension(ExtensionBase):
    ID='interface'
    SETTINGS_KEY='external_interface'

    def __init__(self,host):
        super().__init__(host)
        self.request_until=0; self.request_playing=False; self.interface_status=''
        self.api=None; self.api_port=None; self.api_queue=pet_interface.RequestQueue(); self.api_current=None
        self.request_timer=QTimer(self); self.request_timer.setInterval(100); self.request_timer.timeout.connect(self.process_api)

    # Settings.
    def interface_options(self): return pet_interface.options(self.pet.settings)

    def enabled(self): return self.interface_options()['enabled']

    def update_interface_settings(self,**changes):
        item=dict(self.pet.settings.get('external_interface') or {}); item.update(changes)
        self.pet.settings['external_interface']={k:item[k] for k in ('enabled','port','queue_limit','clients') if k in item}

    def set_interface(self,on):
        settings=self.pet.settings
        if 'chat_input' not in settings:
            typing=self.host.get('typing')
            if typing: settings['chat_input']=typing.chat_options()  # keeps an older build's typing switch
        self.update_interface_settings(enabled=bool(on)); ok=self.pet.save_settings(); self.apply(); return ok

    def set_enabled(self,on): return self.set_interface(on)

    def set_interface_port(self,port):
        self.update_interface_settings(port=int(port)); ok=self.pet.save_settings(); self.apply(); return ok

    def apply_interface(self): self.apply()

    def apply(self):
        """Start or stop the local server to match the settings."""
        o=self.interface_options(); self.api_queue.limit=o['queue_limit']
        if not o['enabled']:
            self.request_timer.stop()
            if self.api and self.api.listening():
                self.drop_api_requests('接口已关闭'); self.api.stop(); self.interface_status='接口已关闭。'
            self.api_port=None; return
        self.request_timer.start()
        if self.api is None:
            from .pet_api import ApiServer
            self.api=ApiServer(self,self)
        if self.api.listening() and self.api_port==o['port']: return
        pet_interface.reset_cache(pet_interface.FOLDER)
        self.api_port=o['port']
        if self.api.start(o['port']): self.interface_status=f'正在监听 127.0.0.1:{self.api.port}'
        else: self.interface_status=self.api.error

    def shutdown(self):
        self.request_timer.stop()
        if self.api: self.drop_api_requests('桌宠退出'); self.api.stop()

    # What the pet asks of it (ExtensionHost.ask).
    def api_listeners(self):
        """Programs connected over WebSocket right now (they receive the 'message' events)."""
        return self.api.connected_apps() if self.enabled() and self.api and self.api.listening() else []

    def answer_listeners(self): return self.api_listeners()

    def answer_record_message(self,source,text,command='',answered_by=''):
        return self.api_message(source,text,command,answered_by) if self.enabled() else None

    def api_address(self):
        port=self.api.port if self.api and self.api.listening() else self.interface_options()['port']
        return f'ws://127.0.0.1:{port}/v1',f'http://127.0.0.1:{port}/v1'

    # What the server asks of the package (pet_api.ApiServer handler).
    def api_clients(self): return self.interface_options()['clients']

    def api_grant(self,app,digest):
        clients=[c for c in self.api_clients() if c['app']!=app]+[dict(app=app,token_sha256=digest,created=pet_interface.now())]
        self.update_interface_settings(clients=clients); self.pet.save_settings(); self.interface_status=f'已允许「{app}」连接'

    def api_revoke(self,app):
        self.update_interface_settings(clients=[c for c in self.api_clients() if c['app']!=app]); ok=self.pet.save_settings()
        if self.api: self.api.drop_app(app)
        return ok

    def api_ask(self,app,done): self.ask_permission(app,done)

    def ask_permission(self,app,done):
        """Ask the user whether a program may use the interface; no answer within 60 seconds counts as no."""
        from PySide6.QtWidgets import QMessageBox
        name=PROFILE['name']
        box=QMessageBox(QMessageBox.Icon.Question,f'{name} · 外部程序接口',
                        f'程序「{app}」请求连接外部程序接口。\n\n允许后，它可以让{name}说话、做动作，并收到你在打字输入框和语音里对她说的话。'
                        '\n只在你信任这个程序时允许。60 秒内不答复视为拒绝。')
        allow=box.addButton('允许',QMessageBox.ButtonRole.AcceptRole); box.addButton('拒绝',QMessageBox.ButtonRole.RejectRole)
        box.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint,True); box.setWindowIcon(self.pet.icon)
        answered=[]
        def finish(value):
            if answered: return
            answered.append(value); done(value)
            try: box.deleteLater()
            except RuntimeError: pass
        def expire():
            if not answered: box.hide(); finish(False)
        box.buttonClicked.connect(lambda button:finish(button is allow)); box.rejected.connect(lambda:finish(False))
        QTimer.singleShot(60_000,expire); box.show(); box.raise_(); box.activateWindow()

    def api_request(self,app,kind,data):
        if kind=='say': return self.api_say(app,data)
        if kind=='clear': return dict(dropped=self.drop_api_requests('请求方清空了队列'))
        return self.api_status()

    def api_say(self,app,data):
        request=pet_interface.validate_say(data,pet_interface.FOLDER,self.pet.state_labels()); request['app']=app
        try: position=self.api_queue.add(request)
        except pet_interface.ApiError:
            pet_interface.discard(request); raise
        pet_interface.log_request(pet_interface.FOLDER,request['request_id'],'accepted',app=app,reply_to=request['reply_to'],position=position)
        self.interface_status=f'收到「{app}」的请求，排在第 {position} 位'
        self.host.emit('reply_arrived',request['reply_to'])
        QTimer.singleShot(0,self.process_api)
        return dict(request_id=request['request_id'],position=position,queue=len(self.api_queue))

    def api_status(self):
        pet=self.pet; current=self.api_current
        return dict(speaking=bool(pet.voice.busy),current=current['request']['request_id'] if current else None,queue=len(self.api_queue),
                    queue_limit=self.api_queue.limit,state=pet.state,task_state=pet.live_status.get('state','idle'),
                    connected=self.api.connected_apps() if self.api else [])

    def task_state_event(self,status):
        state=status.get('state','idle')
        # The task note is only passed on when the user lets her bubble show it (设置 → 桌面与声音).
        return dict(state=state,label=self.pet.state_title(state),title=status.get('title',''),active=bool(status.get('active')),
                    message=status.get('message','') if self.pet.show_notes else '')

    def api_message(self,source,text,command='',answered_by=''):
        """A message from the user to her: logged in messages.jsonl and sent to connected programs as 'message'.
        answered_by 'chat_model': the built-in 对话模型 replies to it, so a connected program need not."""
        record=pet_interface.make_message(source,text,command)
        if answered_by: record['answered_by']=answered_by
        try: pet_interface.append_line(pet_interface.FOLDER/pet_interface.MESSAGES,record,pet_interface.LOG_LIMIT)
        except OSError as error: self.interface_status=f'无法写入 {pet_interface.MESSAGES}：{error}'
        if self.api: self.api.broadcast('message',record)
        return record

    def api_event(self,name,request,**extra):
        if self.api: self.api.broadcast(name,dict(request_id=request['request_id'],reply_to=request['reply_to'],app=request.get('app',''),queue=len(self.api_queue),**extra))

    def drop_api_requests(self,reason):
        dropped=self.api_queue.clear()
        for request in dropped:
            pet_interface.discard(request); pet_interface.log_request(pet_interface.FOLDER,request['request_id'],'dropped',reason=reason)
            self.api_event('speech.dropped',request,reason=reason)
        if dropped: self.interface_status=f'已丢弃 {len(dropped)} 条排队的请求（{reason}）'
        return len(dropped)

    # Events from the pet and the other packages.
    def on_status_changed(self,status):
        if self.api: self.api.broadcast('task.state',self.task_state_event(status))

    def on_broadcast(self,name,data):
        """An event another package wants connected programs to receive (对话模型: chat.reply / chat.failed)."""
        if self.api and self.enabled(): self.api.broadcast(name,data)

    def on_voice_finished(self,how):
        current=self.api_current
        if current and current['mode']=='audio' and not current['how']: current['how']=how

    def on_voice_changed(self):
        # A request's subtitle stays while its audio plays and goes with it.
        pet=self.pet
        if self.request_playing and not pet.voice.busy:
            self.request_playing=False
            if pet.said_until-time.monotonic()>60: pet.said_text=''; pet.said_until=0

    # The queue.
    def process_api(self):
        """Say the queued requests one at a time, never over a line she is still saying, and report each one's end."""
        pet=self.pet; now=time.monotonic(); current=self.api_current
        if current:
            mode=current['mode']
            if mode=='audio':
                if pet.voice.busy or not current['how']:
                    # A line that ended without a report (should not happen) is closed after a moment.
                    if pet.voice.busy or now-current['started']<1.0: return
                    current['how']='播完'
                failed=current['how']!='播完'
            else:
                if now<self.request_until or (mode=='action' and pet.voice.busy): return
                failed=False
            self.finish_api(current,failed)
        if not self.enabled() or not self.api_queue or pet.voice.busy or pet.controller.owner=='preview' or now<self.request_until: return
        request=self.api_queue.pop(); mode=self.play_request(request)
        self.api_current=dict(request=request,mode=mode,started=now,how='')
        pet_interface.log_request(pet_interface.FOLDER,request['request_id'],'started',audio=mode=='audio')
        parts=[label for key,label in (('audio','音频'),('action','动作 '+request['action']),('subtitle','字幕'),('text','文本')) if request[key]]
        self.interface_status=f"正在说「{request.get('app','')}」的请求（{'、'.join(parts)}），还有 {len(self.api_queue)} 条排队"
        self.api_event('speech.started',request,audio=mode=='audio')

    def finish_api(self,current,failed):
        self.api_current=None; request=current['request']; pet_interface.discard(request)
        if failed:
            reason=FAILED.get(current['how'],current['how'])
            pet_interface.log_request(pet_interface.FOLDER,request['request_id'],'failed',reason=reason)
            self.api_event('speech.failed',request,reason=reason)
        else:
            pet_interface.log_request(pet_interface.FOLDER,request['request_id'],'finished',audio=current['mode']=='audio')
            self.api_event('speech.finished',request,audio=current['mode']=='audio')

    def play_request(self,request):
        """Start one request; returns 'audio' (her voice player has it), 'words' (shown for a while) or 'action'."""
        pet=self.pet; words=request['subtitle'] or request['text']; now=time.monotonic()
        if request['action']: pet.command_react(request['action'],silent=bool(request['audio'] or words))
        if pet.said_text=='……': pet.said_text=''
        self.request_until=now+.3
        if request['audio']:
            clip=dict(file=request['audio'],subtitle=words,title='',enabled=True)
            binding=dict(pet.binding(pet.state),audio_clips=[clip],audio_enabled=True,audio_policy='entry',audio_delay=0.0,audio_avoid_repeat=False)
            owner=pet.controller.serial if request['action'] else None
            if pet.voice.trigger('request',binding,dict(pet.options,audio_cooldown=0),owner=owner):
                self.request_playing=True
                if words: pet.say(words,600)
                return 'audio'
        if words:
            seconds=text_seconds(words); pet.say(words,seconds); self.request_until=now+seconds; return 'words'
        return 'action' if request['action'] else 'words'

    def build_page(self,prefs,page):
        from .interface_page import InterfacePage
        self.page=InterfacePage(prefs,page,self); return self.page
