import time
import unittest
from unittest.mock import Mock
from dialogue import Dialogue

class ReplacementScreen(unittest.TestCase):
    def setUp(self):
        self.d=Dialogue(lookup=None,plan=None,model=None,speak=None,stt=None,
                        arm_device=Mock(),device_listen=Mock())
        self.d.arm("display",screen=True)
        self.s=self.d.sessions["display"]
        self.s.update(active=True, pending={"decision":"d1","options":[{},{}]})

    def test_k1_cycles_without_committing(self):
        self.d.select=Mock()
        self.assertTrue(self.d.wake_from_device())
        self.assertEqual(self.s["pending"]["focus"],1)
        self.d.select.assert_not_called()
        self.assertEqual(self.s["events"][-1]["kind"],"CHOICE_FOCUS")

    def test_other_sources_and_ec11_rotation_ignored(self):
        for event in (("ec11","ROTATE"),("pic","CONFIRM"),("other","PRESS")):
            self.assertFalse(self.d.display_button(*event))
        self.assertFalse(self.d.ec11_seen)

    def test_ec11_press_confirms_highlighted_only(self):
        self.d.select=Mock()
        self.d.wake_from_device()
        self.assertTrue(self.d.display_button("ec11","PRESS"))
        self.d.select.assert_called_once_with("display",{"decision":"d1","index":1})
        self.assertTrue(self.d.state("display",0)["ec11_available"])

    def test_queued_press_is_not_applied_to_new_choice(self):
        self.d.select=Mock()
        self.s["busy"]=True
        self.assertTrue(self.d.display_button("ec11","PRESS"))
        self.s["pending"]={"decision":"d2","options":[{}]}
        self.d.finish(self.s,self.s["generation"])
        self.d.select.assert_not_called()

    def test_expired_or_unbound_does_not_control(self):
        self.s["seen"]=time.monotonic()-31
        self.assertFalse(self.d.wake_from_device())
        self.assertFalse(self.d.display_button("ec11","PRESS"))
        self.assertNotIn("queued_screen_press",self.s)

if __name__=="__main__":
    unittest.main()
