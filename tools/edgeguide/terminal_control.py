"""R4.8 physical-first display navigation.

The phone renders a session's selected page. Only authenticated/armed physical
events (or the explicitly named browser fallback) change that page. No GPIO
assumptions in this layer. Existing Dialogue owns all business/voice actions.
"""
import threading

PAGES=("home","route","journey","work","device")
PAGE_NAMES={"home":"对话","route":"路线","journey":"行程","work":"执行","device":"仪表"}
KEY_ACTIONS=frozenset(("K1_SHORT","K1_LONG","K2_SHORT","K2_LONG","K3_SHORT","K3_LONG",
                       "K4_SHORT","K4_LONG","ALARM_ACK")+tuple(f"M{i:02d}" for i in range(1,17)))
MATRIX_PAGES={"M01":"home","M02":"route","M03":"journey","M04":"device","M12":"work"}
MATRIX_TASKS={
    "M05":"我现在在哪里？",
    "M06":"附近有什么值得游玩的地方？",
    "M07":"附近有哪些餐厅？",
    "M08":"改用公交或地铁，比较当前路线。",
    "M09":"改为步行，重新计算当前路线。",
    "M10":"改为驾车，重新计算当前路线。",
    "M11":"比较当前目的地的步行、驾车和公共交通方案。",
}

def page(d):
    value=d.get("terminal_page","home")
    return value if value in PAGES else "home"

def set_page(d,value,manual=True):
    if value not in PAGES:raise ValueError("屏幕页面无效")
    d["terminal_page"]=value
    if manual:d["terminal_manual_turn"]=d["turn"]

def observe(d,kind,args):
    """Auto-follow results only if the user is not inspecting another page."""
    if not d.get("screen_control"):return
    if kind=="WAKE":
        d.pop("terminal_manual_turn",None)
        set_page(d,"home",False)
    elif kind=="USER_TRANSCRIPT":
        if d.get("terminal_manual_turn")!=d["turn"]:
            set_page(d,"home",False)
    elif kind=="AGENT_STEP" and args.get("step")==1:
        if d.get("terminal_manual_turn")!=d["turn"]:set_page(d,"work",False)
    elif kind in ("ROUTE","AGENT_ROUTE_OPTION","AGENT_OUTING","NEARBY_RESULTS"):
        if d.get("terminal_manual_turn")!=d["turn"]:set_page(d,"route",False)
    elif kind=="JOURNEY_CONTEXT":
        if d.get("terminal_manual_turn")!=d["turn"]:set_page(d,"journey",False)
    elif kind=="ASSISTANT_TEXT" and not args.get("progress") and args.get("message"):
        d["terminal_reply"]=str(args["message"])[:1000]
        if page(d)=="work" and d.get("terminal_manual_turn")!=d["turn"]:
            set_page(d,"home",False)
    elif kind=="IDLE":
        set_page(d,"home",False)

def snapshot(d):
    pending=d.get("pending")
    selection=None
    if pending and pending.get("options"):
        selection={"index":int(pending.get("focus",0)),"count":len(pending["options"])}
    return {"page":page(d),"last_key":d.get("terminal_key"),
            "notice":d.get("terminal_notice",""),"selection":selection}

def notice(dialogue,d,key,text):
    d["terminal_key"]=key
    d["terminal_notice"]=text
    return dialogue.emit(d,d["generation"],"SCREEN_NOTICE",key=key,message=text,page=page(d))

def move(dialogue,d,key,delta):
    pending=d.get("pending")
    if pending and pending.get("options") and dialogue.valid(d,d["generation"]):
        focus=(int(pending.get("focus",0))+delta)%len(pending["options"])
        pending["focus"]=focus
        d.pop("queued_screen_press",None)
        dialogue.emit(d,d["generation"],"CHOICE_FOCUS",index=focus,message=key+" 切换候选")
        return notice(dialogue,d,key,"候选 %d / %d"%(focus+1,len(pending["options"])))
    set_page(d,PAGES[(PAGES.index(page(d))+delta)%len(PAGES)])
    return notice(dialogue,d,key,PAGE_NAMES[page(d)])

def submit(dialogue,owner,d,text,key):
    if d["busy"]:return notice(dialogue,d,key,"当前任务仍在执行，可切页查看或长按 K4 结束")
    if not d["active"]:dialogue.start(owner,source="PIC 快捷键",greet=False)
    d["chosen"]={}
    d["busy"]=True
    d["turn"]+=1
    g=d["generation"]
    notice(dialogue,d,key,"已提交："+text)
    threading.Thread(target=dialogue.run,args=(owner,d,g,"PIC 快捷键",None,text),daemon=True).start()
    return True

def replay(dialogue,owner,d,key):
    text=d.get("terminal_reply")
    if not text:return notice(dialogue,d,key,"还没有可重播的回答")
    if d["busy"]:return notice(dialogue,d,key,"本轮仍在执行")
    if not dialogue.speak or d["muted"]:return notice(dialogue,d,key,"当前静音，完整回答在对话页")
    if not d["active"]:
        # Starting a replay must not clear the answer or run a fresh model turn.
        dialogue.start(owner,source="PIC 重播",greet=False)
        set_page(d,"home")
    d["busy"]=True
    g=d["generation"]
    notice(dialogue,d,key,"重播上次结论")
    def play():
        try:
            for i in range(0,min(len(text),72),24):
                if not dialogue.valid(d,g):break
                dialogue.audio(d,g,text[i:i+24],publish=False)
        finally:dialogue.finish(d,g,typed=True)
    threading.Thread(target=play,daemon=True).start()
    return True

