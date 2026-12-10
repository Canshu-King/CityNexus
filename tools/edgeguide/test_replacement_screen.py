import time
import threading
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


class TypedConversationTests(unittest.TestCase):
    def test_typed_turn_is_quiet_and_opens_session(self):
        finished=threading.Event()
        speaker=Mock()
        d=Dialogue(lookup=None,plan=None,model=None,speak=speaker,stt=None)
        orig=d.finish
        def on_finish(*a,**kw):
            orig(*a,**kw)
            finished.set()
        d.finish=on_finish
        d.solve=Mock(return_value="文字结果")
        d.chat_preference("screen",{"mode":"transit","reasoning":True})
        d.chat_submit("screen",{"text":"去天津站"})
        self.assertTrue(finished.wait(2))
        state=d.state("screen",0)
        self.assertTrue(state["active"])
        self.assertEqual(state["events"][-1]["kind"],"CHAT_READY")
        self.assertIn("文字结果",[e["message"] for e in state["events"]])
        self.assertEqual(d.sessions["screen"]["preferred_mode"],"transit")
        speaker.assert_not_called()
        d.chat_clear("screen")
        self.assertFalse(d.state("screen",0)["active"])
        self.assertFalse(d.state("screen",0)["events"])
        self.assertEqual(d.sessions["screen"]["previous"],{})
        self.assertIsNone(d.sessions["screen"]["preferred_mode"])

    def test_original_model_reasoning_only_when_opted_in(self):
        emitted="由接口返回的内容"
        def model(inp, *, on_reasoning=None):
            if on_reasoning:on_reasoning(emitted)
            return {"origin":None,"destination":"博物馆","mode":"walk"}
        d=Dialogue(lookup=None,plan=None,model=model,speak=None,stt=None)
        for show in (False, True):
            owner=str(show)
            d.chat_preference(owner,{"mode":None,"reasoning":show})
            session=d.session(owner)
            session["active"]=True
            d.solve(owner,session,0,"我要找个博物馆")
            self.assertEqual(show,any(e.get("message")==emitted for e in session["events"]))


class RealSpeechRepairTests(unittest.TestCase):
    def test_hesitant_location_then_misheard_school_is_not_four_missing_origin_prompts(self):
        gps=Mock(side_effect=ValueError('板载 GPS 尚未定位，可授权手机定位。'))
        school={'key':'edu-1','name':'天津职业技术师范大学','area':'天津','locality':'津南区'}
        geocode=Mock(side_effect=lambda name,owner: [school] if name=='天津职业技术' else [])
        model=Mock(side_effect=AssertionError('slot should be inferred without calling model'))
        d=Dialogue(lookup=geocode,plan=Mock(),model=model,speak=None,stt=None,
                   live_position=gps,map_city='天津市')
        session=d.session('display');session.update(active=True)
        self.assertIn('从当前位置出发',d.solve('display',session,0,'呃，我就用现在我这个位置。'))
        self.assertIsNone(d.solve('display',session,0,'我。'))
        self.assertIn('相近地点',d.solve('display',session,0,'天津职业技术院。'))
        choices=[e for e in session['events'] if e['kind']=='TASK_NEEDS_DECISION']
        self.assertIn('天津职业技术师范大学',choices[-1]['options'][0])
        self.assertIn('GPS 尚未定位',d.solve('display',session,0,'第一个。'))
        self.assertEqual(session['previous']['origin'],'当前位置')
        self.assertEqual(session['previous']['destination'],'天津职业技术师范大学')
        model.assert_not_called()
        d.plan.assert_not_called()

    def test_followup_place_fills_origin_instead_of_overwriting_destination(self):
        hits=lambda name,owner:[{'key':name,'name':name,'area':'天津','locality':''}]
        plan=Mock(return_value={'destination':'津湾广场','meters':700,'time_min':10})
        d=Dialogue(lookup=hits,plan=plan,model=Mock(side_effect=AssertionError()),speak=None,stt=None,map_city='天津市')
        session=d.session('display');session.update(active=True)
        self.assertIn('目的地记为',d.solve('display',session,0,'我想去津湾广场。'))
        self.assertIn('10分钟',d.solve('display',session,0,'天津站。'))
        self.assertEqual(plan.call_args.args[0],dict(origin='天津站',destination='津湾广场',mode='walk'))

if __name__=="__main__":
    unittest.main()
