"""外部程序接口的数据层：设置、请求校验、请求队列和日志。传输层（本机 WebSocket / HTTP）在 pet_api.py。
完整规范见 docs/external-interface.md。

仅在 设置 → 拓展功能 → 外部程序接口 启用时工作（settings.json 'external_interface'，默认关闭）。
目录 <桌宠文件夹>/interface/：
  messages.jsonl  用户消息日志：打字输入框发送的消息，以及启用语音指令时以唤醒词开头的语音，一行一条 JSON。
  requests.jsonl  请求日志：每个 say 请求的接受、开始、结束、失败、丢弃。
  cache/          以 base64 传入的音频的临时文件，播放结束后删除，启动接口时清空。
"""
import base64,binascii,datetime,json,os,pathlib,shutil,uuid
from pet_host.paths import ROOT
from pet_host.ext_host import TEXT_SECONDS  # noqa: F401  (shared with the pet and the other packages)

API_VERSION=1
FOLDER=ROOT/'interface'
MESSAGES='messages.jsonl'
LOG='requests.jsonl'
CACHE='cache'
LOG_LIMIT=1024*1024
DEFAULT_PORT=47920
DEFAULT_QUEUE=50
QUEUE_LIMITS=(1,500)
AUDIO_TYPES={'wav','mp3','ogg','flac','m4a','aac'}
MAX_AUDIO=20*1024*1024
MAX_TEXT=1000
MAX_ID=64
MAX_APP=40
PRIORITIES=('queue','next')


class ApiError(Exception):
    """A request the pet refuses. code: stable machine-readable name; message: the reason in Chinese."""
    def __init__(self,code,message):
        super().__init__(message); self.code=code; self.message=message


def options(settings):
    """The interface settings with defaults and limits applied."""
    item=settings.get('external_interface') if isinstance(settings,dict) else None
    item=item if isinstance(item,dict) else {}
    port=item.get('port'); port=port if isinstance(port,int) and not isinstance(port,bool) and 1024<=port<=65535 else DEFAULT_PORT
    limit=item.get('queue_limit'); low,high=QUEUE_LIMITS
    limit=limit if isinstance(limit,int) and not isinstance(limit,bool) and low<=limit<=high else DEFAULT_QUEUE
    clients=[c for c in item.get('clients',[]) if isinstance(c,dict) and isinstance(c.get('app'),str) and isinstance(c.get('token_sha256'),str)] if isinstance(item.get('clients'),list) else []
    return dict(enabled=item.get('enabled') is True,port=port,queue_limit=limit,clients=clients)


def enabled(settings): return options(settings)['enabled']


def now():
    return datetime.datetime.now().astimezone().isoformat(timespec='seconds')


def append_line(path,record,limit=None):
    path=pathlib.Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    if limit and path.is_file() and path.stat().st_size>limit: os.replace(path,path.with_name(path.stem+'.1'+path.suffix))
    with open(path,'a',encoding='utf-8',newline='\n') as f: f.write(json.dumps(record,ensure_ascii=False)+'\n')


def make_message(source,text,command=''):
    """One user message: what messages.jsonl records and the 'message' event carries."""
    return dict(version=API_VERSION,id=uuid.uuid4().hex,time=now(),source=source,text=str(text)[:MAX_TEXT],command=command or '')


def record_message(folder,source,text,command=''):
    """Append one user message to messages.jsonl; returns the record."""
    record=make_message(source,text,command)
    append_line(pathlib.Path(folder)/MESSAGES,record,LOG_LIMIT); return record


def log_request(folder,request_id,status,**fields):
    """One line in requests.jsonl; a full disk never stops the pet."""
    try: append_line(pathlib.Path(folder)/LOG,dict(version=API_VERSION,time=now(),request_id=request_id,status=status,**fields),LOG_LIMIT)
    except OSError: pass


def reset_cache(folder):
    shutil.rmtree(pathlib.Path(folder)/CACHE,ignore_errors=True)


def discard(request):
    """Delete the temporary audio of a request that came as base64."""
    if request and request.get('cached') and request.get('audio'):
        try: os.remove(request['audio'])
        except OSError: pass


