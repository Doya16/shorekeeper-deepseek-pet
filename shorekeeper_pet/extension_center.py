"""设置 → 拓展功能: the list of optional features on the left; for the selected one, its version, state and buttons
(安装 / 启用 / 更新 / 卸载) and four tabs: 介绍, 演示, 设置 (the feature's own settings page) and 开发文档.

Every feature is a separate package, downloaded only when the user installs it (ext_store.py) and loaded by
ext_host.py. Rules for installing, dependencies and updates: extensions.py and docs/extensions/README.md."""
import pathlib
from PySide6.QtCore import Qt,QUrl
from PySide6.QtGui import QDesktopServices,QTextDocument
from PySide6.QtWidgets import (QWidget,QHBoxLayout,QVBoxLayout,QListWidget,QListWidgetItem,QLabel,QPushButton,QCheckBox,QTabWidget,
                               QStackedWidget,QTextBrowser,QMessageBox)
from . import extensions,ext_store
from .appearance import font
from .ext_host import PROFILE
from .paths import ROOT,UPDATE_REPOSITORY

DOCS=ROOT/'docs'
# The intro documents live in the program package: a one-click update replaces it, but never touches docs/.
INTRO=ROOT/__package__/'extension_docs'
if not INTRO.is_dir(): INTRO=pathlib.Path(__file__).resolve().parent/'extension_docs'
LIST_WIDTH=150
BADGES={'none':('未安装','#eef1f5','#5b6b80'),'downloading':('下载中','#e8f1fb','#185fa5'),'off':('已安装 · 未启用','#eef1f5','#5b6b80'),
        'on':('已启用','#e7f4ec','#2b7a4b'),'update':('有更新','#fbf1de','#8a5a0b'),'error':('无法加载','#fbe9e7','#a33a22')}
TABS=('介绍','演示','设置','开发文档')


def size_text(package):
    if not package: return ''
    mb=package['bytes']/1048576
    return f'{mb:.1f} MB' if mb>=.1 else f"{max(1,round(package['bytes']/1024))} KB"


