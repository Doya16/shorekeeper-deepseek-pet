"""Versioned and validated per-state presentation settings."""
import copy,math
from .voice_pool import clean_clips,clips_for
PLAYBACKS={'once':'播放一次','loop':'正向循环','pingpong':'往返循环'}
MANUAL={'pet','feed','hover','drag','drop','doubleclick'}
# Held by the mouse: dragging lasts until the button is released, hovering until the pointer leaves. Entered any
# other way (a chained next state, a live state, a command), they end on their own after a short while instead.
GESTURES={'drag','hover'}
GESTURE_SECONDS=4.0
# Poses that are not states of their own: by default each takes everything from another state (art, voice, bubble),
# including the user's choices for it, until something is chosen for the pose itself.
# 'peek' is the pose tucked against a screen edge (edge_dock.py): she shows it, and may say its line, when she tucks.
FALLBACK={'peek':'hover'}
NUMBERS={'speed':(.1,4),'hold_seconds':(0,600),'loop_seconds':(0,3600),'bubble_seconds':(0,600),'font_size':(0,40),'audio_delay':(0,60),'audio_chance':(0,100),'audio_min_interval':(0,3600)}

class BindingMap:
    def __init__(self,defaults,assets,once_states,saved=None,baseline=None):
        self.defaults=defaults; self.assets=set(assets); self.once_states=set(once_states)
        self.states=set().union(*(set(p) for p in defaults.values())); self.overrides={}
        self.states|={pose for pose,source in FALLBACK.items() if source in self.states}
        self.baseline={state:self.clean(value) for state,value in (baseline or {}).items() if state in self.states and isinstance(value,dict)}
        if isinstance(saved,dict):
            for state,item in saved.items():
                if state in self.states and isinstance(item,dict):
                    valid=self.clean(item)
                    if valid: self.overrides[state]=valid

    def clean(self,item):
        result={}
        for key,value in item.items():
            if key=='asset' and isinstance(value,str) and value in self.assets: result[key]=value
            elif key=='playback' and isinstance(value,str) and value in PLAYBACKS: result[key]=value
            elif key=='next_state' and isinstance(value,str) and value in self.states|{'auto','hold'}: result[key]=value
            elif key=='bubble_mode' and value in ('auto','custom','audio','off'): result[key]=value
            elif key=='audio_policy' and value in ('entry','turn','session','occasional'): result[key]=value
            elif key in NUMBERS and isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value):
                low,high=NUMBERS[key]; result[key]=max(low,min(high,float(value)))
            elif key=='bubble_text' and isinstance(value,str): result[key]=value
            elif key in ('font_family','audio_file') and isinstance(value,str): result[key]=value[:2000]
            elif key in ('audio_enabled','interruptible','audio_avoid_repeat','audio_subtitles') and isinstance(value,bool): result[key]=value
            elif key=='audio_clips' and isinstance(value,list): result[key]=clean_clips(value)
        return result

    def default_asset(self,pack,state):
        preset=self.defaults[pack]
        if state in preset: return preset[state]
        if state in FALLBACK: return self.resolve(pack,FALLBACK[state])['asset']
        return preset['idle']

    def resolve(self,pack,state):
        if state in FALLBACK: return self.resolve_pose(pack,state)
        preset=self.defaults[pack]; item=self.overrides.get(state,{}); fallback=self.default_asset(pack,state)
        result=dict(asset=fallback,playback='once' if state in self.once_states else 'pingpong',speed=1.0,hold_seconds=2.0,loop_seconds=5.0 if state in MANUAL-{'drag','hover'} else 0.0,next_state='auto',interruptible=state not in MANUAL|{'done','error'},bubble_mode='auto',bubble_text='',bubble_seconds=10.0,font_family='',font_size=0.0,audio_file='',audio_enabled=True,audio_delay=0.0)
        result.update(audio_avoid_repeat=True,audio_subtitles=True,audio_policy='turn' if state=='thinking' else ('session' if state=='idle' else 'entry'),audio_chance=20.0,audio_min_interval=300.0)
        base=self.baseline.get(state,{})
        result.update(base); result.update(item)
        voice=item if 'audio_clips' in item or 'audio_file' in item else base
        result['audio_clips']=clips_for(voice); result['custom']=bool(item)
        if result['asset'] not in self.assets: result['asset']=base.get('asset',fallback)
        if result['asset'] not in self.assets: result['asset']=fallback
        return result

    def resolve_pose(self,pack,state):
        """A pose: its source state's binding, with whatever was chosen for the pose itself on top. Its voice is the
        source's lines until lines are chosen for the pose."""
        result=dict(self.resolve(pack,FALLBACK[state])); fallback=result['asset']
        item=self.overrides.get(state,{}); base=self.baseline.get(state,{})
        result.update(base); result.update(item)
        voice=item if 'audio_clips' in item or 'audio_file' in item else (base if 'audio_clips' in base or 'audio_file' in base else None)
        if voice is not None: result['audio_clips']=clips_for(voice)
        result['custom']=bool(item)
        if result['asset'] not in self.assets: result['asset']=fallback
        return result

    def set(self,state,**changes):
        if state not in self.states: raise ValueError('Unknown interaction')
        changes={k:v for k,v in changes.items() if v is not None}; clean=self.clean(changes)
        if set(clean)!=set(changes): raise ValueError('Invalid binding value')
        self.overrides.setdefault(state,{}).update(clean)
    def reset(self,state): self.overrides.pop(state,None)
    def to_dict(self): return copy.deepcopy(self.overrides)

