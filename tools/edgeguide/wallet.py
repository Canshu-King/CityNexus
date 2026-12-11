import os, argparse, asyncio, hmac, json, re, secrets, threading, time
from http.cookies import SimpleCookie
from datetime import datetime,timedelta
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from zoneinfo import ZoneInfo
import httpx
from deepseek_intent import parse_intent, ModelUnavailable, STATUS_MESSAGES
from app.integrations.discovery.photon import PhotonGeocoder
from app.integrations.mobility.valhalla_http import ValhallaHTTPMobilityProvider
from amap_wallet import AmapWallet, MapUnavailable, checked_pair
folder=Path(__file__).resolve().parent
ap=argparse.ArgumentParser()
ap.add_argument('--port',type=int,default=8767)
ap.add_argument('--gateway-port',type=int,default=8766)
ap.add_argument('--voice-port')
a=ap.parse_args()
root='/edgeguide-wallet/'
map_provider=os.environ.get('EDGEGUIDE_MAP_PROVIDER','global').strip().lower()
if map_provider not in ('amap','global'):
    raise ValueError('EDGEGUIDE_MAP_PROVIDER must be amap or global')
amap=AmapWallet(os.environ.get('EDGEGUIDE_AMAP_CITY','')) if map_provider=='amap' else None
def map_info():
    return {'provider':'高德地图' if amap else 'Photon / Valhalla',
            'mode':map_provider,'city':amap.city if amap else None,
            'configured':amap.configured() if amap else True,
            'transit':bool(amap),'nearby':bool(amap)}
page=(folder/'wallet.html').read_bytes().replace(b'__VOICE_VISIBILITY__', b'' if a.voice_port else b' hidden')
lock=threading.RLock()
places={};plans={};positions={}
TTL=600
POSITION_TTL=120
def prune(table):
    now=time.monotonic()
    for k,(expiry,_,_) in tuple(table.items()):
        if expiry<=now:del table[k]
    while len(table)>=1500:del table[next(iter(table))]
async def search(term):
    if amap:return await asyncio.to_thread(amap.search,term)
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
            key=secrets.token_urlsafe(8)
            if isinstance(v,dict):info=dict(v)
            else:
                raw=(v.raw or {}).get('properties',{})
                info={'name':v.name,'city':v.city or raw.get('county') or raw.get('state') or '','country':v.country or '','provider':'Photon','crs':'WGS84','location':{'latitude':v.latitude,'longitude':v.longitude}}
            places[key]=(time.monotonic()+TTL,owner,info)
            hits.append({'key':key,'name':info['name'],
                         'area':' · '.join(filter(None,[info.get('city'),info.get('district'),info.get('country')])),
                         'locality':info.get('address',''),'provider':info.get('provider'),
                         'opening_hours_text':info.get('opening_hours_text','')})
        return hits
def position(body,owner):
    lat,lon=checked_pair(body.get('lat'),body.get('lon'))
    with lock:
        prune(places);prune(positions)
        clear_position(owner)
        key=secrets.token_urlsafe(12)
        info={'name':'手机或电脑定位','provider':'浏览器定位','crs':'WGS84','location':{'latitude':lat,'longitude':lon}}
        expiry=time.monotonic()+POSITION_TTL
        places[key]=(expiry,owner,info)
        positions[owner]=(expiry,owner,info)
        return key

def clear_position(owner):
    with lock:
        positions.pop(owner,None)
        for key,(_,bound,info) in tuple(places.items()):
            if bound==owner and info.get('provider')=='浏览器定位':places.pop(key,None)
    return {'ok':True}

