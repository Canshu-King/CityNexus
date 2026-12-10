import unittest
from dataclasses import replace
from io import BytesIO
from unittest.mock import patch
import wave

from tts_provider import (
    Settings, Clip, synthesize, pcm_wav, style_for, GREETING, decode_for_board,
    edge_media, QWEN_VOICES
)


class TTSProviderTests(unittest.TestCase):
    def setUp(self):
        self.qwen = Settings(engine="qwen", qwen_key="a"*32)

    def test_default_windows_keeps_board_contract(self):
        c = synthesize("你好", lambda _: b"\x80"*8000, Settings())
        self.assertEqual(c.engine, "windows")
        self.assertEqual(c.info()["seconds"], 1)
        self.assertFalse(c.fallback)

    def test_edge_requires_explicit_network_opt_in(self):
        with patch("tts_provider.edge_media") as edge:
            with self.assertRaises(ValueError):
                synthesize("私人行程", lambda _: b"x", Settings(engine="edge"))
            edge.assert_not_called()

    def test_local_failure_falls_back_only_to_local(self):
        with patch("tts_provider.native_media", side_effect=RuntimeError("secret")):
            with patch("tts_provider.edge_media") as edge:
                c = synthesize("你好", lambda _: b"\x80", self.qwen)
                self.assertTrue(c.fallback)
                self.assertEqual(c.engine, "windows")
                self.assertNotIn("secret", str(c.info()))
                edge.assert_not_called()

    def test_strict_mode_never_masks_engine_failure(self):
        with patch("tts_provider.native_media", side_effect=RuntimeError("failed")):
            with self.assertRaises(RuntimeError):
                synthesize("你好", lambda _: self.fail("unexpected fallback"),
                           replace(self.qwen, fallback_windows=False))

    def test_actual_qwen_metadata(self):
        with patch("tts_provider.native_media", return_value=b"wav"):
            with patch("tts_provider.decode_for_board", return_value=b"\x80"*16000):
                c = synthesize("你好", lambda _: self.fail("unexpected fallback"), self.qwen)
                self.assertEqual((c.engine,c.voice,c.info()["seconds"]), ("qwen","Serena",2))

    def test_long_clip_rejected_not_truncated(self):
        with patch("tts_provider.shutil.which", return_value="ffmpeg"):
            with patch("tts_provider.subprocess.run") as run:
                run.return_value.returncode = 0
                run.return_value.stdout = b"\x80"*64001
                with self.assertRaises(RuntimeError):
                    decode_for_board(b"audio", self.qwen)

    def test_missing_ffmpeg_does_not_return_raw_media(self):
        with patch("tts_provider.shutil.which", return_value=None):
            with self.assertRaises(RuntimeError):
                decode_for_board(b"audio", self.qwen)

    def test_wav_matches_board_format(self):
        with wave.open(BytesIO(pcm_wav(b"\x80"*80)), "rb") as w:
            self.assertEqual((w.getnchannels(),w.getsampwidth(),w.getframerate(),w.getnframes()),
                             (1,1,8000,80))

    def test_style_and_speaker_validation(self):
        self.assertEqual(style_for(GREETING), "greeting")
        self.assertEqual(style_for("现在出发可能来不及。"), "warning")
        self.assertIn("Serena", QWEN_VOICES)
        with self.assertRaises(ValueError):
            replace(self.qwen, voice="unknown").validate()

    def test_qwen_key_required(self):
        with self.assertRaises(ValueError):
            Settings(engine="qwen").validate()


if __name__ == "__main__":
    unittest.main()
