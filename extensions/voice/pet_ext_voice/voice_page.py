"""设置 → 拓展功能 → 语音指令：启用开关、识别器状态、模型下载、唤醒词与指令表、识别参数。说明见 docs/voice-commands.md。"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QLabel,QCheckBox,QPushButton,QLineEdit,QTableWidget,QTableWidgetItem,QComboBox,QHBoxLayout,
                               QWidget,QDoubleSpinBox,QHeaderView,QAbstractItemView)
from . import voice_commands
from pet_host.binding_editor import TRIGGERS
from pet_host.ext_host import PROFILE
NAME=PROFILE['name']

ACTIONS=[(TRIGGERS[s][0],s) for s in voice_commands.STATES]
DOC=str(__import__('pathlib').Path(__file__).resolve().parents[1]/'docs'/'voice-commands.md')  # this package's own document
MIC_HINT='请在 Windows 设置 → 隐私和安全性 → 麦克风 里允许桌面应用使用麦克风，并检查默认录音设备。'
STATUS={
    'off':'未启用。',
    'starting':'正在启动语音监听进程…',
    'loading-model':'正在加载识别模型（首次加载需要几秒）…',
    'listening':f'监听中。可以说「{NAME}，摸摸头」测试。',
    'restarting':'语音监听进程意外退出，正在重新启动…',
}
HEARD={'command':'→ 执行「{label}」','no-wake-word':'（未检测到唤醒词，已忽略）','wake-word-only':'（只有唤醒词，等待指令）','no-command':'（指令表中没有匹配的短语）','cooldown':'（距上一条指令太近，已忽略）'}


class VoicePage:
    def __init__(self,prefs,page,ext):
        # pet: the voice package (it answers for the pet whatever it does not handle itself, see ExtensionBase).
        self.prefs=prefs; self.pet=pet=ext; self.loading=True
        page.section('语音指令')
        intro=QLabel(f'使用本地离线语音识别控制桌宠：先说唤醒词（她的名字），再说指令表中的短语，例如「{NAME}，摸摸头」，桌宠执行对应的动作，'
                     '并播放该动作自带的台词和字幕。音频只在本机处理，不上传、不保存，也不进入 DeepSeek 对话；日志只记录识别出的指令和错误。')
        intro.setWordWrap(True); page.addRow(intro)
        self.enabled=QCheckBox('启用语音指令（启用期间持续占用麦克风）'); self.enabled.toggled.connect(lambda v:self.save(enabled=v)); page.addRow(self.enabled)
        self.status=QLabel(); self.status.setObjectName('settingsLabel'); self.status.setWordWrap(True); page.addRow('运行状态',self.status)
        row=QWidget(); line=QHBoxLayout(row); line.setContentsMargins(0,0,0,0)
        self.model=QLabel(); self.model.setWordWrap(True); line.addWidget(self.model,1)
        self.download=QPushButton('下载识别模型'); self.download.setMaximumWidth(260); self.download.clicked.connect(self.toggle_download); line.addWidget(self.download)
        page.addRow('识别模型',row)
        note=QLabel('识别模型：SenseVoice（FunAudioLLM 发布，k2-fsa/sherpa-onnx 的 int8 量化版本，约 230 MB）。需要手动点击下载：'
                    '优先使用 hf-mirror 镜像，失败时改用 Hugging Face，下载后逐个校验 SHA-256。如果 DeepSeek Harness 的语音输入已经下载过同一模型，直接复用。'
                    '识别引擎使用 DeepSeek Harness 自带的 sherpa-onnx 运行时，不需要另外安装，也不需要 Harness 处于打开状态。')
        note.setWordWrap(True); page.addRow(note)
        doc=QPushButton('查看说明文档'); doc.clicked.connect(lambda:pet.show_doc(DOC)); page.addRow(doc)

        page.section('唤醒词与指令表')
        self.wake=QLineEdit(); self.wake.setPlaceholderText(PROFILE['wake_hint']); self.wake.editingFinished.connect(self.save_wake); page.addRow('唤醒词',self.wake)
        wake_note=QLabel('多个唤醒词用顿号或逗号分隔。匹配时按拼音比较，识别结果中的同音字也能匹配（例如把「摸摸头」识别成「磨磨头」时）。'); wake_note.setWordWrap(True); page.addRow(wake_note)
        self.require=QCheckBox('必须以唤醒词开头（推荐，可以减少误触发）'); self.require.toggled.connect(lambda v:self.save(require_wake_word=v)); page.addRow(self.require)
        self.table=QTableWidget(0,2); self.table.setHorizontalHeaderLabels(['短语（用顿号或逗号分隔）','动作'])
        self.table.horizontalHeader().setSectionResizeMode(0,QHeaderView.ResizeMode.Stretch); self.table.horizontalHeader().setSectionResizeMode(1,QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().setVisible(False); self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setMinimumHeight(360); self.table.itemChanged.connect(lambda _:self.save_table()); page.addRow(self.table)
        buttons=QWidget(); line=QHBoxLayout(buttons); line.setContentsMargins(0,0,0,0)
        for text,slot in (('添加一条',self.add_row),('删除选中的',self.remove_rows),('恢复默认指令表',self.reset_table)):
            button=QPushButton(text); button.clicked.connect(slot); line.addWidget(button)
        line.addStretch(1); page.addRow(buttons)
        table_note=QLabel('匹配规则：识别结果去掉唤醒词后，包含某行的任一短语即匹配该行；四个字及以上的短语允许一个字不同；语音输入还会按拼音比较同音字（如「磨磨」匹配「摸摸」）。'
                          '打字输入框发送的消息不需要唤醒词。「拖动中」「鼠标停留」等持续动作播放几秒后自动结束。修改立即生效。')
        table_note.setWordWrap(True); page.addRow(table_note)

        page.section('识别参数')
        self.numbers={}
        for key,label,low,high,step,suffix,tip in (
            ('vad_threshold','语音检测阈值',.2,.9,.05,'','语音活动检测（VAD）的灵敏度。环境噪声大、误触发多时调高（0.5–0.8）；说话经常没有反应时调低。'),
            ('min_silence','断句静音时长',.1,1.5,.05,' 秒','停顿超过这个时长即视为一句话结束。数值越小响应越快，但可能把一句话分成两段。'),
            ('cooldown','指令最短间隔',0,30,.5,' 秒','两条指令之间的最短时间，防止同一句话被重复执行。')):
            spin=QDoubleSpinBox(); spin.setRange(low,high); spin.setSingleStep(step); spin.setDecimals(2); spin.setSuffix(suffix); spin.setKeyboardTracking(False)
            spin.setToolTip(tip); spin.valueChanged.connect(lambda v,key=key:self.save(**{key:v})); self.numbers[key]=spin; page.addRow(label,spin)


        pet.voice_listener.status.connect(lambda *_:self.show_status()); pet.voice_listener.heard.connect(lambda *_:self.show_status())
        # The download reports from its own thread: queue onto the settings window's thread.
        pet.model_download.progress.connect(self.model.setText,Qt.ConnectionType.QueuedConnection)
        pet.model_download.finished.connect(self.download_finished,Qt.ConnectionType.QueuedConnection)
        self.loading=False; self.refresh()

    # Showing.
    def refresh(self):
        self.loading=True; o=self.pet.voice_options()
        self.enabled.setChecked(o['enabled']); self.require.setChecked(o['require_wake_word']); self.wake.setText('、'.join(o['wake_words']))
        for key,spin in self.numbers.items(): spin.setValue(o[key])
        self.fill_table(o['commands']); self.loading=False; self.show_model(); self.show_status()

    def fill_table(self,commands):
        self.table.blockSignals(True); self.table.setRowCount(0)
        for command in commands: self.append(command)
        self.table.blockSignals(False)

    def append(self,command):
        row=self.table.rowCount(); self.table.insertRow(row)
        self.table.setItem(row,0,QTableWidgetItem('、'.join(command['phrases'])))
        combo=QComboBox()
        for label,state in ACTIONS: combo.addItem(label,state)
        combo.setCurrentIndex(max(0,combo.findData(command['state']))); combo.currentIndexChanged.connect(lambda _:self.save_table())
        self.table.setCellWidget(row,1,combo)

    def show_model(self):
        if self.pet.model_download.running: self.download.setText('取消下载'); return
        folder=voice_commands.model_dir()
        if folder is None: self.model.setText(f'未下载（约 {voice_commands.MODEL_BYTES/1048576:.0f} MB）。'); self.download.setText('下载识别模型'); self.download.setVisible(True)
        else:
            self.model.setText('已就绪'+('（复用 DeepSeek Harness 语音输入的模型）。' if folder==voice_commands.HARNESS_MODEL else '。'))
            self.download.setVisible(False)

    def show_status(self):
        listener=self.pet.voice_listener; state=listener.state
        if not self.pet.voice_options()['enabled']: text=STATUS['off']
        elif state in STATUS: text=STATUS[state]
        else: text=listener.error or state
        if state=='mic-error': text+='\n'+MIC_HINT
        heard=self.pet.voice_heard
        if state=='listening' and heard.get('text'):
            text+=f"\n最近识别：「{heard['text']}」"+HEARD.get(heard.get('match',''),'').format(label=heard.get('label',''))
        self.status.setText(text)

    # Saving.
    def save(self,**changes):
        if self.loading: return
        ok=self.pet.set_voice_options(**changes); self.prefs.status.setText('已自动保存' if ok else '保存失败，请检查文件夹是否可写。'); self.show_status()

    def save_wake(self):
        words=voice_commands.split_phrases(self.wake.text())
        if words: self.save(wake_words=words)
        else: self.wake.setText('、'.join(self.pet.voice_options()['wake_words']))

    def rows(self):
        result=[]
        for row in range(self.table.rowCount()):
            item=self.table.item(row,0); combo=self.table.cellWidget(row,1)
            phrases=voice_commands.split_phrases(item.text() if item else '')
            if phrases and combo is not None: result.append(dict(phrases=phrases,state=combo.currentData()))
        return result

    def save_table(self):
        if not self.loading: self.save(commands=self.rows())

    def add_row(self):
        self.table.blockSignals(True); self.append(dict(phrases=[],state='pet')); self.table.blockSignals(False)
        self.table.setCurrentCell(self.table.rowCount()-1,0); self.table.editItem(self.table.item(self.table.rowCount()-1,0))

    def remove_rows(self):
        for row in sorted({i.row() for i in self.table.selectedIndexes()},reverse=True): self.table.removeRow(row)
        self.save_table()

    def reset_table(self):
        self.fill_table(voice_commands.DEFAULT_COMMANDS); self.save_table()

    # The model.
    def toggle_download(self):
        download=self.pet.model_download
        if download.running: download.cancel(); self.model.setText('正在取消…'); return
        if download.start(): self.download.setText('取消下载'); self.model.setText('开始下载…')

    def download_finished(self,ok,text):
        self.show_model(); self.model.setText(text if not ok else self.model.text())
        if ok: self.pet.apply_voice_commands()
