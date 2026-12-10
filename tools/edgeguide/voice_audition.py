"""Generate the same fixed audition phrases in native and actual board quality.
Never opens the microphone or serial port. No automatic playback.
"""
import argparse
from dataclasses import replace
from pathlib import Path
import json
import time

from tts_provider import (
    Settings, AUDITION_TEXTS, native_media, decode_for_board, pcm_wav, synthesize,
)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--engine", choices=("qwen", "edge", "windows"), required=True)
    ap.add_argument("--voice", default="")
    ap.add_argument("--output", type=Path, required=True)
    args = ap.parse_args()
    s = replace(Settings.from_env(), engine=args.engine, voice=args.voice, fallback_windows=False)
    s.validate()
    args.output.mkdir(parents=True, exist_ok=True)
    report = []
    for i, phrase in enumerate(AUDITION_TEXTS, 1):
        base = f"{s.engine}_{s.selected_voice}_{i:02d}"
        t0 = time.monotonic()
        if s.engine == "windows":
            from voice_bridge import synthesize_windows
            clip = synthesize(phrase, synthesize_windows, s)
            data = clip.data
        else:
            media = native_media(phrase, s)
            ext = ".wav" if s.engine == "qwen" else ".mp3"
            (args.output / (base + "_native" + ext)).write_bytes(media)
            data = decode_for_board(media, s)
        (args.output / (base + "_board.wav")).write_bytes(pcm_wav(data))
        report.append({"phrase": phrase, "engine": s.engine, "voice": s.selected_voice,
                       "ms": round((time.monotonic()-t0)*1000),
                       "board_seconds": round(len(data)/8000,3)})
    (args.output / f"{s.engine}_{s.selected_voice}_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Audition files written. No audio was played.")


if __name__ == "__main__":
    main()
