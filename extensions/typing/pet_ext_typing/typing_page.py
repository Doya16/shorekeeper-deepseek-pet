"""设置 → 拓展功能 → 打字输入框：启用开关、尺寸、相对余额框的位置和发送冷却。说明见 docs/chat-input.md。
Every change applies at once; an open typing bar shows it (the preview button opens one)."""
from PySide6.QtWidgets import QLabel,QCheckBox,QPushButton,QComboBox,QSpinBox
from pet_host.ext_host import PROFILE
NAME=PROFILE['name']

DOC=str(__import__('pathlib').Path(__file__).resolve().parents[1]/'docs'/'chat-input.md')  # this package's own document
POSITIONS=(('在余额框下方','below'),('在余额框上方','above'))
COOLDOWNS=(('不限制','off'),('固定时长','fixed'),('等待回复','reply'))


class TypingPage:
    def __init__(self,prefs,page,ext):
        # pet: the typing package (it answers for the pet whatever it does not handle itself, see ExtensionBase).
        self.prefs=prefs; self.pet=pet=ext; self.loading=True
        page.section('打字输入框')
        intro=QLabel(f'在桌宠下方显示一个文本输入框，跟随桌宠移动；从右键菜单「和{NAME}说句话…」打开。输入框本身不处理消息，'
                     '发送的消息交给其他功能处理：启用「语音指令」时先与指令表匹配；不是指令的消息，启用「对话模型」时由模型回复，'
                     '启用「外部程序接口」时推送给已连接的外部程序。这几项都没有启用时，消息不会被处理。')
        intro.setWordWrap(True); page.addRow(intro)
        self.enabled=QCheckBox('启用打字输入框'); self.enabled.toggled.connect(lambda v:self.save(enabled=v)); page.addRow(self.enabled)
        self.preview=QPushButton('打开输入框（预览）'); self.preview.clicked.connect(pet.open_chat); page.addRow(self.preview)
        doc=QPushButton('查看说明文档'); doc.clicked.connect(lambda:pet.show_doc(DOC)); page.addRow(doc)

        page.section('尺寸')
        self.numbers={}
        self.numbers['width']=self.spin('width',' px','宽度按 100% 大小计算，随「字体与大小 → 整体大小」一起缩放。'); page.addRow('宽度',self.numbers['width'])
        self.numbers['lines']=self.spin('lines',' 行','大于 1 行时，Enter 发送，Shift+Enter 换行。'); page.addRow('显示行数',self.numbers['lines'])
        self.numbers['font_size']=self.spin('font_size',' px','字体与气泡默认字体相同。'); page.addRow('文字大小',self.numbers['font_size'])
        size_note=QLabel('宽度按 100% 大小计算，随「整体大小」缩放。显示行数大于 1 时，Enter 发送，Shift+Enter 换行。每条消息最多 500 个字符。')
        size_note.setWordWrap(True); page.addRow(size_note)

        page.section('位置')
        self.position=self.combo(POSITIONS,'position'); page.addRow('相对余额框',self.position)
        place_note=QLabel('输入框占用余额框所在的位置：没有显示余额框时，紧贴桌宠下方；显示余额框时，按这里的选择排在余额框下方或上方。'
                          '修改后立即生效，可以先点「打开输入框（预览）」再调整。')
        place_note.setWordWrap(True); page.addRow(place_note)

        page.section('发送冷却')
        self.cooldown=self.combo(COOLDOWNS,'cooldown'); page.addRow('冷却方式',self.cooldown)
        self.numbers['cooldown_seconds']=self.spin('cooldown_seconds',' 秒','「固定时长」：每次发送后等待的时间。'); page.addRow('固定时长',self.numbers['cooldown_seconds'])
        self.numbers['reply_timeout']=self.spin('reply_timeout',' 秒','「等待回复」：最长等待时间，超时后自动解除。'); page.addRow('最长等待',self.numbers['reply_timeout'])
        cooldown_note=QLabel('不限制：可以连续发送。\n'
                             '固定时长：每次发送后，在设定的秒数内不能再次发送。\n'
                             '等待回复：消息交给对话模型后，等到收到回复或出错再解除；交给外部程序后，等到桌宠接受它的回复再解除——say 请求的 reply_to 等于这条消息的 id，'
                             '或 say 请求不带 reply_to。超过最长等待时间仍没有回复时自动解除。被指令表直接执行的消息，或者既没有启用对话模型、也没有程序通过 WebSocket 连接外部程序接口时，不需要等待。\n'
                             '冷却期间可以继续输入，只是不能发送；输入框左侧的圆点为黄色。')
        cooldown_note.setWordWrap(True); page.addRow(cooldown_note)
        self.loading=False; self.refresh()

    def spin(self,key,suffix,tip):
        from .chat_input import NUMBERS
        low,high=NUMBERS[key]; box=QSpinBox(); box.setRange(low,high); box.setSuffix(suffix); box.setKeyboardTracking(False); box.setToolTip(tip)
        box.valueChanged.connect(lambda value,key=key:self.save(**{key:value})); return box

    def combo(self,items,key):
        box=QComboBox()
        for label,value in items: box.addItem(label,value)
        box.currentIndexChanged.connect(lambda _:self.save(**{key:box.currentData()})); return box

    def refresh(self):
        self.loading=True; o=self.pet.chat_options()
        self.enabled.setChecked(o['enabled'])
        for key,box in self.numbers.items(): box.setValue(o[key])
        self.position.setCurrentIndex(max(0,self.position.findData(o['position']))); self.cooldown.setCurrentIndex(max(0,self.cooldown.findData(o['cooldown'])))
        self.loading=False; self.show_state()

    def show_state(self):
        o=self.pet.chat_options(); self.preview.setEnabled(o['enabled'])
        self.numbers['cooldown_seconds'].setEnabled(o['cooldown']=='fixed'); self.numbers['reply_timeout'].setEnabled(o['cooldown']=='reply')

    def save(self,**changes):
        if self.loading: return
        ok=self.pet.set_chat_options(**changes); self.prefs.status.setText('已自动保存' if ok else '保存失败，请检查文件夹是否可写。'); self.show_state()
