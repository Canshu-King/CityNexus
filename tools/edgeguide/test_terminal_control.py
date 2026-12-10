import time
import unittest
from unittest.mock import Mock
from dialogue import Dialogue
from terminal_control import page, set_page, PAGES


class TerminalTests(unittest.TestCase):
    def setUp(self):
        self.d=Dialogue(lookup=None,plan=None,model=None,speak=None,stt=None,
                        arm_device=Mock(),device_listen=Mock())
        self.d.arm("screen",screen=True)
        self.s=self.d.sessions["screen"]
    def press(self,action):
        return self.d.display_button("pic",action)

    def test_all_pages_cycle_in_idle(self):
        self.assertEqual(page(self.s),"home")
        for expected in PAGES[1:]+PAGES[:1]:
            self.assertTrue(self.press("K2_SHORT"))
            self.assertEqual(page(self.s),expected)
        self.press("K4_SHORT")
        self.assertEqual(page(self.s),"device")
        self.assertFalse(self.s["active"])

    def test_choice_focus_and_confirmation_are_distinct(self):
        self.s.update(active=True,pending={"decision":"d1","options":[{},{}]})
        self.d.select=Mock()
        self.press("K2_SHORT")
        self.assertEqual(self.s["pending"]["focus"],1)
        self.d.select.assert_not_called()
        self.press("K3_SHORT")
        self.d.select.assert_called_once_with("screen",{"decision":"d1","index":1})

    def test_confirmation_queued_only_for_current_choice(self):
        self.s.update(active=True,busy=True,pending={"decision":"d1","options":[{},{}]})
        self.d.select=Mock()
        self.press("K3_SHORT")
        self.press("K2_SHORT")
        self.assertNotIn("queued_screen_press",self.s)
        self.d.finish(self.s,self.s["generation"])
        self.d.select.assert_not_called()

    def test_ec11_only_press_no_rotation(self):
        self.s.update(active=True,pending={"decision":"d","options":[{}]})
        self.d.select=Mock()
        self.assertFalse(self.d.display_button("ec11","ROTATE"))
        self.assertTrue(self.d.display_button("ec11","PRESS"))
        self.d.select.assert_called_once()

    def test_k4_long_invalidates_current_generation(self):
        self.s.update(active=True,busy=True)
        g=self.s["generation"]
        self.press("K4_LONG")
        self.assertFalse(self.d.valid(self.s,g))
        self.assertEqual(page(self.s),"home")

    def test_local_alarm_ack_does_not_start_recording(self):
        self.d.record_one=Mock()
        self.press("ALARM_ACK")
        self.assertFalse(self.s["active"])
        self.d.record_one.assert_not_called()

    def test_matrix_menu_and_scroll(self):
        self.press("M11")
        self.press("M10")
        self.assertEqual(self.s["terminal_menu_focus"],1)
        self.press("M06")
        self.assertEqual(page(self.s),"route")
        self.press("M10")
        self.assertTrue(any(x["kind"]=="SCREEN_SCROLL" and x["delta"]==1 for x in self.s["events"]))
        self.press("M05")
        self.assertEqual(page(self.s),"home")

    def test_matrix_dpad_both_directions_and_star_back(self):
        self.press("M11")
        self.press("M10")
        self.press("M02")
        self.assertEqual(self.s["terminal_menu_focus"],0)
        self.press("M13")
        self.assertNotIn("terminal_menu_focus",self.s)
        self.assertEqual(page(self.s),"home")
        self.press("M07")
        self.assertEqual(page(self.s),"route")
        self.press("M05")
        self.assertEqual(page(self.s),"home")
        set_page(self.s,"route")
        for key in ("M02","M10"):
            self.press(key)
        deltas=[e["delta"] for e in self.s["events"] if e["kind"]=="SCREEN_SCROLL"]
        self.assertEqual(deltas[-2:],[-1,1])
        self.press("M13")
        self.assertEqual(page(self.s),"home")

    def test_matrix_volume_is_global_and_does_not_select(self):
        self.s.update(active=True,pending={"decision":"d","options":[{},{}]})
        self.d.select=Mock()
        self.d.speaker_volume=Mock(side_effect=[4,3,0])
        for a in ("M04","M08","M03"):self.assertTrue(self.press(a))
        self.assertEqual([x.args[0] for x in self.d.speaker_volume.call_args_list],["up","down","mute"])
        self.assertIn("静音",self.s["terminal_notice"])
        self.d.select.assert_not_called()

    def test_physical_page_not_overridden_by_result_during_same_turn(self):
        self.s.update(active=True,turn=2)
        self.press("K2_SHORT")
        self.press("K2_SHORT")
        self.d.emit(self.s,self.s["generation"],"AGENT_ROUTE_OPTION",minutes=3)
        self.assertEqual(page(self.s),"journey")

    def test_automatic_follow_when_not_manually_pinned(self):
        self.s.update(active=True,turn=1)
        g=self.s["generation"]
        self.d.emit(self.s,g,"AGENT_STEP",step=1)
        self.assertEqual(page(self.s),"work")
        self.d.emit(self.s,g,"ROUTE",minutes=3)
        self.assertEqual(page(self.s),"route")

    def test_work_page_toggles_model_reasoning_not_fake_text(self):
        set_page(self.s,"work")
        self.press("K3_SHORT")
        self.assertTrue(self.s["show_reasoning"])
        self.assertFalse(any(x["kind"]=="MODEL_REASONING" for x in self.s["events"]))
        self.press("K3_SHORT")
        self.assertFalse(self.s["show_reasoning"])

    def test_expired_binding_and_unknown_sources_rejected(self):
        self.assertFalse(self.d.display_button("browser","K2_SHORT"))
        self.assertFalse(self.d.display_button("pic","CONFIRM"))
        self.s["seen"]=time.monotonic()-31
        self.assertFalse(self.press("K2_SHORT"))

    def test_manual_fallback_not_a_physical_event(self):
        self.d.screen_page("screen",{"page":"device"})
        self.assertEqual(page(self.s),"device")
        self.assertEqual(self.s["terminal_key"],"网页备用")
        with self.assertRaises(ValueError):self.d.screen_page("screen",{"page":"invalid"})


if __name__=="__main__":unittest.main()
