"""A window that shows one of the Markdown documents in docs/ (the 拓展功能 pages open them from a button).
Shown inside the pet, so no program has to be associated with .md files; links between the documents work."""
from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices,QTextDocument
from PySide6.QtWidgets import QDialog,QVBoxLayout,QHBoxLayout,QTextBrowser,QPushButton
from .appearance import font
from .paths import ROOT

DOCS=ROOT/'docs'


def heading(path):
    """The first '# ' heading of a Markdown file, for the window title."""
    try:
        with open(path,encoding='utf-8') as f:
            for line in f:
                if line.startswith('# '): return line[2:].strip()
    except OSError: pass
    return ''


class DocViewer(QDialog):
    def __init__(self,pet):
        super().__init__(None); self.pet=pet; self.path=None
        self.setWindowIcon(pet.icon); self.resize(860,760); self.setMinimumSize(560,420)
        layout=QVBoxLayout(self); layout.setContentsMargins(16,14,16,14)
        self.browser=QTextBrowser(); self.browser.setOpenExternalLinks(True); self.browser.setSearchPaths([str(DOCS)]); layout.addWidget(self.browser,1)
        buttons=QHBoxLayout(); buttons.addStretch(1)
        folder=QPushButton('打开文档所在文件夹'); folder.clicked.connect(self.open_folder); buttons.addWidget(folder)
        close=QPushButton('关闭'); close.setMinimumWidth(110); close.clicked.connect(self.hide); buttons.addWidget(close)
        layout.addLayout(buttons)
        self.browser.sourceChanged.connect(self.retitle)

    def show_doc(self,name):
        """name: a path under docs/, e.g. 'extensions/README.md', or the full path of a document in an extension package."""
        path=DOCS/name; size=int(self.pet.options['ui_font_size'])  # an absolute path (a package's own document) is used as is
        self.browser.setSearchPaths([str(DOCS),str(path.parent)])
        self.browser.setFont(font(self.pet.options['font_family'],size))
        if path.is_file(): self.browser.setSource(QUrl.fromLocalFile(str(path)),QTextDocument.ResourceType.MarkdownResource)
        else: self.browser.setPlainText(f'找不到说明文档：{path}\n请重新解压完整程序包。')
        self.path=path; self.retitle(); self.show(); self.raise_(); self.activateWindow()

    def retitle(self,*_):
        title=heading(self.browser.source().toLocalFile()) or (self.path.stem if self.path else '')
        self.setWindowTitle('守岸人 · 说明文档'+(f' · {title}' if title else ''))

    def open_folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str((self.path or DOCS).parent)))
