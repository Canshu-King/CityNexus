import os
import unittest
from unittest.mock import patch
from r41_device import DeviceIO


class FakeDevice(DeviceIO):
    def __init__(self, caps, replies=()):
        with patch.dict(os.environ, {'EDGEGUIDE_R42_USB_BAUD': '115200'}):
            super().__init__('COM-test')
        self.caps=caps
        self.replies=list(replies)
        self.sent=[]
    def get_caps(self):
        return self.caps
    def send(self, data):
        self.sent.append(data)
    def line(self):
        if not self.replies:
            raise AssertionError('unexpected serial read')
        return self.replies.pop(0),None


class FastWakeTests(unittest.TestCase):
    def test_old_firmware_keeps_legacy_chunk_size_and_fallback(self):
        d=FakeDevice({'board_vad': True})
        self.assertEqual(d.chunk_limit(),768)
        self.assertIs(d.play_greeting(b'a',123,None,lambda:True),False)
        self.assertEqual(d.sent,[])

    def test_negotiated_chunk(self):
        self.assertEqual(FakeDevice({'record_chunk_max':1536}).chunk_limit(),1536)
        self.assertEqual(FakeDevice({'record_chunk_max':99999}).chunk_limit(),768)

    def test_cache_hit_requires_real_start_and_done(self):
        d=FakeDevice({'greeting_cache':True},['VOICE CACHE 1 0000007b','VOICE PLAYING 1','VOICE DONE ESP_OK'])
        starts=[]
        out=d.play_greeting(b'a',123,lambda:starts.append(True),lambda:True)
        self.assertTrue(out['cached'])
        self.assertEqual(starts,[True])
        self.assertEqual(d.sent,['VOICE CACHE?','VOICE GREET'])

    def test_cache_miss_no_playback(self):
        d=FakeDevice({'greeting_cache':True},['VOICE CACHE 0 00000000'])
        self.assertIs(d.play_greeting(b'a',123,None,lambda:True),False)
        self.assertEqual(d.sent,['VOICE CACHE?'])

    def test_bad_playback_receipt_not_success(self):
        d=FakeDevice({'greeting_cache':True},['VOICE CACHE 1 0000007b','VOICE PLAYING 1','VOICE DONE ESP_FAIL'])
        with self.assertRaises(RuntimeError):
            d.play_greeting(b'a',123,None,lambda:True)
        self.assertEqual(d.sent.count('VOICE GREET'),1)

    def test_cancel_before_play(self):
        d=FakeDevice({'greeting_cache':True})
        self.assertIsNone(d.play_greeting(b'a',123,None,lambda:False))
        self.assertEqual(d.sent,[])

    def test_preload_only_no_play(self):
        d=FakeDevice({'greeting_cache':True},['VOICE READY','VOICE GOT 1','VOICE CACHE 1 0000007b'])
        self.assertTrue(d.preload_greeting(b'a',123))
        self.assertEqual(d.sent,['VOICE BEGIN 1 0000007b','VOICE DATA 61','VOICE CACHE'])

    def test_preload_cancel_cleans_partial_upload(self):
        d=FakeDevice({'greeting_cache':True},['VOICE READY','VOICE ABORTED'])
        calls=iter([True,True,True,False])
        self.assertFalse(d.preload_greeting(b'a',123,lambda:next(calls,False)))
        self.assertEqual(d.sent,['VOICE BEGIN 1 0000007b','VOICE ABORT'])


if __name__=='__main__':
    unittest.main()

class GnssDeviceTests(unittest.TestCase):
    def test_gnss_rejects_stale_bad_crs_or_invalid_bounds(self):
        from unittest.mock import Mock
        import time
        d=DeviceIO("COM-test")
        d.last_gnss=(time.monotonic(),"fixed")
        valid=dict(state="fixed", crs="WGS84", age_ms=10,lat=39.1,lon=117.2)
        d.get=Mock(return_value=valid)
        self.assertEqual(d.gnss()["lat"],39.1)
        for fields in (dict(age_ms=5000),dict(crs="GCJ02"),dict(lat=91),dict(lat=float("nan")),dict(lon=True),dict(state="acquiring")):
            d.get.return_value={**valid,**fields}
            self.assertIsNone(d.gnss())
        d.last_gnss=(time.monotonic()-6,"fixed")
        self.assertEqual(d.gnss_state(),"offline")
        self.assertIsNone(d.gnss())