def live_position(owner):
    fix=board_gnss() if board_gnss else None
    if fix:
        lat,lon=checked_pair(fix['lat'],fix['lon'])
        with lock:
            prune(places)
            key=secrets.token_urlsafe(12)
            places[key]=(time.monotonic()+fix['valid_s'],owner,{'name':'板载 GPS 起点',
                'provider':'板载 GPS','crs':'WGS84','location':{'latitude':lat,'longitude':lon}})
        return {'key':key,'source':'板载 GPS'}
    with lock:
        prune(places);prune(positions)
        saved=positions.get(owner)
        if saved:
            for key,(_,bound,info) in places.items():
                if bound==owner and info is saved[2]:
                    return {'key':key,'source':'授权手机定位'}
    raise ValueError('板载 GPS 尚未定位。可等它定位、授权手机定位，或直接说出发地。')

def tool_anchor(owner,anchor_key=None):
    if anchor_key is None:return live_position(owner)
    with lock:
        prune(places)
        record=places.get(anchor_key)
        if not record or record[1]!=owner:raise ValueError('选定地标已过期，请重新确认')
        name=record[2].get('name') or '指定地点'
    return {'key':anchor_key,'source':'指定地标：'+name}


def nearby(query,owner,anchor_key=None):
    if not amap:raise ValueError('附近查询需要启用高德地图')
    loc=tool_anchor(owner,anchor_key)
    with lock:
        prune(places)
        lease=places.get(loc['key'])
    if not lease or lease[1]!=owner:raise ValueError('定位已过期，请重新查询')
    found=amap.nearby(lease[2],query)
    with lock:
        if loc['source']!='板载 GPS':
            prune(places)
            if places.get(loc['key']) is not lease:raise ValueError('定位已撤销、更新或过期，请重新查询')
        return {'places':remember(found,owner),'source':loc['source']}
def agent_location(owner):
    loc=live_position(owner)
    if not amap:return loc
    with lock:
        prune(places);lease=places.get(loc['key'])
    if not lease or lease[1]!=owner:raise ValueError('定位已过期')
    try:region=amap.locate(lease[2])
    except MapUnavailable as ex:return {**loc,'region_error':ex.code}
    with lock:
        if loc['source']!='板载 GPS' and (places.get(loc['key']) is not lease or lease[0]<=time.monotonic()):
            raise ValueError('定位已撤销或过期')
    return {**loc,'city':region.get('city'),'district':region.get('district')}

