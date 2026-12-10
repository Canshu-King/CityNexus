"""CityNexus's existing AMap Web Service, adapted to EdgeGuide's temporary wallet.

Explicit local deployment city/provider, no guessed current location, no credential
in browser responses. All provider-native POIs stay GCJ02 until conversion at a
defined boundary. Only owner-bound opaque place keys are exposed by wallet.py.
"""
import math
import os
import re
import threading
import time

from app.core.config import settings
from app.integrations.china.amap import wgs84_to_gcj02, gcj02_to_wgs84
from app.integrations.china.amap_provider import AmapClient

ERRORS = {
    "AMAP_NOT_CONFIGURED": "未配置高德 Web 服务密钥",
    "AMAP_INVALID_KEY": "高德密钥无效或应用/IP绑定不匹配",
    "AMAP_QUOTA_EXCEEDED": "高德服务配额不足",
    "AMAP_RATE_LIMITED": "高德查询过于频繁，请稍后重试",
    "AMAP_SERVICE_PERMISSION_DENIED": "高德服务权限不足",
    "AMAP_NO_ROUTE": "高德未返回路线",
    "AMAP_OUT_OF_PROVIDER_RANGE": "该路线超出高德支持范围",
    "AMAP_HTTP_ERROR": "高德网络请求失败",
    "AMAP_INVALID_RESPONSE": "高德未返回可用数据",
}

class MapUnavailable(ValueError):
    def __init__(self, code):
        self.code = code if code in ERRORS else "AMAP_PROVIDER_REJECTED"
        super().__init__(ERRORS.get(self.code, "高德未返回可用结果"))


def checked_pair(lat, lon):
    if isinstance(lat, bool) or isinstance(lon, bool):
        raise ValueError("定位坐标无效")
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("定位坐标无效") from None
    if not math.isfinite(lat) or not math.isfinite(lon) or not -90 <= lat <= 90 or not -180 <= lon <= 180:
        raise ValueError("定位坐标无效")
    return lat, lon


def to_gcj(point):
    loc = point.get("location", {})
    pair = checked_pair(loc.get("latitude"), loc.get("longitude"))
    if point.get("crs") == "GCJ02":
        return pair
    if point.get("crs") == "WGS84":
        return wgs84_to_gcj02(*pair)
    raise ValueError("未知坐标系，不能计算路线")


def _name(s, n=120):
    return s.strip()[:n] if isinstance(s, str) else ""


def _city(s):
    return _name(s).removesuffix("市")


def place_info(row, city=None):
    if not isinstance(row, dict) or row.get("coordinate_system") != "GCJ02":
        raise ValueError("高德地点缺少坐标来源")
    lat, lon = checked_pair(row.get("latitude"), row.get("longitude"))
    name = _name(row.get("name"), 200)
    if not name or not _name(row.get("provider_id")):
        raise ValueError("高德地点缺少标识")
    actual_city = _name(row.get("city"))
    province = _name(row.get("province"))
    # Direct-admin municipalities can be returned as province when city is empty.
    if not actual_city and _city(province) in {"北京", "天津", "上海", "重庆"}:
        actual_city = province
    if city and _city(actual_city) != _city(city):
        return None
    return {
        "name": name, "city": actual_city, "country": "中国",
        "district": _name(row.get("district")), "address": _name(row.get("address"),300),
        "provider_id": _name(row.get("provider_id")),
        "provider": "高德地图", "crs": "GCJ02",
        "citycode": _name(row.get("citycode"),12), "adcode": _name(row.get("adcode"),6),
        "opening_hours_text": _name(row.get("opening_hours_text"),400),
        "location": {"latitude": lat, "longitude": lon},
    }


