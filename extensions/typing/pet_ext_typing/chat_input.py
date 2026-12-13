"""打字输入框（设置 → 拓展功能 → 打字输入框）：显示在桌宠下方并随桌宠移动的文本输入框。docs/chat-input.md

设置保存在 settings.json 'chat_input'，默认关闭。消息如何处理由另外两项决定：启用语音指令时与指令表匹配，
启用对话模型时由模型回复，启用外部程序接口时推送给外部程序（message 事件）。输入框占用余额框所在的位置：未显示余额框时紧贴桌宠下方，
显示余额框时位于余额框下方或上方（position）。发送冷却（cooldown）：
  off    不限制；
  fixed  每次发送后等待 cooldown_seconds 秒；
  reply  消息交给对话模型后等到收到回复或出错；交给外部程序后等到桌宠接受对应的 say 请求（reply_to 为该消息 id，
         或不带 reply_to）。最长 reply_timeout 秒。
"""
import math,time
from PySide6.QtCore import Qt,QTimer,Signal
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QWidget,QHBoxLayout,QPlainTextEdit,QPushButton,QFrame
from pet_host.appearance import font
from pet_host.ext_host import PROFILE

DEFAULTS=dict(enabled=False,width=340,lines=1,font_size=16,position='below',cooldown='reply',cooldown_seconds=3,reply_timeout=60)
NUMBERS=dict(width=(200,1000),lines=(1,6),font_size=(12,40),cooldown_seconds=(1,600),reply_timeout=(5,600))
CHOICES=dict(position=('below','above'),cooldown=('off','fixed','reply'))
MAX_LENGTH=500
READY='#3fbf7f'; BUSY='#e0a43a'


def options(settings):
    """The typing bar's settings with defaults and limits applied."""
    saved=settings.get('chat_input') if isinstance(settings,dict) else None
    saved=saved if isinstance(saved,dict) else {}
    result=dict(DEFAULTS)
    # Test builds before 2026-11-26 kept the switch in external_interface.typing.
    legacy=settings.get('external_interface') if isinstance(settings,dict) else None
    if 'enabled' not in saved and isinstance(legacy,dict) and legacy.get('typing') is True: result['enabled']=True
    if isinstance(saved.get('enabled'),bool): result['enabled']=saved['enabled']
    for key,(low,high) in NUMBERS.items():
        value=saved.get(key)
        if isinstance(value,(int,float)) and not isinstance(value,bool): result[key]=int(min(high,max(low,round(value))))
    for key,allowed in CHOICES.items():
        if saved.get(key) in allowed: result[key]=saved[key]
    return result


class ChatEdit(QPlainTextEdit):
    """Enter sends, Shift+Enter starts a new line, Esc closes the bar."""
    send=Signal(); cancel=Signal()

    def __init__(self):
        super().__init__(); self.setTabChangesFocus(True); self.textChanged.connect(self.limit)

    def limit(self):
        text=self.toPlainText()
        if len(text)>MAX_LENGTH:
            self.blockSignals(True); self.setPlainText(text[:MAX_LENGTH]); self.blockSignals(False)
            cursor=self.textCursor(); cursor.movePosition(cursor.MoveOperation.End); self.setTextCursor(cursor)

    def keyPressEvent(self,event):
        if event.key() in (Qt.Key.Key_Return,Qt.Key.Key_Enter) and not event.modifiers()&Qt.KeyboardModifier.ShiftModifier: self.send.emit(); return
        if event.key()==Qt.Key.Key_Escape: self.cancel.emit(); return
        super().keyPressEvent(event)


