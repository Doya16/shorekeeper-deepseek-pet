"""外部程序接口的传输层：本机 WebSocket（ws://127.0.0.1:<端口>/v1）和 HTTP（http://127.0.0.1:<端口>/v1/<类型>）共用一个端口。
规范见 docs/external-interface.md。

安全：只监听 127.0.0.1；带 Origin 请求头（由网页发起）或 Host 不是本机的请求一律拒绝；HTTP 的 POST 必须是 application/json。
程序第一次连接时发 hello，桌宠弹窗请用户允许，允许后返回口令；之后凭口令连接。桌宠只保存口令的 SHA-256。

The handler (the pet) provides:
  api_clients()                 -> list of dict(app, token_sha256, created)
  api_grant(app, token_sha256)  stores a new client
  api_ask(app, done)            asks the user; done(bool) is called once
  api_request(app, type, data)  -> dict for say / clear / status; raises pet_interface.ApiError
"""
import hashlib,hmac,json,secrets
from PySide6.QtCore import QObject,QTimer,Signal
from PySide6.QtNetwork import QTcpServer,QHostAddress
from PySide6.QtWebSockets import QWebSocketServer,QWebSocketProtocol
from pet_host.ext_host import PROFILE
from .pet_interface import API_VERSION,MAX_APP,MAX_ID,ApiError,now

MAX_HEADER=16*1024
MAX_BODY=32*1024*1024
SOCKET_TIMEOUT=15_000
DENY_COOLDOWN=60_000
REQUESTS=('say','clear','status')
EVENTS=('message','speech.started','speech.finished','speech.failed','speech.dropped','task.state','chat.reply','chat.failed')
STATUS={'ok':200,'bad_json':400,'bad_request':400,'unknown_type':400,'not_found':404,'not_authenticated':401,'denied':403,
        'forbidden':403,'too_large':413,'unsupported_media_type':415,'queue_full':429,'timeout':408,'internal':500}
REASONS={200:'OK',400:'Bad Request',401:'Unauthorized',403:'Forbidden',404:'Not Found',408:'Request Timeout',413:'Payload Too Large',
         415:'Unsupported Media Type',429:'Too Many Requests',500:'Internal Server Error'}


def token_hash(token): return hashlib.sha256(token.encode('utf-8')).hexdigest()


def detach(socket):
    """Stop reading a plain-HTTP socket once (a second disconnect only makes Qt print a warning)."""
    try:
        if socket.property('shorekeeper_detached'): return
        socket.setProperty('shorekeeper_detached',True); socket.readyRead.disconnect()
    except (RuntimeError,TypeError): pass  # the socket is already gone


def reply(kind,ident,ok,code,message='',data=None):
    return dict(type=kind+'.result',id=ident,ok=ok,code=code,message=message,data=data or {})


