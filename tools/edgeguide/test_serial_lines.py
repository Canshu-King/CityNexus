import unittest
from serial_lines import SerialLines


class SerialLineTests(unittest.TestCase):
    def test_timeout_keeps_partial_json(self):
        r = SerialLines()
        self.assertIsNone(r.feed(b'{"v":1,'))
        self.assertIsNone(r.feed(b''))
        self.assertEqual(r.feed(b'"type":"record_chunk"}\n'), b'{"v":1,"type":"record_chunk"}')

    def test_overflow_discard_until_newline(self):
        r = SerialLines(limit=4)
        self.assertIsNone(r.feed(b'12345'))
        self.assertIsNone(r.feed(b'ok\n'))
        self.assertEqual(r.feed(b'ok\n'), b'ok')

    def test_reset_after_reconnect(self):
        r = SerialLines()
        r.feed(b'stale')
        r.reset()
        self.assertEqual(r.feed(b'fresh\n'), b'fresh')

    def test_exact_limit(self):
        r = SerialLines(limit=4)
        self.assertEqual(r.feed(b'1234\n'), b'1234')


if __name__ == '__main__':
    unittest.main()
