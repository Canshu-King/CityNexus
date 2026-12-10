"""Deterministic R4.7 runtime/physical-session regressions.
Mock model output and provider fixtures are software tests, not live AI/GPS tests.
"""
import json
import tempfile
import time
import unittest
from datetime import datetime,timedelta
from pathlib import Path

import httpx
from xiaolu_agent import Agent, Cancelled, CHINA, ProtocolError, append_turn, effective_return, known_place, parse_action, place_rows, state
from xiaolu_memory import Memory
from dialogue import Dialogue
from deepseek_intent import ModelUnavailable
from amap_wallet import AmapWallet
from app.integrations.china.amap_provider import AmapClient


def action(name,**args):
    return {"tool":name,"args":args}

def calls(*items):
    return json.dumps({"actions":list(items)},ensure_ascii=False)

def reply(answer="好，已经查到了。",speech="查到了。"):
    return json.dumps({"answer":answer,"speech":speech},ensure_ascii=False)

def poi(key="opaque-place",name="天津站"):
    return {"key":key,"name":name,"area":"天津市","provider":"高德地图","locality":"公开地点"}

class Scripted:
    def __init__(self,*answers):
        self.answers=iter(answers)
        self.messages=[]
    def __call__(self,messages,reasoning,valid,deadline):
        self.messages.append([dict(x) for x in messages])
        item=next(self.answers)
        if isinstance(item,Exception):raise item
        return item

