"""Bind the agent to R4.6's real device, wallet and authorized Journey tools."""
import re
import secrets
from xiaolu_agent import (state, append_turn, known_place, place_rows, brief_route,
                          require_string, clip, Cancelled, JOURNEY_QUESTIONS, MODES)
from deepseek_intent import ModelUnavailable, STATUS_MESSAGES


def get_state(dialogue,owner,d):
    if 'agent_state' not in d:
        loaded=None
        if dialogue.agent_memory and not d.get('private_lease') and d.get('remember_agent'):
            try:loaded=dialogue.agent_memory.load(owner)
            except Exception:pass
        d['agent_state']=loaded[0] if loaded else state()
        if loaded and not d.get('preferred_mode') and loaded[1] in MODES:d['preferred_mode']=loaded[1]
    return d['agent_state']


def memory_setting(dialogue,owner,d,enabled):
    if type(enabled) is not bool:raise ValueError('记忆设置无效')
    if d.get('private_lease') and enabled:raise ValueError('私人行程会话只保留本轮上下文')
    if d['busy']:raise ValueError('请等本轮结束再调整记忆')
    d['remember_agent']=enabled
    if not dialogue.agent_memory:return
    if enabled:
        s=get_state(dialogue,owner,d)
        dialogue.agent_memory.save(owner,s,d.get('preferred_mode'))
    else:dialogue.agent_memory.clear(owner)


def clear_memory(dialogue,owner,d):
    d.pop('agent_state',None)
    d.pop('agent_selected',None)
    d['remember_agent']=False
    if dialogue.agent_memory:dialogue.agent_memory.clear(owner)


