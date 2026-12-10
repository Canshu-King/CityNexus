"""Deterministic fixtures; no live key, network or hardware required."""
import math
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from app.integrations.china.amap import wgs84_to_gcj02
from app.integrations.china.amap_provider import AmapClient
from amap_wallet import AmapWallet, MapUnavailable, checked_pair, place_info, to_gcj
from dialogue import Dialogue, nearby_category, speech_intent

def poi(name="天津站", city="天津市", provider_id="test-poi"):
    return {"provider_id":provider_id, "name":name, "city":city,
            "province":"天津市", "district":"河北区", "address":"测试地址",
            "citycode":"022", "adcode":"120105", "latitude":39.13,
            "longitude":117.21, "coordinate_system":"GCJ02"}

def point(name, lat, lon, provider="高德地图", crs="GCJ02"):
    return {"name":name,"provider":provider,"city":"天津市","citycode":"022",
            "crs":crs,"location":{"latitude":lat,"longitude":lon}}

def answer(mode="WALK", seconds=121):
    return {"status":"ok","route":{"provider_key":"amap-web-service",
        "mode":mode,"coordinate_system":"GCJ02","duration_seconds":seconds,
        "distance_m":201,"instructions":["向前走"],
        "geometry_status":"AVAILABLE","path":{"type":"LineString",
        "coordinate_system":"GCJ02","coordinates":[[117.2,39.1],[117.201,39.101]]}}}

class FakeClient:
    def __init__(self, result):
        self.result=result
        self.calls=[]
    def __enter__(self):return self
    def __exit__(self,*args):pass
    def __getattr__(self, name):
        def run(*args,**kwargs):
            self.calls.append((name,args,kwargs))
            return self.result
        return run

