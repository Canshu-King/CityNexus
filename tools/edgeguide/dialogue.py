"""EdgeGuide R4.1: bounded, cancellable temporary-route dialogue (no Journey mutations)."""
import base64
import struct
from difflib import SequenceMatcher
import re
import secrets
import threading
import time
from datetime import datetime
from pathlib import Path

from tts_provider import GREETING as BOARD_GREETING
from deepseek_intent import ModelUnavailable, STATUS_MESSAGES

CURRENT_PLACES = {'当前位置','现在的位置','我现在的位置','我的位置','这个位置','我这个位置','我所在的位置','这里','这儿','原地','当前所在位置'}
CURRENT_QUERY = re.compile(r'^(?:请|帮我|给我)?(?:用|从|由)(?:我)?(?:的)?(当前位置|现在的位置|我的位置|这里|这儿|原地|当前所在位置)')
WHERE_AM_I = re.compile(r'^(?:小路[，, ]*)?(?:我)?(?:现在|目前)?(?:在|是)(?:哪儿|哪里|哪[个裡里])(?:啊|呀|呢)?[？?。！!]?$')

PROMPT = '我在。你现在在哪里，想去哪儿？'
DEVICE = 'INMP441'
WAKE_WORD = re.compile(r'^(?:你好[，,、]?)?小[路鹿陆璐][。！!？?．.]?$')
WORD_SOURCE = '电脑唤醒词 · 小路'
CHAT_SOURCE = '屏幕打字'
TRAVEL_MODES = ('walk','drive','transit')
BOARD_WORD_SOURCE = '板载唤醒词 · 小路'
FOLLOW = re.compile(r'(?:换成|改去|那就去|那去|去|到)(.{2,55})$')
EXPLICIT = re.compile(r'(?:从|我在|我现在在)(.{2,55}?)[，, ]*(?:现在|想|准备|打算)?[ ]*(?P<travel_mode>步行|开车|驾车|走路|坐公交|乘公交|坐地铁|乘地铁|公交|地铁|骑车|坐火车|乘高铁)?[ ]*(?:走到|到|去|前往)(.{2,55})$')
STOP = re.compile(r'^(?:停止|退出|取消|结束对话|别说了)[。！!]?$')
ETA = re.compile(r'^(?:还要|需要|得走|步行|还有)?(?:多久|多少分钟|多长时间)[？?。]?$')
DEVICE_DIRECTION = re.compile(r'朝向|面向|方位|指南针|罗盘|向左还是向右')
VOICE_CHOICE = re.compile(r'^(?:选|选择|就选)?\s*第\s*([一二两三四五六七八九1-9])\s*(?:个|项)?[。！!\s]*$')
TTL = 180
MAX_SESSIONS = 8
SPOKEN_PROGRESS_DELAY = 4.5
ORIGIN_ONLY=re.compile(r'^(?:从|起点(?:是|设成)?|我(?:现在|目前)?在)(.{2,55})$')
DEST_ONLY=re.compile(r'^(?:我)?(?:(?:想|要|要想)?(?:去|到)|目的地(?:是|设成)?)(.{2,55})$')
BARE_PLACE=re.compile(r'^[a-zA-Z0-9\u4e00-\u9fff·（）()\-]{2,40}$')
SCHOOL_FRAGMENT=re.compile(r'(?:职业技术|职业教育|科技|工业|师范).{0,6}(?:院|示范|师范|大学|学院|学校)$')
def spoken_text(q):
    return re.sub(r'^(?:(?:小路|嗯+|呃+|啊+|那个)[，,、 ]*)+', '', q.strip(' ，,。？?！!'))

def current_only(q):
    q=spoken_text(q)
    for tail in sorted(CURRENT_PLACES,key=len,reverse=True):
        if q.endswith(tail) and re.fullmatch(r'(?:我|就|现在|当前|目前|是|在|从|用|按|[，, ])*',q[:-len(tail)]):
            return True
    return False

def slot_intent(q,previous):
    if current_only(q):return {'origin':'当前位置','destination':None,'mode':None}
    q=spoken_text(q)
    if EXPLICIT.search(q):return None
    for role,pattern in (('origin',ORIGIN_ONLY),('destination',DEST_ONLY)):
        m=pattern.fullmatch(q)
        if m and not re.search(r'怎么|哪里|哪儿|多久|能不能|要不要',m[1]):
            return {'origin':None,'destination':None,'mode':None,role:clean_place(m[1])}
    role=previous.get('waiting')
    if role not in ('origin','destination') or not BARE_PLACE.fullmatch(q):return None
    if re.search(r'为什么|怎么|哪里|哪儿|多久|好不好|什么|怎么办|等一下',q):return None
    if role=='origin' and previous.get('destination') and SequenceMatcher(None,q,previous['destination']).ratio()>=.75:
        role='destination'
    return {'origin':None,'destination':None,'mode':None,role:q}


def clean_place(v):
    v=re.sub(r'(?:怎么走|怎么去|步行要多久|要多久|路线)$','',v.strip(' ，,。？?！!'))
    return v.strip(' ，,。？?！!') or None

def exact_place(label, hit):
    norm=lambda q: re.sub(r'[\s·,，]+','',q or '').casefold()
    q,n=norm(label),norm(hit.get('name'))
    if n and q==n:return True
    for area in hit.get('area','').split(' · '):
        city=norm(area)
        # Match measured provider fields, never infer a city solely from the user text.
        if city and city not in ('中国','china') and q in (city+n,city.removesuffix('市')+n):
            return True
    return False


def nearby_category(query):
    # Explicit nearby questions only; no automatic lookup on incidental mention.
    q=query.strip(' ，,。？?！!').removeprefix('小路').strip(' ，,')
    if not re.match(r'^(?:我想找|帮我找|查一下|看看|找)?(?:我)?(?:这|这里|周围|附近|周边)',q):
        return None
    if not any(word in q for word in ('附近','周边','周围')):return None
    for pattern,category in (
        ('好玩|景点|游玩|旅游|公园','景点'),('吃饭|好吃|美食|餐厅|饭店','餐厅'),
        ('咖啡|咖啡厅','咖啡店'),('厕所|卫生间','公共厕所'),
        ('地铁站','地铁站'),('公交站','公交站'),('酒店|住宿','酒店')):
        if re.search(pattern,q):return category
    return None


