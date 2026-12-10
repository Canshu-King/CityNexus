"""Exclusive COM owner for R4.1; actual PIC wake events and mic/compass RPC."""
import base64
import json
import secrets
import struct
import threading
import time

from voice_bridge import serial

class DeviceIO:
    def __init__(self,port):
        self.port=port
        self.lock=threading.RLock()
        self.io_turn=threading.Lock()
        self.s=None
        self.on_wake=None
        self.pending_wake=False
        self.wake_ids=[]
        self.next_retry=0

    def connect(self):
        if self.s and self.s.is_open:return self.s
        if time.monotonic()<self.next_retry:raise RuntimeError('设备正在重连')
        s=serial.Serial(None,115200,timeout=.1,write_timeout=2)
        s.port=self.port;s.dtr=False;s.rts=False
        try:s.open()
        except serial.SerialException:
            self.next_retry=time.monotonic()+3
            raise
        self.s=s
        return s

    def close(self):
        if self.s:self.s.close()
        self.s=None
        self.next_retry=time.monotonic()+1

    def line(self):
        raw=self.connect().readline(2500)
        if not raw:return '',None
        text=raw.decode('utf8','replace').strip()
        if not text.startswith('{'):return text,None
        try:p=json.loads(text)
        except ValueError:return '',None
        if p.get('v')!=1:return '',None
        if p.get('type')=='event' and p.get('action')=='WAKE' and p.get('source')=='pic':
            key=p.get('id')
            if key and key not in self.wake_ids:
                self.wake_ids=(self.wake_ids+[key])[-32:]
                self.pending_wake=True
            return '',None
        return text,p

    def start(self,callback):
        self.on_wake=callback
        threading.Thread(target=self.listen,daemon=True).start()

    def listen(self):
        while True:
            wake=False
            try:
                with self.lock:
                    try:
                        self.line()
                        if self.pending_wake:
                            self.pending_wake=False
                            wake=True
                    except (OSError,serial.SerialException):
                        self.close()
            except RuntimeError:time.sleep(.25)
            if wake and self.on_wake:
                try:self.on_wake('PIC K1 长按')
                except Exception:pass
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
                while valid() and len(data)<n:
                    msg=self.get('record_chunk','record_chunk',id=key,offset=len(data))
                    part=base64.b64decode(msg['data_b64'],validate=True)
                    if msg.get('offset')!=len(data) or not 0<len(part)<=768 or msg.get('bytes')!=len(part) or len(data)+len(part)>n:
                        raise RuntimeError('录音块偏移、长度不一致')
                    data.extend(part)
                if len(data)!=n or not valid():return None
                return [a[0]/32768 for a in struct.iter_unpack('<h',data)]
            finally:
                try:self.send(json.dumps({'v':1,'type':'record_release','id':key}))
                except Exception:pass

    def keyword_ready(self):
        with self.lock:
            return self.get('get_capabilities','capabilities').get('board_vad') is True

    def record_keyword(self,valid):
        with self.io_turn:
            if not valid():return None
            key=secrets.token_hex(6)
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
                data=bytearray()
                while valid() and len(data)<n:
                    block=rpc('record_chunk','record_chunk',offset=len(data))
                    b=base64.b64decode(block['data_b64'],validate=True)
                    if block.get('offset')!=len(data) or block.get('bytes')!=len(b) or not 0<len(b)<=768 or len(data)+len(b)>n:
                        raise RuntimeError('待机音频块无效')
                    data.extend(b)
                if len(data)!=n or not valid():return None
                return [v/32768 for (v,) in struct.iter_unpack('<h',data) for _ in range(2)]
            finally:
                try:
                    rpc('record_release','record_released')
                    # release marks an in-flight I2S read cancelled; let it actually unwind before playback.
                    for _ in range(6):
                        if rpc('record_status','record_status').get('state')!='recording':break
                        time.sleep(.045)
                except Exception:pass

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