def run_turn(dialogue,owner,d,g,q):
    from dialogue import STOP, VOICE_CHOICE, spoken_text, exact_place
    if STOP.fullmatch(q):
        dialogue.stop(owner)
        return None
    if len(spoken_text(q))<2:return None
    def valid():return dialogue.valid(d,g)
    def emit(kind,**args):
        if not valid():raise Cancelled()
        dialogue.emit(d,g,kind,**args)
    with dialogue.mu:
        s=get_state(dialogue,owner,d)
        selected=d.pop('agent_selected',None)
        pending=d.get('pending')
        m=VOICE_CHOICE.fullmatch(q)
        if m:
            if not pending or not pending.get('agent'):return {'answer':'现在没有待选地点。','speech':'现在没有待选地点。'}
            ix=int(m[1])-1 if m[1].isdigit() else {'一':0,'二':1,'两':1,'三':2,'四':3,'五':4,'六':5,'七':6,'八':7,'九':8}[m[1]]
            if not 0<=ix<len(pending['options']):return {'answer':'没有这个选项，请重新选择。','speech':'没有这个选项。'}
            selected=pending['options'][ix];q=pending['query']
            d['pending']=None
            emit('PLACE_CHOSEN',message='已确认 '+selected['name'])
        elif pending and pending.get('agent'):
            d['pending']=None
            emit('PLACE_CHOICES_CLEARED',message='根据新要求继续')
    def finish(answer,speech=None):
        return {'answer':answer,'speech':speech or answer[:55]}
    def save_result(result):
        with dialogue.mu:
            if not valid():return None
            # Private CityNexus responses never enter subsequent remote-model history.
            if not d.get('private_lease'):
                append_turn(s,'user',q)
                append_turn(s,'assistant',result['answer'])
                if d.get('remember_agent') and dialogue.agent_memory:
                    try:dialogue.agent_memory.save(owner,s,d.get('preferred_mode'))
                    except Exception:emit('MEMORY_NOTICE',message='本轮记忆保留在内存，磁盘保存未完成')
            return result

    if re.match(r'^(?:请)?记住[：:，, ]*',q):
        fact=re.sub(r'^(?:请)?记住[：:，, ]*','',q).strip().rstrip('。！？.!?').rstrip()
        if not 2<=len(fact)<=150:return finish('请说出想记住的内容。')
        if d.get('private_lease'):return finish('当前是私人行程。请在普通小路会话里保存偏好。')
        # Only explicit user text, not a model inference.
        if len(s['facts'])>=12:s['facts'].pop(next(iter(s['facts'])))
        s['facts'][secrets.token_hex(4)]=fact
        return save_result(finish('记住了：'+fact+'。'+('以后在这台设备也会记得。' if d.get('remember_agent') else '这段会话里会记得。'),'记住啦。'))
    if re.fullmatch(r'(?:你)?(?:记得|记住了)(?:我)?(?:什么|哪些)(?:事情|偏好)?[？?。]?',q):
        facts=list(s['facts'].values())
        return finish('我明确记住了：'+'；'.join(facts) if facts else '你还没有让我保存具体偏好。','屏幕上是我记住的偏好。' if facts else '还没有明确保存的偏好。')

    tools={}
    if dialogue.live_position:
        def location(args,s):
            if args:raise ValueError('定位工具不需要参数')
            loc=(dialogue.agent_location or dialogue.live_position)(owner)
            area=' '.join(filter(None,[loc.get('city'),loc.get('district')]))
            return {'ref':'here','source':loc['source'],'city':loc.get('city'),'district':loc.get('district'),
                    'region_error':loc.get('region_error'),'summary':'采用'+loc['source']+(' · '+area if area else '')}
        tools['location']=location

    def search(args,s):
        term=require_string(args,'query')
        hits=dialogue.lookup(term,owner)
        rows=place_rows(s,hits)
        exact=[row['ref'] for row,hit in zip(rows,hits) if exact_place(term,hit)]
        return {'places':rows,'exact_refs':exact,'summary':f'{dialogue.search_provider}返回{len(rows)}个候选'}
    if dialogue.lookup:tools['search']=search

    def anchor(args,s):
        ref=args.get('anchor')
        if ref is None or ref=='here':return None
        if not isinstance(ref,str):raise ValueError('地标引用无效')
        return known_place(s,ref)['key']

    if dialogue.nearby:
        def nearby(args,s):
            term=require_string(args,'query')
            key=anchor(args,s)
            r=dialogue.nearby(term,owner,key) if key else dialogue.nearby(term,owner)
            rows=place_rows(s,r['places'])
            emit('NEARBY_RESULTS',provider=dialogue.search_provider,query=term,places=rows[:3],message='基于'+r['source'])
            return {'places':rows,'source':r['source'],'summary':f'{r["source"]} · 返回{len(rows)}个候选'}
        tools['nearby']=nearby

    def endpoint(ref,s):
        if ref=='here':
            if not dialogue.live_position:raise ValueError('定位未连接')
            loc=dialogue.live_position(owner)
            return loc['key'],loc['source']+'起点'
        p=known_place(s,ref)
        return p['key'],p['info']['name']

    if dialogue.plan:
        def route(args,s):
            origin=require_string(args,'origin',20);dest=require_string(args,'destination',20)
            mode=require_string(args,'mode',10)
            if mode not in MODES:raise ValueError('不支持的出行方式')
            if mode=='transit' and not dialogue.map_city:raise ValueError('公共交通需开启高德')
            if origin==dest:raise ValueError('起点和目的地相同')
            # Resolve other endpoint before the short-lived GNSS fix.
            if origin=='here':
                dst,dname=endpoint(dest,s);src,oname=endpoint(origin,s)
            else:
                src,oname=endpoint(origin,s);dst,dname=endpoint(dest,s)
            if not valid():raise Cancelled()
            r=dialogue.plan({'origin':src,'destination':dst,'mode':mode},owner)
            if not valid():raise Cancelled()
            out=brief_route(r,oname,dname,mode)
            out['summary']=f'{out["provider"]} · {out["minutes"]}分钟'
            old=s['task']
            comparisons=list(old.get('comparisons',[])) if old.get('origin_ref')==origin and old.get('destination_ref')==dest else []
            comparisons=[r for r in comparisons if r.get('mode')!=mode]+[out]
            s['task']={'origin':oname,'destination':dname,'origin_ref':origin,'destination_ref':dest,'mode':mode,'last_route':out,'comparisons':comparisons[-3:]}
            d['previous']={'origin':'当前位置' if origin=='here' else oname,'destination':dname,'mode':mode,'time_min':out['minutes']}
            emit('ROUTE',destination=dname,minutes=out['minutes'],meters=out['meters'],mode=mode,
                 provider=out['provider'],steps=out['steps'],message='实际地图估算')
            emit('AGENT_ROUTE_OPTION',**out)
            return out
        tools['route']=route

    if dialogue.agent_outing:
        def outing(args,s):
            term=require_string(args,'query')
            target=require_string(args,'return_by',40)
            mode=require_string(args,'mode',10)
            stay=args.get('stay_min',30)
            from xiaolu_agent import effective_return, CHINA
            from datetime import datetime
            window=None
            if d.get('private_lease') and dialogue.journey_read:
                current=dialogue.journey_read(owner,'最迟出发')
                if current:
                    window=current.get('return_window') or {}
                    if not valid():raise Cancelled()
                    emit('JOURNEY_CONTEXT',message=current['text'],evidence=current['evidence'],journey_path=current['journey_path'])
            deadline,protection=effective_return(target,datetime.now(CHINA),window)
            key=anchor(args,s)
            params=(term,owner,deadline.isoformat(),mode,stay,valid)
            result=dialogue.agent_outing(*params,key) if key else dialogue.agent_outing(*params)
            if not valid():raise Cancelled()
            result['protection']=protection
            emit('AGENT_OUTING',**result)
            if d.get('private_lease'):
                # Keep the exact private schedule deadline on the authorized
                # screen. The model gets only derived feasible outing options.
                safe={**result}
                safe.pop('return_by',None)
                safe['candidates']=[{k:v for k,v in row.items() if k!='latest_leave'} for row in result['candidates']]
                s['task']={'outing_query':term,'mode':mode,'stay_min':stay,'outing':safe}
                return safe
            s['task']={'outing_query':term,'return_by':result['return_by'],'mode':mode,
                       'stay_min':stay,'outing':result}
            return result
        tools['outing']=outing

    if dialogue.compass:
        def compass(args,s):
            if args:raise ValueError('罗盘工具不需要参数')
            r=dialogue.compass_status(owner)
            calibrated=r.get('calibrated') is True
            emit('COMPASS_STATE',heading=r.get('heading'),calibrated=calibrated)
            return {'calibrated':calibrated,'heading':r.get('heading') if calibrated else None,
                    'reference':'磁北','summary':'已校准磁北朝向' if calibrated else '已读取罗盘，尚未校准'}
        tools['compass']=compass

    if dialogue.journey_read and d.get('private_lease'):
        def journey(args,s):
            kind=require_string(args,'kind',30)
            if kind not in JOURNEY_QUESTIONS:raise ValueError('行程查询类型无效')
            result=dialogue.journey_read(owner,JOURNEY_QUESTIONS[kind])
            if not result:raise ValueError('行程暂不可用')
            emit('JOURNEY_CONTEXT',message=result['text'],evidence=result['evidence'],journey_path=result['journey_path'])
            return {'summary':'已在本地读取授权行程，详细事实直接显示','local_answer':result['text']}
        tools['journey']=journey

    try:
        result=dialogue.agent.run(s,q,tools=tools,emit=emit,valid=valid,
                                  reasoning=bool(d.get('show_reasoning')),preferred=d.get('preferred_mode'),selected=selected)
    except Cancelled:return None
    except ModelUnavailable as ex:
        # A provider outage must not disable an explicit local route or device command.
        from dialogue import WHERE_AM_I, EXPLICIT, ETA, DEVICE_DIRECTION, nearby_category
        simple=(WHERE_AM_I.fullmatch(q) or EXPLICIT.search(q) or ETA.fullmatch(q)
                or DEVICE_DIRECTION.search(q) or nearby_category(q))
        if simple and not selected and valid():
            emit('AGENT_FALLBACK',message='模型暂未响应，直接执行可确定的本地工具')
            try:local=dialogue.solve_legacy(owner,d,g,q)
            except Exception:local=None
            if local:
                if d.get('previous'):s['task']={'last_local_route':dict(d['previous'])}
                result=finish(local)
            else:result=finish(STATUS_MESSAGES.get(ex.code,'本轮暂未得到结果，可以继续原任务。'))
        else:result=finish(STATUS_MESSAGES.get(ex.code,'模型暂不可用。你可以稍后继续同一任务。'))
    if not valid():return None
    if result.get('choice'):
        choice=result['choice']
        decision=secrets.token_hex(6)
        options=choice['options']
        with dialogue.mu:
            if not valid():return None
            d['pending']={'agent':True,'role':'agent','chosen':{},'options':options,
                          'query':choice['query'],'decision':decision,'focus':0}
        emit('TASK_NEEDS_DECISION',message=choice['question'],decision=decision,
             options=[' · '.join(filter(None,(p['name'],p['area'],p['locality']))) for p in options])
    return save_result(result)
