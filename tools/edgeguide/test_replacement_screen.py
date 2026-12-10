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


class CurrentOriginTests(unittest.TestCase):
    def setUp(self):
        self.lookup=Mock(return_value=[{'key':'target','name':'津湾广场','area':'天津','locality':''}])
        self.plan=Mock(return_value={'destination':'津湾广场','time_min':11,'meters':774})
        self.position=Mock(return_value={'key':'fix','source':'板载 GPS'})
        self.model=Mock(side_effect=AssertionError('explicit GPS route needs no model'))
        self.d=Dialogue(lookup=self.lookup,plan=self.plan,model=self.model,speak=None,stt=None,
                        live_position=self.position,map_city='天津市')
        self.s=self.d.session('phone')
        self.s.update(active=True,previous={'origin':'旧起点','mode':'walk'})

    def test_current_position_is_used_not_old_origin_or_place_search(self):
        self.assertIn('11分钟',self.d.solve('phone',self.s,0,'帮我从当前位置走到津湾广场'))
        self.lookup.assert_called_once_with('津湾广场','phone')
        self.position.assert_called_once_with('phone')
        self.model.assert_not_called()
        self.assertEqual(self.plan.call_args.args[0]['origin'],'fix')
        self.assertIn('ROUTE_INTENT',[e['kind'] for e in self.s['events']])
        self.assertIn('定位 · 当前起点',[e.get('tool') for e in self.s['events'] if e['kind']=='TOOL_COMPLETED'])

    def test_missing_position_never_substitutes_old_origin(self):
        self.position.side_effect=ValueError('还没有有效定位')
        self.assertEqual(self.d.solve('phone',self.s,0,'从这里去津湾广场'),'还没有有效定位')
        self.plan.assert_not_called()

    def test_where_am_i_never_calls_model(self):
        self.assertIn('板载 GPS已定位',self.d.solve('phone',self.s,0,'我现在在哪儿？'))
        self.position.assert_called_once_with('phone')
        self.model.assert_not_called()

    def test_model_format_error_is_not_outage(self):
        from deepseek_intent import ModelFormat
        self.model.side_effect=ModelFormat('internal details')
        answer=self.d.solve('phone',self.s,0,'帮我规划一个好玩的路线')
        self.assertIn('有响应',answer)
        self.assertNotIn('internal',answer)

if __name__=="__main__":
    unittest.main()
