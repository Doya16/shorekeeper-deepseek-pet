"""对话模型 as a package: answers the messages no command handled with the user's own model API."""
import collections,time
from pet_host.ext_host import ExtensionBase,make_message,now,text_seconds
from . import chat_model


class Extension(ExtensionBase):
    ID='chat_model'
    SETTINGS_KEY='chat_model'

    def __init__(self,host):
        super().__init__(host)
        # The worker service, the message waiting for its reply, recent finished tasks (only sent when include_tasks is on).
        self.chat_service=None; self.chat_waiting=None; self.chat_tasks=collections.deque(maxlen=chat_model.TASK_NOTES); self.chat_status=''

    def chat_model_options(self): return chat_model.options(self.pet.settings)

    def enabled(self): return self.chat_model_options()['enabled']

    def chat_model_on(self): return self.enabled()

    def set_chat_model_options(self,**changes):
        settings=self.pet.settings
        saved=dict(settings.get('chat_model') or {}); saved.update(changes)
        result=chat_model.options(dict(chat_model=saved))
        # The shipped persona is not copied into the settings, so a later version's wording reaches everyone who kept it.
        if result['persona']==chat_model.DEFAULT_PERSONA: result.pop('persona')
        settings['chat_model']=result
        if not result['enabled'] and self.chat_service and self.chat_service.busy: self.cancel_chat('对话模型已关闭')
        return self.pet.save_settings()

    def set_enabled(self,on): return self.set_chat_model_options(enabled=bool(on))

    def shutdown(self):
        if self.chat_service: self.chat_service.cancel()

    # Events from the pet.
    def on_task_finished(self,event):
        self.chat_tasks.append(dict(state=event.get('state'),title=event.get('title',''),time=time.time()))

    # The conversation.
    def ask_model(self,text,source='typed',message_id=''):
        """Send one message to the model. Returns the id her reply will carry (the typing bar waits for it), or ''."""
        pet=self.pet; o=self.chat_model_options()
        if self.chat_service is None:
            from .chat_service import ChatService
            self.chat_service=ChatService(self); self.chat_service.finished.connect(self.on_chat_finished)
        if self.chat_service.busy:
            pet.say('上一句我还在想，等我回答完再聊吧。',4); return ''
        key=chat_model.load_key()
        if not key:
            pet.say('还没有填写对话模型的 API Key，\n请到「设置 → 拓展功能 → 对话模型」里填写。',8); return ''
        note=chat_model.task_note(pet.live_status,self.chat_tasks) if o['include_tasks'] else ''
        messages=chat_model.build_messages(o,chat_model.load_history(),text,note)
        message_id=message_id or make_message(source,text)['id']
        self.chat_waiting=dict(id=message_id,text=str(text)[:chat_model.MAX_TEXT],source=source)
        self.chat_service.start('reply',lambda:chat_model.complete(o,key,messages),message_id=message_id)
        self.chat_status='正在等待模型回复…'; pet.say('……',o['timeout']+5)
        return message_id

    def cancel_chat(self,reason):
        pet=self.pet
        if self.chat_service: self.chat_service.cancel()
        waiting=self.chat_waiting; self.chat_waiting=None
        if pet.said_text=='……': pet.said_text=''; pet.update_layout(); pet.update()
        if waiting: self.host.emit('reply_arrived',waiting['id'])
        self.chat_status=reason

    def on_chat_finished(self,result):
        if result.get('kind')!='reply': return
        pet=self.pet
        waiting=self.chat_waiting or dict(id=result.get('message_id',''),text='',source='typed'); self.chat_waiting=None
        if pet.said_text=='……': pet.said_text=''
        self.host.emit('reply_arrived',waiting['id'])
        if not result['ok']:
            self.chat_status='出错：'+result['message']; pet.say('对话模型出错了：\n'+result['message'],10)
            self.host.emit('broadcast','chat.failed',dict(reply_to=waiting['id'],code=result['code'],message=result['message']))
            return
        reply=result['result']; text,action=chat_model.parse_reply(reply['content'])
        history=chat_model.load_history(); stamp=now()
        if waiting['text']:
            history+=[dict(role='user',content=waiting['text'],time=stamp),dict(role='assistant',content=reply['content'][:2000],time=stamp)]
        try: chat_model.save_history(history)
        except OSError as error: self.chat_status=f'对话记录无法保存：{error}'
        if action: pet.command_react(action,silent=True)  # before say(): a reaction clears the bubble text
        if text: pet.say(text,text_seconds(text))
        usage=reply['usage']
        used=f"{usage['prompt_tokens']} + {usage['completion_tokens']} = {usage.get('total_tokens',usage['prompt_tokens']+usage['completion_tokens'])} tokens" if 'prompt_tokens' in usage and 'completion_tokens' in usage else '服务没有返回用量'
        self.chat_status=f"{now()[11:16]} 收到回复（{reply['model']}，{used}）"
        self.host.emit('broadcast','chat.reply',dict(reply_to=waiting['id'],text=text,action=action,model=reply['model'],usage=usage))

    def build_page(self,prefs,page):
        from .chat_model_page import ChatModelPage
        self.page=ChatModelPage(prefs,page,self); return self.page
