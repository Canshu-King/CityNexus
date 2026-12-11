import base64
import threading
import time
import unittest
from unittest.mock import Mock
from dialogue import Dialogue
from test_fast_wake import FakeDevice


class K1ToggleTests(unittest.TestCase):
    def test_two_physical_events_keep_one_clip_and_do_not_restart(self):
        d=Dialogue(lookup=None,plan=None,model=None,speak=None,stt=None,
                   arm_device=Mock(),device_listen=Mock())
        d.arm("screen", screen=True)
        armed=threading.Event()
        decoded=threading.Event()
        def device(valid,stop,started,finished):
            started()
            armed.set()
            assert stop.wait(2) and valid()
            finished()
            return [.1,.2]
        def run(owner,session,g,source,samples,query):
            self.assertEqual(samples,[.1,.2])
            d.finish(session,g)
            decoded.set()
        d.device_toggle=Mock(side_effect=device)
        d.run=run
        self.assertTrue(d.display_button("pic","K1_SHORT"))
        self.assertTrue(armed.wait(2))
        self.assertTrue(d.display_button("pic","K1_SHORT"))
        self.assertTrue(decoded.wait(2))
        for _ in range(100):
            if "k1_stop" not in d.sessions["screen"]:break
            time.sleep(.005)
        d.device_toggle.assert_called_once()
        d.device_listen.assert_not_called()
        self.assertTrue(d.sessions["screen"]["active"])
        self.assertFalse(d.sessions["screen"]["busy"])
        self.assertNotIn("k1_stop", d.sessions["screen"])

    def test_stop_preserves_ids_and_reads_pcm_before_release(self):
        dev=FakeDevice({"record_stop":True,"record_chunk_max":1536})
        calls=[]
        samples=b"\x00\x40"*2000
        def get(kind,want,**kw):
            calls.append((kind,kw))
            if kind=="record_status":
                return dict(state="ready",rate=8000,format="pcm_s16le",bytes=len(samples))
            if kind=="record_chunk":
                off=kw["offset"]; b=samples[off:off+kw["limit"]]
                return dict(offset=off,bytes=len(b),data_b64=base64.b64encode(b))
            return {"ok":True}
        dev.get=get
        stop=threading.Event()
        starts=[]; finishes=[]
        def start():
            starts.append(True)
            stop.set()
        self.assertEqual(dev.record_toggle(lambda:True,stop,start,lambda:finishes.append(True)),[.5]*4000)
        self.assertEqual([k for k,_ in calls],
            ["record_start","record_stop","record_status","record_chunk","record_chunk","record_chunk","record_release"])
        self.assertEqual(len({v["id"] for _,v in calls}),1)
        self.assertEqual(calls[0][1]["ms"],8000)
        self.assertEqual(starts,[True])
        self.assertEqual(finishes,[True])

    def test_old_firmware_refuses_manual_mode_without_recording(self):
        dev=FakeDevice({})
        dev.get=Mock()
        with self.assertRaisesRegex(RuntimeError,"ESP32"):
            dev.record_toggle(lambda:True,threading.Event(),Mock(),Mock())
        dev.get.assert_not_called()
