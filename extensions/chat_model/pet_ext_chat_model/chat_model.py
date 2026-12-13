"""对话模型（设置 → 拓展功能 → 对话模型）：用你自己的 API Key 调用兼容 OpenAI 格式的模型接口，让守岸人回复你在打字输入框
（或语音里叫她名字后）说的话。规范见 docs/chat-model.md。

This module has no Qt: settings, the request body, the call itself (urllib, run on a worker thread by chat_service),
reply parsing, the local history and the API key store. Nothing here runs unless the user turned the feature on.

- 设置保存在 settings.json 'chat_model'，默认关闭；API Key 不进 settings.json，单独存在 chat/api-key.bin，
  用 Windows 数据保护（DPAPI，绑定当前 Windows 用户）加密。配置导出、便携包和一键更新都不包含 chat/ 文件夹。
- 对话记录（history.json）只保存在本机 chat/ 文件夹，发送时只带最近 memory_rounds 轮；与 DeepSeek Harness 的会话完全分开。
- 任务动态默认不发给模型（include_tasks=False）。
"""
import json,pathlib,re,sys,time,urllib.error,urllib.request
from pet_host.paths import ROOT
from pet_host.ext_host import PROFILE

FOLDER=ROOT/'chat'
HISTORY='history.json'
KEY_FILE='api-key.bin'
PROVIDERS={
    # id: (label, base URL, suggested model). Model names change often: 「获取模型列表」 asks the service itself.
    'deepseek':('DeepSeek','https://api.deepseek.com','deepseek-flash'),
    'gemini':('Gemini（哈基米）','https://generativelanguage.googleapis.com/v1beta/openai',''),
    'custom':('其他兼容 OpenAI 格式的接口','',''),
}
DEFAULT_PERSONA=PROFILE['persona']
# Expressions the model may ask for, by the words of the shipped voice-command table (voice_commands.DEFAULT_COMMANDS),
# which describe what each state's picture shows in the three presets.
ACTIONS=tuple(PROFILE['actions'])
DEFAULTS=dict(enabled=False,provider='deepseek',base_url=PROVIDERS['deepseek'][1],model=PROVIDERS['deepseek'][2],
              persona=DEFAULT_PERSONA,memory_rounds=10,max_tokens=400,timeout=60,include_tasks=False,actions=True)
NUMBERS=dict(memory_rounds=(0,50),max_tokens=(50,4000),timeout=(10,300))
MAX_PERSONA=4000
MAX_TEXT=500           # one message, same as the typing bar
MAX_REPLY=300          # characters shown in her bubble
MAX_HISTORY=200        # messages kept on disk
MAX_RESPONSE=4*1024*1024
TASK_NOTES=5


class ChatError(Exception):
    """code: no_key, bad_settings, auth, balance, rate_limit, not_found, bad_request, server, timeout, network, bad_response, empty."""
    def __init__(self,code,message):
        super().__init__(message); self.code=code; self.message=message


def options(settings):
    saved=settings.get('chat_model') if isinstance(settings,dict) else None
    saved=saved if isinstance(saved,dict) else {}
    result=dict(DEFAULTS)
    for key in ('enabled','include_tasks','actions'):
        if isinstance(saved.get(key),bool): result[key]=saved[key]
    if saved.get('provider') in PROVIDERS: result['provider']=saved['provider']
    for key in ('base_url','model'):
        if isinstance(saved.get(key),str): result[key]=saved[key].strip()[:300]
    if isinstance(saved.get('persona'),str) and saved['persona'].strip(): result['persona']=saved['persona'][:MAX_PERSONA]
    for key,(low,high) in NUMBERS.items():
        value=saved.get(key)
        if isinstance(value,(int,float)) and not isinstance(value,bool): result[key]=int(min(high,max(low,round(value))))
    return result


def endpoint(base_url,path):
    """'https://api.deepseek.com' + 'chat/completions'; a base that already ends in the path is used as it is."""
    base=str(base_url or '').strip().rstrip('/')
    if not re.match(r'^https?://[^\s/]+',base): raise ChatError('bad_settings','接口地址要以 http:// 或 https:// 开头。')
    if base.lower().endswith('/'+path): return base
    return base+'/'+path