def playback_seconds(binding,duration_ms,pingpong_ms):
    if binding['playback']=='once': return duration_ms/1000/binding['speed']+binding['hold_seconds']
    return binding['loop_seconds'] or None

class PlaybackController:
    """One entry per real event; finished one-shots do not retrigger on polling."""
    def __init__(self,resolve,duration,now=0):
        self.resolve=resolve; self.duration=duration; self.state='idle'; self.started=now; self.serial=0
        self.live_state='idle'; self.live_key=None; self.consumed_key=None; self.owner='live'; self.hard_deadline=None; self.held=False; self.bounded=False
    def enter(self,state,now,owner='interaction',hard_limit=None,held=False,bounded=False):
        """held: a drag or hover kept up by the mouse, which ends it; any other entry of them ends by itself.
        bounded: a command (voice or typed) whose endless loop should also end by itself after a short while."""
        self.state=state; self.started=now; self.owner=owner; self.serial+=1; self.held=held; self.bounded=bounded
        self.hard_deadline=now+hard_limit if hard_limit is not None else None
    def loose_gesture(self):
        """Nothing like a mouse release or a new task event is coming to end this entry: it ends by itself."""
        return self.owner!='preview' and (self.bounded or (self.state in GESTURES and not self.held))
    def deadline(self,binding):
        duration,ping=self.duration(binding['asset']); deadline=playback_seconds(binding,duration,ping)
        # Nothing but the mouse would end a loose drag or hover: give it a bounded run, at least one full cycle.
        if self.loose_gesture() and deadline is None: deadline=max(GESTURE_SECONDS,ping/1000/binding['speed'])
        return deadline
    def set_live(self,state,key,now):
        changed=key!=self.live_key; self.live_state=state; self.live_key=key
        if changed and self.owner not in ('preview','notification') and (self.serial==0 or self.loose_gesture() or self.resolve(self.state)['interruptible']): self.enter(state,now,'live')
    def resume(self,now): self.enter('idle' if self.consumed_key==self.live_key else self.live_state,now,'live')
    def tick(self,now):
        b=self.resolve(self.state); deadline=self.deadline(b)
        hard=self.hard_deadline is not None and now>=self.hard_deadline
        hold=b['next_state']=='hold' and not self.loose_gesture()
        if not hard and (hold or deadline is None or now-self.started<deadline): return
        target=b['next_state']
        if target=='auto' or target=='hold' or hard:
            if self.state==self.live_state: self.consumed_key=self.live_key
            self.resume(now)
        else:
            self.consumed_key=self.live_key; self.enter(target,now,'chain')
