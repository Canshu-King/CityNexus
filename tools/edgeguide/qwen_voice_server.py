"""Optional isolated Qwen3-TTS worker. No model downloads, serial or cloud service.
Run in its own Python environment; do not install Torch into CityNexus's venv.
"""
import argparse
import hmac
import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
from pathlib import Path

from tts_provider import QWEN_VOICES, STYLE, MAX_WAV, checked_text


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model-dir", required=True)
    ap.add_argument("--size", choices=("0.6b", "1.7b"), default="0.6b")
    ap.add_argument("--device", choices=("cuda:0", "cpu"), default="cuda:0")
    ap.add_argument("--cpu-dtype", choices=("float32", "bfloat16"), default="float32")
    ap.add_argument("--port", type=int, default=int(os.environ.get("EDGEGUIDE_QWEN_PORT", "8771")))
    args = ap.parse_args()
    key = os.environ.get("EDGEGUIDE_QWEN_KEY", "")
    import re
    if not re.fullmatch(r"[A-Za-z0-9_-]{24,128}", key) or not 1024 <= args.port <= 65535:
        ap.error("configure a private EDGEGUIDE_QWEN_KEY and valid port")
    path = Path(args.model_dir).expanduser().resolve()
    if not (path / "config.json").is_file():
        ap.error("local Qwen CustomVoice model directory required")

    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    import numpy as np
    import soundfile as sf
    import torch
    from qwen_tts import Qwen3TTSModel

    if args.device == "cuda:0":
        if not torch.cuda.is_available():
            ap.error("CUDA unavailable; use an explicitly selected CPU mode or another voice")
        dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
    else:
        torch.set_num_threads(min(4, max(1, os.cpu_count() or 1)))
        torch.set_num_interop_threads(1)
        dtype = getattr(torch, args.cpu_dtype)
    # SDPA avoids the optional FlashAttention2 installation on Windows.
    model = Qwen3TTSModel.from_pretrained(
        str(path), device_map=args.device, dtype=dtype,
        attn_implementation="sdpa", local_files_only=True,
    )
    available = {v.lower() for v in model.get_supported_speakers()}
    if not {"serena", "vivian"} <= available:
        ap.error("model is not the expected CustomVoice checkpoint")
    actual_size = str(getattr(model.model, "tts_model_size", ""))
    expected_size = "0b6" if args.size == "0.6b" else "1b7"
    if actual_size != expected_size:
        ap.error("model size does not match --size; verify local checkpoint metadata")

    def render(text, speaker, style):
        kw = {"text": text, "language": "Chinese", "speaker": speaker,
              "max_new_tokens": 1024}
        if args.size == "1.7b":
            kw["instruct"] = STYLE[style]
        with torch.inference_mode():
            waves, rate = model.generate_custom_voice(**kw)
        pcm = np.asarray(waves[0], dtype=np.float32)
        if not isinstance(rate, (int, np.integer)) or not 8000 <= rate <= 48000:
            raise ValueError("unexpected sample rate")
        if pcm.ndim != 1 or not 0 < pcm.size <= rate * 20 or not np.isfinite(pcm).all():
            raise ValueError("invalid model audio")
        b = BytesIO()
        sf.write(b, np.clip(pcm, -1.0, 1.0), rate, format="WAV", subtype="PCM_16")
        data = b.getvalue()
        if len(data) > MAX_WAV:
            raise ValueError("audio too large")
        return data

    class H(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def reply(self, code, data, mime="application/json"):
            self.send_response(code)
            self.send_header("Content-Type", mime)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def authorized(self):
            supplied = self.headers.get("X-EdgeGuide-TTS-Key", "")
            return (supplied.isascii()
                    and self.headers.get("Host") == f"127.0.0.1:{args.port}"
                    and not self.headers.get("Origin")
                    and hmac.compare_digest(supplied, key))

        def do_GET(self):
            if self.path != "/health" or not self.authorized():
                return self.reply(403, b'{"error":"forbidden"}')
            self.reply(200, b'{"ready":true}')

        def do_POST(self):
            self.connection.settimeout(5)
            if self.path != "/synthesize" or not self.authorized():
                return self.reply(403, b'{"error":"forbidden"}')
            try:
                if self.headers.get("Transfer-Encoding"):
                    raise ValueError("transfer encoding")
                n = int(self.headers.get("Content-Length", "0"))
                if not 0 < n <= 4096:
                    raise ValueError("size")
                b = json.loads(self.rfile.read(n))
                if not isinstance(b, dict) or set(b) != {"text", "speaker", "style"}:
                    raise ValueError("schema")
                text = checked_text(b["text"])
                speaker, style = b["speaker"], b["style"]
                if not isinstance(speaker, str) or speaker not in QWEN_VOICES or speaker.lower() not in available:
                    raise ValueError("speaker")
                if not isinstance(style, str) or style not in STYLE:
                    raise ValueError("style")
            except (ValueError, TypeError, OSError):
                return self.reply(422, b'{"error":"invalid request"}')
            try:
                data = render(text, speaker, style)
            except Exception:
                return self.reply(503, b'{"error":"synthesis unavailable"}')
            self.reply(200, data, "audio/wav")

    # A single model and single inference at a time; no unbounded GPU request queue.
    with HTTPServer(("127.0.0.1", args.port), H) as server:
        print(f"Qwen CustomVoice {args.size} ready on loopback port {args.port} ({args.device}, {dtype})", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