class ApiServer(QObject):
    """Owns the listening port, the WebSocket sessions and the pending HTTP requests."""
    changed=Signal()  # listening state or connected programs changed

    def __init__(self,handler,parent=None):
        super().__init__(parent); self.handler=handler; self.port=0; self.error=''
        self.tcp=QTcpServer(self); self.tcp.newConnection.connect(self.accept)
        self.ws=QWebSocketServer(PROFILE['user_agent'],QWebSocketServer.SslMode.NonSecureMode,self); self.ws.newConnection.connect(self.open_session)
        self.sessions={}  # QWebSocket -> dict(app or None)
        self.asking={}    # app -> list of callbacks waiting for the user's answer
        self.denied={}    # app -> QTimer while new requests from it are refused

    # Lifecycle.
    def start(self,port):
        self.stop(); self.error=''
        if not self.tcp.listen(QHostAddress.SpecialAddress.LocalHost,port):
            self.error=f'端口 {port} 无法使用（{self.tcp.errorString()}），请换一个端口。'; self.changed.emit(); return False
        self.port=self.tcp.serverPort(); self.changed.emit(); return True

    def stop(self):
        for socket in list(self.sessions): socket.close(QWebSocketProtocol.CloseCode.CloseCodeGoingAway,'接口已关闭')
        self.sessions.clear()
        if self.tcp.isListening(): self.tcp.close()
        self.port=0; self.changed.emit()

    def listening(self): return self.tcp.isListening()

    def drop_app(self,app):
        """Disconnect a program whose permission was withdrawn."""
        for socket,session in list(self.sessions.items()):
            if session['app']==app: self.close_socket(socket,'授权已撤销')

    def close_socket(self,socket,reason):
        """Close a session that may already have gone away on its own."""
        if socket not in self.sessions: return
        try: socket.close(QWebSocketProtocol.CloseCode.CloseCodePolicyViolated,reason)
        except RuntimeError: self.sessions.pop(socket,None)
    def connected_apps(self): return sorted({s['app'] for s in self.sessions.values() if s['app']})

    # Events to every program that has said hello.
    def broadcast(self,name,data):
        text=json.dumps(dict(type='event',name=name,time=now(),data=data),ensure_ascii=False)
        for socket,session in list(self.sessions.items()):
            if session['app']: socket.sendTextMessage(text)

    # Permission.
    def check_token(self,token):
        if not isinstance(token,str) or not token: return None
        digest=token_hash(token)
        for client in self.handler.api_clients():
            if hmac.compare_digest(client['token_sha256'],digest): return client['app']
        return None

    def authorize(self,app,done):
        """done(token or None): a new token once the user allows this program, None when refused."""
        if app in self.denied: done(None); return
        waiting=self.asking.setdefault(app,[]); waiting.append(done)
        if len(waiting)>1: return
        def answer(allowed):
            token=None
            if allowed:
                token=secrets.token_urlsafe(24); self.handler.api_grant(app,token_hash(token))
            else:
                timer=QTimer(self); timer.setSingleShot(True); timer.timeout.connect(lambda:self.denied.pop(app,None)); timer.start(DENY_COOLDOWN); self.denied[app]=timer
            for callback in self.asking.pop(app,[]): callback(token)
        self.handler.api_ask(app,answer)

    def hello(self,data,done):
        """done(ok, code, message, result data)."""
        app=data.get('app') if isinstance(data,dict) else None
        if not isinstance(app,str) or not app.strip() or len(app.strip())>MAX_APP:
            done(False,'bad_request',f'hello 需要 app（程序名，1–{MAX_APP} 个字符）',{}); return
        app=app.strip(); token=data.get('token'); known=self.check_token(token) if token else None
        info=dict(api_version=API_VERSION,pet=PROFILE['program'],requests=list(REQUESTS),events=list(EVENTS))
        if known: done(True,'ok','',dict(info,app=known)); return
        def granted(new):
            if new: done(True,'ok','已获得用户授权，请保存 token，下次连接时带上',dict(info,app=app,token=new))
            else: done(False,'denied','用户拒绝了这个程序，或没有在 60 秒内答复',{})
        self.authorize(app,granted)

    def request(self,app,kind,data):
        if kind not in REQUESTS: raise ApiError('unknown_type',f'未知的请求类型 {kind}')
        return self.handler.api_request(app,kind,data if isinstance(data,dict) else {})

    # WebSocket.
    def open_session(self):
        socket=self.ws.nextPendingConnection()
        if socket is None: return
        socket.setMaxAllowedIncomingMessageSize(MAX_BODY)
        self.sessions[socket]=dict(app=None,asking=False)
        socket.textMessageReceived.connect(lambda text,s=socket:self.on_text(s,text))
        socket.binaryMessageReceived.connect(lambda _,s=socket:self.send(s,dict(type='error',ok=False,code='bad_json',message='只接受文本帧（UTF-8 JSON）')))
        socket.disconnected.connect(lambda s=socket:self.close_session(s))

    def close_session(self,socket):
        if self.sessions.pop(socket,None) is not None: self.changed.emit()
        try: socket.deleteLater()
        except RuntimeError: pass  # Qt already deleted it with the server

    def send(self,socket,message):
        if socket in self.sessions: socket.sendTextMessage(json.dumps(message,ensure_ascii=False))

    def on_text(self,socket,text):
        session=self.sessions.get(socket)
        if session is None: return
        try: message=json.loads(text)
        except ValueError as error: self.send(socket,reply('error','',False,'bad_json',f'JSON 解析失败（{error}）')); return
        if not isinstance(message,dict) or not isinstance(message.get('type'),str):
            self.send(socket,reply('error','',False,'bad_request','消息必须是带 type 字段的 JSON 对象')); return
        kind=message['type']; ident=message.get('id','')
        if not isinstance(ident,str) or len(ident)>MAX_ID: ident=''
        data=message.get('data',{})
        if kind=='ping': self.send(socket,reply('ping',ident,True,'ok')); return
        if kind=='hello':
            if session['app']: self.send(socket,reply('hello',ident,True,'ok','已经连接',dict(app=session['app']))); return
            if session['asking']: self.send(socket,reply('hello',ident,False,'bad_request','正在等待用户授权')); return
            session['asking']=True
            def done(ok,code,message,result):
                if socket not in self.sessions: return
                session['asking']=False
                if ok: session['app']=result['app']; self.changed.emit()
                self.send(socket,reply('hello',ident,ok,code,message,result))
                if code=='denied': QTimer.singleShot(200,lambda:self.close_socket(socket,'denied'))
            self.hello(data,done); return
        if not session['app']: self.send(socket,reply(kind,ident,False,'not_authenticated','请先发送 hello')); return
        try: self.send(socket,reply(kind,ident,True,'ok','',self.request(session['app'],kind,data)))
        except ApiError as error: self.send(socket,reply(kind,ident,False,error.code,error.message))
        except Exception as error: self.send(socket,reply(kind,ident,False,'internal',f'桌宠内部错误：{error}'))

    # Plain HTTP (and the WebSocket upgrade) on the same port.
    def accept(self):
        while self.tcp.hasPendingConnections():
            socket=self.tcp.nextPendingConnection()
            state=dict(head=None,body=b'',length=0)
            timer=QTimer(socket); timer.setSingleShot(True); timer.timeout.connect(socket.abort); timer.start(SOCKET_TIMEOUT)
            socket.readyRead.connect(lambda s=socket,st=state,t=timer:self.on_http(s,st,t))
            socket.disconnected.connect(socket.deleteLater)

    def on_http(self,socket,state,timer):
        if state['head'] is None:
            peek=bytes(socket.peek(MAX_HEADER+4)); end=peek.find(b'\r\n\r\n')
            if end<0:
                if len(peek)>MAX_HEADER: self.respond(socket,'too_large',{'message':'请求头过大'})
                return
            try: head=self.parse_head(peek[:end].decode('latin-1'))
            except ValueError: self.respond(socket,'bad_request',dict(message='无法解析的 HTTP 请求')); return
            refusal=self.refuse(head)
            if refusal: self.respond(socket,'forbidden',dict(message=refusal)); return
            if head['headers'].get('upgrade','').lower()=='websocket':
                detach(socket); timer.stop()
                if head['path']!='/v1': self.respond(socket,'not_found',dict(message='WebSocket 地址是 /v1')); return
                self.ws.handleConnection(socket); return
            socket.read(end+4); state['head']=head
            try: state['length']=int(head['headers'].get('content-length','0'))
            except ValueError: state['length']=-1
            if not 0<=state['length']<=MAX_BODY: self.respond(socket,'too_large' if state['length']>MAX_BODY else 'bad_request',dict(message='Content-Length 无效或过大')); return
        state['body']+=bytes(socket.readAll())
        if len(state['body'])<state['length']: return
        detach(socket); timer.stop()
        self.route(socket,state['head'],state['body'][:state['length']])

    @staticmethod
    def parse_head(text):
        lines=text.split('\r\n'); method,target,_=lines[0].split(' ',2)
        headers={}
        for line in lines[1:]:
            name,_,value=line.partition(':')
            if not _: raise ValueError(line)
            headers[name.strip().lower()]=value.strip()
        return dict(method=method.upper(),path=target.split('?',1)[0].rstrip('/') or '/',headers=headers)

    def refuse(self,head):
        """Why a request is refused before reading it: requests from web pages and from other host names."""
        if 'origin' in head['headers']: return '不接受网页发起的请求（带有 Origin 请求头）'
        host=head['headers'].get('host','')
        if host not in (f'127.0.0.1:{self.port}',f'localhost:{self.port}','127.0.0.1','localhost'): return f'Host 必须是 127.0.0.1:{self.port}'
        return ''

    def route(self,socket,head,body):
        method,path,headers=head['method'],head['path'],head['headers']
        if not path.startswith('/v1/'): self.respond(socket,'not_found',dict(message='接口地址以 /v1/ 开头')); return
        kind=path[len('/v1/'):]
        if method=='GET' and kind=='status': data={}
        elif method=='POST' and kind in ('hello',)+REQUESTS:
            if headers.get('content-type','').split(';')[0].strip().lower()!='application/json':
                self.respond(socket,'unsupported_media_type',dict(message='POST 的 Content-Type 必须是 application/json')); return
            try: data=json.loads(body.decode('utf-8-sig')) if body else {}
            except (ValueError,UnicodeDecodeError) as error: self.respond(socket,'bad_json',dict(message=f'JSON 解析失败（{error}）')); return
            if not isinstance(data,dict): self.respond(socket,'bad_request',dict(message='请求体必须是 JSON 对象')); return
        else: self.respond(socket,'not_found',dict(message=f'没有 {method} /v1/{kind} 这个接口')); return
        if kind=='hello':
            auth=headers.get('authorization','')
            if auth.lower().startswith('bearer ') and 'token' not in data: data=dict(data,token=auth[7:].strip())
            self.hello(data,lambda ok,code,message,result:self.respond(socket,code,dict(message=message,data=result))); return
        auth=headers.get('authorization','')
        app=self.check_token(auth[7:].strip()) if auth.lower().startswith('bearer ') else None
        if not app: self.respond(socket,'not_authenticated',dict(message='缺少有效口令：请求头加 Authorization: Bearer <token>，口令通过 hello 获得')); return
        try: self.respond(socket,'ok',dict(data=self.request(app,kind,data)))
        except ApiError as error: self.respond(socket,error.code,dict(message=error.message))
        except Exception as error: self.respond(socket,'internal',dict(message=f'桌宠内部错误：{error}'))

    def respond(self,socket,code,payload):
        detach(socket)
        status=STATUS.get(code,500)
        body=json.dumps(dict(ok=code=='ok',code=code,message=payload.get('message',''),data=payload.get('data') or {}),ensure_ascii=False).encode('utf-8')
        head=(f'HTTP/1.1 {status} {REASONS.get(status,"Error")}\r\nContent-Type: application/json; charset=utf-8\r\n'
              f'Content-Length: {len(body)}\r\nConnection: close\r\n\r\n').encode('ascii')
        try:
            socket.write(head+body); socket.flush(); socket.disconnectFromHost()
        except RuntimeError: pass  # the caller went away while the user was deciding
