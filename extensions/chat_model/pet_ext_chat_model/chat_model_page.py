"""设置 → 拓展功能 → 对话模型：开关、模型服务（接口地址、模型、API Key）、人设与记忆、回复设置。说明见 docs/chat-model.md。"""
from PySide6.QtCore import Qt,QTimer
from PySide6.QtWidgets import QLabel,QCheckBox,QPushButton,QComboBox,QSpinBox,QLineEdit,QPlainTextEdit,QHBoxLayout,QWidget
from . import chat_model
from .chat_service import ChatService
from pet_host.ext_host import PROFILE

DOC=str(__import__('pathlib').Path(__file__).resolve().parents[1]/'docs'/'chat-model.md')  # this package's own document
TEST_TEXT='你好，这是一条连接测试，请用一句话回复。'


class ChatModelPage:
    def __init__(self,prefs,page,ext):
        # pet: the chat-model package (it answers for the pet whatever it does not handle itself, see ExtensionBase).
        self.prefs=prefs; self.pet=pet=ext; self.loading=True
        self.service=ChatService(page.scroll); self.service.finished.connect(self.on_finished)
        page.section('对话模型')
        intro=QLabel(f'用你自己的 API Key 接入一个大语言模型，让{PROFILE["name"]}回复你在打字输入框里对她说的话（启用语音指令时，叫她名字后说的、'
                     '不是指令的话也会交给模型）。支持 DeepSeek、Gemini 以及其他兼容 OpenAI 格式的接口。'
                     '对话有自己独立的记录，和 DeepSeek Harness 的会话互不影响；任务提醒照常显示，不经过模型。')
        intro.setWordWrap(True); page.addRow(intro)
        self.enabled=QCheckBox('启用对话模型'); self.enabled.toggled.connect(lambda v:self.save(enabled=v)); page.addRow(self.enabled)
        warning=QLabel('注意：每次对话都会把你说的话、人设和最近几轮记录发送给你选择的模型服务，按服务商的价格消耗你自己账户的额度。'
                       '需要同时启用「打字输入框」（或「语音指令」）才能对她说话。')
        warning.setObjectName('settingsLabel'); warning.setWordWrap(True); page.addRow(warning)
        doc=QPushButton('查看说明文档'); doc.clicked.connect(lambda:pet.show_doc(DOC)); page.addRow(doc)

        page.section('模型服务')
        self.provider=QComboBox(); self.provider.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon); self.provider.setMinimumContentsLength(12)
        self.provider.setProperty('longList',True)  # its own width: as a short control it would widen the label column of the card
        for key,(label,_,_) in chat_model.PROVIDERS.items(): self.provider.addItem(label,key)
        self.provider.currentIndexChanged.connect(self.choose_provider); page.addRow('服务',self.provider)
        self.base_url=QLineEdit(); self.base_url.setPlaceholderText('例如 https://api.deepseek.com'); self.base_url.editingFinished.connect(lambda:self.save(base_url=self.base_url.text().strip()))
        page.addRow('接口地址',self.base_url)
        row=QWidget(); line=QHBoxLayout(row); line.setContentsMargins(0,0,0,0)
        self.model=QComboBox(); self.model.setEditable(True); self.model.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon); self.model.setMinimumContentsLength(12); self.model.lineEdit().setPlaceholderText('模型名称，可点右侧按钮获取')
        self.model.lineEdit().editingFinished.connect(self.save_model); self.model.activated.connect(lambda _:self.save_model()); line.addWidget(self.model,1)
        self.models_button=QPushButton('获取模型列表'); self.models_button.clicked.connect(self.fetch_models); line.addWidget(self.models_button)
        page.addRow('模型',row)
        key_row=QWidget(); key_line=QHBoxLayout(key_row); key_line.setContentsMargins(0,0,0,0)
        self.key=QLineEdit(); self.key.setEchoMode(QLineEdit.EchoMode.Password); self.key.setPlaceholderText('粘贴 API Key 后点「保存」'); key_line.addWidget(self.key,1)
        save_key=QPushButton('保存'); save_key.clicked.connect(self.save_key); key_line.addWidget(save_key)
        clear_key=QPushButton('删除'); clear_key.clicked.connect(self.clear_key); key_line.addWidget(clear_key)
        page.addRow('API Key',key_row)
        self.key_state=QLabel(); self.key_state.setObjectName('settingsLabel'); self.key_state.setWordWrap(True); page.addRow('',self.key_state)
        key_note=QLabel('API Key 只保存在本机的 chat 文件夹，用 Windows 数据保护加密（换电脑或换 Windows 用户后需要重新填写），'
                        '不会写进 settings.json，也不会被导出的配置包、便携包或一键更新带走。只能使用 API Key，会员订阅不能在这里使用。')
        key_note.setWordWrap(True); page.addRow(key_note)
        self.test=QPushButton('测试连接'); self.test.clicked.connect(self.run_test); page.addRow(self.test)
        self.result=QLabel(); self.result.setObjectName('settingsLabel'); self.result.setWordWrap(True)
        self.result.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse); page.addRow('结果',self.result)

        page.section('人设与记忆')
        self.persona=QPlainTextEdit(); self.persona.setMinimumHeight(130); self.persona.textChanged.connect(lambda:self.persona_timer.start())
        page.addRow('人设',self.persona)
        self.persona_timer=QTimer(self.persona); self.persona_timer.setSingleShot(True); self.persona_timer.setInterval(800); self.persona_timer.timeout.connect(self.save_persona)
        reset=QPushButton('恢复默认人设'); reset.clicked.connect(self.reset_persona); page.addRow(reset)
        self.actions=QCheckBox('允许她配合回复做动作'); self.actions.toggled.connect(lambda v:self.save(actions=v)); page.addRow(self.actions)
        actions_note=QLabel('启用后，模型可以在回复开头写「[动作:名称]」，她会切换到对应的表情（不播放语音）。可用的动作：'+chat_model.action_words()+'。')
        actions_note.setWordWrap(True); page.addRow(actions_note)
        self.rounds=self.spin('memory_rounds',' 轮'); page.addRow('记忆轮数',self.rounds)
        history_row=QWidget(); history_line=QHBoxLayout(history_row); history_line.setContentsMargins(0,0,0,0)
        self.history_state=QLabel(); history_line.addWidget(self.history_state,1)
        forget=QPushButton('清空对话记录'); forget.clicked.connect(self.forget); history_line.addWidget(forget)
        page.addRow('对话记录',history_row)
        memory_note=QLabel('每次发送时带上最近几轮对话，让她记得前面聊过什么；轮数越多，每次消耗的额度越多。设为 0 时，每句话都单独回答。'
                           '对话记录保存在本机的 chat\\history.json。')
        memory_note.setWordWrap(True); page.addRow(memory_note)
        self.tasks=QCheckBox('让她知道任务进度'); self.tasks.toggled.connect(lambda v:self.save(include_tasks=v)); page.addRow(self.tasks)
        tasks_note=QLabel('默认关闭：关闭时，模型完全不知道 DeepSeek Harness 在做什么。启用后，每次对话会附带当前任务和最近 5 个已结束任务的标题与结果，'
                          '你问起时她能回答；任务标题会发送给模型服务，并多消耗少量额度。任务提醒本身始终不经过模型。')
        tasks_note.setWordWrap(True); page.addRow(tasks_note)

        page.section('回复')
        self.max_tokens=self.spin('max_tokens',' tokens'); page.addRow('回复长度上限',self.max_tokens)
        self.timeout=self.spin('timeout',' 秒'); page.addRow('超时',self.timeout)
        reply_note=QLabel('回复显示在她的气泡里，最多显示 300 个字，不播放语音。等待回复时气泡显示「……」；打字输入框的冷却方式为「等待回复」时，'
                          '收到回复或出错后才能发送下一条。有思考过程的模型会把思考也算进长度上限，回复为空时请调大上限。')
        reply_note.setWordWrap(True); page.addRow(reply_note)
        self.last=QLabel(); self.last.setObjectName('settingsLabel'); self.last.setWordWrap(True); page.addRow('最近',self.last)
        self.timer=QTimer(self.last); self.timer.setInterval(1000); self.timer.timeout.connect(self.show_state); self.timer.start()
        self.loading=False; self.refresh()

    def spin(self,key,suffix):
        low,high=chat_model.NUMBERS[key]; box=QSpinBox(); box.setRange(low,high); box.setSuffix(suffix); box.setKeyboardTracking(False)
        box.valueChanged.connect(lambda value,key=key:self.save(**{key:value})); return box

    def refresh(self):
        self.loading=True; o=self.pet.chat_model_options()
        self.enabled.setChecked(o['enabled']); self.provider.setCurrentIndex(max(0,self.provider.findData(o['provider'])))
        self.base_url.setText(o['base_url']); self.model.setEditText(o['model'])
        if self.persona.toPlainText()!=o['persona']: self.persona.setPlainText(o['persona'])
        self.actions.setChecked(o['actions']); self.tasks.setChecked(o['include_tasks'])
        self.rounds.setValue(o['memory_rounds']); self.max_tokens.setValue(o['max_tokens']); self.timeout.setValue(o['timeout'])
        self.loading=False; self.show_key(); self.show_state()

    def save(self,**changes):
        if self.loading: return
        ok=self.pet.set_chat_model_options(**changes); self.prefs.status.setText('已自动保存' if ok else '保存失败，请检查文件夹是否可写。'); self.show_state()

    def choose_provider(self,_):
        if self.loading: return
        key=self.provider.currentData(); _,base,model=chat_model.PROVIDERS[key]
        changes=dict(provider=key)
        if base: changes.update(base_url=base,model=model)
        self.save(**changes); self.refresh(); self.model.clear(); self.model.setEditText(self.pet.chat_model_options()['model'])

    def save_model(self):
        name=self.model.currentText().strip()
        if not self.loading and name!=self.pet.chat_model_options()['model']: self.save(model=name)

    def save_persona(self):
        text=self.persona.toPlainText()
        if not self.loading: self.save(persona=text if text.strip() else chat_model.DEFAULT_PERSONA)

    def reset_persona(self):
        self.save(persona=chat_model.DEFAULT_PERSONA); self.refresh()

    # The key.
    def save_key(self):
        try: chat_model.save_key(self.key.text())
        except chat_model.ChatError as error: self.key_state.setText(error.message); return
        self.key.clear(); self.prefs.status.setText('API Key 已保存'); self.show_key()

    def clear_key(self):
        chat_model.clear_key(); self.prefs.status.setText('API Key 已删除'); self.show_key()

    def show_key(self):
        if not chat_model.has_key(): self.key_state.setText('还没有保存 API Key。'); return
        key=chat_model.load_key()
        self.key_state.setText(f'已保存：{chat_model.mask(key)}' if key else '保存的 API Key 无法读取（可能是换了电脑或 Windows 用户），请重新填写。')

    # Test and model list: on this page's own service, never mixed into her conversation.
    def options_now(self):
        o=self.pet.chat_model_options(); o['base_url']=self.base_url.text().strip(); o['model']=self.model.currentText().strip(); return o

    def run_test(self):
        if self.service.busy: return
        o=self.options_now(); key=chat_model.load_key(); messages=chat_model.build_messages(o,[],TEST_TEXT)
        self.result.setText('正在测试…'); self.test.setEnabled(False)
        self.service.start('test',lambda:chat_model.complete(o,key,messages))

    def fetch_models(self):
        if self.service.busy: return
        o=self.options_now(); key=chat_model.load_key()
        self.result.setText('正在获取模型列表…'); self.models_button.setEnabled(False)
        self.service.start('models',lambda:chat_model.list_models(o,key))

    def on_finished(self,result):
        self.test.setEnabled(True); self.models_button.setEnabled(True)
        if not result['ok']: self.result.setText('失败：'+result['message']); return
        if result['kind']=='models':
            names=result['result']; current=self.model.currentText()
            self.model.blockSignals(True); self.model.clear(); self.model.addItems(names); self.model.setEditText(current); self.model.blockSignals(False)
            self.result.setText(f'找到 {len(names)} 个模型，可以在「模型」下拉框里选择。' if names else '服务没有列出任何模型。')
            return
        reply=result['result']; text,_=chat_model.parse_reply(reply['content']); usage=reply['usage']
        used=f"，用量 {usage['total_tokens']} tokens" if 'total_tokens' in usage else ''
        self.result.setText(f"连接成功（{reply['model']}{used}）：{text}")

    def forget(self):
        chat_model.clear_history(); self.prefs.status.setText('对话记录已清空'); self.show_state()

    def show_state(self):
        count=len(chat_model.load_history())//2
        self.history_state.setText(f'已记录 {count} 轮' if count else '还没有对话记录')
        self.last.setText(self.pet.chat_status or '还没有对话。')