class RuntimeTests(unittest.TestCase):
    def run_agent(self,model,s,tools,query="测试",**kwargs):
        events=[]
        result=Agent(model).run(s,query,tools=tools,emit=lambda kind,**data:events.append((kind,data)),valid=lambda:True,**kwargs)
        return result,events

    def test_multi_step_uses_real_tool_output(self):
        model=Scripted(calls(action("search",query="天津站")),calls(action("route",origin="here",destination="p1",mode="walk")),reply("步行约11分钟。"))
        s=state()
        result,events=self.run_agent(model,s,{"search":lambda a,s:{"places":place_rows(s,[poi()])},
              "route":lambda a,s:{"destination":"天津站","mode":"walk","minutes":11,"summary":"高德11分钟"}})
        self.assertEqual(result["answer"],"步行约11分钟。")
        self.assertIn('"ref": "p1"',model.messages[1][-1]["content"])
        self.assertIn('"minutes": 11',model.messages[2][-1]["content"])
        self.assertNotIn("opaque-place",json.dumps(model.messages))
        self.assertEqual(sum(k=="TOOL_COMPLETED" for k,_ in events),5)

    def test_conversation_and_facts_reach_model(self):
        s=state()
        append_turn(s,"user","我要去天津站")
        append_turn(s,"assistant","已经找到天津站")
        s["facts"]={"f1":"我喜欢步行"}
        s["task"]={"destination":"天津站","mode":"walk"}
        model=Scripted(reply())
        self.run_agent(model,s,{},query="那坐地铁呢",preferred="walk")
        self.assertIn("我喜欢步行",model.messages[0][0]["content"])
        self.assertEqual(model.messages[0][-3]["content"],"我要去天津站")
        self.assertEqual(model.messages[0][-1]["content"],"那坐地铁呢")

    def test_repeat_tool_not_dispatched_twice(self):
        m=Scripted(calls(action("search",query="天津站")),calls(action("search",query="天津站")),reply())
        seen=[]
        self.run_agent(m,state(),{"search":lambda a,s:seen.append(a) or {"summary":"候选"}})
        self.assertEqual(len(seen),1)

    def test_unknown_tool_not_executed(self):
        m=Scripted(calls(action("delete_booking",id="fake")),reply())
        self.run_agent(m,state(),{})
        self.assertIn("工具不可用",m.messages[1][-1]["content"])

    def test_model_failure_after_route_retains_actual_result(self):
        m=Scripted(calls(action("route",origin="here",destination="p1",mode="walk")),ModelUnavailable("offline"))
        out,_=self.run_agent(m,state(),{"route":lambda a,s:{"destination":"津湾广场","mode":"walk","minutes":11}})
        self.assertIn("11分钟",out["answer"])

    def test_stalled_reasoning_does_not_drop_the_task(self):
        used=[]
        def model(messages, reasoning, valid, deadline):
            used.append(reasoning is not None)
            if reasoning is not None:
                reasoning("测试片段")
                raise ModelUnavailable("stream stalled")
            return reply("正常完成。")
        result,events=self.run_agent(model,state(),{},reasoning=True)
        self.assertEqual(used,[True,False])
        self.assertEqual(result["answer"],"正常完成。")
        self.assertTrue(any(k=="MODEL_STATUS" for k,_ in events))

    def test_private_journey_fact_is_local(self):
        m=Scripted(calls(action("journey",kind="next")),reply("我知道了。"))
        out,_=self.run_agent(m,state(),{"journey":lambda a,s:{"summary":"本地读取","local_answer":"私人行程：测试预约"}})
        self.assertIn("私人行程",out["answer"])
        self.assertNotIn("测试预约",m.messages[1][-1]["content"])

    def test_choice_returns_real_candidate_and_original_query(self):
        s=state()
        refs=place_rows(s,[poi("a","天津站"),poi("b","天津西站")])
        m=Scripted(calls(action("choose_place",refs=[p["ref"] for p in refs],question="选哪个车站？")))
        out,_=self.run_agent(m,s,{},query="去车站")
        self.assertEqual(out["choice"]["query"],"去车站")
        self.assertEqual([r["name"] for r in out["choice"]["options"]],["天津站","天津西站"])

    def test_unknown_and_expired_refs(self):
        s=state()
        p=place_rows(s,[poi()])[0]
        self.assertEqual(known_place(s,p["ref"])["key"],"opaque-place")
        s["places"][p["ref"]]["expires"]=time.monotonic()-1
        with self.assertRaises(ProtocolError):known_place(s,p["ref"])

    def test_cancellation_prevents_tool(self):
        model=Scripted(calls(action("clock")))
        with self.assertRaises(Cancelled):
            Agent(model).run(state(),"现在几点",tools={},emit=lambda *a,**kw:None,valid=lambda:False)
        self.assertEqual(model.messages,[])

    def test_model_schema_strict(self):
        for raw in ["[]",'{"answer":"x"}','{"actions":[]}','{"actions":[{"tool":"route","args":[]}]}']:
            with self.assertRaises(ProtocolError):parse_action(raw)

    def test_memory_restores_text_and_explicit_facts_not_handles(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"mem.db"
            s=state();append_turn(s,"user","我喜欢博物馆");s["facts"]={"f":"记住偏好"}
            place_rows(s,[poi()])
            Memory(path).save("owner",s,"walk")
            loaded,mode=Memory(path).load("owner")
            self.assertEqual(mode,"walk");self.assertEqual(loaded["history"],s["history"])
            self.assertEqual(loaded["facts"],s["facts"]);self.assertFalse(loaded["places"])
            self.assertIsNone(Memory(path).load("different-owner"))
            Memory(path).clear("owner");self.assertIsNone(Memory(path).load("owner"))

    def test_protected_departure_caps_outing(self):
        now=datetime(2026,12,10,12,tzinfo=CHINA)
        due=now+timedelta(hours=2)
        window={"snapshot_at":now.isoformat(),"must_depart_by":due.isoformat()}
        self.assertEqual(effective_return("16:00",now,window)[0],due)
        self.assertEqual(effective_return("journey",now,window)[0],due)
        with self.assertRaises(ValueError):effective_return("journey",now,{"snapshot_at":"2021-10-01T12:00:00+08:00","must_depart_by":due.isoformat()})

    def test_dialogue_real_tool_adapter_followup(self):
        m=Scripted(calls(action("search",query="天津站")),calls(action("route",origin="here",destination="p1",mode="walk")),reply("步行11分钟。"),
                   calls(action("route",origin="here",destination="p1",mode="drive")),reply("驾车4分钟。"))
        routes=[]
        def plan(a,owner):
            routes.append(dict(a))
            return {"provider":"高德地图","time_min":11 if a["mode"]=="walk" else 4,"meters":800,"steps":["测试指引"]}
        d=Dialogue(lookup=lambda q,o:[poi()],plan=plan,model=None,speak=None,stt=None,live_position=lambda o:{"key":"gnss-opaque","source":"板载 GPS"},map_city="天津市")
        d.agent=Agent(m)
        session=d.session("owner");session.update(active=True,busy=True)
        self.assertIn("11分钟",d.solve("owner",session,0,"去天津站")["answer"])
        self.assertIn("4分钟",d.solve("owner",session,0,"那开车呢")["answer"])
        self.assertEqual([r["origin"] for r in routes],["gnss-opaque","gnss-opaque"])
        self.assertEqual(len(session["agent_state"]["task"]["comparisons"]),2)

    def test_dialogue_voice_choice_reuses_confirmed_ref(self):
        m=Scripted(calls(action("search",query="车站")),calls(action("choose_place",refs=["p1","p2"],question="要去哪座车站？")),
                   calls(action("route",origin="here",destination="p2",mode="walk")),reply("走到天津西站。"))
        picked=[]
        d=Dialogue(lookup=lambda q,o:[poi("one","天津站"),poi("two","天津西站")],
            plan=lambda a,o:picked.append(a["destination"]) or {"provider":"高德地图","time_min":10,"meters":500},
            model=None,speak=None,stt=None,live_position=lambda o:{"key":"gps","source":"板载 GPS"},map_city="天津市")
        d.agent=Agent(m);s=d.session("o");s.update(active=True,busy=True)
        d.solve("o",s,0,"去车站")
        self.assertTrue(s["pending"]["agent"])
        self.assertIn("天津西站",d.solve("o",s,0,"第二个。")["answer"])
        self.assertEqual(picked,["two"])
        self.assertIn('"ref": "p2"',m.messages[2][0]["content"])

    def test_reverse_geocode_city_for_municipality(self):
        def handler(req):
            self.assertEqual(req.url.path,"/v3/geocode/regeo")
            return httpx.Response(200,json={"status":"1","regeocode":{"addressComponent":{
                "city":[],"province":"天津市","district":"河北区","citycode":"022","adcode":"120105"}}})
        with AmapClient(api_key="test-not-secret",transport=httpx.MockTransport(handler)) as c:
            self.assertEqual(c.reverse(39.13,117.21)["region"]["citycode"],"022")


if __name__=="__main__":unittest.main()
