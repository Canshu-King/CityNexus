"""Read-only CityNexus journey voice adapter, independent of the temporary-route wallet.

Only use a bearer from an explicitly authorized CityNexus browser session.
The caller owns session binding, revocation and a short lease; no token is stored here.
No model-generated time, no database writes, no proposal acceptance.
"""
from datetime import datetime, timezone
import math
import re
from urllib.parse import quote
from zoneinfo import ZoneInfo

UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
TERMINAL = {"COMPLETED", "SKIPPED", "CANCELLED"}
QUESTIONS = {
    "next": re.compile(r"下一站|下个(?:活动|地点|安排)|接下来(?:去哪|做什么|的安排)"),
    "current": re.compile(r"当前(?:活动|安排|行程)|现在(?:该做什么|的安排)"),
    "deadline": re.compile(r"最(?:晚|迟)出发|(?:什么|啥)时候(?:出发|走)|几点(?:出发|走)|多久(?:必须|需要|该)出发|还来得及|剩余时间|还能(?:玩|逛)多久"),
    "commitments": re.compile(r"重要(?:安排|预约)|受保护|(?:必须|需要)保留的(?:安排|预约)|(?:后面|下一个|还有|我的|查看)(?:的)?预约"),
    "replans": re.compile(r"(?:查看|有没有)(?:重规划|调整|改线)方案|已有(?:重规划|调整)方案|有哪些(?:重规划|调整)建议"),
    "guardian": re.compile(r"行程守护状态|查看行程风险|行程有没有风险|查看行程异常"),
}
MUTATION = re.compile(r"取消预约|改签|付款|接受方案|确认重规划|修改预约|重新安排|重新规划|重排行程|调整行程|帮我改")


class JourneyUnavailable(ValueError):
    pass


def question_kind(text):
    if not isinstance(text, str):
        return None
    if MUTATION.search(text):
        return "mutation"
    return next((k for k, p in QUESTIONS.items() if p.search(text)), None)


def _id(value):
    if not isinstance(value, str) or not UUID.fullmatch(value):
        raise JourneyUnavailable("行程或计划标识无效")
    return value


def _instant(value):
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else None
    except ValueError:
        return None


def _time(value, zone):
    dt = _instant(value)
    if dt is None:
        return "暂无"
    return dt.astimezone(zone).strftime("%m月%d日 %H:%M")


def _label(value, fallback="未命名"):
    if not isinstance(value, str) or not value.strip():
        return fallback
    return value.strip()[:120]


def _activity(item):
    if item is None:
        return None
    return {k: item.get(k) for k in ("id", "title", "start_at", "end_at", "status", "locked", "travel_from_prev_min")}


def _matching_twin(twin, journey_id, plan_id=None):
    if not isinstance(twin, dict) or twin.get("journey_id") != journey_id:
        raise JourneyUnavailable("Journey Twin 标识不一致")
    if twin.get("projection_status") != "READY":
        raise JourneyUnavailable("行程投影暂未就绪，请刷新原行程")
    if plan_id is not None and twin.get("active_plan_version_id") != plan_id:
        raise JourneyUnavailable("计划版本已变化，请重试")
    if not isinstance(twin.get("context"), dict) or _instant(twin.get("snapshot_at")) is None:
        raise JourneyUnavailable("行程快照缺少可信上下文")


