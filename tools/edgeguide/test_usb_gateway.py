import json
import unittest
from usb_gateway import Bridge, device_message, host_message

class FakeSerial:
    is_open = True

    def __init__(self):
        self.writes = []
        self.bridge = None
        self.pic_applied = True

    def write(self, data):
        self.writes.append(data)
        msg = json.loads(data)
        # Test double, not physical evidence.
        self.bridge.ingest(json.dumps({"v": 1, "type": "ack", "id": msg["id"], "ok": True, "pic_applied": self.pic_applied}))
        return len(data)

def snapshot():
    return {"v": 1, "type": "sync_journey", "id": "eg-test", "journey": {
        "journey_id": "j1", "projection_status": "READY",
        "snapshot_at": "2026-12-10T08:00:00+08:00",
        "current_activity_id": "a1", "next_activity_id": "a2",
        "next_start_at": "2026-12-10T09:00:00+08:00",
        "must_depart_by": "2026-12-10T08:40:00+08:00",
        "next_commitment_start": "2026-12-10T09:00:00+08:00",
    }}

class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.serial = FakeSerial()
        self.bridge = Bridge(self.serial)
        self.serial.bridge = self.bridge

    def test_diagnostic_firmware_cannot_receive_business_command(self):
        result = self.bridge.request(snapshot())
        self.assertEqual(result["result"], "FIRMWARE_UNSUPPORTED")
        self.assertEqual(self.serial.writes, [])

    def test_matching_ack(self):
        self.bridge.ingest('{"v":1,"type":"hello","firmware":"EdgeGuide-CityNexus-R1"}')
        result = self.bridge.request(snapshot())
        self.assertEqual(result, {"result": "ACK", "id": "eg-test", "pic_applied": True, "esp_received": True, "code": None})
        self.assertEqual(json.loads(self.serial.writes[0])["journey"]["next_activity_id"], "a2")

    def test_esp_only_ack_is_not_pic_success(self):
        self.serial.pic_applied = False
        self.bridge.ingest('{"v":1,"type":"hello","firmware":"EdgeGuide-CityNexus-R1"}')
        result = self.bridge.request(snapshot())
        self.assertEqual(result["result"], "NACK")
        self.assertFalse(result["pic_applied"])
        self.assertTrue(result["esp_received"])

    def test_timestamp_is_generated_by_gateway(self):
        data = snapshot()
        data["journey"]["sent_at_epoch_s"] = -12
        self.assertGreater(host_message(data)["journey"]["sent_at_epoch_s"], 1700000000)

    def test_plain_diagnostic_log_is_not_status(self):
        self.bridge.ingest("PING 6/6")
        self.assertIsNone(self.bridge.state()["status"])

    def test_status_truth_and_gps_bounds(self):
        self.bridge.ingest('{"v":1,"type":"status","seq":1,"pic_online":true,"gps_fix":false,"mode":"NAV","alarm":0}')
        self.assertTrue(self.bridge.state()["status"]["pic_online"])
        self.assertIsNone(device_message('{"v":1,"type":"status","seq":1,"pic_online":true,"gps_fix":true,"mode":"NAV","alarm":0,"lat":91,"lon":0}'))

    def test_stale_status(self):
        self.bridge.ingest('{"v":1,"type":"status","seq":1,"pic_online":true,"gps_fix":false,"mode":"NAV","alarm":0}')
        self.bridge.status_at -= 11
        self.assertIsNone(self.bridge.state()["status"])

    def test_stale_projection_rejected(self):
        data = snapshot()
        data["journey"]["projection_status"] = "STALE"
        with self.assertRaises(ValueError):
            host_message(data)

    def test_no_credentials_forwarded(self):
        data = snapshot()
        data["bearer"] = "DO_NOT_SEND"
        data["journey"]["bearer"] = "DO_NOT_SEND"
        self.assertNotIn("DO_NOT_SEND", json.dumps(host_message(data)))

    def test_unzoned_timestamp_rejected(self):
        data = snapshot()
        data["journey"]["snapshot_at"] = "2026-12-10T08:00:00"
        with self.assertRaises(ValueError):
            host_message(data)

    def test_unrelated_ack_and_unknown_event(self):
        self.bridge.ingest('{"v":1,"type":"ack","id":"old","ok":true}')
        self.assertIsNone(self.bridge.reply)
        self.bridge.ingest('{"v":1,"type":"event","id":"x","action":"DELETE"}')
        self.assertIsNone(self.bridge.state()["event"])

if __name__ == "__main__":
    unittest.main()
