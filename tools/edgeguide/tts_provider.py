"""Natural speech engines with explicit network opt-in and legacy board PCM output.

No microphones, hardware access or downloads here. Keep the existing U8/8kHz
wire format until a separately tested firmware protocol supports higher quality.
"""
import asyncio
from dataclasses import dataclass
import json
import os
import re
import shutil
import subprocess
import time
import urllib.request
import wave
from io import BytesIO

MAX_SECONDS = 8
MAX_TEXT = 200
MAX_WAV = 2_000_000
QWEN_VOICES = {"Serena", "Vivian", "Uncle_Fu", "Dylan", "Eric"}
EDGE_VOICES = {"zh-CN-XiaoxiaoNeural", "zh-CN-XiaoyiNeural", "zh-CN-YunxiNeural", "zh-CN-YunyangNeural"}
STYLE = {
    "greeting": "像年轻的旅行伙伴一样自然亲切地问候，语速适中，轻松，不夸张。",
    "progress": "轻声自然地告知正在处理，简短、平静。",
    "warning": "语气认真而温和，清楚说出时间和风险，不惊慌。",
    "normal": "自然口语，温暖清晰，适当停顿，像在与朋友面对面聊天。",
}
GREETING = "小路在。你想去哪儿？"
AUDITION_TEXTS = (
    GREETING,
    "嗯，我帮你看看附近有什么好玩的。",
    "等等，你下午还有预约，现在出发可能来不及。",
    "找到啦！我们可以走这条路线。",
)

@dataclass(frozen=True)
class Settings:
    engine: str = "windows"
    voice: str = ""
    allow_network: bool = False
    fallback_windows: bool = True
    ffmpeg: str = "ffmpeg"
    qwen_port: int = 8771
    qwen_key: str = ""
    timeout: int = 25

    @classmethod
    def from_env(cls):
        engine = os.environ.get("EDGEGUIDE_TTS_ENGINE", "windows").lower()
        port = int(os.environ.get("EDGEGUIDE_QWEN_PORT", "8771"))
        timeout = int(os.environ.get("EDGEGUIDE_TTS_TIMEOUT", "25"))
        return cls(engine, os.environ.get("EDGEGUIDE_TTS_VOICE", ""),
                   os.environ.get("EDGEGUIDE_TTS_ALLOW_NETWORK") == "1",
                   os.environ.get("EDGEGUIDE_TTS_FALLBACK", "windows") == "windows",
                   os.environ.get("EDGEGUIDE_TTS_FFMPEG", "ffmpeg"), port,
                   os.environ.get("EDGEGUIDE_QWEN_KEY", ""), timeout)

    def validate(self):
        if self.engine not in ("windows", "edge", "qwen"):
            raise ValueError("unsupported TTS engine")
        if not 1024 <= self.qwen_port <= 65535 or not 3 <= self.timeout <= 120:
            raise ValueError("invalid TTS port or timeout")
        if self.engine == "edge":
            if not self.allow_network:
                raise ValueError("online TTS requires explicit network consent")
            if self.selected_voice not in EDGE_VOICES:
                raise ValueError("unsupported Edge voice")
        if self.engine == "qwen":
            if self.selected_voice not in QWEN_VOICES:
                raise ValueError("unsupported Qwen voice")
            if not re.fullmatch(r"[A-Za-z0-9_-]{24,128}", self.qwen_key):
                raise ValueError("local Qwen service key missing or invalid")
        if self.engine == "windows" and self.voice:
            raise ValueError("Windows fallback uses the existing Huihui voice")

    @property
    def selected_voice(self):
        return self.voice or {"qwen": "Serena", "edge": "zh-CN-XiaoxiaoNeural",
                              "windows": "Microsoft Huihui Desktop"}[self.engine]


@dataclass(frozen=True)
class Clip:
    data: bytes
    engine: str
    voice: str
    fallback: bool = False
    reason: str = ""
    elapsed_ms: int = 0

    def info(self):
        return {"engine": self.engine, "voice": self.voice,
                "fallback": self.fallback, "reason": self.reason,
                "synthesis_ms": self.elapsed_ms, "sample_rate": 8000,
                "sample_format": "u8", "seconds": round(len(self.data) / 8000, 3)}


