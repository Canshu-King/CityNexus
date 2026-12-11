import json
import unittest
from demo_bilingual import chinese_phrases, english_phrases, render_english
from xiaolu_agent import Agent, parse_action, ProtocolError


class DemoBilingualTests(unittest.TestCase):
    def test_opt_in_and_invalid_english_keep_chinese(self):
        payload=dict(answer="先乘地铁。",speech="建议乘地铁。",speech_en="Take the metro.")
        with self.assertRaises(ProtocolError):
            parse_action(json.dumps(payload))
        self.assertEqual(parse_action(json.dumps(payload),bilingual=True),payload)
        for invalid in ("",{}, "继续", "a"*181):
            reply=parse_action(json.dumps(dict(payload,speech_en=invalid)),bilingual=True)
            self.assertEqual(reply,{"answer":payload["answer"],"speech":payload["speech"]})

    def test_display_translation_is_independent_of_short_audio(self):
        long="Take the metro from the railway station. "*8
        payload=dict(answer="先乘地铁。",speech="乘地铁。",answer_en=long.strip(),speech_en="Take the metro.")
        self.assertEqual(parse_action(json.dumps(payload),bilingual=True),payload)
        del payload["speech_en"]
        self.assertEqual(parse_action(json.dumps(payload),bilingual=True),payload)
        reply=parse_action(json.dumps({**payload,"answer_en":"中英","speech_en":"Take the metro."}),bilingual=True)
        self.assertNotIn("answer_en",reply)
        self.assertEqual(reply["speech_en"],"Take the metro.")

    def test_agent_emits_optional_english_field(self):
        def turn(messages,*_):
            self.assertIn("演示模式",messages[0]["content"])
            return json.dumps(dict(answer="乘地铁。",speech="乘地铁。",speech_en="Take the metro."))
        s={"task":{},"places":{},"facts":[],"history":[]}
        r=Agent(turn,bilingual=True).run(s,"怎么走",tools={},emit=lambda *_a,**_k:None,valid=lambda:True)
        self.assertEqual(r["speech_en"],"Take the metro.")

    def test_boundaries(self):
        self.assertEqual(chinese_phrases("建议乘地铁。预计二十分钟。"),["建议乘地铁。","预计二十分钟。"])
        self.assertEqual(english_phrases("Take the metro! Then walk to the station."),["Take the metro!","Then walk to the station."])
        words="The international railway station can be reached by taking the metro from the campus."
        self.assertEqual(" ".join(english_phrases(words)),words)

    def test_duration_resplit_and_cancellation(self):
        class TooLong(RuntimeError):pass
        calls=[]
        def synth(t):
            calls.append(t)
            if len(t.split())>2:raise TooLong()
            return t.encode()
        self.assertEqual(render_english("Take the metro now.",synth,TooLong,lambda:True),[b"Take the",b"metro now."])
        self.assertEqual(render_english("Take the metro now.",synth,TooLong,lambda:False),[])
        calls.clear()
        self.assertEqual(render_english("Take the metro.",synth,TooLong,lambda:not calls),[])

    def test_dialogue_delivers_chinese_before_english(self):
        from dialogue import Dialogue, DEVICE, CHAT_SOURCE
        heard=[]
        def speaker(lang):
            def speak(text,began,valid):
                self.assertTrue(valid())
                began()
                heard.append((lang,text))
                return True
            return speak
        d=Dialogue(lookup=None,plan=None,model=None,speak=speaker("zh"),stt=None)
        state=d.session("screen")
        d.speak_english=speaker("en")
        display="Take the metro to the central interchange. Then walk five minutes to the main entrance."
        d.solve=lambda *_:{"answer":"说明。","answer_en":display,"speech":"乘地铁。再走五分钟。","speech_en":"Take the metro, then walk five minutes."}
        state["active"]=True
        d.run("screen",state,state["generation"],DEVICE,None,"怎么走")
        self.assertEqual(heard,[("zh","乘地铁。"),("zh","再走五分钟。"),("en","Take the metro, then walk five minutes.")])
        event=next(e for e in state["events"] if e["kind"]=="ASSISTANT_TEXT" and "English:" in e["message"])
        self.assertEqual(event["answer_en"],display)
        self.assertIn(display,event["message"])
        self.assertNotIn(display,[text for _,text in heard])
        from terminal_control import observe
        state["screen_control"]=True
        observe(state,"ASSISTANT_TEXT",event)
        self.assertEqual(state["terminal_reply"],"乘地铁。再走五分钟。")
        heard.clear()
        state["active"]=True
        d.run("screen",state,state["generation"],CHAT_SOURCE,None,"怎么走")
        self.assertEqual(heard,[])
        state["muted"]=True
        state["active"]=True
        d.run("screen",state,state["generation"],DEVICE,None,"怎么走")
        self.assertEqual(heard,[])
