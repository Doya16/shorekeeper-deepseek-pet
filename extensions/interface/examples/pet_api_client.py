"""守岸人桌宠 · 外部程序接口的最小客户端（Python 3，只用标准库）。规范见 docs/external-interface.md。

    from pet_api_client import PetClient
    pet = PetClient('我的程序')                 # 第一次连接时，桌宠弹窗请用户允许；口令保存在 token_file
    pet.say(text='你好', action='pet')          # 返回 {'request_id': ..., 'position': ..., 'queue': ...}
    for event in pet.events():                  # message / speech.started / speech.finished / speech.failed / ...
        print(event['name'], event['data'])

只想发一句话时可以只用 HTTP：http_request('say', {...}, token=...)，见 say.py。
"""
import base64,json,os,pathlib,re,socket,struct,urllib.error,urllib.request

DEFAULT_PORT=47920


class ApiError(Exception):
    def __init__(self,code,message):
        super().__init__(f'{code}: {message}'); self.code=code; self.message=message


def default_token_file(app):
    """Tokens are kept next to the examples, one file per program name."""
    return pathlib.Path(__file__).with_name('.token-'+re.sub(r'[^\w.-]+','_',app))


def audio_fields(path,embed=False):
    """The audio part of a say request: the file path (same computer), or the bytes as base64."""
    path=pathlib.Path(path).resolve()
    if not embed: return dict(audio_path=str(path))
    return dict(audio_base64=base64.b64encode(path.read_bytes()).decode('ascii'),audio_format=path.suffix.lstrip('.').lower())


class PetClient:
    def __init__(self,app,port=DEFAULT_PORT,token_file=None,timeout=90):
        self.app=app; self.port=port; self.token_file=pathlib.Path(token_file) if token_file else default_token_file(app)
        self.events_waiting=[]; self.counter=0; self.buffer=b''
        self.sock=socket.create_connection(('127.0.0.1',port),timeout=timeout)
        try:
            self.handshake()
            token=self.token_file.read_text('utf-8').strip() if self.token_file.is_file() else ''
            self.info=self.request('hello',dict(app=app,token=token) if token else dict(app=app),timeout=timeout)
        except BaseException:
            self.sock.close(); raise
        if self.info.get('token'): self.token_file.write_text(self.info['token'],'utf-8')

    # WebSocket framing (RFC 6455, client side).
    def handshake(self):
        key=base64.b64encode(os.urandom(16)).decode('ascii')
        self.sock.sendall((f'GET /v1 HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
                           f'Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n').encode('ascii'))
        while b'\r\n\r\n' not in self.buffer:
            chunk=self.sock.recv(4096)
            if not chunk: raise ConnectionError('桌宠关闭了连接')
            self.buffer+=chunk
        head,_,self.buffer=self.buffer.partition(b'\r\n\r\n')
        if b' 101 ' not in head.split(b'\r\n')[0]: raise ConnectionError('WebSocket 握手失败：'+head.decode('utf-8','replace'))

    def read(self,n):
        while len(self.buffer)<n:
            chunk=self.sock.recv(65536)
            if not chunk: raise ConnectionError('桌宠关闭了连接')
            self.buffer+=chunk
        data,self.buffer=self.buffer[:n],self.buffer[n:]; return data

    def send_frame(self,opcode,payload):
        mask=os.urandom(4); n=len(payload)
        head=bytes([0x80|opcode])+(bytes([0x80|n]) if n<126 else bytes([0x80|126])+struct.pack('>H',n) if n<65536 else bytes([0x80|127])+struct.pack('>Q',n))
        self.sock.sendall(head+mask+bytes(b^mask[i%4] for i,b in enumerate(payload)))

    def receive(self):
        """The next complete text message as a dict (pings answered, fragments joined)."""
        parts=[]
        while True:
            first,second=self.read(2); fin=first&0x80; opcode=first&0x0f; n=second&0x7f
            if n==126: n=struct.unpack('>H',self.read(2))[0]
            elif n==127: n=struct.unpack('>Q',self.read(8))[0]
            mask=self.read(4) if second&0x80 else b''
            payload=self.read(n)
            if mask: payload=bytes(b^mask[i%4] for i,b in enumerate(payload))
            if opcode==0x9: self.send_frame(0xA,payload); continue
            if opcode==0xA: continue
            if opcode==0x8: raise ConnectionError('桌宠关闭了连接：'+payload[2:].decode('utf-8','replace'))
            parts.append(payload)
            if fin: return json.loads(b''.join(parts).decode('utf-8'))

    # Requests and events.
    def request(self,kind,data=None,timeout=None):
        self.counter+=1; ident=f'{kind}-{self.counter}'
        self.send_frame(0x1,json.dumps(dict(type=kind,id=ident,data=data or {}),ensure_ascii=False).encode('utf-8'))
        self.sock.settimeout(timeout)
        while True:
            message=self.receive()
            if message.get('type')=='event': self.events_waiting.append(message); continue
            if message.get('id')==ident or message.get('type')=='error':
                if not message.get('ok'): raise ApiError(message.get('code','error'),message.get('message',''))
                return message.get('data',{})

    def say(self,**data): return self.request('say',data,timeout=30)
    def clear(self): return self.request('clear',timeout=30)
    def status(self): return self.request('status',timeout=30)

    def events(self,timeout=None):
        """Events as they come: dict(name, time, data). Blocks until the next one (or until timeout seconds)."""
        while True:
            while self.events_waiting: yield self.events_waiting.pop(0)
            self.sock.settimeout(timeout)
            message=self.receive()
            if message.get('type')=='event': yield message

    def close(self):
        try: self.send_frame(0x8,struct.pack('>H',1000)); self.sock.close()
        except OSError: pass


def http_request(kind,data=None,token='',port=DEFAULT_PORT,timeout=90):
    """One request over HTTP: GET /v1/status, or POST /v1/<kind> with a JSON body. Returns its data."""
    url=f'http://127.0.0.1:{port}/v1/{kind}'
    headers={'Authorization':f'Bearer {token}'} if token else {}
    if kind=='status': request=urllib.request.Request(url,headers=headers)
    else: request=urllib.request.Request(url,data=json.dumps(data or {},ensure_ascii=False).encode('utf-8'),headers=dict(headers,**{'Content-Type':'application/json'}),method='POST')
    try:
        with urllib.request.urlopen(request,timeout=timeout) as response: body=json.loads(response.read().decode('utf-8'))
    except urllib.error.HTTPError as error:
        body=json.loads(error.read().decode('utf-8') or '{}')
    if not body.get('ok'): raise ApiError(body.get('code','error'),body.get('message',''))
    return body.get('data',{})
