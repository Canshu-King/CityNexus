import math
import unittest
from dialogue import exact_place, speech_intent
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

if __name__=='__main__':unittest.main()
