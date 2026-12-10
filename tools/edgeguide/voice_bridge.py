"""Local-only EdgeGuide speech: synthesize a genuine route summary, then play it on ESP32."""
import json
import os
import subprocess
import tempfile
import threading
import time
import wave
from pathlib import Path

import sys
_serial_path = os.environ.get('EDGEGUIDE_SERIAL_PATH')
if _serial_path: sys.path.append(_serial_path)
import serial

LOCK = threading.Lock()

def announcement(plan):
    dest = ' '.join(plan['destination'].split())[:23]
    if plan['has_deadline']:
        from datetime import datetime
        due = datetime.fromisoformat(plan['leave_at'])
        return f"去{dest}，最晚{due.hour}点{due.minute:02d}分出发。"
    mode = {'walk':'步行','drive':'驾车','transit':'公共交通'}[plan['mode']]
    return f"去{dest}，{mode}约{int(plan['time_min'])}分钟。"

class SpeechTooLong(RuntimeError):
    pass


def synthesize_windows(text, *, english=False):
    with tempfile.TemporaryDirectory(prefix="edgeguide-voice-") as d:
        wav = Path(d)/'route.wav'
        child_env = {**os.environ, 'EG_TEXT': text, 'EG_WAV': str(wav), 'EG_LANG': 'en-US' if english else 'zh-CN'}
        script = """$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Speech
$s=[System.Speech.Synthesis.SpeechSynthesizer]::new()
try {
  if ($env:EG_LANG -eq 'en-US') { $s.SelectVoice('Microsoft Zira Desktop') }
  else { $s.SelectVoice('Microsoft Huihui Desktop') }
  $s.Rate=1
  $fmt=[System.Speech.AudioFormat.SpeechAudioFormatInfo]::new(8000,[System.Speech.AudioFormat.AudioBitsPerSample]::Eight,[System.Speech.AudioFormat.AudioChannel]::Mono)
  $s.SetOutputToWaveFile($env:EG_WAV,$fmt)
  $s.Speak($env:EG_TEXT)
} finally { $s.Dispose() }
"""
        r=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',script],
            env=child_env, capture_output=True,timeout=16,creationflags=subprocess.CREATE_NO_WINDOW)
        if r.returncode: raise RuntimeError('Windows 中文语音合成失败')
        with wave.open(str(wav),'rb') as w:
            if (w.getframerate(),w.getsampwidth(),w.getnchannels())!=(8000,1,1):
                raise RuntimeError('语音格式不是 8 kHz 单声道 U8')
            n=w.getnframes()
            if not n: raise RuntimeError('语音引擎返回空音频')
            if n>64000: raise SpeechTooLong('播报超过 8 秒')
            return w.readframes(n)

def synthesize_with_info(text):
    from tts_provider import synthesize as render
    return render(text,synthesize_windows)


def synthesize(text):
    # Preserve existing callers and board wire format.
    return synthesize_with_info(text).data


def playback(data,port,began=None,valid=lambda:True,device=None):
    h=2166136261
    for n in data: h=((h^n)*16777619)&0xffffffff
    if device:
        return device.play(data,h,began,valid)
    s=serial.Serial(None,115200,timeout=.2,write_timeout=2)
    s.port=port;s.dtr=False;s.rts=False
    s.open()
    def expect(want,seconds=3):
        until=time.monotonic()+seconds
        while time.monotonic()<until:
            line=s.readline().decode('ascii','replace').strip()
            if line==want:return
            if line.startswith('VOICE '):raise RuntimeError('板端返回：'+line)
        raise RuntimeError('板端未确认 '+want)
    def send(line):
        s.write(line.encode('ascii')+b'\n')
        s.flush()
    try:
        time.sleep(.25);s.reset_input_buffer()
        send('VOICE?');expect('VOICE 1 PCM_U8_8KHZ')
        send(f'VOICE BEGIN {len(data)} {h:08x}');expect('VOICE READY')
        for i in range(0,len(data),300):
            chunk=data[i:i+300]
            send('VOICE DATA '+chunk.hex());expect(f'VOICE GOT {i+len(chunk)}')
        if not valid():return
        send('VOICE PLAY')
        expect(f'VOICE PLAYING {len(data)}')
        if began:began()
        expect('VOICE DONE ESP_OK',len(data)/8000+3)
        return {'samples':len(data),'elapsed_audio_s':round(len(data)/8000,2),'board':'VOICE DONE ESP_OK'}
    finally:s.close()

def speak(plan,port):
    if not LOCK.acquire(blocking=False):raise ValueError('已有播报在进行')
    try:
        phrase=announcement(plan)
        clip=synthesize_with_info(phrase)
        return {'text':phrase, 'tts':clip.info(), **playback(clip.data,port)}
    except serial.SerialException as ex:
        raise RuntimeError('板子未连接或串口正在被占用') from ex
    finally:LOCK.release()