# The request.
def action_words(): return '、'.join(label for label,_ in ACTIONS)


def build_messages(o,history,text,task_note=''):
    system=o['persona'].strip() or DEFAULT_PERSONA
    if o['actions']:
        system+=('\n\n如果想配合一个动作，在回复最前面写「[动作:名称]」，名称只能从这些里选：'+action_words()+'。不需要动作就不写。')
    if task_note: system+='\n\n'+task_note
    messages=[dict(role='system',content=system)]
    rounds=o['memory_rounds']
    if rounds:
        recent=[m for m in history if m.get('role') in ('user','assistant') and isinstance(m.get('content'),str)][-2*rounds:]
        # Start with the user's side, so a cut never leaves her reply without its question.
        while recent and recent[0]['role']!='user': recent.pop(0)
        messages+=[dict(role=m['role'],content=m['content']) for m in recent]
    messages.append(dict(role='user',content=str(text)[:MAX_TEXT]))
    return messages


def task_note(status,events):
    """What DeepSeek Harness is doing, for the model (only when 让她知道任务进度 is on). status: the live status;
    events: recent finished turns, newest last, each dict(state, title, time)."""
    words={'done':'已完成','error':'出错了','paused':'已暂停'}
    lines=[]
    for event in list(events)[-TASK_NOTES:]:
        title=str(event.get('title') or '未命名任务')[:60]
        lines.append(f"- {time.strftime('%H:%M',time.localtime(event.get('time',time.time())))} 「{title}」{words.get(event.get('state'),event.get('state',''))}")
    active=isinstance(status,dict) and status.get('active') and not status.get('stale')
    now='DeepSeek Harness 现在'+('正在执行任务「'+str(status.get('title') or '未命名任务')[:60]+'」' if active else '没有在执行任务')
    note='以下是用户电脑上 DeepSeek Harness 的任务动态，只在用户问起或确实相关时提到：\n'+now+'。'
    if lines: note+='\n最近结束的任务：\n'+'\n'.join(lines)
    return note


def request_body(o,messages):
    body=dict(model=o['model'],messages=messages,stream=False)
    if o['max_tokens']: body['max_tokens']=o['max_tokens']
    return body


# The call.
def http_error(status,body):
    detail=''
    try:
        data=json.loads(body.decode('utf8','replace'))
        error=data.get('error') if isinstance(data,dict) else None
        if isinstance(error,dict): detail=str(error.get('message') or '')
        elif isinstance(error,str): detail=error
        elif isinstance(data,dict) and data.get('message'): detail=str(data['message'])
    except (ValueError,AttributeError): detail=body.decode('utf8','replace').strip()
    detail=re.sub(r'\s+',' ',detail)[:160]
    suffix=f'（服务返回：{detail}）' if detail else ''
    if status in (401,403): return ChatError('auth',f'API Key 无效或没有使用这个模型的权限（HTTP {status}）。'+suffix)
    if status==402: return ChatError('balance','账户余额不足，请到服务商那里充值（HTTP 402）。'+suffix)
    if status==429: return ChatError('rate_limit','请求太频繁或额度已用完，请稍后再试（HTTP 429）。'+suffix)
    if status==404: return ChatError('not_found','接口地址或模型名称不对（HTTP 404）。'+suffix)
    if status in (400,422): return ChatError('bad_request',f'请求被拒绝，常见原因是模型名称不对（HTTP {status}）。'+suffix)
    if status>=500: return ChatError('server',f'服务暂时不可用，请稍后再试（HTTP {status}）。'+suffix)
    return ChatError('bad_response',f'服务返回了 HTTP {status}。'+suffix)