def speech_intent(query, model, previous):
    q=spoken_text(query)
    slot=slot_intent(q,previous)
    if slot:return slot
    m=EXPLICIT.search(q)
    if m:
        raw_mode=m.group('travel_mode') or q[:m.start()]
        mode='unsupported' if re.search('骑车|火车|高铁',raw_mode) else 'transit' if re.search('公交|地铁',raw_mode) else 'drive' if re.search('开车|驾车',raw_mode) else 'walk' if re.search('步行|走路',raw_mode) or '走到' in q else None
        return {'origin':clean_place(m[1]),'destination':clean_place(m[3]),'mode':mode}
    m=FOLLOW.fullmatch(q)
    if m and previous.get('origin'):
        return {'origin':None,'destination':clean_place(m[1]),'mode':previous.get('mode','walk')}
    return model({'query':query,'waiting_for':previous.get('waiting')})

class OfflineASR:
    def __init__(self, model_dir, *, language="zh"):
        self.dir=Path(model_dir) if model_dir else None
        if language not in ("zh","auto"):raise ValueError("Unsupported ASR language mode")
        self.language=language
        self.rec=None
        self.vosk=None
        self.lock=threading.Lock()

    def warmup(self):
        # Initialize the actual offline recognizer before arming microphone capture.
        # No microphone samples or synthetic transcripts are needed.
        if not self.dir:
            raise RuntimeError('本机中文转写模型未配置')
        with self.lock:
            if (self.dir/'am'/'final.mdl').is_file():
                if self.vosk is None:
                    from vosk import Model, SetLogLevel
                    SetLogLevel(-1)
                    self.vosk=Model(str(self.dir))
            elif self.rec is None:
                import sherpa_onnx
                self.rec=sherpa_onnx.OfflineRecognizer.from_sense_voice(
                    model=str(self.dir/'model.int8.onnx'),tokens=str(self.dir/'tokens.txt'),
                    language=self.language,use_itn=True,num_threads=2,debug=False)

    def __call__(self, samples, rate=16000):
        if not 4000<=len(samples)<=16000*12 or not 8000<=rate<=48000:
            raise ValueError('录音长度或采样率超出范围')
        if not self.dir:
            raise RuntimeError('本机中文转写模型未配置，可用文字继续')
        if (self.dir/'am'/'final.mdl').is_file():
            from vosk import KaldiRecognizer, Model, SetLogLevel
            import json
            import array
            pcm=array.array('h',(round(max(-1,min(1,x))*32767) for x in samples))
            with self.lock:
                if self.vosk is None:
                    SetLogLevel(-1)
                    self.vosk=Model(str(self.dir))
                rec=KaldiRecognizer(self.vosk,float(rate))
                parts=[]
                raw=pcm.tobytes()
                for off in range(0,len(raw),8000):
                    if rec.AcceptWaveform(raw[off:off+8000]):
                        parts.append(json.loads(rec.Result()).get('text',''))
                parts.append(json.loads(rec.FinalResult()).get('text',''))
                return ''.join(''.join(parts).split())

        import numpy as np
        import sherpa_onnx
        a=np.asarray(samples,dtype=np.float32)
        if not np.isfinite(a).all():
            raise ValueError('录音样本无效')
        if float(np.sqrt(np.mean(a*a))) < .0015:
            return ''
        with self.lock:
            if self.rec is None:
                self.rec=sherpa_onnx.OfflineRecognizer.from_sense_voice(
                    model=str(self.dir/'model.int8.onnx'),tokens=str(self.dir/'tokens.txt'),
                    language=self.language,use_itn=True,num_threads=2,debug=False)
            stream=self.rec.create_stream()
            stream.accept_waveform(rate,a)
            self.rec.decode_stream(stream)
            return stream.result.text.strip()