class ChatInput(QWidget):
    submitted=Signal(str)

    def __init__(self,pet):
        super().__init__(None,Qt.WindowType.Tool|Qt.WindowType.FramelessWindowHint|Qt.WindowType.WindowStaysOnTopHint)
        self.pet=pet; self.shown=False; self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground); self.setWindowTitle(f"和{PROFILE['name']}说句话")
        self.until=0.0; self.mode=''; self.waiting_id=''; self.note=''
        outer=QHBoxLayout(self); outer.setContentsMargins(6,4,6,4)
        self.panel=QFrame(); self.panel.setObjectName('chatPanel'); outer.addWidget(self.panel)
        row=QHBoxLayout(self.panel); row.setContentsMargins(14,4,8,4); row.setSpacing(6)
        self.dot=QFrame(); self.dot.setFixedSize(8,8); row.addWidget(self.dot,0,Qt.AlignmentFlag.AlignVCenter)
        self.edit=ChatEdit(); self.edit.send.connect(self.send); self.edit.cancel.connect(self.hide); row.addWidget(self.edit,1)
        self.send_button=QPushButton('发送'); self.send_button.setObjectName('chatSend'); self.send_button.clicked.connect(self.send); row.addWidget(self.send_button)
        close=QPushButton('×'); close.setObjectName('chatClose'); close.setToolTip('关闭输入框（Esc）'); close.clicked.connect(self.hide); row.addWidget(close)
        self.timer=QTimer(self); self.timer.setInterval(200); self.timer.timeout.connect(self.refresh)
        self.setStyleSheet('QFrame#chatPanel{background:#fbfcfe;border:1px solid #d3dceb;border-radius:18px;}'
                           'QPlainTextEdit{border:0;background:transparent;color:#304966;}'
                           'QPushButton{border:0;background:transparent;color:#6b7c93;padding:4px 8px;}'
                           'QPushButton:hover{color:#2f6db5;} QPushButton#chatSend{color:#2f6db5;font-weight:600;}'
                           'QPushButton#chatSend:disabled{color:#9aa8ba;font-weight:400;}')
        self.apply_options(); self.refresh()

    # Size and place.
    def target_width(self):
        return max(200,round(self.pet.chat_options()['width']*self.pet.scale_factor))

    def position(self):
        """'below' or 'above' the quota box (设置 → 拓展功能 → 打字输入框)."""
        return self.pet.chat_options()['position']

    def apply_options(self):
        """Font, number of lines and width from the settings; the slot under her follows a new height."""
        o=self.pet.chat_options(); old=self.height()
        text_font=font(self.pet.options['bubble_font_family'],o['font_size']); self.edit.setFont(text_font)
        self.send_button.setFont(font(self.pet.options['font_family'],max(12,o['font_size']-2)))
        metrics=QFontMetrics(text_font); lines=o['lines']
        self.edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap if lines==1 else QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.edit.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.edit.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff if lines==1 else Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.edit.setFixedHeight(math.ceil(metrics.lineSpacing()*lines+2*self.edit.document().documentMargin()+2*self.edit.frameWidth())+2)
        self.show_placeholder()
        self.layout().activate(); self.setFixedSize(self.target_width(),self.sizeHint().height())
        if self.shown and self.height()!=old: self.pet.update_layout()
        self.place()

    def follow(self):
        """The pet moved or changed size: keep the width in proportion and stay in her slot."""
        width=self.target_width()
        if self.width()!=width: self.setFixedWidth(width)
        self.place()

    def place(self):
        if not self.shown: return
        p=self.pet; s=p.scale_factor; slot=getattr(p,'chat_rect',None)
        if slot is None or slot.isEmpty(): return
        area=p.screen_area()
        x=round(p.x()+p.pet_rect.center().x()*s-self.width()/2); x=max(area.left(),min(x,area.right()-self.width()+1))
        self.move(x,round(p.y()+slot.top()*s)); self.raise_()

    def open(self):
        self.apply_options(); self.show(); self.raise_(); self.activateWindow(); self.edit.setFocus()

    def showEvent(self,event):
        super().showEvent(event); self.shown=True; self.pet.update_layout(); self.place()

    def hideEvent(self,event):
        super().hideEvent(event); self.shown=False
        try: self.pet.update_layout()
        except RuntimeError: pass  # the pet is already being deleted

    # Sending and the cooldown.
    def send(self):
        text=self.edit.toPlainText().strip()
        if not text or self.cooling(): return
        self.edit.clear(); self.submitted.emit(text)

    def cooling(self): return time.monotonic()<self.until

    def after_send(self,forwarded_id=''):
        """Start the cooldown for the message just sent. forwarded_id: its message id when an external program
        is expected to reply (外部程序接口 on and not handled by the command table)."""
        o=self.pet.chat_options(); now=time.monotonic(); self.note=''
        if o['cooldown']=='fixed': self.mode='fixed'; self.until=now+o['cooldown_seconds']; self.waiting_id=''
        elif o['cooldown']=='reply' and forwarded_id: self.mode='reply'; self.until=now+o['reply_timeout']; self.waiting_id=forwarded_id
        else: self.mode=''; self.until=0.0; self.waiting_id=''
        self.show_placeholder(); self.refresh()

    def reply_arrived(self,reply_to=''):
        """A request was taken from the queue: it ends the wait when it names this message or names none."""
        if self.mode=='reply' and self.cooling() and (not reply_to or reply_to==self.waiting_id):
            self.until=0.0; self.waiting_id=''; self.refresh()

    def refresh(self):
        left=self.until-time.monotonic()
        if left>0:
            self.send_button.setEnabled(False); self.dot.setStyleSheet(f'background:{BUSY};border-radius:4px;')
            if self.mode=='fixed':
                self.send_button.setText(f'{math.ceil(left)} 秒'); self.send_button.setToolTip('发送冷却中')
            else:
                self.send_button.setText('等待回复'); self.send_button.setToolTip(f'等待回复，最多再等 {math.ceil(left)} 秒')
            if not self.timer.isActive(): self.timer.start()
            return
        if self.mode=='reply' and self.waiting_id:
            self.note=f"上一条消息 {self.pet.chat_options()['reply_timeout']} 秒内没有收到回复，可以继续发送。"; self.waiting_id=''
        self.mode=''; self.timer.stop(); self.send_button.setEnabled(True); self.send_button.setText('发送'); self.send_button.setToolTip('发送（Enter）')
        self.dot.setStyleSheet(f'background:{READY};border-radius:4px;'); self.show_placeholder()

    def show_placeholder(self):
        lines=self.pet.chat_options()['lines']
        self.edit.setPlaceholderText(self.note or ('想和我说些什么？' if lines==1 else '想和我说些什么？（Enter 发送，Shift+Enter 换行）'))
