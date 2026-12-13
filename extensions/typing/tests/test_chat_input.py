"""打字输入框 and the 拓展功能 tab: size, the slot next to the quota box, following the pet, the send cooldown, the documents."""
import pathlib as _p,sys as _s; _s.path.insert(0,str(_p.Path(__file__).resolve().parents[3]/'tests'))
import ext_helpers  # noqa: E402,F401  (package sources on sys.path, pet_host alias)
import json,pathlib,tempfile,time,unittest
from unittest.mock import patch
from PySide6.QtWidgets import QApplication,QLabel,QPlainTextEdit,QScrollArea
from pet_ext_typing import chat_input
from pet_ext_interface import pet_interface as api
from shorekeeper_pet import pet as module
from shorekeeper_pet.config_io import save_atomic

EXT=pathlib.Path(__file__).resolve().parents[2]
DOCS={'voice':EXT/'voice'/'docs'/'voice-commands.md','interface':EXT/'interface'/'docs'/'external-interface.md','typing':EXT/'typing'/'docs'/'chat-input.md','chat_model':EXT/'chat_model'/'docs'/'chat-model.md'}
METAPHORS=('弹药','扳机','开火','装填')


class OptionTests(unittest.TestCase):
    def test_defaults_limits_and_the_older_switch(self):
        self.assertEqual(chat_input.options({}),chat_input.DEFAULTS);self.assertFalse(chat_input.DEFAULTS['enabled'])
        o=chat_input.options(dict(chat_input=dict(width=5000,lines=0,font_size='big',position='left',cooldown='fixed',cooldown_seconds=2.4)))
        self.assertEqual((o['width'],o['lines'],o['font_size'],o['position'],o['cooldown'],o['cooldown_seconds']),(1000,1,16,'below','fixed',2))
        self.assertTrue(chat_input.options(dict(external_interface=dict(enabled=True,typing=True)))['enabled'])
        self.assertFalse(chat_input.options(dict(external_interface=dict(typing=True),chat_input=dict(enabled=False)))['enabled'])


class PetCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([]);cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=pathlib.Path(self.temp.name);path=self.root/'settings.json'
        save_atomic(path,dict(appearance=dict(audio_muted=True)))
        self.patches=[patch.object(module,'SETTINGS',path),patch.object(api,'FOLDER',self.root/'interface'),patch.object(api,'DEFAULT_PORT',0)]
        for p in self.patches:p.start()
        ext_helpers.use(self);self.pet=ext_helpers.with_extensions(module.Pet(offline=True));self.pet.timer.stop();self.pet.slow_timer.stop();self.pet.request_timer.stop()
        self.pet.voice_listener.find_runner=lambda:None
        self.mock=patch.object(self.pet.voice,'trigger',return_value=True);self.mock.start()
        self.pet.show();self.app.processEvents()
    def tearDown(self):
        self.mock.stop()
        if self.pet.api: self.pet.api.stop()
        for w in (self.pet.chat_input,self.pet.preferences,self.pet.doc_viewer):
            if w:w.hide();w.deleteLater()
        self.pet.voice_listener.stop();self.pet.extensions.shutdown();self.pet.voice.stop();self.pet.hide()
        for p in self.patches:p.stop()
        self.app.processEvents();self.temp.cleanup()

    def open(self,**options):
        p=self.pet;p.set_chat_options(enabled=True,**options);p.open_chat();self.app.processEvents();return p.chat_input
    def top(self,bar):return bar.y()-self.pet.y()
    def send(self,bar,text):bar.edit.setPlainText(text);bar.send()
    def reply(self,**request):
        """An external program's say request, as the local server would pass it on."""
        return self.pet.api_say('测试程序',dict(dict(text='好的'),**request))


