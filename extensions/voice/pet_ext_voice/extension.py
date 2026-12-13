"""语音指令 as a package: the listener, the model download and the settings. What a recognised command does is the
pet's own business (pet.on_voice_command / pet.on_voice_heard), so this package only reports what was heard."""
import shutil
from pet_host.ext_host import ExtensionBase
from pet_host.bridge import discover_deepseek
from . import voice_commands


class Extension(ExtensionBase):
    ID='voice'
    SETTINGS_KEY='voice_commands'

    def __init__(self,host):
        super().__init__(host); pet=self.pet
        self.voice_heard=dict(text='',match='',label='')
        self.voice_listener=voice_commands.VoiceListener(self,find_runner=lambda:discover_deepseek(pet.options['deepseek_executable']))
        self.voice_listener.command.connect(pet.on_voice_command); self.voice_listener.heard.connect(self.on_heard)
        self.model_download=voice_commands.ModelDownload(self)
        self.model_download.finished.connect(self.download_finished)

    # Settings.
    def voice_options(self): return voice_commands.options(self.pet.settings)

    def enabled(self): return self.voice_options()['enabled']

    def set_voice_options(self,**changes):
        settings=self.pet.settings
        saved=dict(settings.get('voice_commands') or {}); saved.update(changes)
        settings['voice_commands']=saved; settings['voice_commands']=dict(voice_commands.options(settings))
        ok=self.pet.save_settings(); self.apply(); return ok

    def set_enabled(self,on): return self.set_voice_options(enabled=bool(on))

    def apply_voice_commands(self): self.apply()

    def apply(self):
        o=self.voice_options()
        if o['enabled']: self.voice_listener.start(voice_commands.listener_config(o,self.pet.state_labels()))
        else: self.voice_listener.stop()

    def on_settings_reloaded(self): self.apply()

    def on_heard(self,heard):
        self.voice_heard=heard; self.pet.on_voice_heard(heard)

    # What the pet asks of it.
    def answer_match_typed(self,text):
        """A typed message is matched against the command table while 语音指令 is on."""
        o=self.voice_options()
        return voice_commands.match_typed(text,o) if o['enabled'] else None

    def shutdown(self):
        self.voice_listener.stop(); self.model_download.cancel()

    # The recognition model (what 安装 downloads besides the package).
    def needs_download(self): return voice_commands.model_dir() is None
    def start_download(self): return False if self.model_download.running else self.model_download.start()
    def cancel_download(self): self.model_download.cancel()
    def downloading(self): return self.model_download.running

    def own_download(self):
        """The model in the pet's own folder (one reused from DeepSeek Harness is not ours to delete)."""
        return voice_commands.complete(voice_commands.MODEL_HOME)

    def remove_download(self):
        folder=voice_commands.MODEL_HOME
        if not folder.is_dir() or folder.name!='sensevoice': return False
        shutil.rmtree(folder,ignore_errors=True); return not folder.exists()

    def build_page(self,prefs,page):
        from .voice_page import VoicePage
        self.page=VoicePage(prefs,page,self); return self.page