class AmapWallet:
    def __init__(self, city, *, client_factory=None, min_interval=.4):
        if not isinstance(city, str) or not 2 <= len(city.strip()) <= 30:
            raise ValueError("请明确配置高德查询城市，例如天津市")
        self.city = city.strip()
        self._client_factory = client_factory or self._client
        self._lock = threading.Lock()
        self._last = 0.0
        self._interval = min_interval

    @staticmethod
    def configured():
        return bool(settings.amap_web_key or os.getenv('AMAP_WEB_KEY'))

    @staticmethod
    def _client():
        key = settings.amap_web_key or os.getenv("AMAP_WEB_KEY") or None
        if not key:
            raise MapUnavailable("AMAP_NOT_CONFIGURED")
        return AmapClient(api_key=key, timeout_s=12)

    def _call(self, method, *args, **kwargs):
        # One shared serial gate prevents browser parallel searches from bursting
        # the provider account. No silent retries or provider fallback.
        with self._lock:
            delay = self._interval - (time.monotonic() - self._last)
            if delay > 0:
                time.sleep(delay)
            try:
                with self._client_factory() as client:
                    self._last = time.monotonic()
                    result = getattr(client, method)(*args, **kwargs)
            except MapUnavailable:
                raise
            except Exception:
                raise MapUnavailable("AMAP_HTTP_ERROR") from None
        if not isinstance(result, dict):
            raise MapUnavailable("AMAP_INVALID_RESPONSE")
        if result.get("status") != "ok":
            raise MapUnavailable(result.get("reason_code"))
        return result

    def search(self, query):
        rows = self._call("search", query, self.city, limit=5).get("places")
        return self._places(rows)

    def _places(self, rows):
        if not isinstance(rows, list):
            raise MapUnavailable("AMAP_INVALID_RESPONSE")
        out = []
        for row in rows:
            try:
                p = place_info(row, self.city)
            except ValueError:
                continue
            if p is not None:
                out.append(p)
        return out

    def nearby(self, center, query, radius_m=1500):
        # A browser location is not silently treated as a POI, and the city
        # restriction filters out results outside the explicitly selected city.
        lat, lon = to_gcj(center)
        if type(radius_m) is not int or not 100 <= radius_m <= 5000:
            raise ValueError("附近查询半径应为100至5000米")
        if not isinstance(query, str) or not 2 <= len(query.strip()) <= 100:
            raise ValueError("请指定想查找的地点类别")
        rows = self._call("around", lat, lon, query.strip(), radius_m=radius_m, limit=5).get("places")
        return self._places(rows)

    def locate(self, point):
        region=self._call("reverse", *to_gcj(point)).get("region")
        if not isinstance(region,dict):raise MapUnavailable("AMAP_INVALID_RESPONSE")
        return region

    def route(self, x, y, mode):
        if mode not in ("walk", "drive", "transit"):
            raise ValueError("不支持的出行方式")
        # Location records are created only by wallet.live_position/position.
        # Accept a validated fix as either endpoint (including a return trip).
        for point in (x,y):
            provider=point.get("provider")
            if provider not in ("高德地图","浏览器定位","板载 GPS"):
                raise ValueError("请确认有效高德地点或实时定位")
            if provider=="高德地图" and _city(point.get("city"))!=_city(self.city):
                raise ValueError("地点不属于当前高德城市")
            if provider!="高德地图" and point.get("crs")!="WGS84":
                raise ValueError("定位坐标系无效")
        if x.get("provider")!="高德地图" and y.get("provider")!="高德地图":
            raise ValueError("请至少确认一个高德地点")
        p, q = to_gcj(x), to_gcj(y)
        if p == q:
            raise ValueError("起点与目的地相同")
        if mode == "transit":
            # Real location endpoints are reverse-geocoded to confirm the
            # correct telephone city code; never use an assumed adcode.
            codes=[]
            for point in (x,y):
                region=point if point.get("provider")=="高德地图" else self.locate(point)
                code=region.get("citycode")
                if _city(region.get("city"))!=_city(self.city) or not isinstance(code,str) or not re.fullmatch(r"[0-9]{3,4}",code):
                    raise ValueError("公交路线的定位城市与查询城市不一致或城市代码不可用")
                codes.append(code)
            if codes[0]!=codes[1]:raise ValueError("当前公交适配仅支持同城路线")
            raw=self._call("transit",p,q,codes[0])
        else:
            raw = self._call("walking" if mode == "walk" else "driving", p, q)
        r = raw.get("route")
        expected = {'walk':'WALK','drive':'AUTO','transit':'TRANSIT'}[mode]
        if not isinstance(r, dict) or r.get("provider_key") != "amap-web-service" or r.get('mode') != expected or r.get('coordinate_system') != 'GCJ02':
            raise MapUnavailable("AMAP_INVALID_RESPONSE")
        secs, meters = r.get("duration_seconds"), r.get("distance_m")
        if type(secs) is not int or type(meters) is not int or secs <= 0 or meters <= 0:
            raise MapUnavailable("AMAP_INVALID_RESPONSE")
        directions = r.get("instructions") if mode != "transit" else r.get("lines")
        steps = [_name(s,300) for s in directions[:100] if isinstance(s,str) and s.strip()] if isinstance(directions,list) else []
        # AMap-native geometry may be absent or disconnected. Never invent a
        # straight line to make a map look complete.
        geometry = None
        line = r.get("path")
        if r.get("geometry_status") == "AVAILABLE" and isinstance(line, dict) and line.get("coordinate_system") == "GCJ02":
            coords = line.get("coordinates")
            if isinstance(coords,list) and 2 <= len(coords) <= 20000:
                try:
                    converted = []
                    for pt in coords:
                        if not isinstance(pt,(list,tuple)) or len(pt) != 2:
                            raise ValueError("bad point")
                        lat,lon = checked_pair(pt[1],pt[0])
                        a,b = gcj02_to_wgs84(lat,lon)
                        converted.append([b,a])
                    geometry = {"type":"LineString","coordinates":converted,"coordinate_system":"WGS84"}
                except ValueError:
                    geometry = None
        fare = r.get("fare_minor")
        return {"time_min": math.ceil(secs/60), "duration_seconds": secs, "meters": meters,
                "provider": "高德地图", "provider_key": "amap-web-service",
                "steps": steps, "geometry": geometry,
                "geometry_status": "AVAILABLE" if geometry else "UNAVAILABLE",
                "fare_minor": fare if mode == "transit" and type(fare) is int and fare >= 0 else None,
                "source_crs":"GCJ02", "domain_crs":"WGS84"}
