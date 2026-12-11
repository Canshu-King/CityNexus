"""Exclusive COM owner for R4.1; actual PIC wake events and mic/compass RPC."""
import base64
import json
import queue
import math
import os
import secrets
import struct
import threading
import time

from voice_bridge import serial
from serial_lines import SerialLines

class DeviceIO:
    def __init__(self,port):
        self.port=port
        self.usb_baud=int(os.environ.get('EDGEGUIDE_R42_USB_BAUD','115200'))
        if self.usb_baud not in (115200,230400,460800,921600):raise ValueError('unsupported USB baud')
        self.lines=SerialLines()
        self.capabilities=None
        self.last_keyword_metrics=None
        self.last_gnss=(0.0,"offline")
        self.last_keys=(0.0,False,False,False)
        self.last_pic=(0.0,False,'PIC_WAIT',0)
        self.lock=threading.RLock()
        self.io_turn=threading.Lock()
        self.s=None
        self.on_wake=None
        self.button_callback=None
        self.key_events=queue.Queue(maxsize=32)
        self.key_overflow=False
        self.wake_ids=[]
        self.next_retry=0

    def connect(self):
        if self.s and self.s.is_open:return self.s
        if time.monotonic()<self.next_retry:raise RuntimeError('设备正在重连')
        s=serial.Serial(None,self.usb_baud,timeout=.1,write_timeout=2)
        s.port=self.port;s.dtr=False;s.rts=False
        try:s.open()
        except serial.SerialException:
            self.next_retry=time.monotonic()+3
            raise
        self.lines.reset()
        self.capabilities=None
        self.s=s
        return s

    def close(self):
        if self.s:self.s.close()
        self.s=None
        self.lines.reset()
        self.capabilities=None
        self.last_gnss=(0.0,"offline")
        self.last_keys=(0.0,False,False,False)
        self.last_pic=(0.0,False,'PIC_WAIT',0)
        self.key_overflow=False
        while True:
            try:self.key_events.get_nowait()
            except queue.Empty:break
        self.next_retry=time.monotonic()+1

    def line(self):
        s=self.connect()
        raw=self.lines.feed(s.readline(2500))
        if raw is None:return '',None
        text=raw.decode('utf8','replace').strip()
        if not text.startswith('{'):return text,None
        try:p=json.loads(text)
        except ValueError:return '',None
        if not isinstance(p,dict) or p.get('v')!=1:return '',None
        if p.get('type')=='gps_status':
            state=p.get('state')
            if state in ('fixed','acquiring','no_data','uart_error'):
                self.last_gnss=(time.monotonic(),state)
            return '',None
        if p.get('type')=='key_state':
            self.last_keys=(time.monotonic(),p.get('ready') is True,p.get('matrix') is True,p.get('overflow') is True)
            return '',None
        if p.get('type')=='status' and type(p.get('pic_online')) is bool:
            mode=p.get('mode')
            if mode in ('PIC_WAIT','RESYNC_REQUIRED','DEPART_NOW','JOURNEY'):
                self.last_pic=(time.monotonic(),p['pic_online'],mode,1 if p.get('alarm')==1 else 0)
        from terminal_control import KEY_ACTIONS
        pair=(p.get('source'),p.get('action'))
        if p.get('type')=='event' and (pair in (('pic','WAKE'),('ec11','PRESS')) or
                (pair[0]=='pic' and isinstance(pair[1],str) and pair[1] in KEY_ACTIONS)):
            key=p.get('id')
            if isinstance(key,str) and 1<=len(key)<=80 and key not in self.wake_ids:
                self.wake_ids=(self.wake_ids+[key])[-32:]
                try:self.key_events.put_nowait((time.monotonic(),*pair))
                except queue.Full:self.key_overflow=True
            return '',None
        return text,p

    def start(self,callback,button_callback=None):
        self.on_wake=callback
        self.button_callback=button_callback
        threading.Thread(target=self.dispatch_keys,daemon=True).start()
        threading.Thread(target=self.listen,daemon=True).start()

    def dispatch_keys(self):
        # Do not hold the serial lock while calling Dialogue. Events decoded
        # inside recording RPCs can still be dispatched immediately.
        while True:
            seen,source,action=self.key_events.get()
            if time.monotonic()-seen>10:continue
            try:
                if (source,action)==('pic','WAKE') and self.on_wake:self.on_wake('PIC K1 长按')
                elif self.button_callback:self.button_callback(source,action)
            except Exception:pass

    def listen(self):
        while True:
            try:
                with self.lock:
                    try:self.line()
                    except (OSError,serial.SerialException):self.close()
            except RuntimeError:time.sleep(.25)
            time.sleep(.015)

    def send(self,data):
        s=self.connect()
        s.write(data.encode('ascii')+b'\n');s.flush()

    def get(self,t,expect,timeout=2,**kwargs):
        key=kwargs.pop('id',None) or secrets.token_hex(6)
        self.send(json.dumps({'v':1,'type':t,'id':key,**kwargs},separators=(',',':')))
        until=time.monotonic()+timeout
        while time.monotonic()<until:
            _,p=self.line()
            if p and p.get('id')==key and p.get('type')==expect:
                if p.get('ok') is False:raise RuntimeError(str(p.get('code','设备拒绝')))
                return p
        raise RuntimeError('设备未响应 '+t)

    def terminal_state(self):
        now=time.monotonic()
        t,keys,matrix,overflow=self.last_keys
        pt,online,mode,alarm=self.last_pic
        fresh=now-t<=5 and keys
        return {'keys':fresh,'matrix':fresh and matrix,'key_overflow':self.key_overflow or (fresh and overflow),'pic_online':now-pt<=5 and online,
                'pic_mode':mode if now-pt<=5 and online else 'PIC_WAIT','alarm':alarm if now-pt<=5 and online else 0}

    def gnss_state(self):
        seen,state=self.last_gnss
        return state if time.monotonic()-seen<=5 else 'offline'

    def gnss(self):
        if self.gnss_state()!='fixed':return None
        if not self.lock.acquire(timeout=.35):return None
        try:
            msg=self.get('get_gps','gps',timeout=.7)
        except (OSError,RuntimeError):
            return None
        finally:
            self.lock.release()
        lat,lon,age=msg.get('lat'),msg.get('lon'),msg.get('age_ms')
        if (msg.get('state')!='fixed' or msg.get('crs')!='WGS84' or type(age) is not int or not 0<=age<5000 or
                type(lat) not in (float,int) or type(lon) not in (float,int) or
                not math.isfinite(lat) or not math.isfinite(lon) or not -90<=lat<=90 or not -180<=lon<=180):
            return None
        return {'lat':lat,'lon':lon,'valid_s':(5000-age)/1000}

    def arm(self):
        with self.lock:
            return self.get("wake_enable","wake_enabled",enabled=True)

    def compass(self):
        with self.lock:
            p=self.get('get_compass','compass')
            return {**p,'heading':p.get('heading_deg')}

    def record(self,valid):
        with self.io_turn,self.lock:
            key=secrets.token_hex(6)
            try:
                self.get('record_start','record_started',id=key,ms=4000)
                end=time.monotonic()+6
                while valid() and time.monotonic()<end:
                    state=self.get('record_status','record_status',id=key)
                    if state.get('state')=='ready':break
                    if state.get('state')=='error':raise RuntimeError('录音失败')
                    time.sleep(.15)
                else:return None
                n=state.get('bytes')
                if state.get('rate')!=16000 or state.get('format')!='pcm_s16le' or not isinstance(n,int) or not 8000<=n<=128000 or n%2:
                    raise RuntimeError('录音规格无效')
                data=bytearray()
                limit=self.chunk_limit()
                while valid() and len(data)<n:
                    msg=self.get('record_chunk','record_chunk',id=key,offset=len(data),limit=limit)
                    part=base64.b64decode(msg['data_b64'],validate=True)
                    if msg.get('offset')!=len(data) or not 0<len(part)<=limit or msg.get('bytes')!=len(part) or len(data)+len(part)>n:
                        raise RuntimeError('录音块偏移、长度不一致')
                    data.extend(part)
                if len(data)!=n or not valid():return None
                return [a[0]/32768 for a in struct.iter_unpack('<h',data)]
            finally:
                try:self.send(json.dumps({'v':1,'type':'record_release','id':key}))
                except Exception:pass

    def get_caps(self):
        with self.lock:
            self.connect()
            if self.capabilities is None:
                self.capabilities=self.get('get_capabilities','capabilities')
            return self.capabilities

    def chunk_limit(self):
        caps=self.get_caps()
        return 1536 if caps.get('record_chunk_max')==1536 else 768

    def record_toggle(self,valid,stopped,started,finished):
        with self.io_turn:
            if not valid():return None
            if self.get_caps().get('record_stop') is not True:
                raise RuntimeError('ESP32 尚不支持 K1 停止录音')
            key=secrets.token_hex(6)
            def rpc(kind,want,**kw):
                with self.lock:return self.get(kind,want,id=key,**kw)
            try:
                rpc('record_start','record_started',ms=8000,manual=True)
                started()
                deadline=time.monotonic()+10
                stop_sent=False
                while valid() and time.monotonic()<deadline:
                    if stopped.is_set() and not stop_sent:
                        # The recording may have just reached its limit; read status after the stop request.
                        rpc('record_stop','record_stopped')
                        stop_sent=True
                    v=rpc('record_status','record_status')
                    if v.get('state')=='ready':break
                    if v.get('state')=='error':
                        if v.get('code')=='MIC_CAPTURE_TOO_SHORT':return None
                        raise RuntimeError(v.get('code','板载录音失败'))
                    time.sleep(.04)
                else:return None
                finished()
                n=v.get('bytes')
                if v.get('rate')!=8000 or v.get('format')!='pcm_s16le' or type(n) is not int or not 4000<=n<=128000 or n%2:
                    raise RuntimeError('按键录音格式无效')
                data=bytearray()
                limit=self.chunk_limit()
                while valid() and len(data)<n:
                    block=rpc('record_chunk','record_chunk',offset=len(data),limit=limit)
                    part=base64.b64decode(block['data_b64'],validate=True)
                    if block.get('offset')!=len(data) or block.get('bytes')!=len(part) or not 0<len(part)<=limit or len(data)+len(part)>n:
                        raise RuntimeError('按键录音块无效')
                    data.extend(part)
                if len(data)!=n or not valid():return None
                return [v/32768 for (v,) in struct.iter_unpack('<h',data) for _ in range(2)]
            finally:
                try:rpc('record_release','record_released')
                except Exception:pass

    def keyword_ready(self):
        return self.get_caps().get('board_vad') is True

    def record_keyword(self,valid):
        with self.io_turn:
            if not valid():return None
            key=secrets.token_hex(6)
            self.last_keyword_metrics=None
            started=time.monotonic()
            limit=self.chunk_limit()
            def rpc(kind,want,**kw):
                with self.lock:return self.get(kind,want,id=key,**kw)
            try:
                rpc('record_start','record_started',ms=2600,vad=True)
                deadline=time.monotonic()+16
                while valid() and time.monotonic()<deadline:
                    v=rpc('record_status','record_status')
                    if v.get('state')=='ready':break
                    if v.get('state')=='error':
                        if v.get('code')=='WAKE_NO_SPEECH':return None
                        raise RuntimeError(v.get('code','板载采样不可用'))
                    time.sleep(.15)
                else:return None
                n=v.get('bytes')
                if v.get('rate')!=8000 or v.get('format')!='pcm_s16le' or type(n) is not int or not 2400<=n<=41600 or n%2:
                    raise RuntimeError('板载待机音频格式无效')
                ready_at=time.monotonic()
                data=bytearray();chunks=0
                while valid() and len(data)<n:
                    block=rpc('record_chunk','record_chunk',offset=len(data),limit=limit)
                    b=base64.b64decode(block['data_b64'],validate=True)
                    if block.get('offset')!=len(data) or block.get('bytes')!=len(b) or not 0<len(b)<=limit or len(data)+len(b)>n:
                        raise RuntimeError('待机音频块无效')
                    data.extend(b);chunks+=1
                if len(data)!=n or not valid():return None
                done=time.monotonic()
                self.last_keyword_metrics={'usb_baud':self.usb_baud,'bytes':n,'chunks':chunks,'wait_capture_ms':round((ready_at-started)*1000),'download_ms':round((done-ready_at)*1000)}
                return [v/32768 for (v,) in struct.iter_unpack('<h',data) for _ in range(2)]
            finally:
                try:
                    rpc('record_release','record_released')
                    # release marks an in-flight I2S read cancelled; let it actually unwind before playback.
                    for _ in range(6):
                        if rpc('record_status','record_status').get('state')!='recording':break
                        time.sleep(.045)
                except Exception:pass

    def _expect_voice(self,wanted,timeout=3):
        until=time.monotonic()+timeout
        while time.monotonic()<until:
            txt,_=self.line()
            if txt==wanted:return
            if txt.startswith('VOICE '):raise RuntimeError(txt)
        raise RuntimeError('板端未确认音频操作')

    def _upload(self,data,h,valid):
        if not valid():return False
        self.send(f'VOICE BEGIN {len(data)} {h:08x}')
        self._expect_voice('VOICE READY')
        for i in range(0,len(data),600):
            if not valid():return False
            chunk=data[i:i+600]
            self.send('VOICE DATA '+chunk.hex())
            self._expect_voice(f'VOICE GOT {i+len(chunk)}')
        return valid()

    def preload_greeting(self,data,h,valid=lambda:True):
        if not 0<len(data)<=24000 or not valid():return False
        with self.io_turn,self.lock:
            if self.get_caps().get('greeting_cache') is not True or not valid():return False
            committed=False
            try:
                if not self._upload(data,h,valid):return False
                if not valid():return False
                self.send('VOICE CACHE')
                self._expect_voice(f'VOICE CACHE {len(data)} {h:08x}')
                committed=True
                return True
            finally:
                if not committed:
                    try:
                        self.send('VOICE ABORT')
                        self._expect_voice('VOICE ABORTED')
                    except Exception:pass

    def play_greeting(self,data,h,began,valid):
        # False means no playback was initiated: safe to use the old upload path.
        # Once GREET is sent, any failure propagates, preventing duplicate speech.
        with self.io_turn,self.lock:
            if not valid():return None
            if self.get_caps().get('greeting_cache') is not True:return False
            self.send('VOICE CACHE?')
            until=time.monotonic()+2
            match=False
            while time.monotonic()<until:
                txt,_=self.line()
                if txt.startswith('VOICE CACHE '):
                    match=txt==f'VOICE CACHE {len(data)} {h:08x}'
                    break
                if txt.startswith('VOICE '):raise RuntimeError(txt)
            if not match:return False
            if not valid():return None
            self.send('VOICE GREET')
            self._expect_voice(f'VOICE PLAYING {len(data)}')
            if began:began()
            self._expect_voice('VOICE DONE ESP_OK',len(data)/8000+3)
            return {'samples':len(data),'elapsed_audio_s':round(len(data)/8000,2),'board':'VOICE DONE ESP_OK','cached':True}

    def play(self,data,h,began,valid):
        with self.io_turn,self.lock:
            def expect(wanted,timeout=3):
                until=time.monotonic()+timeout
                while time.monotonic()<until:
                    txt,_=self.line()
                    if txt==wanted:return
                    if txt.startswith('VOICE '):raise RuntimeError(txt)
                raise RuntimeError('板端未确认音频操作')
            self.send('VOICE?');expect('VOICE 1 PCM_U8_8KHZ')
            self.send(f'VOICE BEGIN {len(data)} {h:08x}');expect('VOICE READY')
            for i in range(0,len(data),300):
                if not valid():return
                chunk=data[i:i+300]
                self.send('VOICE DATA '+chunk.hex());expect(f'VOICE GOT {i+len(chunk)}')
            if not valid():return
            self.send('VOICE PLAY');expect(f'VOICE PLAYING {len(data)}')
            if began:began()
            expect('VOICE DONE ESP_OK',len(data)/8000+3)
            return {'samples':len(data),'elapsed_audio_s':round(len(data)/8000,2),'board':'VOICE DONE ESP_OK'}
