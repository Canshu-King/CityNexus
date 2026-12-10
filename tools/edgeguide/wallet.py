import argparse, asyncio, hmac, json, re, secrets, threading, time
from http.cookies import SimpleCookie
from datetime import datetime,timedelta
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from zoneinfo import ZoneInfo
import httpx
from deepseek_intent import parse_intent
from app.integrations.discovery.photon import PhotonGeocoder
from app.integrations.mobility.valhalla_http import ValhallaHTTPMobilityProvider
folder=Path(__file__).resolve().parent
ap=argparse.ArgumentParser()
ap.add_argument('--port',type=int,default=8767)
ap.add_argument('--gateway-port',type=int,default=8766)
ap.add_argument('--voice-port')
a=ap.parse_args()
root='/edgeguide-wallet/'
page=(folder/'wallet.html').read_bytes().replace(b'__VOICE_VISIBILITY__', b'' if a.voice_port else b' hidden')
lock=threading.RLock()
places={};plans={}
TTL=600
def prune(table):
    now=time.monotonic()
    for k,(expiry,_,_) in tuple(table.items()):
        if expiry<=now:del table[k]
    while len(table)>=1500:del table[next(iter(table))]
async def search(term):
    async def normalize(request):
        request.url=httpx.URL(str(request.url).replace('+','%20'))
    async with httpx.AsyncClient(timeout=9,headers={'User-Agent':'EdgeGuide CityNexus Prototype/1.0'},event_hooks={'request':[normalize]}) as c:
        found=await PhotonGeocoder(client=c).search(term,limit=3)
    return found
def remember(values,owner):
    with lock:
        prune(places)
        hits=[]
        for v in values:
            key=secrets.token_urlsafe(8); raw=(v.raw or {}).get('properties',{})
            info={'name':v.name,'city':v.city or raw.get('county') or raw.get('state') or '','country':v.country or '','crs':'WGS84','location':{'latitude':v.latitude,'longitude':v.longitude}}
            places[key]=(time.monotonic()+TTL,owner,info);hits.append({'key':key,'name':info['name'],'area':' · '.join(filter(None,[info['city'],info['country']]))})
        return hits
def position(body,owner):
    lat=float(body['lat']);lon=float(body['lon'])
    if not -90<=lat<=90 or not -180<=lon<=180:raise ValueError('定位超出范围')
    with lock:
        prune(places);key=secrets.token_urlsafe(12);places[key]=(time.monotonic()+TTL,owner,{'name':'手机或电脑定位','crs':'WGS84','location':{'latitude':lat,'longitude':lon}})
        return key
def route(body,owner):
    k1,k2=body.get('origin'),body.get('destination')
    with lock:
        prune(places)
        x,y=(places.get(k) for k in (k1,k2))
        x,y=(item[2] if item and item[1]==owner else None for item in (x,y))
    if not x or not y or k1==k2:raise ValueError('请分别确认起点和目的地')
    mode=body.get('mode','walk')
    if mode not in ('walk','drive'):raise ValueError('不支持的出行方式')
    with httpx.Client(timeout=12) as c:
        v=ValhallaHTTPMobilityProvider(client=c,base_url='https://valhalla1.openstreetmap.de',place_lookup={k1:x,k2:y}.__getitem__,costing='pedestrian' if mode=='walk' else 'auto',timeout_s=12)
        found=v.estimate(k1,k2)
    if found.duration_min<=0:raise ValueError('路程过短或地图没有有效用时，请核对地点')
    now=datetime.now(ZoneInfo('Asia/Shanghai'))
    target=str(body.get('arrive_by','')).strip()
    deadline=datetime.fromisoformat(target).replace(tzinfo=now.tzinfo) if target else None
    leave=(deadline-timedelta(minutes=found.duration_min)) if deadline else now
    if deadline and leave < now:raise ValueError("按当前耗时已来不及到达，请调整抵达时间")
    arrival=deadline or now+timedelta(minutes=found.duration_min)
    result={'origin':x['name'],'destination':y['name'],'time_min':found.duration_min,'meters':found.distance_m,'mode':mode,
            'leave_at':leave.isoformat(),'arrival_at':arrival.isoformat(),'has_deadline':bool(deadline),'provider':'Photon / Valhalla','steps':[]}
    for leg in found.raw.get('trip',{}).get('legs',[]):
        for m in leg.get('maneuvers',[]):
            if isinstance(m.get('instruction'),str): result['steps'].append(m['instruction'])
    key=secrets.token_urlsafe(12)
    with lock:
        prune(plans)
        plans[key]=(time.monotonic()+TTL,owner,result)
    return {'ticket':key,**result}