def agent_outing(query,owner,return_by,mode,stay_min,valid,anchor_key=None):
    """One fresh origin, two real legs for each candidate; never estimate return
    by doubling the outbound leg. Only public POI descriptions leave the tool."""
    from xiaolu_agent import CHINA, parse_return
    if not amap:raise ValueError('往返游玩测算需高德地图')
    if mode not in ('walk','drive') or type(stay_min) is not int or not 0<=stay_min<=240:
        raise ValueError('请指定步行或驾车，以及0至240分钟的停留时间')
    if not isinstance(query,str) or not 2<=len(query.strip())<=100:raise ValueError('请指定想找的地点')
    deadline=parse_return(return_by,datetime.now(CHINA))
    loc=tool_anchor(owner,anchor_key)
    with lock:
        prune(places)
        lease=places.get(loc['key'])
    if not lease or lease[1]!=owner:raise ValueError('定位已过期，请重试')
    anchor=dict(lease[2])
    def check():
        if not valid():raise RuntimeError('cancelled')
        if loc['source']!='板载 GPS':
            with lock:
                prune(places)
                if places.get(loc['key']) is not lease:raise ValueError('手机定位已撤销或过期')
    check()
    rows=amap.nearby(anchor,query)
    check()
    candidates=[];failed=0;buffer=10
    for poi in rows[:2]:
        check()
        try:
            out=amap.route(anchor,poi,mode)
            check()
            back=amap.route(poi,anchor,mode)
            check()
        except MapUnavailable:
            failed+=1;continue
        except ValueError:
            check();failed+=1;continue
        now=datetime.now(CHINA)
        latest=deadline-timedelta(minutes=back['time_min']+buffer)
        free=int((deadline-now).total_seconds()//60)-out['time_min']-back['time_min']-buffer
        candidates.append({'name':poi['name'],'address':poi.get('address',''),'out_min':out['time_min'],
                           'back_min':back['time_min'],'stay_min':stay_min,'free_min':max(0,free),
                           'feasible':free>=stay_min,'latest_leave':latest.isoformat(timespec='minutes'),
                           'provider':'高德地图'})
    check()
    candidates.sort(key=lambda r:(not r['feasible'],r['out_min']+r['back_min']))
    good=sum(r['feasible'] for r in candidates)
    summary=f'已实算{len(candidates)}个地点，{good}个符合停留和返程时间'
    return {'summary':summary,'source':loc['source'],'mode':mode,'return_by':deadline.isoformat(timespec='minutes'),
            'buffer_min':buffer,'stay_min':stay_min,'candidates':candidates,'failed_candidates':failed,
            'estimate':'按当前路线耗时估算，非未来交通保证'}

def route(body,owner):
    k1,k2=body.get('origin'),body.get('destination')
    with lock:
        prune(places)
        x,y=(places.get(k) for k in (k1,k2))
        x,y=(item[2] if item and item[1]==owner else None for item in (x,y))
    if not x or not y or k1==k2:raise ValueError('请分别确认起点和目的地')
    mode=body.get('mode','walk')
    target=str(body.get('arrive_by','')).strip()
    if mode=='transit' and target:raise ValueError('公交路线目前仅支持当前时刻的估算，请清空指定抵达时间')
    if amap:
        measurement=amap.route(x,y,mode)
    else:
        if mode not in ('walk','drive'):raise ValueError('当前地图仅支持步行和驾车')
        with httpx.Client(timeout=12) as c:
            v=ValhallaHTTPMobilityProvider(client=c,base_url='https://valhalla1.openstreetmap.de',place_lookup={k1:x,k2:y}.__getitem__,costing='pedestrian' if mode=='walk' else 'auto',timeout_s=12)
            found=v.estimate(k1,k2)
        if found.duration_min<=0:raise ValueError('路程过短或地图没有有效用时，请核对地点')
        measurement={'time_min':found.duration_min,'meters':found.distance_m,'provider':'Photon / Valhalla','steps':[]}
        for leg in found.raw.get('trip',{}).get('legs',[]):
            for m in leg.get('maneuvers',[]):
                if isinstance(m.get('instruction'),str):measurement['steps'].append(m['instruction'])
    now=datetime.now(ZoneInfo('Asia/Shanghai'))
    deadline=datetime.fromisoformat(target) if target else None
    if deadline is not None:
        deadline=deadline.replace(tzinfo=now.tzinfo) if deadline.tzinfo is None else deadline.astimezone(now.tzinfo)
    leave=(deadline-timedelta(minutes=measurement['time_min'])) if deadline else now
    if deadline and leave < now:raise ValueError("按当前耗时已来不及到达，请调整抵达时间")
    arrival=deadline or now+timedelta(minutes=measurement['time_min'])
    result={**measurement,'origin':x['name'],'destination':y['name'],'mode':mode,
            'leave_at':leave.isoformat(),'arrival_at':arrival.isoformat(),'has_deadline':bool(deadline)}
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



board_gnss=None
board_gnss_state=None

def setup_dialogue():
    global board_gnss,board_gnss_state
    import sys
    dep=os.environ.get("EDGEGUIDE_DEPS")
    if dep:sys.path.append(dep)
    fallback=os.environ.get("EDGEGUIDE_VOSK_DEPS")
    if fallback:sys.path.append(fallback)
    from dialogue import Dialogue, OfflineASR
    is_device=os.environ.get('EDGEGUIDE_R41_DEVICE')=='1'
    device=None
    speak=None
    prepare_greeting=None
    speak_english=None
    bilingual_demo=os.environ.get('EDGEGUIDE_BILINGUAL_DEMO')=='1'
    if a.voice_port:
        from voice_bridge import synthesize_with_info,playback
        if is_device:
            from r41_device import DeviceIO
            device=DeviceIO(a.voice_port)
        from tts_provider import GREETING
        from terminal_control import VOLUME_GAIN
        speaker_level=3
        speaker_restore=3
        speaker_lock=threading.Lock()
        def speaker_volume(action):
            nonlocal speaker_level,speaker_restore
            with speaker_lock:
                if action=="mute":
                    if speaker_level:
                        speaker_restore=speaker_level
                        speaker_level=0
                    else:speaker_level=speaker_restore
                elif action=="up":speaker_level=min(5,speaker_level+1)
                elif action=="down":speaker_level=max(0,speaker_level-1)
                if speaker_level:speaker_restore=speaker_level
                return speaker_level
        def speaker_pcm(data,level):
            # Cached level is the middle setting. Lower settings attenuate
            # around unsigned PCM silence; higher ones saturate safely.
            if level==3:return data
            gain=VOLUME_GAIN[level]
            return bytes(max(0,min(255,128+(sample-128)*gain//65)) for sample in data)
        greeting_lock=threading.Lock()
        greeting_clip=None
        def greeting_audio():
            nonlocal greeting_clip
            with greeting_lock:
                if greeting_clip is not None:return greeting_clip
                clip=synthesize_with_info(GREETING)
                # Do not cache a transient local model failure for the whole process.
                h=2166136261
                for n in clip.data:h=((h^n)*16777619)&0xffffffff
                result=(clip,h)
                if not clip.fallback:greeting_clip=result
                return result
        def prepare_greeting(valid):
            if not device or not valid():return False
            if device.get_caps().get('greeting_cache') is not True:return False
            clip,h=greeting_audio()
            if clip.fallback:return False
            return device.preload_greeting(clip.data,h,valid)
        def board_speak(text,began,valid):
            if not valid() or not speaker_volume('read'):return
            if text==GREETING:
                clip,h=greeting_audio()
                if not valid():return
                if device and not clip.fallback and speaker_volume('read')==3:
                    result=device.play_greeting(clip.data,h,began,valid)
                    if result is not False:
                        return {**result,'tts':clip.info()} if result else None
            else:clip=synthesize_with_info(text)
            if not valid():return
            level=speaker_volume('read')
            if not level:return
            result=playback(speaker_pcm(clip.data,level),a.voice_port,began=began,valid=valid,device=device)
            return {**result,'tts':clip.info()} if result else None
        speak=board_speak
        if bilingual_demo:
            from demo_bilingual import render_english
            from voice_bridge import synthesize_windows, SpeechTooLong
            from tts_provider import Clip
            def speak_english(text,began,valid):
                if not valid() or not speaker_volume('read'):return None
                clips=render_english(text,lambda s:synthesize_windows(s,english=True),SpeechTooLong,valid)
                result=None
                for pcm in clips:
                    level=speaker_volume('read')
                    if not valid() or not level:return None
                    result=playback(speaker_pcm(pcm,level),a.voice_port,began=began,valid=valid,device=device)
                    if not result:return None
                return {**result,'tts':Clip(clips[-1],'windows','Microsoft Zira Desktop').info()} if result else None
    d=Dialogue(lookup=lambda q,o:remember(asyncio.run(search(q)),o),plan=route,model=parse_intent,
        speak=speak,stt=OfflineASR(os.environ.get('EDGEGUIDE_STT_MODEL'), language=os.environ.get('EDGEGUIDE_ASR_LANGUAGE','zh')),
        compass=device.compass if device else None,
        device_listen=device.record if device else None,
        arm_device=device.arm if device and os.environ.get("EDGEGUIDE_R41_NEW_PIC")=="1" else None,
        board_keyword=device.record_keyword if device else None,
        board_keyword_ready=device.keyword_ready if device else None,
        prepare_greeting=prepare_greeting if device else None,
        keyword_metrics=(lambda:device.last_keyword_metrics) if device else None,
        map_label='高德地图' if amap else 'Photon / Valhalla',
        map_city=amap.city if amap else None,
        nearby=nearby if amap else None,live_position=live_position,
        default_muted=os.environ.get("EDGEGUIDE_R41_QUIET")=="1")
    if os.environ.get('EDGEGUIDE_AGENT_RUNTIME','1')!='0':
        from xiaolu_agent import Agent
        from xiaolu_memory import Memory
        d.agent=Agent(bilingual=bilingual_demo)
        d.speak_english=speak_english
        d.agent_memory=Memory()
        d.agent_outing=agent_outing if amap else None
        d.agent_location=agent_location
    if device:
        d.device_toggle=device.record_toggle if os.environ.get("EDGEGUIDE_K1_TOGGLE")=="1" else None
        d.speaker_volume=speaker_volume
        board_gnss=device.gnss
        board_gnss_state=device.gnss_state
        d.terminal_hardware=device.terminal_state
        device.start(d.wake_from_device,button_callback=d.display_button)
    return d
dialogue=setup_dialogue() if os.environ.get('EDGEGUIDE_R41')=='1' else None
def voice_page(name):
    if not dialogue:return b''
    data=(folder/name).read_bytes()
    if getattr(dialogue,'speak_english',None):
        data=data.replace(b'</head>',b'<meta name="edgeguide-bilingual-demo" content="enabled"></head>',1)
    if getattr(dialogue,'device_toggle',None):
        data=data.replace(b'</head>',b'<meta name="edgeguide-k1-toggle" content="enabled"></head>',1)
    if getattr(dialogue.stt,'language','zh')=='auto':
        data=data.replace(b'</head>',b'<meta name="edgeguide-asr-language" content="auto"></head>',1)
    return data
dialog_html=voice_page('dialogue.html')
screen_html=voice_page('screen.html')

from journey_voice import UUID, JourneyReadClient, JourneyUnavailable
voice_origin=os.environ.get('EDGEGUIDE_JOURNEY_ORIGIN','')
if voice_origin and not re.fullmatch(r'http://127\.0\.0\.1:[1-9][0-9]{0,4}',voice_origin):
    raise ValueError('Invalid explicit loopback voice proxy origin')
voice_host=voice_origin.removeprefix('http://')
voice_bindings={}
voice_lease_seconds=35
voice_client=JourneyReadClient(port=int(os.environ.get('EDGEGUIDE_JOURNEY_BACKEND_PORT','8000')))
def binding_live(binding):
    return binding.get('expires',0)>time.monotonic()
def bound_answer(owner,question):
    with dialogue.mu:
        b=voice_bindings.get(owner)
        if not b or not binding_live(b):raise JourneyUnavailable('行程授权已结束，请重新绑定')
        bearer,jid=b['bearer'],b['id']
    result=voice_client.answer(bearer,jid,question)
    with dialogue.mu:
        if voice_bindings.get(owner) is not b or not binding_live(b):
            raise JourneyUnavailable('行程授权已更新，已丢弃旧回复')
    return result
if dialogue:
    dialogue.journey_read=bound_answer
    dialogue.journey_alive=binding_live

class H(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def answer(self,code,data=None,cookie=None,html=None,cookie_age=3600):
        raw=(page if html is None else html) if data is None else json.dumps(data,ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header('Content-Type','text/html; charset=utf-8' if data is None else 'application/json; charset=utf-8')
        self.send_header('Cache-Control','no-store');self.send_header('Referrer-Policy','no-referrer')
        if cookie:self.send_header('Set-Cookie','edgeguide_sid='+cookie+'; Path=/edgeguide-wallet/; HttpOnly; SameSite=Strict; Max-Age='+str(cookie_age))
        self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
    def owner(self):
        c=SimpleCookie();c.load(self.headers.get('Cookie',''))
        v=c.get('edgeguide_sid');s=v.value if v else ''
        return s if re.fullmatch(r'[A-Za-z0-9_-]{32}',s) else None
    def supplied_bearer(self):
        raw=self.headers.get('Authorization','')
        return raw[7:] if raw.startswith('Bearer ') and 7<len(raw)<=4103 and raw[7:].isascii() else ''
    def voice_host_allowed(self):
        return self.headers.get('Host') in (f'127.0.0.1:{a.port}',voice_host) and bool(self.headers.get('Host'))
    def voice_access(self,owner):
        with dialogue.mu:
            b=voice_bindings.get(owner)
            if not b:return self.voice_host_allowed()
            return (self.voice_host_allowed() and self.headers.get('Host')==voice_host
                    and binding_live(b) and hmac.compare_digest(b['bearer'],self.supplied_bearer()))
    def revoke_voice(self,owner):
        with dialogue.mu:
            b=voice_bindings.pop(owner,None)
            if b:b['expires']=0
            d=dialogue.session(owner)
            dialogue.stop(owner)
            d['events'].clear()
            d['id']=secrets.token_hex(8)
            d.pop('private_lease',None)
            d.pop('agent_state',None)
            d.pop('agent_selected',None)
            d.pop('terminal_reply',None)
            d['previous']={}
            if dialogue.board_owner==owner:dialogue.board_owner=None
            if dialogue.arm_owner==owner:dialogue.arm_owner=None
    def voice_binding_action(self,owner,action,body):
        with dialogue.mu:
            for previous,b in list(voice_bindings.items()):
                if not binding_live(b):self.revoke_voice(previous)
        if not voice_origin or self.headers.get('Host')!=voice_host or self.headers.get('X-EdgeGuide')!='1':
            return self.answer(403,{'error':'请从已登录的本机 CityNexus 行程打开'})
        token=self.supplied_bearer()
        if not token:return self.answer(401,{'error':'请先登录 CityNexus'})
        if action=='dialog-bind-journey':
            jid=body.get('journey')
            if not isinstance(jid,str) or not UUID.fullmatch(jid):
                raise ValueError('行程标识无效')
            with dialogue.mu:
                if not self.voice_access(owner):return self.answer(403,{'error':'语音票夹身份不匹配'})
            voice_client.answer(token,jid,'下一站')
            with dialogue.mu:
                if not self.voice_access(owner):return self.answer(403,{'error':'语音票夹身份不匹配'})
                self.revoke_voice(owner)
                b={'bearer':token,'id':jid,'expires':time.monotonic()+voice_lease_seconds}
                voice_bindings[owner]=b
                dialogue.session(owner)['private_lease']=b
            return self.answer(200,{'bound':True})
        with dialogue.mu:
            if not self.voice_access(owner) or owner not in voice_bindings:
                return self.answer(403,{'error':'行程授权已结束'})
            b=voice_bindings[owner]
            if action!='dialog-renew-journey':
                self.revoke_voice(owner)
                return self.answer(200,{'bound':False})
        try:voice_client.authorize(token,b['id'])
        except JourneyUnavailable:
            with dialogue.mu:
                if voice_bindings.get(owner) is b:self.revoke_voice(owner)
            raise
        with dialogue.mu:
            if voice_bindings.get(owner) is not b or not binding_live(b):
                return self.answer(403,{'error':'行程授权已结束'})
            b['expires']=time.monotonic()+voice_lease_seconds
            return self.answer(200,{'bound':True})
    def do_GET(self):
        if self.path==root+'map-info':return self.answer(200,map_info())
        if dialogue and self.path in (root+'dialog',root+'screen'):
            if not self.voice_host_allowed():return self.answer(403,{'error':'仅本机可访问'})
            owner=self.owner()
            return self.answer(200,cookie=None if owner else secrets.token_urlsafe(24),html=screen_html if self.path==root+'screen' else dialog_html)
        if dialogue and self.path.startswith(root+'dialog-events?after='):
            try:
                owner=self.owner()
                if not owner:return self.answer(403,{'error':'请先进入语音票夹'})
                if not self.voice_access(owner):return self.answer(403,{'error':'行程授权已结束，请刷新后重新绑定'})
                after=int(self.path.split('after=',1)[1])
                return self.answer(200,{**dialogue.state(owner,after),'gnss':board_gnss_state() if board_gnss_state else 'offline'})
            except ValueError:return self.answer(422,{'error':'会话参数无效'})

        if self.path==root:self.answer(200,cookie=None if self.owner() else secrets.token_urlsafe(24))
        else:self.send_error(404)
    def do_POST(self):
        f=self.path.removeprefix(root) if self.path.startswith(root) else ''

        if dialogue and f in ('dialog-start','dialog-arm','dialog-stop','dialog-screen-arm','dialog-screen-page','dialog-screen-record','dialog-chat','dialog-chat-preference','dialog-chat-clear','dialog-submit','dialog-compass','dialog-record','dialog-select','dialog-audio-mode','dialog-calibrate','dialog-keyword-mode','dialog-keyword-chunk','dialog-board-keyword','dialog-bind-journey','dialog-renew-journey','dialog-unbind-journey'):
            try:
                owner=self.owner()
                if not owner or not self.voice_host_allowed() or self.headers.get('Origin')!='http://'+self.headers.get('Host',''):
                    return self.answer(403,{'error':'请打开本机语音票夹'})
                self.connection.settimeout(5)
                n=int(self.headers.get('Content-Length','0'))
                if (f=='dialog-chat' and n>2500) or not 0<n<520000 or (f not in ('dialog-submit','dialog-chat','dialog-keyword-chunk') and n>128) or (f=='dialog-keyword-chunk' and n>180200):raise ValueError('请求大小无效')
                b=json.loads(self.rfile.read(n))
                if not isinstance(b,dict):raise ValueError('请求格式无效')
                if f in ('dialog-bind-journey','dialog-renew-journey','dialog-unbind-journey'):
                    return self.voice_binding_action(owner,f,b)
                if not self.voice_access(owner):return self.answer(403,{'error':'行程授权已结束'})
                if f=='dialog-board-keyword':
                    if self.headers.get('X-EdgeGuide')!='1':return self.answer(403,{'error':'请使用本机票夹'})
                    return self.answer(200,dialogue.board_keyword_mode(owner,b))
                if f.startswith('dialog-keyword-'):
                    if self.headers.get('X-EdgeGuide')!='1':
                        return self.answer(403,{'error':'唤醒只允许本机票夹调用'})
                    result=dialogue.keyword_mode(owner,b) if f=='dialog-keyword-mode' else dialogue.keyword_chunk(owner,b)
                    return self.answer(200,result)
                if f=='dialog-compass':
                    if not dialogue.compass:return self.answer(409,{'error':'未连接 R4.1 罗盘固件'})
                    c=dialogue.compass_status(owner)
                    return self.answer(200,{k:c.get(k) for k in ('chip','heading','x','y','z','calibrated')})
                if f=='dialog-screen-record':
                    if self.headers.get('X-EdgeGuide')!='1' or b:
                        return self.answer(403,{'error':'请使用替代屏录音按钮'})
                    with dialogue.mu:
                        if dialogue.arm_owner!=owner or not dialogue.session(owner).get('screen_control'):
                            return self.answer(409,{'error':'请先连接实体按键'})
                        state=dialogue.toggle_k1(owner,dialogue.session(owner))
                    if not state:return self.answer(409,{'error':'当前未启用双按录音'})
                    return self.answer(200,{'message':state})
                if f=='dialog-screen-page':
                    if self.headers.get('X-EdgeGuide')!='1':return self.answer(403,{'error':'请使用替代屏备用切页'})
                    return self.answer(200,dialogue.screen_page(owner,b))
                if f=='dialog-screen-arm':
                    if self.headers.get('X-EdgeGuide')!='1':return self.answer(403,{'error':'请从手机替代屏绑定按键'})
                    dialogue.arm(owner,screen=True)
                elif f in ('dialog-chat','dialog-chat-preference','dialog-chat-clear'):
                    if self.headers.get('X-EdgeGuide')!='1':return self.answer(403,{'error':'请使用本机替代屏'})
                    if f=='dialog-chat':dialogue.chat_submit(owner,b)
                    elif f=='dialog-chat-clear':dialogue.chat_clear(owner)
                    else:
                        dialogue.chat_preference(owner,b)
                        if 'memory' in b:
                            return self.answer(200,{'ok':True},cookie=owner,cookie_age=2592000 if b['memory'] else 3600)
                elif f=='dialog-submit':dialogue.submit(owner,b)
                elif f=='dialog-calibrate':dialogue.run_calibration(owner)
                elif f=='dialog-audio-mode':dialogue.audio_mode(owner,b)
                elif f=='dialog-select':dialogue.select(owner,b)
                elif f=='dialog-record':dialogue.record_one(owner)
                elif f=='dialog-start':dialogue.start(owner)
                elif f=='dialog-stop':dialogue.stop(owner)
                else:dialogue.arm(owner)
                return self.answer(200,{'ok':True})
            except ValueError as ex:return self.answer(422,{'error':str(ex)[:120]})
            except Exception:return self.answer(503,{'error':'语音会话当前不可用'})

        if f not in ('search','position','position-clear','nearby','route','push','intent','voice') or self.headers.get('X-EdgeGuide')!='1' or self.headers.get('Transfer-Encoding'):self.send_error(404);return
        try:
            owner=self.owner()
            if not owner:return self.answer(403,{'error':'请重新打开票夹入口'})
            self.connection.settimeout(5)
            n=int(self.headers.get('Content-Length','0'))
            if not 0<n<4096:raise ValueError('请求大小无效')
            b=json.loads(self.rfile.read(n))
            if not isinstance(b,dict):raise ValueError('请求格式无效')
            if f in ('position','position-clear','nearby'):
                if self.headers.get('Host')!=f'127.0.0.1:{a.port}' or self.headers.get('Origin')!=f'http://127.0.0.1:{a.port}':
                    return self.answer(403,{'error':'定位仅允许本机票夹明确授权'})
            if f=='search':
                q=str(b.get('query','')).strip()
                if not 2<=len(q)<=100:raise ValueError('请填写地区和地点名称')
                out={'places':remember(asyncio.run(search(q)),owner),'map':map_info()}
            elif f=='position-clear':out=clear_position(owner)
            elif f=='nearby':out={**nearby(b.get('query'),owner),'map':map_info()}
            elif f=='intent':out=parse_intent(b)
            elif f=='voice':
                if self.headers.get('Host')!=f'127.0.0.1:{a.port}' or self.headers.get('Origin')!=f'http://127.0.0.1:{a.port}':return self.answer(403,{'error':'请从本机票夹发起播报'})
                out=voice(b,owner)
            else:out={'key':position(b,owner)} if f=='position' else route(b,owner) if f=='route' else push(b,owner,self.headers.get('X-EdgeGuide-Key',''))
            self.answer(200,out)
        except ModelUnavailable as ex:
            return self.answer(429 if ex.code in ('MODEL_BUSY','MODEL_RATE_LIMITED') else 503,
                               {'error':STATUS_MESSAGES[ex.code],'code':ex.code,'provider':'DeepSeek-Flash'})
        except MapUnavailable as ex:
            self.answer(503,{'error':str(ex),'code':ex.code,'provider':'高德地图'})
        except ValueError as ex:
            self.answer(422,{'error':str(ex)[:180]})
        except Exception:
            self.answer(503,{'error':'地图或设备服务暂不可用'})
with ThreadingHTTPServer(('127.0.0.1',a.port),H) as h:
    print(f'http://127.0.0.1:{a.port}{root}',flush=True)
    h.serve_forever()
