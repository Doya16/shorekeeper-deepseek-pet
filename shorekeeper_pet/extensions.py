"""拓展功能中心: what each optional feature is, whether its package is installed and switched on, and how features
depend on each other. No Qt widgets here; the page is extension_center.py. See docs/extensions/README.md.

The features are not part of the program. Each is a package downloaded only when the user installs it (ext_store.py)
and loaded by ext_host.py:
- 安装 downloads and checks the package (and what it needs besides, e.g. 语音指令's recognition model) and switches it on;
- 卸载 switches it off and deletes the package (and, if the user agrees, what it downloaded); its settings stay;
- an update is offered when the signed package list on the release page has a newer version.

Dependencies: needs=(ids…) means at least one of those features must be on for this one to work. With hard=True the
feature cannot work without one of them (对话模型 needs a way to talk to her); with hard=False the user may decline
(打字输入框 alone only shows a hint). Switching a feature on asks to switch on, and if needed install, one of its
needs; switching off a feature that another one relies on asks whether to switch that one off as well.
"""
from . import ext_store

CATALOG=(
    dict(id='voice',name='语音指令',key='voice_commands',
         summary='说「{name}，摸摸头」，她做对应的动作。本地离线识别，声音不上传。',
         extra='还需要下载约 230 MB 的识别模型（DeepSeek Harness 已下载过时直接复用）',files='识别模型（约 230 MB）',
         intro='extensions/intro/voice-commands.md',doc='voice-commands.md',demo=None,needs=(),hard=False),
    dict(id='chat_model',name='对话模型',key='chat_model',
         summary='填入你自己的 API Key，她用 DeepSeek、Gemini 等模型回复你打的字。',extra='',files='',
         intro='extensions/intro/chat-model.md',doc='chat-model.md',demo=None,needs=('typing','voice'),hard=True,
         reason='对话模型需要一种对她说话的方式。'),
    dict(id='interface',name='外部程序接口',key='external_interface',
         summary='本机 WebSocket / HTTP 接口，让你自己的程序控制她说话、显示字幕和做动作。',extra='',files='',
         intro='extensions/intro/external-interface.md',doc='external-interface.md',demo=None,needs=(),hard=False),
    dict(id='typing',name='打字输入框',key='chat_input',
         summary='桌宠下方的输入框，随她移动；把你打的字交给其他拓展功能处理。',extra='',files='',
         intro='extensions/intro/chat-input.md',doc='chat-input.md',demo=None,needs=('chat_model','interface','voice'),hard=False,
         reason='打字输入框本身不处理消息，需要另一项功能来处理你打的字。'),
)
IDS=tuple(e['id'] for e in CATALOG)
BY_ID={e['id']:e for e in CATALOG}
TITLES={e['name']:e['id'] for e in CATALOG}


def get(ext_id): return BY_ID[ext_id]


def enabled(settings,ext_id):
    """The feature's own switch (its settings section's 'enabled'); kept while the package is not installed."""
    item=settings.get(get(ext_id)['key']) if isinstance(settings,dict) else None
    return isinstance(item,dict) and item.get('enabled') is True


def installed(ext_id,folder=None):
    return ext_store.installed(ext_id,*((folder,) if folder else ())) is not None


def satisfied(ext_id,on):
    """Whether a feature's needs are met when the features in `on` are switched on."""
    needs=get(ext_id)['needs']
    return not needs or any(n in on for n in needs)


def switched_on(settings,ids=IDS): return {i for i in ids if enabled(settings,i)}


def dependents(settings,ext_id,ids=IDS):
    """Features that are on and would lose the last of their needs if ext_id were switched off (hard needs only)."""
    on=switched_on(settings,ids); after=on-{ext_id}
    return [e['id'] for e in CATALOG if e['id'] in after and e['hard'] and e['needs'] and ext_id in e['needs'] and not satisfied(e['id'],after)]


def choices(settings,ext_id,ready=lambda n:True):
    """The features the user may switch on with ext_id, best first: ones that need nothing more downloaded come first,
    in the catalog's order of needs. Empty when its needs are already met."""
    on=switched_on(settings)|{ext_id}
    if satisfied(ext_id,on): return []
    needs=list(get(ext_id)['needs'])
    return sorted(needs,key=lambda n:(not ready(n),needs.index(n)))
