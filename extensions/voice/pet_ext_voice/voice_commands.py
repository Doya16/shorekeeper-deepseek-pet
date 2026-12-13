"""Voice and typed commands: say 「守岸人，摸摸头」 (or type it) and she answers with her own animation and line.

Speech is recognized on this computer only. listener/listen.js (in this package) runs under DeepSeek Harness's own
executable as plain Node (ELECTRON_RUN_AS_NODE=1), so it uses the sherpa-onnx recognizer Harness ships; the SenseVoice
model (about 230 MB) is downloaded once, only when the user asks for it in the settings. The listener only speaks to the
pet through its stdin/stdout, writes no transcripts to disk, and stops when the pet stops (its stdin closes).

Commands map phrases to the pet's own interactions. A typed line uses the same table without the name in front.
Settings live in settings.json under 'voice_commands' (off by default: the microphone never opens unasked); the page is
设置 → 拓展功能 → 语音指令. The 外部程序接口 (pet_interface.py) is a separate feature with its own switch.
"""
import hashlib,json,math,os,pathlib,re,threading,time,unicodedata,urllib.error,urllib.request
from PySide6.QtCore import QObject,QProcess,QProcessEnvironment,QTimer,Signal
from pet_host.paths import DSH_HOME
from pet_host.ext_host import PROFILE

# The listener scripts and the microphone helper come with this package.
LISTENER_DIR=pathlib.Path(__file__).resolve().parents[1]/'listener'
VOICE_HOME=DSH_HOME/PROFILE['data_dirname']/'voice'
MODEL_HOME=VOICE_HOME/'models'/'sensevoice'
# DeepSeek Harness's own speech input keeps the same model here; reuse it instead of storing it twice.
HARNESS_MODEL=DSH_HOME/'speech-to-text'/'sensevoice'/'models'/'sensevoice-onnx'
LOG=VOICE_HOME/'logs'/'listen.log'

SENSEVOICE='csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/2365baeacb507f821a0c8120fcee3d484dba7a07/'
MODEL_FILES=(
    ('model.int8.onnx',SENSEVOICE+'model.int8.onnx',239233841,'c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51'),
    ('tokens.txt',SENSEVOICE+'tokens.txt',315894,'f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc'),
    ('silero_vad.onnx','csukuangfj/vad/resolve/fba88cd2e921609e7675c3aaf51e0b9b295da4bc/silero_vad.onnx',1807522,'a35ebf52fd3ce5f1469b2a36158dba761bc47b973ea3382b3186ca15b1f5af28'),
)
MODEL_BYTES=sum(f[2] for f in MODEL_FILES)
ORIGINS=('https://hf-mirror.com','https://huggingface.co')

STATES=('pet','feed','doubleclick','hover','drag','drop','idle','thinking','reading','writing','working','waiting','done','error','paused','unknown')
DEFAULT_WAKE_WORDS=list(PROFILE['wake_words'])
DEFAULT_COMMANDS=[dict(c) for c in PROFILE['commands']]
DEFAULTS=dict(enabled=False,wake_words=DEFAULT_WAKE_WORDS,require_wake_word=True,commands=DEFAULT_COMMANDS,
              vad_threshold=.5,min_silence=.25,cooldown=2.0)
LIMITS=dict(vad_threshold=(.2,.9),min_silence=(.1,1.5),cooldown=(0.,30.))
SEPARATORS=re.compile(r'[,，、;；/|\s]+')


def split_phrases(text):
    """「摸摸头、摸摸 抱抱」 -> ['摸摸头','摸摸','抱抱'], without duplicates or empty entries."""
    return list(dict.fromkeys(p for p in SEPARATORS.split(str(text or '')) if p))


def _phrases(value,limit,length):
    items=value if isinstance(value,list) else split_phrases(value) if isinstance(value,str) else []
    return list(dict.fromkeys(p.strip()[:length] for p in items if isinstance(p,str) and p.strip()))[:limit]