def push(body,owner,key):
    ticket=body.get('ticket')
    if not isinstance(ticket,str):raise ValueError('缺少路线凭证')
    if not key or len(key)>128:raise ValueError('请输入设备网关密钥')
    with lock:
        prune(plans)
        pair=plans.get(ticket)
        if not pair or pair[1]!=owner:raise ValueError('方案已发送、已过期或不属于当前会话')
        _,_,p=plans.pop(ticket)
    now=datetime.now(ZoneInfo('Asia/Shanghai')).isoformat()
    msg={'v':1,'type':'sync_journey','id':secrets.token_hex(12),'journey':{
        'journey_id':'temporary-'+ticket,'projection_status':'READY','snapshot_at':now,
        'next_start_at':p['arrival_at'],'must_depart_by':p['leave_at'] if p['has_deadline'] else None,
        'next_commitment_start':None,
    }}
    try:
        with httpx.Client(timeout=10,trust_env=False,follow_redirects=False) as client:
            res=client.post(f'http://127.0.0.1:{a.gateway_port}/api/edgeguide/send',
                            headers={'X-EdgeGuide-Key':key},json=msg)
        if res.status_code==401:raise ValueError('设备网关密钥不正确')
        res.raise_for_status()
        result=res.json()
        applied=result.get('result')=='ACK' and result.get('id')==msg['id'] and result.get('pic_applied') is True
        if applied:return {'ack':True,'esp_received':True,'device_title':p['destination']}
        return {'ack':False,'esp_received':result.get('esp_received') is True,
                'code':result.get('code') or result.get('result')}
    except httpx.HTTPError:
        raise RuntimeError('USB 网关当前不可用，未确认 PIC 接收') from None

def voice(body,owner):
    if not a.voice_port:raise ValueError('此入口未配置喇叭')
    with lock:
        prune(plans)
        p=plans.get(body.get('ticket'))
        if not p or p[1]!=owner:raise ValueError('路线已失效，请重新规划')
        plan=p[2]
    from voice_bridge import speak
    return speak(plan,a.voice_port)


class H(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def answer(self,code,data=None,cookie=None):
        raw=page if data is None else json.dumps(data,ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header('Content-Type','text/html; charset=utf-8' if data is None else 'application/json; charset=utf-8')
        self.send_header('Cache-Control','no-store');self.send_header('Referrer-Policy','no-referrer')
        if cookie:self.send_header('Set-Cookie','edgeguide_sid='+cookie+'; Path=/edgeguide-wallet/; HttpOnly; SameSite=Strict; Max-Age=3600')
        self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
    def owner(self):
        c=SimpleCookie();c.load(self.headers.get('Cookie',''))
        v=c.get('edgeguide_sid');s=v.value if v else ''
        return s if re.fullmatch(r'[A-Za-z0-9_-]{32}',s) else None
    def do_GET(self):
        if self.path==root:self.answer(200,cookie=self.owner() or secrets.token_urlsafe(24))
        else:self.send_error(404)
    def do_POST(self):
        f=self.path.removeprefix(root) if self.path.startswith(root) else ''
        if f not in ('search','position','route','push','intent','voice') or self.headers.get('X-EdgeGuide')!='1' or self.headers.get('Transfer-Encoding'):self.send_error(404);return
        try:
            owner=self.owner()
            if not owner:return self.answer(403,{'error':'请重新打开票夹入口'})
            self.connection.settimeout(5)
            n=int(self.headers.get('Content-Length','0'))
            if not 0<n<4096:raise ValueError('请求大小无效')
            b=json.loads(self.rfile.read(n))
            if f=='search':
                q=str(b.get('query','')).strip()
                if not 2<=len(q)<=100:raise ValueError('请填写地区和地点名称')
                out={'places':remember(asyncio.run(search(q)),owner)}
            elif f=='intent':out=parse_intent(b)
            elif f=='voice':
                if self.headers.get('Host')!=f'127.0.0.1:{a.port}' or self.headers.get('Origin')!=f'http://127.0.0.1:{a.port}':return self.answer(403,{'error':'请从本机票夹发起播报'})
                out=voice(b,owner)
            else:out={'key':position(b,owner)} if f=='position' else route(b,owner) if f=='route' else push(b,owner,self.headers.get('X-EdgeGuide-Key',''))
            self.answer(200,out)
        except Exception as ex:
            self.answer(422 if isinstance(ex,ValueError) else 503,{'error':str(ex)[:180]})
with ThreadingHTTPServer(('127.0.0.1',a.port),H) as h:
    print(f'http://127.0.0.1:{a.port}{root}',flush=True)
    h.serve_forever()