class Dialogue:
    def __init__(self, *, lookup, plan, model, speak, stt, compass=None, device_listen=None, arm_device=None, default_muted=False, board_keyword=None, board_keyword_ready=None, prepare_greeting=None, keyword_metrics=None, live_position=None, map_label='Photon / Valhalla', map_city=None, nearby=None):
        self.journey_read=None
        self.journey_alive=None
        self.agent=None
        self.agent_memory=None
        self.agent_outing=None
        self.agent_location=None
        self.lookup,self.plan,self.model,self.speak,self.stt=lookup,plan,model,speak,stt
        self.compass,self.device_listen=compass,device_listen
        self.arm_device=arm_device
        self.board_keyword,self.board_keyword_ready=board_keyword,board_keyword_ready
        self.prepare_greeting=prepare_greeting
        self.keyword_metrics=keyword_metrics
        self.map_label,self.map_city,self.nearby=map_label,map_city,nearby
        self.live_position=live_position
        self.search_provider='高德地图' if map_city else 'Photon'
        self.route_provider='高德地图' if map_city else 'Valhalla'
        self.board_owner=None
        self.default_muted=default_muted
        self.mu=threading.RLock()
        self.compass_lock=threading.Lock()
        self.keyword_lock=threading.Lock()
        self.sessions={}
        self.arm_owner=None
        self.ec11_seen=False
        self.terminal_hardware=None

    def session(self, owner):
        now=time.monotonic()
        for key,d in list(self.sessions.items()):
            if now-d['seen']>TTL and not d['busy']:del self.sessions[key]
        if owner not in self.sessions:
            if len(self.sessions)>=MAX_SESSIONS:raise ValueError('语音会话已满')
            self.sessions[owner]=dict(id=secrets.token_hex(8),active=False,busy=False,
                generation=0,seq=0,turn=0,events=[],seen=now,previous={},pending=None,muted=self.default_muted)
        d=self.sessions[owner]
        d['seen']=now
        return d

    def emit(self,d,g,kind,**args):
        with self.mu:
            if g!=d['generation']:return False
            from terminal_control import observe
            observe(d,kind,args)
            d['seq']+=1
            d['events'].append(dict(seq=d['seq'],turn=d['turn'],ts=time.time(),kind=kind,**args))
            d['events']=d['events'][-256:]
            return True

    def state(self,owner,after):
        with self.mu:
            d=self.session(owner)
            from terminal_control import snapshot
            hw=self.terminal_hardware() if self.terminal_hardware else {}
            return {'terminal':{**snapshot(d),'hardware':hw,'reasoning':bool(d.get('show_reasoning'))},'id':d['id'],'seq':d['seq'],'active':d['active'],'busy':d['busy'],
                'k1_toggle':bool(getattr(self,'device_toggle',None)),
                'armed':self.arm_owner==owner,'ec11_available':self.ec11_seen,'board_keyword':self.board_owner==owner,'muted':d['muted'],'audio_available':bool(self.speak),'events':[x for x in d['events'] if x['seq']>after]}

    def arm(self,owner,*,screen=False):
        if not self.arm_device:raise ValueError("当前未启用新版 PIC 唤醒；可用手动开始")
        with self.mu:
            d=self.session(owner)
            if self.arm_owner not in (None,owner) and self.arm_owner in self.sessions:
                if time.monotonic()-self.sessions[self.arm_owner]['seen']<30:
                    raise ValueError('设备已绑定到另一个活动窗口')
            self.arm_owner=owner
            d['screen_control']=screen
        try:self.arm_device()
        except Exception:
            with self.mu:
                if self.arm_owner==owner:self.arm_owner=None
            raise ValueError("板端未确认开启唤醒；请检查新版固件和 PIC")
        self.emit(d,d['generation'],'READY',message='已开启唤醒轮询；等待真实 PIC 按键')

    def board_keyword_mode(self,owner,body):
        if type(body.get('enabled')) is not bool:raise ValueError('缺少开关状态')
        if not body['enabled']:
            with self.mu:
                if self.board_owner==owner:self.board_owner=None
            return {'enabled':False}
        if not self.board_keyword or not self.board_keyword_ready or not self.board_keyword_ready():
            raise ValueError('未检测到支持板载语音唤醒的固件')
        with self.mu:
            d=self.session(owner)
            if d['active'] or d['busy']:raise ValueError('请先结束当前对话')
            if self.board_owner==owner:return {'enabled':True}
            if self.board_owner is not None:raise ValueError('另一个票夹已启用板载待机')
            self.board_owner=owner
            token=secrets.token_hex(8)
            d['board_token']=token
        threading.Thread(target=self.board_keyword_worker,args=(owner,d,token),daemon=True).start()
        return {'enabled':True}

    def board_keyword_worker(self,owner,d,token):
        def lease():
            return (self.board_owner==owner and d.get('board_token')==token
                    and time.monotonic()-d['seen']<6)
        def valid():
            with self.mu:return lease() and not d['active'] and not d['busy']
        try:
            if valid():
                with self.mu:
                    if lease():self.emit(d,d['generation'],'WAKE_PREPARING',message='准备离线识别与问候语，尚未开始待机录音')
                warmup=getattr(self.stt,'warmup',None)
                if warmup:
                    warmup()
            if self.prepare_greeting and valid():
                try:
                    cached=self.prepare_greeting(valid)
                    with self.mu:
                        if lease():self.emit(d,d['generation'],'WAKE_CACHE',message='问候语已缓存到板端' if cached else '沿用原语音播报')
                except Exception:
                    with self.mu:
                        if lease():self.emit(d,d['generation'],'WAKE_CACHE',message='问候语缓存不可用，保留原播报方式')
            with self.mu:
                if valid():self.emit(d,d['generation'],'WAKE_READY',message='板载唤醒准备就绪，等待你好小路')
            while True:
                with self.mu:
                    if not lease():break
                    if d['active'] or d['busy']:waiting=True
                    else:waiting=False
                if waiting:
                    time.sleep(.15);continue
                samples=self.board_keyword(valid)
                if samples and valid():
                    t0=time.monotonic()
                    word=self.stt(samples)
                    ms=round((time.monotonic()-t0)*1000)
                    if WAKE_WORD.fullmatch(re.sub(r'\s+','',word)):
                        with self.mu:
                            if valid():
                                self.start(owner,source=BOARD_WORD_SOURCE)
                                metric=self.keyword_metrics() if self.keyword_metrics else None
                                if metric:self.emit(d,d['generation'],'WAKE_TIMING',message='板载候选音频与识别耗时',asr_ms=ms,**metric)
                time.sleep(.12)
        except Exception:
            with self.mu:self.emit(d,d['generation'],'BOARD_WAKE_ERROR',message='板载语音待机异常，已停麦。')
        finally:
            with self.mu:
                if self.board_owner==owner and d.get('board_token')==token:self.board_owner=None

    def keyword_mode(self,owner,body):
        if not self.device_listen or not self.speak:
            raise ValueError('语音唤醒需要已连接的板载麦克风和喇叭')
        if type(body.get('enabled')) is not bool:raise ValueError('缺少开关状态')
        with self.mu:
            d=self.session(owner)
            if body['enabled'] and (d['active'] or d['busy']):
                raise ValueError('请先结束当前会话')
            if not body['enabled'] and body.get('lease') not in (None,d.get('wake_lease')):
                return {'lease':None}
            d['wake_lease']=secrets.token_urlsafe(18) if body['enabled'] else None
            return {'lease':d['wake_lease']}

    def keyword_chunk(self,owner,body):
        with self.mu:
            d=self.session(owner); lease=d.get('wake_lease')
            if not lease or lease!=body.get('lease'):
                return {'matched':False,'expired':True}
            if d['active'] or d['busy']:return {'matched':False}
            if time.monotonic()-d.get('wake_last',-10)<.65:return {'matched':False}
            d['wake_last']=time.monotonic()
        raw=body.get('pcm')
        if not isinstance(raw,str) or len(raw)>180000:raise ValueError('唤醒音频过长')
        try:pcm=base64.b64decode(raw,validate=True)
        except ValueError:raise ValueError('唤醒音频格式无效') from None
        if not 8000<=len(pcm)<=128000 or len(pcm)%2:raise ValueError('唤醒音频长度无效')
        if not self.keyword_lock.acquire(blocking=False):return {'matched':False}
        try:
            word=self.stt([v/32768 for (v,) in struct.iter_unpack('<h',pcm)])
        finally:self.keyword_lock.release()
        if not WAKE_WORD.fullmatch(re.sub(r'\s+','',word)):return {'matched':False}
        with self.mu:
            if d.get('wake_lease')!=lease or d['active'] or d['busy']:
                return {'matched':False}
            self.start(owner,source=WORD_SOURCE)
            return {'matched':True}

    def wake_from_device(self,detail='PIC K1'):
        with self.mu:
            owner=self.arm_owner
            d=self.sessions.get(owner)
            if not d or time.monotonic()-d['seen']>30:
                return False
            if d.get('screen_control') and self.valid(d,d['generation']):
                pending=d.get('pending')
                if pending and pending['options']:
                    current=int(pending.get('focus',0))
                    pending['focus']=(current+1)%len(pending['options'])
                    d.pop('queued_screen_press',None)
                    return self.emit(d,d['generation'],'CHOICE_FOCUS',index=pending['focus'],message='PIC K1 切换候选')
                if not d['busy'] and self.device_listen:
                    self.record_one(owner)
                    return True
                return False
        try:self.start(owner,source=detail)
        except ValueError:return False
        return True

    def screen_page(self,owner,body):
        from terminal_control import set_page, PAGE_NAMES, notice
        with self.mu:
            d=self.session(owner)
            set_page(d,body.get('page'))
            notice(self,d,'网页备用',PAGE_NAMES[d['terminal_page']])
            return {'page':d['terminal_page']}

    def display_button(self,source,action):
        # Legacy PIC CONFIRM is tied to its own journey tag; never use that
        # acknowledgement as consent to select a new search result.
        from terminal_control import KEY_ACTIONS,handle
        if source=='pic' and action in KEY_ACTIONS:
            with self.mu:
                owner=self.arm_owner
                d=self.sessions.get(owner)
                if not d or not d.get('screen_control') or time.monotonic()-d['seen']>30:return False
                return handle(self,owner,d,action)
        if (source,action)!=('ec11','PRESS'):return False
        with self.mu:
            self.ec11_seen=True
            owner=self.arm_owner
            d=self.sessions.get(owner)
            if not d or not d.get('screen_control') or time.monotonic()-d['seen']>30:
                return False
            g=d['generation']
            pending=d.get('pending')
            if not pending:
                return handle(self,owner,d,'EC11')
            if not self.valid(d,g):return False
            payload={'decision':pending['decision'],'index':pending.get('focus',0)}
            if d['busy']:
                d['queued_screen_press']=payload
            else:
                self.select(owner,payload)
            return True

    def valid(self,d,g):
        with self.mu:
            return g==d['generation'] and d['active'] and (not d.get('private_lease') or bool(self.journey_alive and self.journey_alive(d['private_lease'])))

    def start(self,owner,source='网页（手动替代）',*,greet=True):
        with self.mu:
            d=self.session(owner)
            if d['busy'] or d['active']:raise ValueError('当前对话仍在进行，请先结束')
            d['id']=secrets.token_hex(8)
            d['events'].clear()
            d['generation']+=1
            d['active']=True
            d['busy']=greet
            d['previous']={}
            d['pending']=None
            d.pop('chosen',None)
            d['turn']=0
            g=d['generation']
            self.emit(d,g,'WAKE',source=source,message='已唤醒')
        if greet:threading.Thread(target=self.greeting,args=(owner,d,g,source),daemon=True).start()

    def stop(self,owner):
        with self.mu:
            d=self.session(owner)
            d['generation']+=1
            d['active']=False
            # Existing work owns resources until it unwinds, but may no longer publish or act.
            d['pending']=None
            d.pop('queued_screen_press',None)
            self.emit(d,d['generation'],'IDLE',message='对话结束')

    def finish(self,d,g,*,typed=False):
        with self.mu:
            d['busy']=False
            if self.valid(d,g):
                queued=d.pop('queued_screen_press',None)
                pending=d.get('pending')
                if queued and pending and queued['decision']==pending['decision'] and self.sessions.get(self.arm_owner) is d:
                    self.select(self.arm_owner,queued)
                    return
                self.emit(d,g,'CHAT_READY' if typed else 'LISTENING',message='可继续下一轮')

    def audio_mode(self,owner,body):
        if not self.speak:raise ValueError("未配置喇叭播放")
        with self.mu:
            d=self.session(owner)
            if d["busy"]:raise ValueError("请在本轮结束后调整播报")
            d["muted"]=body.get("muted") is not False

    def audio(self,d,g,text,*,progress=False,publish=True,english=False):
        if not self.valid(d,g):return
        if publish:self.emit(d,g,'ASSISTANT_TEXT',message=text,progress=progress)
        speaker=getattr(self,"speak_english",None) if english else self.speak
        if speaker and not d["muted"]:
            try:
                def started():
                    if not self.valid(d,g):return False
                    return self.emit(d,g,'SPEAKING',message='板端开始播放',progress=progress)
                completed=speaker(text,started,lambda:self.valid(d,g))
                if completed:
                    if isinstance(completed,dict) and completed.get('tts'):
                        self.emit(d,g,'TTS_ENGINE',message='本轮实际播报音色',**completed['tts'])
                    self.emit(d,g,'SPOKEN',message='板端确认播放完成',progress=progress,
                              cached=bool(isinstance(completed,dict) and completed.get('cached')))
            except Exception:
                self.emit(d,g,'AUDIO_UNAVAILABLE',message='实体播报未确认，保留字幕')

    def greeting(self,owner,d,g,source):
        try:self.audio(d,g,BOARD_GREETING if source in (WORD_SOURCE,BOARD_WORD_SOURCE) else PROMPT)
        finally:self.finish(d,g)
        if self.device_listen and (source.startswith("PIC") or source in (WORD_SOURCE,BOARD_WORD_SOURCE)):
            for _ in range(10):
                if not self.valid(d,g) or not self.device_capture(owner,d,g):break

    def toggle_k1(self,owner,d):
        device_toggle=getattr(self,'device_toggle',None)
        if not device_toggle:return None
        with self.mu:
            if event:=d.get('k1_stop'):
                if not event.is_set():
                    event.set()
                    return '正在结束录音'
                return '请稍候'
            if d['busy']:return '当前任务执行中'
            if not d['active']:self.start(owner,source='PIC K1 短按',greet=False)
            g=d['generation']
            event=threading.Event()
            d['k1_stop']=event
            d['busy']=True
            d['turn']+=1
        def capture():
            delegated=False
            def started():
                with self.mu:
                    if self.valid(d,g):
                        d['k1_recording']=True
                        self.emit(d,g,'RECORDING',message='正在听，再按一下 K1 结束')
            def finished():
                with self.mu:
                    d.pop('k1_recording',None)
                    if self.valid(d,g):
                        self.emit(d,g,'TRANSCRIBING',message='录音结束，正在识别')
            try:
                samples=device_toggle(lambda:self.valid(d,g),event,started,finished)
                if samples is None:
                    if self.valid(d,g):self.emit(d,g,'ERROR',message='未取得有效语音，请按 K1 重试')
                    return
                delegated=True
                self.run(owner,d,g,DEVICE,samples,None)
            except Exception:
                self.emit(d,g,'ERROR',message='按键录音失败，请检查 ESP32 是否支持停止录音')
            finally:
                with self.mu:
                    if d.get('k1_stop') is event:
                        d.pop('k1_stop',None)
                        d.pop('k1_recording',None)
                    if not delegated:self.finish(d,g)
        threading.Thread(target=capture,daemon=True).start()
        return '正在准备录音'

    def device_capture(self,owner,d,g):
        with self.mu:
            if d['busy'] or not self.valid(d,g):return
            d['busy']=True
            d['turn']+=1
        delegated=False
        try:
            self.emit(d,g,'RECORDING',message='INMP441 录音中')
            samples=self.device_listen(lambda:self.valid(d,g))
            if samples is None:
                self.emit(d,g,'ERROR',message='INMP441 未获取有效语音，可手动录音或输入')
                return
            delegated=True
            return self.run(owner,d,g,DEVICE,samples,None)
        except Exception:
            self.emit(d,g,'ERROR',message='实体麦克风当前不可用，可手动录音或输入')
        finally:
            if not delegated:self.finish(d,g)

    def record_one(self,owner):
        if not self.device_listen:raise ValueError('需要新版 ESP32 录音固件')
        with self.mu:
            d=self.session(owner)
            if not d['active'] or d['busy']:raise ValueError('等到听取状态再录音')
            g=d['generation']
        threading.Thread(target=self.device_capture,args=(owner,d,g),daemon=True).start()

    def select(self,owner,body):
        with self.mu:
            d=self.session(owner)
            pending=d['pending']
            if not d['active'] or d['busy'] or not pending or body.get('decision')!=pending['decision']:
                raise ValueError('这个地点选择已过期')
            index=body.get('index')
            if type(index) is not int or not 0<=index<len(pending['options']):
                raise ValueError('选择项无效')
            d['pending']=None
            if pending.get('agent'):
                d['agent_selected']=pending['options'][index]
                self.emit(d,d['generation'],'PLACE_CHOSEN',message='已确认 '+d['agent_selected']['name'])
            else:d['chosen']={**pending['chosen'],pending['role']:pending['options'][index]}
            d['busy']=True
            d['turn']+=1
            g=d['generation']
        threading.Thread(target=self.run,args=(owner,d,g,'地点确认',None,pending['query']),daemon=True).start()


    def chat_preference(self,owner,body):
        mode=body.get('mode')
        if mode is not None and mode not in TRAVEL_MODES:raise ValueError('不支持该出行偏好')
        show_reasoning=body.get('reasoning',False)
        if type(show_reasoning) is not bool:raise ValueError('思考显示设置无效')
        with self.mu:
            d=self.session(owner)
            d.update(preferred_mode=mode,show_reasoning=show_reasoning)
            if 'memory' in body and self.agent:
                from xiaolu_bridge import memory_setting
                if body['memory']!=d.get('remember_agent') or 'agent_state' not in d:
                    memory_setting(self,owner,d,body['memory'])
                elif d.get('remember_agent') and self.agent_memory and not d.get('private_lease'):
                    self.agent_memory.save(owner,d['agent_state'],mode)

    def chat_clear(self,owner):
        with self.mu:
            d=self.session(owner)
            self.stop(owner)
            d['events'].clear()
            d.update(id=secrets.token_hex(8),previous={},pending=None,preferred_mode=None,show_reasoning=False,turn=0)
            d.pop('chosen',None)
            d.pop('terminal_reply',None)
            if self.agent:
                from xiaolu_bridge import clear_memory
                clear_memory(self,owner,d)

    def chat_submit(self,owner,body):
        query=body.get('text')
        if not isinstance(query,str) or not 2<=len(query.strip())<=(500 if self.agent else 100):
            raise ValueError('请输入 2 到 500 个字' if self.agent else '请输入 2 到 100 个字')
        with self.mu:
            d=self.session(owner)
            if d['busy']:raise ValueError('小路还在处理本轮，等一下再发')
            if not d['active']:self.start(owner,CHAT_SOURCE,greet=False)
            d['chosen']={}
            d['busy']=True
            d['turn']+=1
            g=d['generation']
        threading.Thread(target=self.run,args=(owner,d,g,CHAT_SOURCE,None,query.strip()),daemon=True).start()

    def submit(self,owner,body):
        source=body.get('source')
        query=body.get('text')
        samples=None
        if isinstance(query,str):
            source='文字输入'
            query=query.strip()
            if not 2<=len(query)<=100:raise ValueError('请输入 2 到 100 个字')
        elif source=='浏览器麦克风':
            raw=body.get('pcm')
            if not isinstance(raw,str) or len(raw)>512000:raise ValueError('录音过长')
            pcm=base64.b64decode(raw,validate=True)
            if len(pcm)%2:raise ValueError('录音帧无效')
            import array
            samples=array.array('h');samples.frombytes(pcm)
            samples=[x/32768 for x in samples]
            query=None
        else:raise ValueError('未识别的输入来源')
        with self.mu:
            d=self.session(owner)
            if not d['active'] or d['busy']:raise ValueError('当前还不能接收下一轮')
            d['chosen']={}
            d['busy']=True
            d['turn']+=1
            g=d['generation']
        threading.Thread(target=self.run,args=(owner,d,g,source,samples,query),daemon=True).start()

    def tool(self,d,g,name,call,summary):
        if not self.valid(d,g):raise RuntimeError('cancelled')
        self.emit(d,g,'TOOL_STARTED',tool=name,message='正在调用')
        t=time.monotonic()
        try:
            result=call()
            if not self.valid(d,g):raise RuntimeError('cancelled')
            self.emit(d,g,'TOOL_COMPLETED',tool=name,message=summary(result),ms=round((time.monotonic()-t)*1000))
            return result
        except Exception as ex:
            code=getattr(ex,'code',None)
            safe=code if isinstance(code,str) and re.fullmatch(r'AMAP_[A-Z_]+',code) else None
            msg=STATUS_MESSAGES.get(code) or ('服务未返回可用结果'+(' · '+safe if safe else ''))
            if name=='定位 · 当前起点' and isinstance(ex,ValueError): msg=str(ex)[:120]
            self.emit(d,g,'TOOL_FAILED',tool=name,message=msg,ms=round((time.monotonic()-t)*1000))
            raise

    def compass_status(self,owner):
        if not self.compass:raise ValueError('未连接 R4.1 罗盘固件')
        from compass_cal import apply
        with self.mu:c=self.session(owner).get('cal')
        return apply(self.compass(),c)

    def run_calibration(self,owner):
        if not self.compass:raise ValueError('未连接 R4.1 罗盘固件')
        if not self.compass_lock.acquire(blocking=False):raise ValueError('另一个校准已在进行')
        try:
            with self.mu:
                d=self.session(owner)
                if d['busy'] or d['active']:raise ValueError('请先结束对话，再校准罗盘')
                d['busy']=True
                g=d['generation']
        except Exception:
            self.compass_lock.release()
            raise
        def run():
            try:
                from compass_cal import fit
                self.emit(d,g,'CALIBRATING',message='校准中：请把罗盘保持水平，在 16 秒内慢慢转一整圈。')
                readings=[]
                deadline=time.monotonic()+16
                while time.monotonic()<deadline:
                    c=self.compass()
                    if c.get('chip')!='QMC5883P':raise ValueError('未识别到 QMC5883P')
                    readings.append(tuple(c[k] for k in ('x','y','z')))
                    time.sleep(.19)
                cal=fit(readings)
                with self.mu:
                    if g==d['generation']:d['cal']=cal
                self.emit(d,g,'CALIBRATED',message='水平校准通过。只显示磁北，不用于自动转向。')
            except ValueError as e:
                self.emit(d,g,'CALIBRATION_ERROR',message=str(e))
            except Exception:
                self.emit(d,g,'CALIBRATION_ERROR',message='读不到罗盘，未应用校准。')
            finally:
                self.finish(d,g)
                self.compass_lock.release()
        threading.Thread(target=run,daemon=True).start()


    def solve(self,owner,d,g,q):
        if self.agent:
            # Preserve the original local, authorized Journey reader for explicit private questions.
            if d.get('private_lease') and self.journey_read:
                from journey_voice import question_kind
                if question_kind(q) in ('current','next','deadline','commitments','replans','guardian') and len(q)<=18 and not re.search(r'附近|游玩|比较|顺路|然后|再去|能去|出去',q):
                    return self.solve_legacy(owner,d,g,q)
            from xiaolu_bridge import run_turn
            return run_turn(self,owner,d,g,q)
        return self.solve_legacy(owner,d,g,q)

    def solve_legacy(self,owner,d,g,q):
        prev=d['previous']
        q=q.strip()
        if len(spoken_text(q))<2:
            return None
        if STOP.fullmatch(q):
            self.stop(owner)
            return None
        if self.journey_read:
            from journey_voice import question_kind, JourneyUnavailable
            if question_kind(q) is not None and d.get('private_lease'):
                try:
                    result=self.tool(d,g,'CityNexus · 已授权行程',lambda:self.journey_read(owner,q),
                        lambda _: '已读取真实行程和当前计划')
                except JourneyUnavailable as ex:return str(ex)
                if result:
                    self.emit(d,g,'JOURNEY_CONTEXT',message=result['text'],evidence=result['evidence'],journey_path=result['journey_path'])
                    return result['text']
        if WHERE_AM_I.fullmatch(re.sub(r'\s+','',q)):
            if not self.live_position:
                return '尚未连接定位。可以在替代屏点「授权手机定位」。'
            try:
                loc=self.tool(d,g,'定位 · 当前起点',lambda:self.live_position(owner),lambda x: '已收到近期定位：'+x['source'])
            except ValueError as ex:
                return str(ex)
            return loc['source']+'已定位，可以说「从当前位置去某地」。这里暂不播报详细地址。'
        category=nearby_category(q)
        if category:
            with self.mu:
                if not self.valid(d,g):return None
                if d.get('pending'):
                    d['pending']=None
                    d.pop('chosen',None)
                    self.emit(d,g,'PLACE_CHOICES_CLEARED',message='开始新的附近查询')
            if not self.nearby:return '附近地点查询需要开启高德地图。'
            try:
                found=self.tool(d,g,'高德地图 · 附近地点',lambda:self.nearby(category,owner),lambda h:f"{h['source']} · 返回 {len(h['places'])} 个地点")
                hits=found['places']
            except ValueError as ex:
                return str(ex)[:80]
            if not hits:return '附近暂未找到匹配的地点。'
            options=hits[:3]
            self.emit(d,g,'NEARBY_RESULTS',provider='高德地图',query=category,
                places=[{k:h.get(k) for k in ('name','area','locality','opening_hours_text')} for h in options],
                message='基于'+found['source'])
            return '附近找到了'+'、'.join(h['name'][:15] for h in options)+'。详细地址在屏幕上。'
        if DEVICE_DIRECTION.search(q):
            if not self.compass:return '罗盘还没接入这个会话，不能给出朝向。'
            c=self.tool(d,g,'QMC5883P',lambda:self.compass_status(owner),
                lambda x:'已读到磁场；' + ('已校准' if x.get('calibrated') else '未校准'))
            if not c.get('calibrated'):return '罗盘已读到，但还没校准，不能指路。'
            return '现在朝向约%d度。' % (c['heading'],)
        if ETA.fullmatch(q):
            if d.get('pending'):
                return '先确认屏幕上的地点，再计算时间。'
            if prev.get('time_min') is None:
                return '还没有路线，请先说出起点和目的地。'
            return '去%s，约%d分钟。' % (prev['destination'],prev['time_min'])
        if re.search(r'取消预约|修改预约|确认付款|改签|重排行程|重新安排|承诺|预约冲突',q):
            return '这是临时路线会话，不会改预约。请在已登录的 CityNexus 行程里查看或确认。'
        m=VOICE_CHOICE.fullmatch(q)
        if m:
            with self.mu:
                pending=d.get('pending')
                n='一二两三四五六七八九'.find(m[1])
                idx=int(m[1])-1 if n<0 else (n-1 if n>=2 else n)
                if not pending or not 0<=idx<len(pending['options']):
                    return '没有这个地点选项，请再说一次。'
                if not self.valid(d,g):return None
                d['chosen']={**pending['chosen'],pending['role']:pending['options'][idx]}
                d['pending']=None
                q=pending['query']
                self.emit(d,g,'PLACE_CHOSEN',message=f'已确认第 {idx+1} 个地点')
        elif d.get('pending'):
            with self.mu:
                if not self.valid(d,g):return None
                d['pending']=None
                self.emit(d,g,'PLACE_CHOICES_CLEARED',message='正在按新的说法查找')
        def model(inp):
            def chunk(text):
                if not self.valid(d,g):raise RuntimeError('cancelled')
                if text:self.emit(d,g,'MODEL_REASONING',message=text,provider='DeepSeek-Flash')
                else:self.emit(d,g,'MODEL_REASONING_EMPTY',provider='DeepSeek-Flash')
            call=(lambda:self.model(inp,on_reasoning=chunk)) if d.get('show_reasoning') else (lambda:self.model(inp))
            return self.tool(d,g,'DeepSeek-Flash · 意图提取',call,
                lambda x:'已读取请求中的地点和方式')
        try:intent=speech_intent(q,model,prev)
        except ModelUnavailable as ex:
            return STATUS_MESSAGES[ex.code]
        except Exception:
            return '没有读出起点和目的地。你可以说「从某地到某地」。'
        explicit_current=bool(CURRENT_QUERY.search(spoken_text(q))) or intent.get('origin') in CURRENT_PLACES
        if explicit_current:
            intent['origin']='当前位置'
        selected_mode=intent.get('mode') or prev.get('mode') or d.get('preferred_mode') or 'walk'
        self.emit(d,g,'ROUTE_INTENT',message=' · '.join((
            '起点：'+(intent.get('origin') or prev.get('origin') or '未指定'),
            '目的地：'+(intent.get('destination') or prev.get('destination') or '未指定'),
            '方式：'+{'walk':'步行','drive':'驾车','transit':'公交／地铁','unsupported':'暂不支持'}.get(selected_mode,'步行'))))

        if intent.get('mode')=='unsupported':return '这个入口暂不支持你指定的出行方式。'
        origin=intent.get('origin') or prev.get('origin')
        dest=intent.get('destination') or prev.get('destination')
        if not origin or not dest:
            missing='origin' if not origin else 'destination'
            with self.mu:
                if self.valid(d,g):d['previous']={'origin':origin,'destination':dest,'waiting':missing,'mode':selected_mode}
            if origin=='当前位置':return '好，从当前位置出发。你要去哪儿？'
            if dest:return f'目的地记为「{dest}」。你可以说「从这里出发」，或说一个起点。'
            return '你要去哪儿？可以先说目的地。'
        mode=selected_mode
        with self.mu:
            if not self.valid(d,g):return None
            d['previous']={'origin':origin,'destination':dest,'mode':mode}
        if mode=='transit' and not self.map_city:return '公交和地铁路线需要开启高德地图。'
        with self.mu:
            chosen=d.pop("chosen",{})
        out={}
        order=(('destination',dest),('origin',origin)) if origin=='当前位置' else (('origin',origin),('destination',dest))
        for k,v in order:
            if k=='origin' and v=='当前位置':
                if not self.live_position:
                    return '尚未连接定位。请先说出发地。'
                try:
                    loc=self.tool(d,g,'定位 · 当前起点',lambda:self.live_position(owner),
                        lambda x: '采用'+x['source']+'作为起点')
                    out[k]=loc['key']
                except ValueError as ex:
                    with self.mu:
                        if self.valid(d,g):
                            d['previous'].update(waiting='origin',destination=chosen.get('destination',{}).get('name') or dest)
                    return str(ex)
                continue
            if k in chosen:
                out[k]=chosen[k]['key']
                continue
            try:
                hits=self.tool(d,g,self.search_provider+' · '+('起点' if k=='origin' else '目的地'),
                    lambda:self.lookup(v,owner),lambda h:f'返回 {len(h)} 个地点')
            except ValueError as ex:
                if self.map_city:return str(ex)[:80]
                raise
            matched=[h for h in hits if exact_place(v,h)]
            if self.map_city and not matched and SCHOOL_FRAGMENT.search(v):
                stem=re.sub(r'(?:示范|师范|大学|学院|学校|院)$','',v)
                alternative=re.sub(r'示范(?=$|大学|学院|学校|校区)','师范',v) if '示范' in v else stem
                if len(alternative)>=6 and alternative!=v:
                    extra=self.tool(d,g,'高德地图 · 地名复查',
                        lambda:self.lookup(alternative,owner),lambda h:f'返回 {len(h)} 个地点')
                    possible=[h for h in extra if re.search('大学|学院|学校|职业技术师范',h['name'])]
                    hits=possible or hits or extra
            if not self.map_city and not matched and ' ' not in v and len(v)>=4:
                alternative=v[:2]+' '+v[2:]
                extra=self.tool(d,g,'Photon · 地名复查',lambda:self.lookup(alternative,owner),
                    lambda h:f'返回 {len(h)} 个地点')
                hits=extra or hits
                matched=[h for h in hits if exact_place(v,h)]
            if len(matched)!=1:
                options=matched or hits
                if options:
                    decision=secrets.token_hex(6)
                    with self.mu:
                        if not self.valid(d,g):return None
                        d['pending']={'role':k,'options':options,'query':f'从{origin}去{dest}','chosen':chosen,'decision':decision}
                    self.emit(d,g,'TASK_NEEDS_DECISION',message='需要确认地点：'+v,decision=decision,
                        options=[(h['area']+' '+h['name']+' '+h.get('locality','')).strip() for h in options])
                return '我在屏幕列了相近地点。说「第几个」就可以确认。' if options else '没找到「'+v+'」。我保留另一端，你可以补充完整地名。'
            chosen[k]=matched[0]
            out[k]=matched[0]['key']
        try:
            p=self.tool(d,g,self.route_provider+' · 路线计算',lambda:self.plan({**out,'mode':mode},owner),
                lambda x:'找到 %d 分钟的路线' % x['time_min'])
        except ValueError as ex:
            if self.map_city:return str(ex)[:80]
            raise
        with self.mu:
            if not self.valid(d,g):return None
            d['previous']={'origin':origin,'destination':p['destination'],'mode':mode,
                'time_min':p['time_min']}
        self.emit(d,g,'ROUTE',destination=p['destination'],minutes=p['time_min'],meters=p['meters'],
            provider=p.get('provider') or self.map_label,steps=p.get('steps',[])[:20],
            message='实时地图 · 临时路线，不改原行程')
        return '去%s，%s约%d分钟。' % (p['destination'][:20],{'walk':'步行','drive':'驾车','transit':'公共交通'}[mode],p['time_min'])

    def run(self,owner,d,g,source,samples,query):
        try:
            if not self.valid(d,g):return
            asr_ms=None
            if query is None:
                self.emit(d,g,'TRANSCRIBING',source=source,message='离线转写，显示最终字幕')
                start=time.monotonic()
                query=self.stt(samples)
                asr_ms=round((time.monotonic()-start)*1000)
                if not query:
                    self.emit(d,g,'ERROR',message='没有识别到清晰语音，请再说一次')
                    if source==DEVICE:self.stop(owner)
                    return
                query=query[:100]
            self.emit(d,g,'USER_TRANSCRIPT',source=source,message=query,ms=asr_ms)
            self.emit(d,g,'AGENT_WORKING',message='正在理解行程请求')
            status=None
            lookup_done=threading.Event()
            if source==DEVICE and self.speak and not d["muted"] and not STOP.fullmatch(query):
                def announce():
                    if not lookup_done.is_set() and self.valid(d,g):
                        self.audio(d,g,'我正在查询，请稍等。',progress=True)
                status=threading.Timer(SPOKEN_PROGRESS_DELAY,announce)
                status.daemon=True
                status.start()
            try:
                result=self.solve(owner,d,g,query)
            finally:
                lookup_done.set()
                if status:
                    status.cancel()
                    status.join()
            if result and self.valid(d,g):
                if isinstance(result,dict):
                    english=result.get('speech_en') if getattr(self,'speak_english',None) else None
                    english_display=result.get('answer_en') if getattr(self,'speak_english',None) else None
                    display=english_display or english
                    answer=result['answer']+(("\nEnglish: "+display) if display else "")
                    extras={'replay_text':result['speech']} if display else {}
                    if english_display:extras.update(answer_zh=result['answer'],answer_en=english_display)
                    self.emit(d,g,'ASSISTANT_TEXT',message=answer,final=True,**extras)
                    if source!=CHAT_SOURCE and self.speak and not d['muted']:
                        # Full answer on screen; short independent speech segments preserve the existing 8s board format.
                        speech=result['speech']
                        if english:
                            from demo_bilingual import chinese_phrases
                            parts=chinese_phrases(speech)
                        else:parts=(speech[i:i+24] for i in range(0,len(speech),24))
                        for part in parts:
                            if not self.valid(d,g):break
                            self.audio(d,g,part,publish=False)
                        if english and self.valid(d,g):
                            self.audio(d,g,english,publish=False,english=True)
                elif source==CHAT_SOURCE:self.emit(d,g,'ASSISTANT_TEXT',message=result,final=True)
                else:self.audio(d,g,result)
            return bool(result) and (source==DEVICE or not d['pending'])
        except Exception:
            self.emit(d,g,'ERROR',message='本轮没有得到可用结果，可换个说法或重试')
        finally:self.finish(d,g,typed=source==CHAT_SOURCE)