class AmapWalletTests(unittest.TestCase):
    def setUp(self):
        self.x=point("起点",39.1,117.2)
        self.y=point("终点",39.101,117.201)
    def adapter(self,result):
        client=FakeClient(result)
        return AmapWallet("天津市",client_factory=lambda:client,min_interval=0),client

    def test_missing_secret_is_not_live(self):
        with patch("amap_wallet.settings",SimpleNamespace(amap_web_key=None)),patch.dict("os.environ",{"AMAP_WEB_KEY":""}):
            self.assertFalse(AmapWallet.configured())
            with self.assertRaisesRegex(MapUnavailable,"未配置"):
                AmapWallet("天津市").search("天津站")

    def test_city_filter_and_real_provider(self):
        a,c=self.adapter({"status":"ok","places":[poi(),poi("北京站","北京市")]})
        hits=a.search("火车站")
        self.assertEqual([p["name"] for p in hits],["天津站"])
        self.assertEqual(hits[0]["crs"],"GCJ02")
        self.assertEqual(hits[0]["provider"],"高德地图")
        self.assertEqual(c.calls[0][1],("火车站","天津市"))

    def test_native_coordinates_not_converted_twice(self):
        self.assertEqual(to_gcj(self.x),(39.1,117.2))
        gps=point("定位",39.1,117.2,"浏览器定位","WGS84")
        self.assertEqual(to_gcj(gps),wgs84_to_gcj02(39.1,117.2))
        for lat,lon in [(math.nan,117),(True,117),(91,117)]:
            with self.assertRaises(ValueError):checked_pair(lat,lon)

    def test_nearby_uses_authorized_center_conversion(self):
        a,c=self.adapter({"status":"ok","places":[poi()]})
        gps=point("定位",39.1,117.2,"浏览器定位","WGS84")
        self.assertEqual(len(a.nearby(gps,"景点")),1)
        self.assertEqual(c.calls[0][0],"around")
        self.assertEqual(c.calls[0][1][:2],wgs84_to_gcj02(39.1,117.2))

    def test_walk_uses_actual_duration_and_wgs84_geometry(self):
        a,c=self.adapter(answer())
        r=a.route(self.x,self.y,"walk")
        self.assertEqual((r["time_min"],r["meters"],r["steps"]),(3,201,["向前走"]))
        self.assertEqual(r["geometry"]["coordinate_system"],"WGS84")
        self.assertNotEqual(r["geometry"]["coordinates"][0],[117.2,39.1])
        self.assertEqual(c.calls[0][0],"walking")

    def test_missing_geometry_not_fabricated(self):
        raw=answer()
        raw["route"]["geometry_status"]="BLOCKED_GEOMETRY_DISCONNECTED"
        a,_=self.adapter(raw)
        self.assertIsNone(a.route(self.x,self.y,"walk")["geometry"])

    def test_drive_dispatch_and_mode_mismatch(self):
        a,c=self.adapter(answer("AUTO"))
        self.assertEqual(a.route(self.x,self.y,"drive")["provider"],"高德地图")
        self.assertEqual(c.calls[0][0],"driving")
        with self.assertRaises(MapUnavailable):a.route(self.x,self.y,"walk")

    def test_transit_citycode_not_adcode(self):
        raw=answer("TRANSIT")
        raw["route"].update(lines=["地铁测试线"],fare_minor=200)
        a,c=self.adapter(raw)
        r=a.route(self.x,self.y,"transit")
        self.assertEqual(c.calls[0][1][2],"022")
        self.assertEqual(r["steps"],["地铁测试线"])
        self.assertEqual(r["fare_minor"],200)
        with self.assertRaises(ValueError):
            a.route({**self.x,"citycode":"010"},self.y,"transit")

    def test_invalid_duration_is_not_defaulted(self):
        a,_=self.adapter(answer(seconds=0))
        with self.assertRaises(MapUnavailable):a.route(self.x,self.y,"walk")

    def test_rate_limit_not_silently_fallback(self):
        a,c=self.adapter({"status":"error","reason_code":"AMAP_RATE_LIMITED"})
        with self.assertRaisesRegex(MapUnavailable,"频繁"):
            a.search("景点")
        self.assertEqual(len(c.calls),1)

    def test_real_client_driving_path_and_instructions(self):
        seen=[]
        def respond(request):
            seen.append(request.url.path)
            return httpx.Response(200,json={"status":"1","route":{"paths":[{
                "distance":"201","cost":{"duration":"121"},"steps":[{
                    "distance":"201","instruction":"向前行驶",
                    "polyline":"117.2,39.1;117.201,39.101"}]}]}})
        with AmapClient(api_key="test-not-a-real-secret",transport=httpx.MockTransport(respond)) as c:
            r=c.driving((39.1,117.2),(39.101,117.201))
            w=c.walking((39.1,117.2),(39.101,117.201))
        self.assertEqual(seen,["/v5/direction/driving","/v5/direction/walking"])
        self.assertEqual((r["route"]["mode"],r["route"]["duration_seconds"],r["route"]["instructions"]),("AUTO",121,["向前行驶"]))
        self.assertEqual(w["route"]["mode"],"WALK")

    def test_voice_nearby_is_explicit(self):
        self.assertEqual(nearby_category("小路，附近有什么好玩的？"),"景点")
        self.assertEqual(nearby_category("附近哪里有咖啡店"),"咖啡店")
        self.assertIsNone(nearby_category("从天津站到附近的酒店"))

    def test_voice_transit_intent(self):
        def unexpected(_):raise AssertionError("model must not be called")
        self.assertEqual(speech_intent("从天津站坐地铁去鼓楼",unexpected,{})["mode"],"transit")
        self.assertEqual(speech_intent("我在天津站，想步行去鼓楼",unexpected,{})["destination"],"鼓楼")
        self.assertEqual(speech_intent("从天津站骑车去鼓楼",unexpected,{})["mode"],"unsupported")

    def test_voice_reports_actual_provider(self):
        d=Dialogue(lookup=lambda name,owner:[{"key":name,"name":name,"area":"天津市"}],
                   plan=lambda body,owner:{"destination":"鼓楼","time_min":3,"meters":201,"provider":"高德地图","steps":["向前走"]},
                   model=None,speak=None,stt=None,map_city="天津市",map_label="高德地图")
        s=d.session("owner");s.update(active=True,busy=True)
        self.assertIn("步行约3分钟",d.solve("owner",s,0,"从天津站到鼓楼"))
        self.assertIn("高德地图 · 路线计算",[e.get("tool") for e in s["events"]])
        self.assertEqual([e for e in s["events"] if e["kind"]=="ROUTE"][0]["provider"],"高德地图")

if __name__=="__main__":unittest.main()