def short_string(data,key,limit,required=False):
    value=data.get(key,'')
    if not isinstance(value,str): raise ApiError('bad_request',f'字段 {key} 必须是字符串')
    value=value.strip()
    if len(value)>limit: raise ApiError('bad_request',f'字段 {key} 超过 {limit} 个字符')
    if required and not value: raise ApiError('bad_request',f'缺少字段 {key}')
    return value


def validate_say(data,folder,states):
    """A say request: dict(request_id,reply_to,audio,cached,action,subtitle,text,priority). Raises ApiError.
    Audio comes either as audio_path (a file the caller keeps) or audio_base64 + audio_format (the pet keeps a
    temporary copy in interface/cache and deletes it after playing)."""
    if not isinstance(data,dict): raise ApiError('bad_request','data 必须是 JSON 对象')
    request=dict(request_id=uuid.uuid4().hex,reply_to=short_string(data,'reply_to',MAX_ID),audio='',cached=False,
                 action=short_string(data,'action',MAX_ID),subtitle=short_string(data,'subtitle',MAX_TEXT),text=short_string(data,'text',MAX_TEXT))
    priority=data.get('priority','queue')
    if priority not in PRIORITIES: raise ApiError('bad_request','priority 只能是 queue 或 next')
    request['priority']=priority
    if request['action'] and request['action'] not in states: raise ApiError('bad_request',f"未知的动作 {request['action']}")
    path=short_string(data,'audio_path',4096); encoded=data.get('audio_base64','')
    if path and encoded: raise ApiError('bad_request','audio_path 和 audio_base64 只能提供一个')
    if path:
        audio=pathlib.Path(path)
        if not audio.is_absolute(): audio=pathlib.Path(folder)/audio
        if audio.suffix.lower().lstrip('.') not in AUDIO_TYPES: raise ApiError('bad_request','音频格式只支持 '+'/'.join(sorted(AUDIO_TYPES)))
        if not audio.is_file(): raise ApiError('bad_request',f'音频文件不存在：{audio}')
        request['audio']=str(audio.resolve())
    elif encoded:
        if not isinstance(encoded,str): raise ApiError('bad_request','audio_base64 必须是字符串')
        kind=short_string(data,'audio_format',8,required=True).lower()
        if kind not in AUDIO_TYPES: raise ApiError('bad_request','audio_format 只支持 '+'/'.join(sorted(AUDIO_TYPES)))
        if len(encoded)>MAX_AUDIO*4//3+8: raise ApiError('too_large',f'音频超过 {MAX_AUDIO//1048576} MB')
        try: raw=base64.b64decode(encoded,validate=True)
        except (binascii.Error,ValueError): raise ApiError('bad_request','audio_base64 不是有效的 base64')
        if not raw: raise ApiError('bad_request','audio_base64 是空的')
        cache=pathlib.Path(folder)/CACHE; cache.mkdir(parents=True,exist_ok=True)
        target=cache/f"{request['request_id']}.{kind}"; target.write_bytes(raw)
        request['audio']=str(target); request['cached']=True
    if not any(request[key] for key in ('audio','action','subtitle','text')):
        raise ApiError('bad_request','请求为空：音频、action、subtitle、text 至少提供一个')
    return request


class RequestQueue:
    """Waiting say requests, in order. 'next' goes before every 'queue' request (after earlier 'next' ones)."""
    def __init__(self,limit=DEFAULT_QUEUE): self.items=[]; self.limit=limit
    def __len__(self): return len(self.items)
    def add(self,request):
        if len(self.items)>=self.limit: raise ApiError('queue_full',f'队列已满（{self.limit} 条），请稍后再发')
        if request['priority']=='next':
            index=next((i for i,r in enumerate(self.items) if r['priority']!='next'),len(self.items))
            self.items.insert(index,request); return index+1
        self.items.append(request); return len(self.items)
    def pop(self): return self.items.pop(0) if self.items else None
    def clear(self):
        dropped,self.items=self.items,[]; return dropped
