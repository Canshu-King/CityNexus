import base64
import math
import threading
from unittest.mock import patch
import unittest
from dialogue import BOARD_WORD_SOURCE, DEVICE, Dialogue, WORD_SOURCE, exact_place, speech_intent
from compass_cal import apply, fit

class R41GuardTests(unittest.TestCase):
    def test_known_city_spelling(self):
        self.assertTrue(exact_place('成都 锦里', {'name':'锦里','area':'成都市 · 中国'}))
        self.assertFalse(exact_place('成都锦里', {'name':'成都锦里红牌楼地铁站亚朵酒店','area':'成都市 · 中国'}))

    def test_local_parsing_only_explicit(self):
        def unexpected(_):raise AssertionError('unexpected provider call')
        self.assertEqual(speech_intent('我在北京大学，想步行去清华大学',unexpected,{}),
            {'origin':'北京大学','destination':'清华大学','mode':'walk'})
        self.assertEqual(speech_intent('改去圆明园',unexpected,{'origin':'清华大学','mode':'walk'})['destination'],'圆明园')

    def test_calibration_fit_horizontal_circle(self):
        points=[(100+900*math.cos(i*.1),-300+710*math.sin(i*.1),220) for i in range(63)]
        c=fit(points)
        v={'chip':'QMC5883P','x':100,'y':410,'z':220}
        self.assertAlmostEqual(apply(v,c)['heading'],90,delta=1)
        self.assertEqual(apply(v,c)['reference'],'magnetic')
        self.assertFalse(apply({**v,'z':1200},c)['calibrated'])
        with self.assertRaises(ValueError):fit([(1,2,3)]*40)


    def test_slow_hardware_route_speaks_progress_then_result(self):
        progress=threading.Event()
        spoken=[]
        def speak(text,began,valid):
            if valid():
                spoken.append(text)
                began()
                progress.set()
                return True
        d=Dialogue(lookup=None,plan=None,model=None,speak=speak,stt=None)
        session=d.session('test')
        session.update(active=True,busy=True)
        def solve(*args):
            self.assertTrue(progress.wait(1))
            return '步行约三分钟。'
        d.solve=solve
        with patch('dialogue.SPOKEN_PROGRESS_DELAY',.015):
            self.assertTrue(d.run('test',session,0,DEVICE,None,'去哪儿'))
        self.assertEqual(spoken,['我正在查询，请稍等。','步行约三分钟。'])
        self.assertFalse(session['busy'])

    def test_fast_reply_and_unconfirmed_audio_do_not_fake_progress(self):
        spoken=[]
        def speak(text,began,valid):
            spoken.append(text)
            return None
        d=Dialogue(lookup=None,plan=None,model=None,speak=speak,stt=None)
        session=d.session('test')
        session.update(active=True,busy=True)
        d.solve=lambda *args:'步行约三分钟。'
        self.assertTrue(d.run('test',session,0,DEVICE,None,'去哪儿'))
        self.assertEqual(spoken,['步行约三分钟。'])
        self.assertNotIn('SPOKEN',[e['kind'] for e in session['events']])

    def test_cancelled_route_does_not_speak(self):
        spoken=[]
        d=Dialogue(lookup=None,plan=None,model=None,speak=lambda *a:spoken.append(a),stt=None)
        session=d.session('test')
        session.update(active=True,busy=True)
        def stop(*args):
            d.stop('test')
            return '不应播报'
        d.solve=stop
        d.run('test',session,0,DEVICE,None,'去哪儿')
        self.assertEqual(spoken,[])


    def test_voice_choice_continues_original_route(self):
        lookup=lambda label,owner:[{'key':'finish','name':label,'area':''}]
        calls=[]
        def plan(payload,owner):
            calls.append(payload)
            return {'destination':'圆明园','time_min':3,'meters':250}
        d=Dialogue(lookup=lookup,plan=plan,model=None,speak=None,stt=None)
        session=d.session('test')
        session.update(active=True,busy=True,pending={
            'role':'origin','chosen':{},'query':'从北京大学到圆明园',
            'options':[{'key':'wrong'},{'key':'chosen'}]})
        self.assertIn('先确认',d.solve('test',session,0,'还要多久？'))
        self.assertIn('没有这个',d.solve('test',session,0,'第三个。'))
        self.assertIsNotNone(session['pending'])
        self.assertTrue(d.run('test',session,0,DEVICE,None,'第二个。'))
        self.assertEqual(calls,[{'origin':'chosen','destination':'finish','mode':'walk'}])
        kinds=[e['kind'] for e in session['events']]
        self.assertLess(kinds.index('PLACE_CHOSEN'),kinds.index('ROUTE'))

    def test_poi_ambiguity_keeps_hardware_conversation_open(self):
        d=Dialogue(lookup=None,plan=None,model=None,speak=None,stt=None)
        session=d.session('test')
        session.update(active=True,busy=True)
        def need_choice(*args):
            session['pending']={'options':[1,2]}
            return '请选地点。'
        d.solve=need_choice
        self.assertTrue(d.run('test',session,0,DEVICE,None,'北京大学'))
        self.assertFalse(session['busy'])


    def test_local_keyword_ignores_near_miss_and_starts_only_for_phrase(self):
        got=[]
        d=Dialogue(lookup=None,plan=None,model=None,speak=lambda *args:None,
            stt=lambda _: '今天路上好吗？',device_listen=lambda _:None)
        d.start=lambda owner,source:got.append((owner,source))
        pcm=base64.b64encode(bytes(8000)).decode()
        lease=d.keyword_mode('one',{'enabled':True})['lease']
        self.assertFalse(d.keyword_chunk('two',{'lease':lease,'pcm':pcm})['matched'])
        self.assertFalse(d.keyword_chunk('one',{'lease':lease,'pcm':pcm})['matched'])
        d.session('one')['wake_last']=-1e9
        d.stt=lambda _: '你好，小鹿。'
        self.assertTrue(d.keyword_chunk('one',{'lease':lease,'pcm':pcm})['matched'])
        self.assertEqual(got,[('one',WORD_SOURCE)])

    def test_keyword_cannot_reawaken_after_mic_switch_off(self):
        d=Dialogue(lookup=None,plan=None,model=None,speak=lambda *args:None,
            stt=None,device_listen=lambda _:None)
        def stt(_):
            d.keyword_mode('one',{'enabled':False})
            return '你好小路'
        d.stt=stt
        d.start=lambda *a,**k:self.fail('revoked audio must not open a new dialogue')
        lease=d.keyword_mode('one',{'enabled':True})['lease']
        pcm=base64.b64encode(bytes(8000)).decode()
        self.assertFalse(d.keyword_chunk('one',{'lease':lease,'pcm':pcm})['matched'])


    def test_board_keyword_uses_board_capture_and_rejects_phrase_inside_sentence(self):
        raised=threading.Event()
        inputs=iter(('小路在前面。','你好，小路。'))
        d=Dialogue(lookup=None,plan=None,model=None,speak=None,stt=lambda a:next(inputs),
            board_keyword=lambda valid:[.1] if valid() else None,board_keyword_ready=lambda:True)
        got=[]
        def start(owner,source):
            got.append(source)
            d.board_keyword_mode(owner,{'enabled':False})
            raised.set()
        d.start=start
        self.assertEqual(d.board_keyword_mode('one',{'enabled':True}),{'enabled':True})
        self.assertTrue(raised.wait(1))
        self.assertEqual(got,[BOARD_WORD_SOURCE])
        self.assertFalse(d.state('one',0)['board_keyword'])

if __name__=='__main__':unittest.main()