class ExtensionCenter(QWidget):
    def __init__(self,prefs):
        super().__init__(); self.prefs=prefs; self.pet=pet=prefs.pet; self.host=pet.extensions; self.current=extensions.IDS[0]
        self.settings_pages={}; self.placeholders={}
        self.pending=set()     # features to switch on once their package (and its own download) has arrived
        self.index=None; self.index_error=''; self.progress={}; self.extra_started=set()  # its own download already asked for
        self.jobs=ext_store.PackageJob(self)
        self.jobs.finished.connect(self.package_finished,Qt.ConnectionType.QueuedConnection)
        self.jobs.progress.connect(self.package_progress,Qt.ConnectionType.QueuedConnection)
        self.jobs.index_ready.connect(self.index_arrived,Qt.ConnectionType.QueuedConnection)
        outer=QVBoxLayout(self); outer.setContentsMargins(0,10,0,0); outer.setSpacing(8)
        note=QLabel('可选功能，默认全部关闭，也不随程序下载：点「安装」时才下载对应的功能包（经过发布者签名校验）。'
                    '选择左侧的功能查看介绍、演示和设置；某项功能需要其他功能配合时，安装或启用时会请你确认一并开启。')
        note.setObjectName('settingsNote'); note.setWordWrap(True); outer.addWidget(note)
        body=QHBoxLayout(); body.setSpacing(12); outer.addLayout(body,1)
        self.list=QListWidget(); self.list.setFixedWidth(LIST_WIDTH); self.list.setObjectName('extensionList')
        for ext in extensions.CATALOG:
            item=QListWidgetItem(ext['name']); item.setData(Qt.ItemDataRole.UserRole,ext['id']); self.list.addItem(item)
        self.list.currentRowChanged.connect(self.on_row); body.addWidget(self.list)
        detail=QVBoxLayout(); detail.setSpacing(8); body.addLayout(detail,1)
        head=QHBoxLayout(); head.setSpacing(8)
        self.title=QLabel(); self.title.setObjectName('extensionTitle'); head.addWidget(self.title)
        self.version=QLabel(); self.version.setObjectName('settingsLabel'); head.addWidget(self.version)
        self.badge=QLabel(); head.addWidget(self.badge); head.addStretch(1); detail.addLayout(head)
        self.summary=QLabel(); self.summary.setWordWrap(True); detail.addWidget(self.summary)
        self.size=QLabel(); self.size.setObjectName('settingsLabel'); self.size.setWordWrap(True); detail.addWidget(self.size)
        actions=QHBoxLayout(); actions.setSpacing(10)
        self.install_button=QPushButton('安装'); self.install_button.clicked.connect(lambda:self.install(self.current)); actions.addWidget(self.install_button)
        self.enable=QCheckBox('启用'); self.enable.clicked.connect(lambda on:self.toggle(self.current,on)); actions.addWidget(self.enable)
        self.update_button=QPushButton('更新'); self.update_button.clicked.connect(lambda:self.update_package(self.current)); actions.addWidget(self.update_button)
        self.uninstall_button=QPushButton('卸载'); self.uninstall_button.clicked.connect(lambda:self.uninstall(self.current)); actions.addWidget(self.uninstall_button)
        self.check_button=QPushButton('检查功能包更新'); self.check_button.clicked.connect(self.check); actions.addWidget(self.check_button)
        actions.addStretch(1); detail.addLayout(actions)
        self.update_note=QLabel(); self.update_note.setWordWrap(True); self.update_note.setObjectName('extensionUpdate'); detail.addWidget(self.update_note)
        self.tabs=QTabWidget(); self.tabs.setObjectName('extensionTabs'); self.tabs.setDocumentMode(True); detail.addWidget(self.tabs,1)
        self.intro=self.browser(); self.tabs.addTab(self.intro,'介绍')
        demo=QWidget(); demo_layout=QVBoxLayout(demo); demo_layout.setContentsMargins(12,12,12,12)
        self.demo_text=QLabel(); self.demo_text.setWordWrap(True); demo_layout.addWidget(self.demo_text)
        self.demo_button=QPushButton('在浏览器中观看'); self.demo_button.clicked.connect(self.open_demo); demo_layout.addWidget(self.demo_button,0,Qt.AlignmentFlag.AlignLeft)
        demo_layout.addStretch(1); self.tabs.addTab(demo,'演示')
        self.settings_stack=QStackedWidget(); self.tabs.addTab(self.settings_stack,'设置')
        for ext_id in extensions.IDS:
            label=QLabel('安装后在这里设置这项功能。'); label.setAlignment(Qt.AlignmentFlag.AlignCenter); label.setObjectName('settingsLabel')
            self.placeholders[ext_id]=label; self.settings_stack.addWidget(label)
        self.dev=self.browser(); self.tabs.addTab(self.dev,'开发文档')
        self.setStyleSheet('QLabel#extensionTitle{font-size:19px;font-weight:700;color:#1d3557;}'
                           'QLabel#extensionUpdate{background:#fbf1de;color:#8a5a0b;border-radius:6px;padding:6px 10px;}'
                           'QListWidget#extensionList{background:#ffffff;border:1px solid #d3deeb;border-radius:8px;padding:4px;outline:0;}'
                           'QListWidget#extensionList::item{padding:8px 8px;margin:2px 0;border-radius:6px;color:#24364d;}'
                           'QListWidget#extensionList::item:hover{background:#eaf1fb;}'
                           'QListWidget#extensionList::item:selected{background:#2f6db5;color:#ffffff;}'
                           'QTabWidget#extensionTabs::pane{border:1px solid #d3deeb;border-radius:0 0 8px 8px;top:-1px;}'
                           'QTabWidget#extensionTabs QTabBar::tab{background:transparent;border:none;border-bottom:3px solid transparent;'
                           'padding:7px 16px;color:#5b6b80;}'
                           'QTabWidget#extensionTabs QTabBar::tab:hover{color:#1d4f8f;background:#eaf1fb;}'
                           'QTabWidget#extensionTabs QTabBar::tab:selected{color:#1d4f8f;font-weight:700;background:#ffffff;'
                           'border-bottom:3px solid #2f6db5;}')
        for ext_id in extensions.IDS:
            if self.host.get(ext_id) is not None: self.build_page(ext_id)
        self.list.setCurrentRow(0)

    def browser(self):
        view=QTextBrowser(); view.setOpenExternalLinks(True); view.setSearchPaths([str(DOCS),str(DOCS/'extensions')]); return view

    # Building.
    def build_page(self,ext_id):
        """The feature's own settings page, made by its package once it is loaded."""
        ext=self.host.get(ext_id)
        if ext is None or ext_id in self.settings_pages: return
        page=self.prefs.new_page()
        if self.host.guard(ext_id,'build_page',ext.build_page,self.prefs,page) is None and ext.page is None: return
        # On and off is the center's switch (with its dependency checks), not a second one on the settings page.
        switch=getattr(ext.page,'enabled',None)
        if switch is not None: switch.setVisible(False); switch.toggled.connect(lambda _:self.refresh())
        self.settings_pages[ext_id]=page.scroll; self.settings_stack.addWidget(page.scroll)
        if ext_id==self.current: self.settings_stack.setCurrentWidget(page.scroll)
        self.prefs.page_added(page.scroll)

    def drop_page(self,ext_id):
        scroll=self.settings_pages.pop(ext_id,None)
        if scroll is not None:
            self.settings_stack.removeWidget(scroll); scroll.deleteLater()
        self.settings_stack.setCurrentWidget(self.settings_pages.get(self.current,self.placeholders[self.current]))

    def select(self,ext_id,tab=None):
        self.list.setCurrentRow(extensions.IDS.index(ext_id))
        if tab: self.tabs.setCurrentIndex(TABS.index(tab))

    def settings_page(self,ext_id=None): return self.settings_pages.get(ext_id or self.current)

    def current_widget(self):
        """The visible page: a feature's settings scroll area on 设置, else the tab's own widget."""
        return self.settings_stack.currentWidget() if self.tabs.currentIndex()==TABS.index('设置') else self.tabs.currentWidget()

    def on_row(self,row):
        if row<0: return
        self.current=extensions.IDS[row]; ext=extensions.get(self.current)
        self.settings_stack.setCurrentWidget(self.settings_pages.get(self.current,self.placeholders[self.current]))
        self.show_doc(self.intro,INTRO/ext['intro']); self.show_dev_doc()
        demo=ext['demo']
        self.demo_text.setText(demo['title'] if demo else '演示视频还在制作中。做好后会放在这里，点击在浏览器中观看。')
        self.demo_button.setVisible(bool(demo and demo.get('url')))
        self.refresh()

    def show_doc(self,view,path):
        view.setFont(font(self.pet.options['font_family'],int(self.pet.options['ui_font_size'])))
        view.setSearchPaths([str(DOCS),str(DOCS/'extensions'),str(path.parent)])
        if path.is_file(): view.setSource(QUrl.fromLocalFile(str(path)),QTextDocument.ResourceType.MarkdownResource)
        else: view.setPlainText(f'找不到文档：{path}\n可以在「版本与更新」下载完整程序包，解压后覆盖安装。')

    def doc_url(self,ext_id):
        prefix=PROFILE.get('source_prefix','')
        return f"https://github.com/{UPDATE_REPOSITORY}/blob/main/{prefix}extensions/{ext_id}/docs/{extensions.get(ext_id)['doc']}"

    def show_dev_doc(self):
        folder=ext_store.installed_dir(self.current)
        if folder is not None: self.show_doc(self.dev,folder/'docs'/extensions.get(self.current)['doc']); return
        url=self.doc_url(self.current)
        self.dev.setFont(font(self.pet.options['font_family'],int(self.pet.options['ui_font_size'])))
        self.dev.setHtml(f'<p>开发文档随功能包一起下载，安装后在这里阅读。</p><p>安装前也可以在浏览器中查看：<br><a href="{url}">{url}</a></p>')

    def open_demo(self):
        demo=extensions.get(self.current)['demo']
        if demo and demo.get('url'): QDesktopServices.openUrl(QUrl(demo['url']))

    # The signed package list.
    def showEvent(self,event):
        super().showEvent(event)
        # Read the package list once per session when the page is first shown (never in the offline test mode).
        if self.index is None and not self.index_error and not self.pet.offline: self.check()

    def check(self):
        self.index_error=''; self.check_button.setEnabled(False); self.status('正在读取功能包列表…')
        self.jobs.check(self.pet.options.get('update_source','auto'))

    def index_arrived(self,index,error):
        self.check_button.setEnabled(True)
        if index is not None: self.index=index; self.status('功能包列表已更新')
        else: self.index_error=error; self.status(error)
        self.refresh()

    def available(self,ext_id): return (self.index or {}).get(ext_id)

    # State.
    def installed_version(self,ext_id):
        info=ext_store.installed(ext_id); return info['version'] if info else ''

    def has_update(self,ext_id):
        package=self.available(ext_id); mine=self.installed_version(ext_id)
        return bool(package and mine and ext_store.version_tuple(package['version'])>ext_store.version_tuple(mine))

    def downloading(self,ext_id):
        ext=self.host.get(ext_id)
        return ext_id in self.jobs.running or bool(ext_id in self.pending and ext is not None and ext.downloading())

    def state(self,ext_id):
        if self.downloading(ext_id): return 'downloading'
        if not extensions.installed(ext_id): return 'none'
        if self.host.get(ext_id) is None: return 'error'
        if self.has_update(ext_id): return 'update'
        return 'on' if extensions.enabled(self.pet.settings,ext_id) else 'off'

    def ready(self,ext_id):
        """Installed with nothing more to download."""
        ext=self.host.get(ext_id)
        return ext is not None and not ext.needs_download()

    def describe_size(self,ext_id):
        ext=extensions.get(ext_id); parts=[]
        if not extensions.installed(ext_id):
            package=self.available(ext_id)
            if package: parts.append(f'安装时下载功能包（{size_text(package)}）')
            elif self.index_error: parts.append('功能包大小暂时读不到：功能包列表读取失败，可以点「检查功能包更新」重试')
            else: parts.append('安装时下载功能包（正在读取大小…）')
        loaded=self.host.get(ext_id)
        if ext['extra'] and (loaded is None or loaded.needs_download()): parts.append(ext['extra'])
        return '；'.join(parts)+'。' if parts else '已下载完成，不需要再下载。'

    def refresh(self):
        for row in range(self.list.count()):
            item=self.list.item(row); ext_id=item.data(Qt.ItemDataRole.UserRole); text,_,_=BADGES[self.state(ext_id)]
            item.setText(extensions.get(ext_id)['name']+'\n'+text); item.setToolTip(f"{extensions.get(ext_id)['name']}：{text}")
        ext=extensions.get(self.current); state=self.state(self.current); settings=self.pet.settings
        text,background,colour=BADGES[state]
        mine=self.installed_version(self.current); package=self.available(self.current)
        self.title.setText(ext['name']); self.version.setText(f'已安装 v{mine}' if mine else (f"功能包 v{package['version']}" if package else ''))
        self.summary.setText(ext['summary'].format(name=PROFILE['name']))
        size=self.describe_size(self.current)
        if self.current in self.progress and state=='downloading': size=self.progress[self.current]
        if state=='error': size=self.host.errors.get(self.current,'功能包无法加载，可以卸载后重新安装。')
        self.size.setText(size)
        self.badge.setText(text); self.badge.setStyleSheet(f'background:{background};color:{colour};border:1px solid {colour};'
                                                           'border-radius:10px;padding:2px 10px;font-weight:600;')
        on_disk=extensions.installed(self.current); loaded=self.host.get(self.current) is not None
        self.install_button.setVisible(not on_disk or state=='downloading')
        self.install_button.setText('取消下载' if state=='downloading' else '安装')
        self.enable.setVisible(on_disk and loaded); self.enable.setChecked(extensions.enabled(settings,self.current)); self.enable.setEnabled(state!='downloading')
        self.uninstall_button.setVisible(on_disk)
        update=self.has_update(self.current)
        self.update_button.setVisible(update); self.update_note.setVisible(update)
        if update:
            self.update_button.setText(f"更新到 v{package['version']}")
            self.update_note.setText(f"{ext['name']} v{package['version']} 已发布"+(f"：{package['notes']}" if package['notes'] else '')+'。更新只替换功能包，你的设置会保留。')
        page=self.settings_pages.get(self.current)
        if page: page.setEnabled(loaded)
        self.tabs.setTabToolTip(TABS.index('设置'),'' if loaded else '安装后才能修改设置。')

    def status(self,text): self.prefs.status.setText(text)

    # Dialogs; tests replace ask().
    def ask(self,title,text,buttons):
        """buttons: [(key, label)], the first is the default; returns the chosen key, or None when closed."""
        box=QMessageBox(QMessageBox.Icon.Question,title,text,parent=self); keys={}
        for index,(key,label) in enumerate(buttons):
            button=box.addButton(label,QMessageBox.ButtonRole.AcceptRole if key else QMessageBox.ButtonRole.RejectRole); keys[button]=key
            if index==0: box.setDefaultButton(button)
        box.exec(); return keys.get(box.clickedButton())

    def describe(self,ext_id):
        note='' if self.ready(ext_id) else '（需要下载）'
        return extensions.get(ext_id)['name']+note

    def plan(self,ext_id,planned=None):
        """The features to switch on, needs first, or None when the user cancels."""
        planned=list(planned or [])
        if ext_id in planned or (extensions.enabled(self.pet.settings,ext_id) and self.ready(ext_id)): return planned
        planned.append(ext_id)
        ext=extensions.get(ext_id); on={i for i in extensions.switched_on(self.pet.settings) if self.host.get(i) is not None}|set(planned)
        if extensions.satisfied(ext_id,on): return planned
        options=sorted(ext['needs'],key=lambda n:(not self.ready(n),list(ext['needs']).index(n)))
        buttons=[(n,'一并启用「'+self.describe(n)+'」'+('（推荐）' if i==0 else '')) for i,n in enumerate(options)]
        if not ext['hard']: buttons.append(('',f"只启用「{ext['name']}」"))
        buttons.append((None,'取消'))
        names='、'.join('「'+extensions.get(n)['name']+'」' for n in options)
        text=ext['reason']+f'\n\n请选择一项和「{ext["name"]}」一起启用：{names}。'
        if not ext['hard']: text+=f'\n也可以只启用「{ext["name"]}」，以后再启用其他功能。'
        choice=self.ask('拓展功能 · 需要其他功能配合',text,buttons)
        if choice is None: return None
        if choice=='': return planned
        # The chosen need is planned with this feature already counted as on (打字输入框 then needs nothing more).
        planned=self.plan(choice,planned)
        if planned is None: return None
        planned.remove(ext_id); return planned+[ext_id]

    def confirm_downloads(self,planned):
        rows=[]
        for n in planned:
            if self.ready(n): continue
            size=self.describe_size(n).removeprefix('需要下载：')
            rows.append('· 「'+extensions.get(n)['name']+'」'+size)
        if not rows: return True
        lines='\n'.join(rows)
        return self.ask('拓展功能 · 需要下载',f'接下来要下载：\n{lines}\n\n功能包来自本项目的 GitHub 发布页（或你选择的镜像），安装前校验发布者签名。下载完成后才会启用。是否继续？',
                        [('yes','下载并安装'),(None,'取消')])=='yes'

    def switch_on(self,planned):
        """Install and switch on the planned features in order; ones that need a download wait for it."""
        for ext_id in planned: self.advance(ext_id)
        names='、'.join('「'+extensions.get(n)['name']+'」' for n in planned)
        self.status(f'正在下载，完成后启用：{names}' if self.pending else f'已启用：{names}')
        self.refresh(); self.refresh_pages()

    def advance(self,ext_id):
        """One step towards switching a feature on: its package, then what it downloads itself, then the switch."""
        if not extensions.installed(ext_id):
            self.pending.add(ext_id); self.progress[ext_id]='正在下载功能包…'
            self.jobs.install(ext_id,self.pet.options.get('update_source','auto')); return
        ext=self.host.get(ext_id) or self.load(ext_id)
        if ext is None: self.pending.discard(ext_id); return
        if ext.needs_download():
            self.pending.add(ext_id)
            if not ext.downloading() and ext_id not in self.extra_started:
                self.extra_started.add(ext_id); self.connect_extra(ext_id,ext); self.host.guard(ext_id,'start_download',ext.start_download)
            return
        self.pending.discard(ext_id); self.progress.pop(ext_id,None)
        self.host.guard(ext_id,'set_enabled',ext.set_enabled,True)

    def connect_extra(self,ext_id,ext):
        if getattr(ext,'center_connected',False): return
        ext.center_connected=True
        ext.download_finished.connect(lambda ok,text:self.extra_finished(ext_id,ok,text),Qt.ConnectionType.QueuedConnection)

    def load(self,ext_id):
        ext=self.host.load(ext_id)
        if ext is not None: self.build_page(ext_id)
        return ext

    # Actions.
    def install(self,ext_id):
        if self.downloading(ext_id): return self.cancel(ext_id)
        planned=self.plan(ext_id)
        if planned is None or not self.confirm_downloads(planned): self.refresh(); return False
        if not planned:  # already on and ready
            self.refresh(); return True
        self.switch_on(planned); return True

    def cancel(self,ext_id):
        self.pending.discard(ext_id); self.progress.pop(ext_id,None); self.extra_started.discard(ext_id)
        if ext_id in self.jobs.running: self.jobs.cancel(ext_id)
        ext=self.host.get(ext_id)
        if ext is not None: ext.cancel_download()
        self.status(f"已取消下载「{extensions.get(ext_id)['name']}」"); self.refresh(); return True

    def toggle(self,ext_id,on):
        if on:
            planned=self.plan(ext_id)
            if planned is None or not self.confirm_downloads(planned): self.refresh(); return False
            self.switch_on(planned); return True
        return self.switch_off(ext_id)

    def switch_off(self,ext_id,why='关闭'):
        others=extensions.dependents(self.pet.settings,ext_id)
        if others:
            names='、'.join('「'+extensions.get(n)['name']+'」' for n in others); name=extensions.get(ext_id)['name']
            choice=self.ask('拓展功能 · 其他功能会受影响',f'{why}「{name}」后，{names}就没有办法收到你的话了。\n\n要一并关闭{names}吗？',
                            [('all',f'一并关闭{names}'),('one',f'只{why}「{name}」'),(None,'取消')])
            if choice is None: self.refresh(); return False
            if choice=='all':
                for other in others: self.set_enabled(other,False)
        self.pending.discard(ext_id); self.set_enabled(ext_id,False)
        self.status(f"已关闭「{extensions.get(ext_id)['name']}」"); self.refresh(); self.refresh_pages(); return True

    def set_enabled(self,ext_id,on):
        ext=self.host.get(ext_id)
        if ext is not None: return self.host.guard(ext_id,'set_enabled',ext.set_enabled,on)
        # Not loaded (broken or removed package): only the switch in the settings.
        key=extensions.get(ext_id)['key']; item=dict(self.pet.settings.get(key) or {}); item['enabled']=bool(on)
        self.pet.settings[key]=item; return self.pet.save_settings()

    def uninstall(self,ext_id):
        ext_info=extensions.get(ext_id); ext=self.host.get(ext_id)
        own=bool(ext is not None and self.host.guard(ext_id,'own_download',ext.own_download,default=False))
        buttons=[('yes','卸载')]
        if own: buttons=[('all','卸载并删除'+ext_info['files']),('yes','只卸载功能包，保留'+ext_info['files'])]
        extra=f"\n已下载的{ext_info['files']}可以一并删除，也可以留着，下次安装时不用重新下载。" if own else ''
        choice=self.ask('拓展功能 · 卸载',f"卸载「{ext_info['name']}」：关闭这项功能并删除功能包。\n你的设置会保留，重新安装后恢复。{extra}",buttons+[(None,'取消')])
        if choice not in ('yes','all'): return False
        if extensions.enabled(self.pet.settings,ext_id) and not self.switch_off(ext_id,'卸载'): return False
        self.cancel(ext_id) if self.downloading(ext_id) else None
        removed_files=False
        if choice=='all' and ext is not None: removed_files=bool(self.host.guard(ext_id,'remove_download',ext.remove_download,default=False))
        self.host.unload(ext_id); self.drop_page(ext_id)
        removed=ext_store.remove(ext_id); self.host.errors.pop(ext_id,None)
        if removed: self.status(f"已卸载「{ext_info['name']}」"+('，已删除下载的'+ext_info['files'] if removed_files else ''))
        else: self.status(f"「{ext_info['name']}」的功能包有文件正被占用，没有删干净。重启桌宠后再卸载一次。")
        self.refresh(); self.refresh_pages(); return True

    def update_package(self,ext_id):
        """Replace the package with the newer one; the feature keeps its settings and its switch."""
        self.pending.add(ext_id); self.progress[ext_id]='正在下载新版功能包…'
        self.jobs.install(ext_id,self.pet.options.get('update_source','auto')); self.refresh()

    # Downloads finishing.
    def package_progress(self,ext_id,done,total):
        self.progress[ext_id]=f'正在下载功能包：{done/1048576:.1f} / {total/1048576:.1f} MB' if total else f'正在下载功能包：{done/1048576:.1f} MB'
        if ext_id==self.current: self.refresh()

    def package_finished(self,ext_id,ok,text):
        name=extensions.get(ext_id)['name']
        if not ok:
            self.pending.discard(ext_id); self.progress.pop(ext_id,None)
            self.status(f'「{name}」没有安装：{text}'); self.refresh(); return
        was=self.host.get(ext_id) is not None
        if was:  # an update: the running package makes way for the new one
            self.host.unload(ext_id); self.drop_page(ext_id)
        ext=self.load(ext_id)
        if ext is None:
            self.pending.discard(ext_id); self.status(f'「{name}」已下载，但无法加载：{self.host.errors.get(ext_id,"")}'); self.refresh(); return
        if was:
            self.pending.discard(ext_id); self.progress.pop(ext_id,None); self.host.guard(ext_id,'apply',ext.apply)
            self.status(f'「{name}」已更新到 v{text}'); self.show_dev_doc(); self.refresh(); self.refresh_pages(); return
        self.status(f'「{name}」v{text} 已安装'); self.show_dev_doc()
        if ext_id in self.pending: self.advance(ext_id)
        self.continue_pending(); self.refresh(); self.refresh_pages()

    def extra_finished(self,ext_id,ok,text):
        name=extensions.get(ext_id)['name']; self.extra_started.discard(ext_id)
        if ext_id not in self.pending: self.refresh(); return
        if ok and self.ready(ext_id):
            self.advance(ext_id); self.status(f'下载完成，已启用「{name}」')
        else:
            self.pending.discard(ext_id); self.status(f'「{name}」下载没有完成：{text}')
        self.continue_pending(); self.refresh(); self.refresh_pages()

    def continue_pending(self):
        """Features waiting for another one's download go on once nothing of theirs is still downloading."""
        for other in list(self.pending):
            if other not in self.jobs.running and extensions.installed(other) and not self.downloading(other): self.advance(other)

    def refresh_pages(self):
        for ext_id in extensions.IDS:
            ext=self.host.get(ext_id)
            if ext is not None: self.host.guard(ext_id,'refresh_page',ext.refresh_page)