def call(o,key,path,body=None,opener=None):
    """One HTTP request to the service; returns the decoded JSON. body None: GET."""
    if not key: raise ChatError('no_key','还没有填写 API Key。')
    url=endpoint(o['base_url'],path)
    headers={'Authorization':'Bearer '+key,'Accept':'application/json','User-Agent':'Shorekeeper-Desktop-Pet'}
    data=None
    if body is not None: data=json.dumps(body,ensure_ascii=False).encode('utf8'); headers['Content-Type']='application/json'
    request=urllib.request.Request(url,data=data,headers=headers,method='POST' if body is not None else 'GET')
    try:
        with (opener or urllib.request.urlopen)(request,timeout=o['timeout']) as response:
            raw=response.read(MAX_RESPONSE+1)
    except urllib.error.HTTPError as error:
        try: raw=error.read(64*1024)
        except OSError: raw=b''
        raise http_error(error.code,raw) from None
    except (TimeoutError,) as error:
        raise ChatError('timeout',f"{o['timeout']} 秒内没有收到回复，请稍后再试，或在设置里调长超时。") from None
    except urllib.error.URLError as error:
        reason=error.reason
        if isinstance(reason,TimeoutError) or 'timed out' in str(reason): raise ChatError('timeout',f"{o['timeout']} 秒内没有收到回复，请稍后再试，或在设置里调长超时。") from None
        raise ChatError('network',f'连不上 {url.split("/")[2]}，请检查网络或代理（{reason}）。') from None
    except OSError as error:
        raise ChatError('network',f'网络错误：{error}') from None
    if len(raw)>MAX_RESPONSE: raise ChatError('bad_response','服务返回的内容太大。')
    try: return json.loads(raw.decode('utf8'))
    except ValueError: raise ChatError('bad_response','服务返回的不是 JSON，请检查接口地址。') from None


def complete(o,key,messages,opener=None):
    """Ask the model; returns dict(content, usage, model)."""
    if not o['model']: raise ChatError('bad_settings','还没有填写模型名称。')
    data=call(o,key,'chat/completions',request_body(o,messages),opener)
    try:
        choice=data['choices'][0]; message=choice.get('message') or {}
        content=message.get('content')
        if isinstance(content,list): content=''.join(part.get('text','') for part in content if isinstance(part,dict))
    except (KeyError,IndexError,TypeError,AttributeError): raise ChatError('bad_response','服务返回的格式不对，请检查接口地址。') from None
    content=str(content or '').strip()
    if not content:
        reason=choice.get('finish_reason') if isinstance(choice,dict) else ''
        raise ChatError('empty','模型没有给出回复'+('（回复长度上限太小，思考过程就用完了，请调大「回复长度上限」）' if reason=='length' else '')+'。')
    usage=data.get('usage') if isinstance(data.get('usage'),dict) else {}
    return dict(content=content,usage={k:usage[k] for k in ('prompt_tokens','completion_tokens','total_tokens') if isinstance(usage.get(k),int)},
                model=str(data.get('model') or o['model']))


def list_models(o,key,opener=None):
    data=call(o,key,'models',None,opener)
    rows=data.get('data') if isinstance(data,dict) else None
    if not isinstance(rows,list): raise ChatError('bad_response','服务没有返回模型列表。')
    names=[]
    for row in rows:
        name=row.get('id') if isinstance(row,dict) else None
        if isinstance(name,str) and name:
            names.append(name.removeprefix('models/'))  # Gemini lists 'models/<name>'
    return sorted(dict.fromkeys(names))


# The reply.
TAG=re.compile(r'^\s*[\[【]\s*动作\s*[:：]\s*([^\]】]{1,12})\s*[\]】]\s*')
THINK=re.compile(r'<think>.*?</think>',re.S)


def parse_reply(content):
    """The text for her bubble and the state of an action tag at the start (or '')."""
    text=THINK.sub('',str(content)).strip(); action=''
    match=TAG.match(text)
    if match:
        word=match.group(1).strip(); text=text[match.end():].strip()
        action=next((state for label,state in ACTIONS if label==word),'')
    # A tag the model put somewhere else is not shown either.
    text=re.sub(r'[\[【]\s*动作\s*[:：][^\]】]{0,12}[\]】]','',text)
    text=re.sub(r'\n{3,}','\n\n',text).strip()
    if len(text)>MAX_REPLY: text=text[:MAX_REPLY-1].rstrip()+'…'
    return text,action


