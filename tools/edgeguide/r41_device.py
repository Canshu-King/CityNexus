"""Exclusive COM owner for R4.1; actual PIC wake events and mic/compass RPC."""
import base64
import json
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
        if self.usb_baud not in (115200,230400,460800,921600):
            raise ValueError('unsupported USB baud')
        self.last_record_metrics=None
        self.lock=threading.RLock()
        self.s=None
        self.on_wake=None
        self.pending_wake=False
        self.wake_ids=[]
        self.next_retry=0
        self.lines=SerialLines()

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
        self.s=s
        return s

    def close(self):
        if self.s:self.s.close()
        self.s=None
        self.lines.reset()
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
        with self.lock:
            key=secrets.token_hex(6)
            self.last_record_metrics=None
            t0=time.monotonic()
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
                ready_at=time.monotonic()
                data=bytearray()
                chunks=0
                while valid() and len(data)<n:
                    msg=self.get('record_chunk','record_chunk',id=key,offset=len(data))
                    part=base64.b64decode(msg['data_b64'],validate=True)
                    if msg.get('offset')!=len(data) or not 0<len(part)<=768 or msg.get('bytes')!=len(part) or len(data)+len(part)>n:
                        raise RuntimeError('录音块偏移、长度不一致')
                    data.extend(part)
                    chunks+=1
                if len(data)!=n or not valid():return None
                done=time.monotonic()
                self.last_record_metrics={'usb_baud':self.usb_baud,'bytes':n,'chunks':chunks,'record_ready_ms':round((ready_at-t0)*1000),'download_ms':round((done-ready_at)*1000),'total_ms':round((done-t0)*1000)}
                return [a[0]/32768 for a in struct.iter_unpack('<h',data)]
            finally:
                try:self.send(json.dumps({'v':1,'type':'record_release','id':key}))
                except Exception:pass

    def play(self,data,h,began,valid):
        with self.lock:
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
