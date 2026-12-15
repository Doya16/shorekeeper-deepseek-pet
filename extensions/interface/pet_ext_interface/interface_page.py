"""设置 → 拓展功能 → 外部程序接口：开关、端口和地址、已授权的程序、请求队列。规范见 docs/external-interface.md。"""
from PySide6.QtCore import Qt,QTimer,QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QLabel,QCheckBox,QPushButton,QHBoxLayout,QWidget,QSpinBox,QListWidget,QListWidgetItem
from . import pet_interface
from pet_host.ext_host import PROFILE
EXAMPLES=__import__('pathlib').Path(__file__).resolve().parents[1]/'examples'

DOC=str(__import__('pathlib').Path(__file__).resolve().parents[1]/'docs'/'external-interface.md')  # this package's own document
TEST=dict(text='这是一条测试请求：外部程序接口工作正常。',action='pet')


class InterfacePage:
    def __init__(self,prefs,page,ext):
        # pet: the interface package (it answers for the pet whatever it does not handle itself, see ExtensionBase).
        self.prefs=prefs; self.pet=pet=ext; self.loading=True
        page.section('外部程序接口')
        intro=QLabel('在本机开放一个 WebSocket / HTTP 接口，供你自己的程序连接（例如接入大语言模型、Claude Code 或 GPT-SoVITS 的脚本）：'
                     f'让{PROFILE["name"]}播放音频、显示字幕或文本、执行动作，并把你在打字输入框和语音里对她说的话推送给程序。'
                     '接口只接受本机程序的连接，拒绝网页发起的请求；程序第一次连接时，桌宠会弹窗请你允许。接口只在本机内通信，不会让桌宠向外联网，也不需要任何模型密钥。')
        intro.setWordWrap(True); page.addRow(intro)
        self.enabled=QCheckBox('启用外部程序接口'); self.enabled.toggled.connect(self.save); page.addRow(self.enabled)
        row=QWidget(); line=QHBoxLayout(row); line.setContentsMargins(0,0,0,0)
        self.port=QSpinBox(); self.port.setRange(1024,65535); self.port.setKeyboardTracking(False); line.addWidget(self.port)
        apply=QPushButton('应用端口'); apply.clicked.connect(self.save_port); line.addWidget(apply); line.addStretch(1)
        page.addRow('端口',row)
        self.address=QLabel(); self.address.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse); self.address.setWordWrap(True); page.addRow('地址',self.address)
        self.state=QLabel(); self.state.setObjectName('settingsLabel'); self.state.setWordWrap(True); page.addRow('状态',self.state)
        doc=QPushButton('查看接口文档'); doc.clicked.connect(lambda:pet.show_doc(DOC)); page.addRow(doc)
        examples=QPushButton('打开示例程序所在文件夹'); examples.clicked.connect(lambda:QDesktopServices.openUrl(QUrl.fromLocalFile(str(EXAMPLES)))); page.addRow(examples)
        example_note=QLabel('示例程序在功能包的 examples 文件夹（Python 3，只用标准库）：pet_api_client.py 是可以直接复用的连接代码；echo_bridge.py 把你对她说的话原样回复，用来确认接口已经连通；'
                            'say.py 用一行命令让她说话，适合放进 Claude Code 的 hook。')
        example_note.setWordWrap(True); page.addRow(example_note)

        page.section('已授权的程序')
        auth_note=QLabel('程序第一次连接时，桌宠会弹窗请你允许；允许后程序会收到一个口令，之后凭口令连接，不再询问。撤销后，该程序需要重新请求授权。')
        auth_note.setWordWrap(True); page.addRow(auth_note)
        self.clients=QListWidget(); self.clients.setMinimumHeight(110); page.addRow(self.clients)
        revoke=QPushButton('撤销选中的程序'); revoke.clicked.connect(self.revoke); page.addRow(revoke)

        page.section('请求队列')
        self.status=QLabel(); self.status.setObjectName('settingsLabel'); self.status.setWordWrap(True); page.addRow('最近',self.status)
        self.limit=QSpinBox(); self.limit.setRange(*pet_interface.QUEUE_LIMITS); self.limit.setSuffix(' 条'); self.limit.setKeyboardTracking(False)
        self.limit.valueChanged.connect(self.save_limit); page.addRow('队列上限',self.limit)
        self.test=QPushButton('发送测试请求'); self.test.clicked.connect(self.send_test); page.addRow(self.test)
        self.clear=QPushButton('清空队列'); self.clear.clicked.connect(lambda:(pet.drop_api_requests('在设置页清空'),self.show_status())); page.addRow(self.clear)
        queue_note=QLabel('请求按顺序逐条播放；她正在说话时，新请求排队等她说完，已经开始的台词不会被打断。队列满时新请求会被拒绝（错误码 queue_full）。'
                          '每个请求的处理过程记录在接口目录的 requests.jsonl，你对她说的话记录在 messages.jsonl：\n'+str(pet_interface.FOLDER))
        queue_note.setWordWrap(True); queue_note.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse); page.addRow(queue_note)
        note=QLabel('本功能与「语音指令」相互独立：只启用本项时，消息不与指令表匹配；两项都启用时，指令表能匹配的消息由桌宠直接执行，并在消息的 command 字段中注明。'
                    '在桌宠上输入文字需要另外启用「打字输入框」。')
        note.setWordWrap(True); page.addRow(note)
        self.timer=QTimer(self.status); self.timer.setInterval(1000); self.timer.timeout.connect(self.show_status); self.timer.start()
        self.loading=False; self.refresh()

    def refresh(self):
        self.loading=True; o=self.pet.interface_options()
        self.enabled.setChecked(o['enabled']); self.port.setValue(o['port']); self.limit.setValue(o['queue_limit']); self.loading=False; self.show_status()

    def save(self,value):
        if self.loading: return
        ok=self.pet.set_interface(value); self.prefs.status.setText('已自动保存' if ok else '保存失败，请检查文件夹是否可写。'); self.show_status()

    def save_port(self):
        ok=self.pet.set_interface_port(self.port.value()); self.prefs.status.setText('已自动保存' if ok else '保存失败，请检查文件夹是否可写。'); self.show_status()

    def save_limit(self,value):
        if self.loading: return
        self.pet.update_interface_settings(queue_limit=int(value)); self.pet.api_queue.limit=int(value)
        self.prefs.status.setText('已自动保存' if self.pet.save_settings() else '保存失败，请检查文件夹是否可写。')

    def revoke(self):
        item=self.clients.currentItem()
        if item is None: return
        self.pet.api_revoke(item.data(Qt.ItemDataRole.UserRole)); self.show_status()

    def send_test(self):
        try: self.pet.api_say('设置页测试',dict(TEST)); self.prefs.status.setText('已发送测试请求')
        except pet_interface.ApiError as error: self.prefs.status.setText('测试请求被拒绝：'+error.message)

    def show_status(self):
        pet=self.pet; o=pet.interface_options(); api=pet.api; on=o['enabled']
        ws,http=pet.api_address(); self.address.setText(f'WebSocket：{ws}\nHTTP：{http}/<请求类型>')
        if not on: state='未启用。'
        elif api and api.listening():
            apps=api.connected_apps(); state=f'正在监听 127.0.0.1:{api.port}；'+('已连接：'+'、'.join(apps) if apps else '目前没有程序连接。')
        else: state=(api.error if api and api.error else '未在监听。')
        self.state.setText(state)
        selected=self.clients.currentItem().data(Qt.ItemDataRole.UserRole) if self.clients.currentItem() else None
        connected=set(api.connected_apps()) if api else set()
        wanted=[(c['app'],f"{c['app']}　（{c.get('created','')[:16].replace('T',' ')} 授权{'，已连接' if c['app'] in connected else ''}）") for c in o['clients']]
        current=[(self.clients.item(i).data(Qt.ItemDataRole.UserRole),self.clients.item(i).text()) for i in range(self.clients.count())]
        if wanted!=current:
            self.clients.clear()
            for app,text in wanted:
                item=QListWidgetItem(text); item.setData(Qt.ItemDataRole.UserRole,app); self.clients.addItem(item)
                if app==selected: self.clients.setCurrentItem(item)
        waiting=len(pet.api_queue)
        self.status.setText((pet.interface_status or '尚未收到请求。')+(f'\n排队中：{waiting} 条' if waiting else ''))
        self.test.setEnabled(on); self.clear.setEnabled(on and waiting>0)