# History.
def load_history(folder=None):
    try: data=json.loads((pathlib.Path(folder or FOLDER)/HISTORY).read_text('utf8'))
    except (OSError,ValueError): return []
    rows=data.get('messages') if isinstance(data,dict) else None
    return [m for m in rows if isinstance(m,dict) and m.get('role') in ('user','assistant') and isinstance(m.get('content'),str)] if isinstance(rows,list) else []


def save_history(messages,folder=None):
    folder=pathlib.Path(folder or FOLDER); folder.mkdir(parents=True,exist_ok=True)
    path=folder/HISTORY; temp=path.with_suffix('.tmp')
    temp.write_text(json.dumps(dict(messages=messages[-MAX_HISTORY:]),ensure_ascii=False,indent=1),'utf8'); temp.replace(path)


def clear_history(folder=None):
    try: (pathlib.Path(folder or FOLDER)/HISTORY).unlink()
    except FileNotFoundError: pass


# The API key: Windows data protection (DPAPI), tied to this Windows user; never written in plain text.
ENTROPY=PROFILE['key_entropy']  # changing it would make saved keys unreadable


def _dpapi(data,protect):
    if sys.platform!='win32': raise ChatError('bad_settings','保存 API Key 需要 Windows。')
    import ctypes
    from ctypes import wintypes
    class Blob(ctypes.Structure): _fields_=[('cbData',wintypes.DWORD),('pbData',ctypes.POINTER(ctypes.c_char))]
    def blob(raw):
        buffer=ctypes.create_string_buffer(raw,len(raw)); return Blob(len(raw),ctypes.cast(buffer,ctypes.POINTER(ctypes.c_char))),buffer
    source,keep=blob(data); entropy,keep_entropy=blob(ENTROPY); out=Blob()
    crypt32=ctypes.windll.crypt32; kernel32=ctypes.windll.kernel32
    kernel32.LocalFree.argtypes=[ctypes.c_void_p]; kernel32.LocalFree.restype=ctypes.c_void_p
    if protect:
        ok=crypt32.CryptProtectData(ctypes.byref(source),ctypes.c_wchar_p('Shorekeeper chat model key'),ctypes.byref(entropy),None,None,0x1,ctypes.byref(out))
    else:
        ok=crypt32.CryptUnprotectData(ctypes.byref(source),None,ctypes.byref(entropy),None,None,0x1,ctypes.byref(out))
    if not ok: raise ChatError('bad_settings','无法'+('加密' if protect else '读取')+'保存的 API Key，请重新填写。')
    try: return ctypes.string_at(out.pbData,out.cbData)
    finally: kernel32.LocalFree(ctypes.cast(out.pbData,ctypes.c_void_p))


def save_key(key,folder=None):
    key=str(key or '').strip()
    if not key: raise ChatError('no_key','API Key 不能为空。')
    if len(key)>500 or any(c.isspace() for c in key): raise ChatError('bad_settings','API Key 的格式不对（不能有空格或换行）。')
    folder=pathlib.Path(folder or FOLDER); folder.mkdir(parents=True,exist_ok=True)
    path=folder/KEY_FILE; temp=path.with_suffix('.tmp')
    temp.write_bytes(_dpapi(key.encode('utf8'),True)); temp.replace(path)


def load_key(folder=None):
    path=pathlib.Path(folder or FOLDER)/KEY_FILE
    if not path.is_file(): return ''
    try: return _dpapi(path.read_bytes(),False).decode('utf8')
    except (OSError,UnicodeDecodeError,ChatError): return ''  # another PC or Windows user, or a damaged file


def has_key(folder=None): return (pathlib.Path(folder or FOLDER)/KEY_FILE).is_file()


def clear_key(folder=None):
    try: (pathlib.Path(folder or FOLDER)/KEY_FILE).unlink()
    except FileNotFoundError: pass


def mask(key):
    key=str(key or '')
    return (key[:3]+'…'+key[-4:]) if len(key)>10 else '已保存'