def checked_text(text):
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT or "\x00" in text:
        raise ValueError("invalid speech text")
    return text


def style_for(text):
    if text == GREETING or text.startswith("我在。"):
        return "greeting"
    if text.startswith("我正在查询"):
        return "progress"
    if any(word in text for word in ("来不及", "风险", "最晚", "必须出发")):
        return "warning"
    return "normal"


def pcm_wav(data):
    out = BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(1)
        w.setframerate(8000)
        w.writeframes(data)
    return out.getvalue()


def _checked_pcm(data):
    if not isinstance(data, bytes) or not 0 < len(data) <= MAX_SECONDS * 8000:
        raise RuntimeError("board audio empty or longer than eight seconds")
    return data


def decode_for_board(media, settings):
    """FFmpeg downmix/resample, with a bounded sentinel to reject long clips.
    Do not silently cut a route warning in half or use unsupported audio bytes.
    """
    if not 0 < len(media) <= MAX_WAV:
        raise RuntimeError("invalid media length")
    exe = shutil.which(settings.ffmpeg)
    if not exe:
        raise RuntimeError("ffmpeg missing")
    # 8.1 s is a detection bound, not a permitted duration.
    r = subprocess.run([exe, "-nostdin", "-hide_banner", "-loglevel", "error",
                        "-i", "pipe:0", "-map", "0:a:0", "-vn", "-sn", "-dn",
                        "-t", "8.1", "-ac", "1", "-ar", "8000", "-f", "u8", "pipe:1"],
                       input=media, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       timeout=12, check=False)
    if r.returncode:
        raise RuntimeError("audio conversion failed")
    return _checked_pcm(r.stdout)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def qwen_media(text, settings):
    body = json.dumps({"text": text, "speaker": settings.selected_voice,
                       "style": style_for(text)}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        f"http://127.0.0.1:{settings.qwen_port}/synthesize",
        data=body, headers={"Content-Type": "application/json",
                            "X-EdgeGuide-TTS-Key": settings.qwen_key}, method="POST")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    with opener.open(req, timeout=settings.timeout) as r:
        if r.headers.get_content_type() != "audio/wav":
            raise RuntimeError("unexpected Qwen response")
        media = r.read(MAX_WAV + 1)
    if not 0 < len(media) <= MAX_WAV:
        raise RuntimeError("Qwen response size")
    return media


async def _edge_stream(text, settings):
    import edge_tts
    out = bytearray()
    # This service receives reply text. No private text may be sent without opt-in.
    stream = edge_tts.Communicate(text, settings.selected_voice,
                                 rate="-3%", pitch="-2Hz",
                                 connect_timeout=5, receive_timeout=10)
    async for message in stream.stream():
        if message.get("type") == "audio":
            out.extend(message["data"])
            if len(out) > MAX_WAV:
                raise RuntimeError("Edge response too large")
    if not out:
        raise RuntimeError("empty Edge response")
    return bytes(out)


def edge_media(text, settings):
    if not settings.allow_network:
        raise ValueError("online TTS requires explicit network consent")
    return asyncio.run(asyncio.wait_for(_edge_stream(text, settings), settings.timeout))


def native_media(text, settings):
    checked_text(text)
    settings.validate()
    if settings.engine == "qwen":
        return qwen_media(text, settings)
    if settings.engine == "edge":
        return edge_media(text, settings)
    raise ValueError("native audition requires a neural engine")


def synthesize(text, windows, settings=None):
    """Stable board contract plus truthful engine metadata. Never switch to cloud
    after a local model fails; only the known local Windows engine is a fallback.
    """
    checked_text(text)
    s = settings or Settings.from_env()
    s.validate()
    start = time.monotonic()
    try:
        if s.engine == "windows":
            data = _checked_pcm(windows(text))
        else:
            data = decode_for_board(native_media(text, s), s)
        return Clip(data, s.engine, s.selected_voice,
                    elapsed_ms=round((time.monotonic()-start)*1000))
    except Exception as exc:
        if s.engine == "windows" or not s.fallback_windows:
            raise
        # No text, URLs, keys, or provider exception details in UI/logs.
        reason = type(exc).__name__
        data = _checked_pcm(windows(text))
        return Clip(data, "windows", "Microsoft Huihui Desktop", True, reason,
                    round((time.monotonic()-start)*1000))