class ChatTests(PetCase):
    def test_the_switch_is_off_by_default_and_saved_on_its_own(self):
        p=self.pet;labels=lambda:[a.text() for a in p.context_menu().actions()]
        p.set_interface(True);p.set_voice_options(enabled=True);self.assertNotIn('和守岸人说句话…',labels())
        p.set_typing(True);self.assertIn('和守岸人说句话…',labels())
        p.open_chat();self.assertTrue(p.chat_input.isVisible());p.set_typing(False);self.assertFalse(p.chat_input.isVisible())
        saved=module.load_settings();self.assertEqual(saved['external_interface'],dict(enabled=True));self.assertFalse(saved['chat_input']['enabled'])

    def test_size_follows_the_settings_and_her_scale(self):
        bar=self.open(width=400,lines=1,font_size=16);s=self.pet.scale_factor
        self.assertEqual(bar.width(),round(400*s));one=bar.edit.height()
        self.assertEqual(bar.edit.lineWrapMode(),QPlainTextEdit.LineWrapMode.NoWrap)
        self.pet.set_chat_options(lines=3);self.assertGreater(bar.edit.height(),2*one);self.assertEqual(bar.edit.lineWrapMode(),QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.pet.set_chat_options(font_size=24);self.assertEqual(bar.edit.font().pixelSize() or round(bar.edit.font().pointSizeF()),24)
        self.pet.set_scale(self.pet.requested_scale*.8);self.app.processEvents();self.assertEqual(bar.width(),round(400*self.pet.scale_factor))

    def test_without_the_quota_box_it_takes_its_place(self):
        p=self.pet;p.set_option('show_quota',False);bar=self.open();s=p.scale_factor
        self.assertEqual(self.top(bar),round((p.pet_rect.bottom()+4)*s));self.assertAlmostEqual(p.chat_rect.top(),p.pet_rect.bottom()+4)
        self.assertGreaterEqual(p.height(),round(p.chat_rect.bottom()*s))

    def test_under_or_above_the_quota_box(self):
        p=self.pet;p.set_option('show_quota',True);quota_alone=p.quota_rect.top()
        bar=self.open(position='below');s=p.scale_factor
        self.assertEqual(p.quota_rect.top(),quota_alone);self.assertAlmostEqual(p.chat_rect.top(),p.quota_rect.bottom()+4)
        self.assertEqual(self.top(bar),round(p.chat_rect.top()*s))
        p.set_chat_options(position='above');self.app.processEvents()
        self.assertAlmostEqual(p.chat_rect.top(),quota_alone);self.assertAlmostEqual(p.quota_rect.top(),p.chat_rect.bottom()+4)
        self.assertEqual(self.top(bar),round(p.chat_rect.top()*s))
        bar.hide();self.app.processEvents();self.assertEqual(p.quota_rect.top(),quota_alone);self.assertTrue(p.chat_rect.isEmpty())

    def test_it_moves_with_her_stays_on_screen_and_keeps_her_out(self):
        p=self.pet;bar=self.open();area=p.screen_area()
        p.move(area.center().x()-p.width()//2,area.top()+60);self.app.processEvents();before=(bar.x()-p.x(),bar.y()-p.y())
        self.assertEqual(before[0],round(p.pet_rect.center().x()*p.scale_factor-bar.width()/2))  # centred under her
        p.move(p.x()-30,p.y()-20);self.app.processEvents();self.assertEqual((bar.x()-p.x(),bar.y()-p.y()),before)
        p.move(area.left()-200,p.y());self.app.processEvents();self.assertGreaterEqual(bar.x(),area.left())  # never off the side
        p.move(p.x(),area.bottom());p.clamp_position();self.app.processEvents()
        self.assertLessEqual(bar.geometry().bottom(),area.bottom()+1);self.assertTrue(p.edge_dock.busy())
        p.hide();self.app.processEvents();self.assertFalse(bar.isVisible())

    def test_fixed_cooldown(self):
        p=self.pet;p.set_voice_options(enabled=True);bar=self.open(cooldown='fixed',cooldown_seconds=5)
        self.send(bar,'摸摸头');self.assertEqual(p.state,'pet');self.assertTrue(bar.cooling());self.assertFalse(bar.send_button.isEnabled())
        self.assertIn('秒',bar.send_button.text())
        self.send(bar,'递奶茶');self.assertEqual(bar.edit.toPlainText(),'递奶茶');self.assertNotEqual(p.state,'feed')  # kept, not sent
        bar.until=time.monotonic()-.01;bar.refresh();self.assertTrue(bar.send_button.isEnabled())
        bar.send();self.assertEqual(p.state,'feed')

    def test_no_cooldown(self):
        p=self.pet;p.set_voice_options(enabled=True);bar=self.open(cooldown='off')
        self.send(bar,'摸摸头');self.assertFalse(bar.cooling());self.send(bar,'递奶茶');self.assertEqual(p.state,'feed')

    def test_waiting_for_the_reply(self):
        p=self.pet;p.set_interface(True);p.api_listeners=lambda:['测试程序'];bar=self.open(cooldown='reply',reply_timeout=60)
        self.send(bar,'今天好累');sent=json.loads((self.root/'interface'/'messages.jsonl').read_text('utf-8').splitlines()[-1])
        self.assertTrue(bar.cooling());self.assertEqual(bar.send_button.text(),'等待回复');self.assertEqual(bar.waiting_id,sent['id'])
        self.reply(reply_to='someone-else');self.assertTrue(bar.cooling())
        self.reply(reply_to=sent['id']);self.assertFalse(bar.cooling());self.assertEqual(bar.send_button.text(),'发送')
        self.send(bar,'再来');self.reply();self.assertFalse(bar.cooling())  # a request without reply_to also ends it
        self.send(bar,'还有')
        with self.assertRaises(api.ApiError): self.reply(action='dance')
        self.assertTrue(bar.cooling())  # a refused request is not a reply: the caller gets the error and can send again

    def test_a_reply_that_never_comes_times_out(self):
        p=self.pet;p.set_interface(True);p.api_listeners=lambda:['测试程序'];bar=self.open(cooldown='reply',reply_timeout=5)
        self.send(bar,'在吗');self.assertTrue(bar.cooling())
        bar.until=time.monotonic()-.01;bar.refresh();self.assertFalse(bar.cooling());self.assertIn('没有收到回复',bar.edit.placeholderText())
        self.send(bar,'在吗？');self.assertNotIn('没有收到回复',bar.edit.placeholderText())

    def test_no_wait_and_a_hint_when_no_program_is_connected(self):
        p=self.pet;p.set_interface(True);bar=self.open(cooldown='reply',reply_timeout=60)
        self.send(bar,'有人吗');self.assertFalse(bar.cooling());self.assertIn('没有程序连接',p.bubble_text())
        logged=json.loads((self.root/'interface'/'messages.jsonl').read_text('utf-8').splitlines()[-1]);self.assertEqual(logged['text'],'有人吗')

    def test_no_wait_when_nothing_was_handed_to_a_program(self):
        p=self.pet;p.set_interface(True);p.set_voice_options(enabled=True);bar=self.open(cooldown='reply')
        self.send(bar,'摸摸头');self.assertEqual(p.state,'pet');self.assertFalse(bar.cooling())  # the command table answered it
        p.set_interface(False);self.send(bar,'今天好累');self.assertFalse(bar.cooling())

    def test_enter_sends_and_shift_enter_breaks_the_line(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        p=self.pet;p.set_voice_options(enabled=True);bar=self.open(lines=3,cooldown='off')
        # Typed text goes in directly: simulated key presses only for the keys themselves (QTest crashes on CJK text).
        bar.edit.insertPlainText('摸摸');QTest.keyClick(bar.edit,Qt.Key.Key_Return,Qt.KeyboardModifier.ShiftModifier);bar.edit.insertPlainText('头')
        self.assertEqual(bar.edit.toPlainText(),'摸摸\n头');QTest.keyClick(bar.edit,Qt.Key.Key_Return)
        self.assertEqual(bar.edit.toPlainText(),'');self.assertEqual(p.state,'pet')
        bar.edit.setPlainText('长'*600);self.assertEqual(len(bar.edit.toPlainText()),chat_input.MAX_LENGTH)
        QTest.keyClick(bar.edit,Qt.Key.Key_Escape);self.assertFalse(bar.isVisible())


class ExtensionsTabTests(PetCase):
    """The feature pages inside the 拓展功能 center (the center itself: test_extension_center.py)."""
    def test_the_typing_page_saves_and_previews(self):
        p=self.pet;p.open_preferences('打字输入框');page=p.extensions.get('typing').page
        self.assertFalse(page.enabled.isChecked());self.assertFalse(page.preview.isEnabled())
        page.enabled.setChecked(True);self.assertTrue(p.typing_on());self.assertTrue(page.preview.isEnabled())
        page.preview.click();self.app.processEvents();self.assertTrue(p.chat_input.isVisible())
        page.numbers['width'].setValue(500);self.assertEqual(p.chat_input.width(),round(500*p.scale_factor))
        page.position.setCurrentIndex(page.position.findData('above'));self.assertEqual(p.chat_options()['position'],'above')
        page.cooldown.setCurrentIndex(page.cooldown.findData('fixed'))
        self.assertTrue(page.numbers['cooldown_seconds'].isEnabled());self.assertFalse(page.numbers['reply_timeout'].isEnabled())
        page.cooldown.setCurrentIndex(page.cooldown.findData('reply'))
        self.assertFalse(page.numbers['cooldown_seconds'].isEnabled());self.assertTrue(page.numbers['reply_timeout'].isEnabled())
        saved=module.load_settings()['chat_input'];self.assertEqual((saved['width'],saved['position'],saved['cooldown']),(500,'above','reply'))

    def test_every_page_opens_its_document_and_no_page_uses_metaphors(self):
        p=self.pet;p.open_preferences('语音指令');d=p.preferences
        for attr,name in DOCS.items():
            path=name;self.assertTrue(path.is_file(),name)
            text=path.read_text('utf-8');self.assertFalse([w for w in METAPHORS if w in text],name)
            p.show_doc(name);self.app.processEvents();viewer=p.doc_viewer
            self.assertTrue(viewer.isVisible());heading=text.splitlines()[0][2:]
            self.assertIn(heading,viewer.windowTitle());self.assertIn(heading,viewer.browser.toPlainText())


if __name__=='__main__':unittest.main()