def refresh(dialogue,owner,d,key,current):
    if d["busy"]:return notice(dialogue,d,key,"当前任务仍在执行")
    if current=="journey" and not (d.get("private_lease") and dialogue.journey_read):
        return notice(dialogue,d,key,"请先在 CityNexus 登录行程并绑定替代屏")
    if not d["active"]:dialogue.start(owner,source="PIC 仪表刷新",greet=False)
    set_page(d,current)
    d["busy"]=True
    g=d["generation"]
    notice(dialogue,d,key,"正在读取"+PAGE_NAMES[current])
    def read():
        try:
            if current=="journey":
                rows=[]
                evidence=None
                for q in ("下一站","最迟出发"):
                    if not dialogue.valid(d,g):return
                    try:
                        result=dialogue.journey_read(owner,q)
                        if result:
                            rows.append(result["text"]);evidence=result["evidence"]
                        else:rows.append(q+"暂未返回")
                    except Exception:rows.append(q+"暂不可用")
                if dialogue.valid(d,g):
                    dialogue.emit(d,g,"TERMINAL_JOURNEY",message="\n".join(rows),evidence=evidence)
            else:
                try:
                    loc=(dialogue.agent_location or dialogue.live_position)(owner)
                    if dialogue.valid(d,g):
                        dialogue.emit(d,g,"DEVICE_LOCATION",message=" · ".join(filter(None,[loc.get("source"),loc.get("city"),loc.get("district")])))
                except Exception:
                    if dialogue.valid(d,g):dialogue.emit(d,g,"DEVICE_LOCATION",message="尚无可用定位")
                if not dialogue.valid(d,g):return
                try:
                    r=dialogue.compass_status(owner)
                    dialogue.emit(d,g,"COMPASS_STATE",heading=r.get("heading"),calibrated=r.get("calibrated") is True)
                except Exception:
                    dialogue.emit(d,g,"COMPASS_STATE",heading=None,calibrated=False)
            if dialogue.valid(d,g):
                with dialogue.mu:notice(dialogue,d,key,"读取结束，状态见"+PAGE_NAMES[current]+"页")
        finally:dialogue.finish(d,g,typed=True)
    threading.Thread(target=read,daemon=True).start()
    return True

def confirm(dialogue,owner,d,key):
    pending=d.get("pending")
    if pending and dialogue.valid(d,d["generation"]):
        selection={"decision":pending["decision"],"index":pending.get("focus",0)}
        if d["busy"]:d["queued_screen_press"]=selection
        else:dialogue.select(owner,selection)
        return notice(dialogue,d,key,"确认当前候选")
    current=page(d)
    if current in ("journey","device"):return refresh(dialogue,owner,d,key,current)
    if current=="work":
        # Physical confirmation on the trace page toggles the actual model's
        # reasoning stream; it never fabricates reasoning in the browser.
        if d["busy"]:return notice(dialogue,d,key,"本轮执行中，下一轮可调整思考显示")
        d["show_reasoning"]=not bool(d.get("show_reasoning"))
        return notice(dialogue,d,key,"DeepSeek 思考显示："+("开" if d["show_reasoning"] else "关"))
    return replay(dialogue,owner,d,key)

def handle(dialogue,owner,d,action):
    """Caller holds Dialogue.mu and has verified screen binding."""
    if action not in KEY_ACTIONS and action!="EC11":return False
    if action=="ALARM_ACK":return notice(dialogue,d,action,"PIC 已确认本地风险提醒")
    if action=="K2_SHORT":return move(dialogue,d,action,1)
    if action=="K4_SHORT":return move(dialogue,d,action,-1)
    if action in ("M13","M14"):
        delta=1 if action=="M14" else -1
        if d.get("pending"):return move(dialogue,d,action,delta)
        dialogue.emit(d,d["generation"],"SCREEN_SCROLL",delta=delta)
        return notice(dialogue,d,action,"滚动当前页面")
    if action in ("K3_SHORT","M15","EC11"):return confirm(dialogue,owner,d,action)
    if action=="K3_LONG":return replay(dialogue,owner,d,action)
    if action in ("K4_LONG","M16"):
        dialogue.stop(owner)
        set_page(d,"home")
        return notice(dialogue,d,action,"已结束当前任务，保留已有对话")
    if action=="K2_LONG":return notice(dialogue,d,action,"PIC 已清除通信错误灯")
    if action in MATRIX_PAGES:
        set_page(d,MATRIX_PAGES[action])
        return notice(dialogue,d,action,PAGE_NAMES[page(d)])
    if action in MATRIX_TASKS:
        if d.get("pending"):
            return notice(dialogue,d,action,"先确认候选，或长按 K4 结束当前任务")
        return submit(dialogue,owner,d,MATRIX_TASKS[action],action)
    if action in ("K1_SHORT","K1_LONG"):
        if d["busy"]:return notice(dialogue,d,action,"当前任务执行中")
        if not d["active"]:
            dialogue.start(owner,source="PIC K1 "+("长按" if action.endswith("LONG") else "短按"))
            return notice(dialogue,d,action,"已唤醒小路")
        if not dialogue.device_listen:return notice(dialogue,d,action,"板载麦克风未连接")
        dialogue.record_one(owner)
        return notice(dialogue,d,action,"开始下一轮听取")
    return False