def resolve_context(get_json, journey_id):
    """get_json(relative API path) must enforce the original traveler's authorization."""
    jid = _id(journey_id)
    root = "/journeys/" + quote(jid, safe="")
    journey = get_json(root)
    if not isinstance(journey, dict) or journey.get("id") != jid:
        raise JourneyUnavailable("行程标识不一致")
    first = get_json(root + "/twin")
    _matching_twin(first, jid)
    plan_id = _id(first.get("active_plan_version_id"))
    plan = get_json("/plans/" + quote(plan_id, safe=""))
    twin = get_json(root + "/twin")
    _matching_twin(twin, jid, plan_id)
    if not isinstance(plan, dict) or plan.get("id") != plan_id or plan.get("journey_id") != jid:
        raise JourneyUnavailable("计划不属于当前行程")
    items = plan.get("activities")
    if not isinstance(items, list) or any(not isinstance(a, dict) or not isinstance(a.get("id"), str) or type(a.get("sequence_no")) is not int or not isinstance(a.get("status"), str) for a in items):
        raise JourneyUnavailable("计划活动结构无效")
    items = sorted(items, key=lambda a: a["sequence_no"])
    if len({a["id"] for a in items}) != len(items) or len({a["sequence_no"] for a in items}) != len(items):
        raise JourneyUnavailable("活动顺序或标识不唯一")
    cursor = twin.get("current_activity_id")
    if "current_activity_id" not in twin:
        raise JourneyUnavailable("没有行程执行位置")
    if cursor is not None:
        ix = next((i for i, a in enumerate(items) if a["id"] == cursor), -1)
        if ix < 0:
            raise JourneyUnavailable("当前活动已经失效，请刷新原行程")
        current = items[ix] if items[ix]["status"] not in TERMINAL else None
        nxt = next((a for a in items[ix+1:] if a["status"] not in TERMINAL), None)
    else:
        # No authoritative current step yet: speak of the first upcoming item,
        # not an invented in-progress activity. This is a deliberate voice-surface rule.
        current = None
        nxt = next((a for a in items if a["status"] not in TERMINAL), None)
    zone_name = journey.get("timezone")
    if not isinstance(zone_name, str) or not zone_name:
        raise JourneyUnavailable("行程缺少时区")
    try:
        zone = ZoneInfo(zone_name)
    except Exception:
        raise JourneyUnavailable("行程时区不可用") from None
    commitments = twin.get("upcoming_commitments")
    if not isinstance(commitments, list) or any(not isinstance(c, dict) or c.get("journey_id") != jid for c in commitments):
        raise JourneyUnavailable("承诺列表无效")
    titles = {a["id"]: _label(a.get("title")) for a in items}
    protected = []
    for c in commitments:
        policy = c.get("policy") if isinstance(c.get("policy"), dict) else {}
        protected.append({
            "title": titles.get(c.get("activity_id"), _label(c.get("kind"), "重要安排")),
            "level": c.get("level"), "status": c.get("status"),
            "scheduled_start_at": policy.get("scheduled_start_at"),
        })
    win = twin["context"].get("opportunity_window")
    if win is not None and not isinstance(win, dict):
        raise JourneyUnavailable("出发时间窗口无效")
    return {
        "journey_id": jid, "plan_id": plan_id, "title": _label(journey.get("title")),
        "snapshot_at": twin["snapshot_at"], "timezone": zone.key,
        "current": _activity(current), "next": _activity(nxt), "commitments": protected,
        "window": {k: win.get(k) for k in ("must_depart_by", "next_commitment_start", "available_minutes")} if win else None,
        "context_status": twin["context"].get("journey_status"),
    }


def existing_replans(get_json, context):
    jid = _id(context["journey_id"])
    data = get_json("/journeys/" + quote(jid, safe="") + "/replans")
    if not isinstance(data, list):
        raise JourneyUnavailable("重规划建议列表不可用")
    # Recheck the active plan after the list; no automatic accept or new mutations.
    _matching_twin(get_json("/journeys/" + quote(jid, safe="") + "/twin"), jid, context["plan_id"])
    return [
        {"id": p["id"], "status": p["status"], "locked_commitments_preserved": True,
         "hard_constraints_passed": True}
        for p in data if isinstance(p, dict) and p.get("journey_id") == jid
        and p.get("base_plan_version_id") == context["plan_id"]
        and p.get("status") in ("GENERATED", "PRESENTED")
        and p.get("locked_commitments_preserved") is True and p.get("hard_constraints_passed") is True
        and isinstance(p.get("id"), str) and UUID.fullmatch(p["id"])
    ]


def answer_context(kind, context, proposals=None, now=None):
    """Returns spoken summary and a structured evidence object, no writes."""
    z = ZoneInfo(context["timezone"])
    item = context["next"] if kind == "next" else context["current"]
    if kind in ("next", "current"):
        if item is None:
            text = "当前没有已确认的下一项安排。" if kind == "next" else "当前没有已确认的正在执行活动。"
        else:
            text = ("下一站是" if kind == "next" else "当前活动是") + _label(item.get("title")) + "，计划开始时间" + _time(item.get("start_at"), z) + "。"
    elif kind == "deadline":
        w = context.get("window") or {}
        deadline = _instant(w.get("must_depart_by"))
        if deadline is None:
            text = "CityNexus 当前没有提供有效的最迟出发时间，我不会猜测。"
        else:
            # The server snapshot is the reference clock. Never silently use the host wall
            # clock to turn a classroom simulation into a real-time deadline.
            ref = now if now is not None else _instant(context["snapshot_at"])
            if ref is None or ref.tzinfo is None:
                raise JourneyUnavailable("缺少有效的时间基准")
            seconds = (deadline - ref).total_seconds()
            minutes = math.floor(seconds / 60)
            text = "最迟出发时间" + _time(w["must_depart_by"], z) + "。"
            text += ("按行程快照，出发时间已到。" if seconds <= 0 else f"按行程快照，剩余约{minutes}分钟。")
    elif kind == "commitments":
        c = context["commitments"]
        text = "当前服务器未返回待保护安排。" if not c else "当前有%d项待保护安排：" % len(c) + "；".join(
            x["title"] + ("，" + _time(x["scheduled_start_at"], z) if _instant(x.get("scheduled_start_at")) else "") for x in c[:3]) + "。"
    elif kind == "replans":
        if proposals is None:
            raise JourneyUnavailable("尚未读取真实重规划建议")
        text = ("找到%d条针对当前计划且通过硬约束与预约保护检查的已有建议。请在原行程查看并确认。" % len(proposals)
                if proposals else "当前没有通过检查且适用于此计划的已有建议。")
    elif kind == "mutation":
        text = "我不会通过语音直接修改预约或行程。请在原 CityNexus 行程中发起并确认操作。"
    else:
        raise JourneyUnavailable("此问题不属于已接入的行程只读能力")
    evidence = {"source": "CityNexus Journey Twin / Plan", "kind": kind, "journey_id": context["journey_id"],
                "plan_id": context["plan_id"], "snapshot_at": context["snapshot_at"]}
    if kind == "replans":
        evidence["source"] += " / Replans"
        evidence["proposal_ids"] = [p["id"] for p in proposals]
    result={"text": text, "evidence": evidence, "journey_path": "/v8/" + context["journey_id"]}
    if kind=="deadline":
        # Machine-readable deadline for the local outing planner; never infer it
        # from the Chinese display string or send private Journey data to a model.
        w=context.get("window") or {}
        result["return_window"]={"must_depart_by":w.get("must_depart_by"),"snapshot_at":context["snapshot_at"]}
    return result


