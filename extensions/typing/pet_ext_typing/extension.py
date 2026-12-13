"""打字输入框 as a package: the bar under the pet and its menu entry. What happens to a typed message is the pet's
own routing (pet.on_typed): the command table, the chat model or the external interface."""
from pet_host.ext_host import ExtensionBase,PROFILE
from .chat_input import ChatInput,options as chat_input_options


class Extension(ExtensionBase):
    ID='typing'
    SETTINGS_KEY='chat_input'

    def __init__(self,host):
        super().__init__(host); self.chat_input=None

    def chat_options(self): return chat_input_options(self.pet.settings)

    def enabled(self): return self.chat_options()['enabled']

    def typing_on(self): return self.enabled()

    def set_chat_options(self,**changes):
        pet=self.pet; saved=self.chat_options(); saved.update(changes); pet.settings['chat_input']=chat_input_options(dict(chat_input=saved))
        ok=pet.save_settings()
        if self.chat_input:
            if self.typing_on(): self.chat_input.apply_options()
            else: self.chat_input.hide()
            pet.update_layout()  # a new position or size moves the slot under her
        return ok

    def set_typing(self,on): return self.set_chat_options(enabled=bool(on))

    def set_enabled(self,on): return self.set_typing(on)

    def open_chat(self):
        pet=self.pet
        if self.chat_input is None:
            self.chat_input=ChatInput(self); self.chat_input.submitted.connect(pet.on_typed); pet.size_changed.connect(self.chat_input.follow)
            pet.chat_input=self.chat_input  # the pet keeps a slot for it under her (renderer.py) and stays out while it is open
        self.chat_input.open()

    def shutdown(self):
        pet=self.pet
        if self.chat_input is not None:
            try: pet.size_changed.disconnect(self.chat_input.follow)
            except (RuntimeError,TypeError): pass
            self.chat_input.hide(); self.chat_input.deleteLater(); self.chat_input=None
        pet.chat_input=None
        try: pet.update_layout()
        except RuntimeError: pass

    # Events and questions from the pet.
    def on_menu(self,menu):
        if self.typing_on(): menu.addAction(f"和{PROFILE['name']}说句话…",self.open_chat)

    def answer_cooldown(self):
        """(mode, seconds to wait for a reply) of the send cooldown, for the pet's '……' while it waits."""
        c=self.chat_options(); return (c['cooldown'],c['reply_timeout'])

    def on_after_send(self,forwarded):
        if self.chat_input: self.chat_input.after_send(forwarded)

    def on_reply_arrived(self,reply_to):
        if self.chat_input: self.chat_input.reply_arrived(reply_to)

    def on_moved(self):
        if self.chat_input is not None: self.chat_input.place()  # the typing bar moves with her

    def on_hidden(self):
        if self.chat_input is not None: self.chat_input.hide()

    def apply(self):
        if not self.typing_on() and self.chat_input is not None: self.chat_input.hide()

    def build_page(self,prefs,page):
        from .typing_page import TypingPage
        self.page=TypingPage(prefs,page,self); return self.page