def options(settings):
    """The validated voice-command settings, defaults filled in."""
    saved=settings.get('voice_commands') if isinstance(settings,dict) else None
    saved=saved if isinstance(saved,dict) else {}
    result=json.loads(json.dumps(DEFAULTS))
    result['enabled']=saved.get('enabled') is True
    result['require_wake_word']=saved.get('require_wake_word') is not False
    if 'wake_words' in saved:
        words=_phrases(saved['wake_words'],30,16)
        if words: result['wake_words']=words
    if isinstance(saved.get('commands'),list):
        commands=[]
        for row in saved['commands'][:80]:
            if not isinstance(row,dict) or row.get('state') not in STATES: continue
            phrases=_phrases(row.get('phrases'),20,20)
            if phrases: commands.append(dict(phrases=phrases,state=row['state']))
        result['commands']=commands
    for key,(low,high) in LIMITS.items():
        value=saved.get(key,DEFAULTS[key])
        if isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value): result[key]=max(low,min(high,float(value)))
    return result


def listener_config(opts,labels):
    """What listen.js needs: wake words, the command table and the speech detector settings."""
    return dict(wakeWords=opts['wake_words'],requireWakeWord=opts['require_wake_word'],cooldownSeconds=opts['cooldown'],
                commands=[dict(phrases=c['phrases'],state=c['state'],label=labels.get(c['state'],c['state'])) for c in opts['commands']],
                vadThreshold=opts['vad_threshold'],minSilenceSeconds=opts['min_silence'],minSpeechSeconds=.3,maxSpeechSeconds=12,
                threads=max(1,min(4,(os.cpu_count() or 2)//2)))


def normalize(text):
    text=unicodedata.normalize('NFKC',str(text or '')).lower()
    return ''.join(c for c in text if not unicodedata.category(c)[0] in 'PSZC')


def edit_distance(a,b):
    previous=list(range(len(b)+1))
    for i,x in enumerate(a,1):
        current=[i]
        for j,y in enumerate(b,1): current.append(min(previous[j]+1,current[j-1]+1,previous[j-1]+(x!=y)))
        previous=current
    return previous[-1]


def match_typed(text,opts):
    """The state a typed line asks for, or None. The name in front is optional; one wrong character is forgiven in
    phrases of four characters or more. Exact hits win, then the longest phrase."""
    body=normalize(text)
    for word in sorted((normalize(w) for w in opts['wake_words']),key=len,reverse=True):
        if word and body.startswith(word): body=body[len(word):]; break
    if not body: return None
    best=None
    for command in opts['commands']:
        for phrase in command['phrases']:
            p=normalize(phrase)
            if not p: continue
            if p in body: score=(0,-len(p))
            elif len(p)>=4 and len(body)<=len(p)+2 and any(edit_distance(body[i:i+len(p)],p)<=1 for i in range(max(1,len(body)-len(p)+1))): score=(1,-len(p))
            else: continue
            if best is None or score<best[0]: best=(score,command['state'])
    return best[1] if best else None


def find_harness(executable=''):
    """DeepSeek Harness's own executable, which runs the listener as plain Node. The full packages take a path the
    user may have chosen in the settings; the market edition finds Harness by itself (it runs under it)."""
    import inspect
    from pet_host.bridge import discover_deepseek
    return discover_deepseek(executable) if inspect.signature(discover_deepseek).parameters else discover_deepseek()


def complete(folder,sizes=True):
    folder=pathlib.Path(folder)
    for name,_,size,_ in MODEL_FILES:
        path=folder/name
        if not path.is_file() or (sizes and path.stat().st_size!=size): return False
    return True


def model_dir():
    """The folder with a complete model: our own download first, else the one Harness's speech input keeps."""
    if complete(MODEL_HOME): return MODEL_HOME
    if complete(HARNESS_MODEL,sizes=False): return HARNESS_MODEL
    return None


def sha256(path,chunk=1<<20):
    digest=hashlib.sha256()
    with open(path,'rb') as f:
        for block in iter(lambda:f.read(chunk),b''): digest.update(block)
    return digest.hexdigest()


class ModelDownload(QObject):
    """Downloads the three model files into MODEL_HOME on request: resumable, size- and SHA-256-checked."""
    progress=Signal(str); finished=Signal(bool,str)

    def __init__(self,parent=None,target=None,origins=ORIGINS,opener=None):
        super().__init__(parent); self.target=pathlib.Path(target or MODEL_HOME); self.origins=origins
        self.opener=opener or urllib.request.urlopen; self.thread=None; self.cancelled=False

    @property
    def running(self): return self.thread is not None and self.thread.is_alive()

    def start(self):
        if self.running: return False
        self.cancelled=False; self.thread=threading.Thread(target=self.run,daemon=True); self.thread.start(); return True

    def cancel(self): self.cancelled=True

    def run(self):
        try:
            self.target.mkdir(parents=True,exist_ok=True); done=0
            for name,path,size,digest in MODEL_FILES:
                final=self.target/name
                if final.is_file() and final.stat().st_size==size and sha256(final)==digest: done+=size; continue
                self.fetch(name,path,size,digest,done); done+=size
            self.finished.emit(True,'识别模型已下载并校验完成。')
        except Exception as error:
            self.finished.emit(False,'已取消下载，下次会从断点继续。' if self.cancelled else f'下载没有完成：{error}。可以稍后再试，会从断点继续。')

    def fetch(self,name,path,size,digest,before):
        part=self.target/(name+'.part'); last=None
        for origin in self.origins:
            for attempt in range(3):
                if self.cancelled: raise RuntimeError('已取消')
                have=part.stat().st_size if part.is_file() else 0
                if have>size: part.unlink(); have=0
                try:
                    if have<size:
                        request=urllib.request.Request(f'{origin}/{path}',headers={'User-Agent':PROFILE['user_agent'],'Range':f'bytes={have}-'})
                        with self.opener(request,timeout=30) as response:
                            if have and getattr(response,'status',200)!=206: have=0
                            with open(part,'ab' if have else 'wb') as out:
                                shown=0
                                while chunk:=response.read(1<<16):
                                    if self.cancelled: raise RuntimeError('已取消')
                                    out.write(chunk); have+=len(chunk)
                                    if have-shown>=1<<21 or have==size:
                                        shown=have; self.progress.emit(f'正在下载识别模型：{(before+have)/1048576:.0f} / {MODEL_BYTES/1048576:.0f} MB')
                    if part.stat().st_size!=size: raise OSError('文件大小不对')
                    self.progress.emit(f'正在校验 {name}…')
                    if sha256(part)!=digest: part.unlink(); raise OSError('校验值不对，已删除重下')
                    os.replace(part,self.target/name); return
                except (OSError,urllib.error.URLError,TimeoutError) as error:
                    last=error
                    if self.cancelled: raise RuntimeError('已取消')
                    time.sleep(min(10,2*(attempt+1)))
        raise RuntimeError(f'{name}：{last}')


class VoiceListener(QObject):
    """Runs listen.js under DeepSeek Harness while voice commands are on; restarts it a few times if it falls over."""
    status=Signal(str,str); heard=Signal(dict); command=Signal(dict)
    RESTARTS=5; WINDOW=600

    def __init__(self,parent=None,find_runner=None,listener_dir=None,voice_home=None,find_model=None):
        super().__init__(parent)
        self.find_runner=find_runner; self.listener_dir=pathlib.Path(listener_dir or LISTENER_DIR)
        self.voice_home=pathlib.Path(voice_home or VOICE_HOME); self.find_model=find_model or model_dir
        self.process=None; self.config=None; self.wanted=False; self.starts=[]; self.buffer=b''
        self.state='off'; self.error=''
        self.retry=QTimer(self); self.retry.setSingleShot(True); self.retry.timeout.connect(self.launch)

    def set_state(self,state,error=''):
        self.state=state; self.error=error; self.status.emit(state,error)

    @property
    def running(self): return self.process is not None and self.process.state()!=QProcess.ProcessState.NotRunning

    def start(self,config):
        """Listen with this configuration; a running listener takes it over at once."""
        self.config=config; self.wanted=True
        if self.running: self.send(); return
        self.starts.clear(); self.launch()

    def stop(self):
        self.wanted=False; self.retry.stop(); process,self.process=self.process,None
        if process is not None:
            process.blockSignals(True)
            try: process.closeWriteChannel()
            except RuntimeError: pass
            if not process.waitForFinished(1500): process.kill(); process.waitForFinished(1000)
            process.deleteLater()
        self.set_state('off')

    def send(self):
        if self.running and self.config is not None:
            self.process.write((json.dumps(dict(type='config',config=self.config),ensure_ascii=False)+'\n').encode('utf-8'))

    def launch(self):
        if not self.wanted or self.running: return
        runner=self.find_runner() if self.find_runner else None
        if not runner: self.set_state('no-harness','没有找到 DeepSeek Harness：语音识别借用它自带的识别引擎。'); return
        model=self.find_model()
        if not model: self.set_state('no-model','还没有识别模型，请先下载。'); return
        script=self.listener_dir/'listen.js'
        if not script.is_file(): self.set_state('engine-missing','功能包不完整：缺少 listener 文件夹，请卸载后重新安装语音指令。'); return
        now=time.monotonic(); self.starts=[t for t in self.starts if now-t<self.WINDOW]
        if len(self.starts)>=self.RESTARTS: self.set_state('crashed','语音监听多次意外退出，已暂停。关掉再打开语音指令即可重试。'); return
        self.starts.append(now)
        self.voice_home.mkdir(parents=True,exist_ok=True)
        process=QProcess(self); env=QProcessEnvironment.systemEnvironment()
        for key,value in dict(ELECTRON_RUN_AS_NODE='1',PET_VOICE_MODEL=str(model),PET_VOICE_MIC=str(self.mic()),
                              PET_VOICE_LOG=str(self.voice_home/'logs'/'listen.log')).items(): env.insert(key,value)
        process.setProcessEnvironment(env); process.setWorkingDirectory(str(self.voice_home))
        process.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        process.readyReadStandardOutput.connect(self.read); process.finished.connect(self.ended)
        process.readyReadStandardError.connect(lambda:process.readAllStandardError())
        self.process=process; self.buffer=b''; self.set_state('starting')
        process.start(str(runner),[str(script)])
        if not process.waitForStarted(5000): self.process=None; process.deleteLater(); self.set_state('engine-missing','无法启动 DeepSeek Harness 的运行环境。'); return
        self.send()

    def mic(self):
        override=os.environ.get('PET_VOICE_MIC_OVERRIDE')
        return pathlib.Path(override) if override else self.listener_dir/'mic-capture.exe'

    def read(self):
        process=self.sender() if isinstance(self.sender(),QProcess) else self.process
        if process is None: return
        self.buffer+=bytes(process.readAllStandardOutput())
        *lines,self.buffer=self.buffer.split(b'\n')
        for line in lines:
            try: message=json.loads(line.decode('utf-8'))
            except (ValueError,UnicodeDecodeError): continue
            if not isinstance(message,dict): continue
            kind=message.get('type')
            if kind=='status' and message.get('state')!='stopped': self.set_state(str(message.get('state','')),str(message.get('error',''))[:300])
            elif kind=='heard': self.heard.emit(dict(text=str(message.get('text',''))[:200],match=str(message.get('match','')),label=str(message.get('label','')),body=str(message.get('body',''))[:200]))
            elif kind=='command' and message.get('state') in STATES:
                self.command.emit(dict(id=str(message.get('id','')),state=message['state'],label=str(message.get('label',''))[:40],text=str(message.get('text',''))[:200],body=str(message.get('body',''))[:200]))

    def ended(self,*_):
        process=self.sender()
        if process is not self.process: return
        self.process=None; process.deleteLater()
        if self.wanted:
            self.set_state('restarting','语音监听意外退出，正在重新启动…'); self.retry.start(5000)