class JourneyReadClient:
    """Fixed loopback, existing auth, no redirects/proxies, no token persistence."""
    def __init__(self, port=8000):
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("invalid backend port")
        self.base = "http://127.0.0.1:%d/api/v1" % port

    def authorize(self,bearer,journey_id):
        import httpx
        jid=_id(journey_id)
        if not isinstance(bearer,str) or not 1<=len(bearer)<=4096 or any(ord(c)<=32 or ord(c)>=127 for c in bearer):
            raise JourneyUnavailable("请先登录 CityNexus")
        try:
            with httpx.Client(timeout=5,follow_redirects=False,trust_env=False) as client:
                r=client.get(self.base+"/journeys/"+quote(jid,safe=""),headers={"Authorization":"Bearer "+bearer})
                r.raise_for_status()
                if r.json().get("id")!=jid:raise ValueError("journey mismatch")
        except (httpx.HTTPError,ValueError,AttributeError):
            raise JourneyUnavailable("行程授权不可用或已撤销") from None

    def answer(self, bearer, journey_id, question):
        import httpx
        if not isinstance(bearer, str) or not 1 <= len(bearer) <= 4096 or any(ord(c) <= 32 or ord(c) >= 127 for c in bearer):
            raise JourneyUnavailable("请先使用 CityNexus 原有登录授权")
        kind = question_kind(question)
        if kind is None:
            return None
        with httpx.Client(timeout=8, follow_redirects=False, trust_env=False,
                          headers={"Authorization": "Bearer " + bearer, "Accept": "application/json", "Cache-Control": "no-store"}) as client:
            def get_json(path):
                try:
                    response = client.get(self.base + path)
                    if response.status_code in (401, 403, 404):
                        raise JourneyUnavailable("行程授权已失效或当前行程不可访问")
                    response.raise_for_status()
                    return response.json()
                except (httpx.HTTPError, ValueError) as ex:
                    if isinstance(ex, JourneyUnavailable):
                        raise
                    raise JourneyUnavailable("CityNexus 行程接口当前不可用") from None
            ctx = resolve_context(get_json, journey_id)
            if kind == "guardian":
                stream=get_json("/journeys/"+quote(ctx["journey_id"],safe="")+"/guardian/stream")
                if not isinstance(stream,dict) or stream.get("journey_id")!=ctx["journey_id"]:
                    raise JourneyUnavailable("守护状态与当前行程不匹配")
                counts=stream.get("counts")
                if not isinstance(counts,dict) or type(counts.get("open_events")) is not int or counts["open_events"]<0:
                    raise JourneyUnavailable("没有有效的守护事件统计")
                status=stream.get("status")
                if status=="WATCH_NOT_RUNNING":
                    text="当前行程的守护服务未运行，暂时无法确认实时风险。"
                elif status=="HAS_EVENTS":
                    text=f"CityNexus 守护记录中有{counts['open_events']}项未关闭事件。请在原行程查看详情。"
                else:raise JourneyUnavailable("未知守护状态")
                return {"text":text,"evidence":{"source":"CityNexus Guardian Stream","kind":"guardian",
                         "journey_id":ctx["journey_id"],"plan_id":ctx["plan_id"],"snapshot_at":ctx["snapshot_at"]},
                        "journey_path":"/v8/"+ctx["journey_id"]}
            proposals = existing_replans(get_json, ctx) if kind == "replans" else None
            return answer_context(kind, ctx, proposals)
