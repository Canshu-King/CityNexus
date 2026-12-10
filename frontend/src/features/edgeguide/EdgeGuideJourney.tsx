import { useCallback, useEffect, useRef, useState } from "react";
import { cityNexusApi, type Activity, type JourneyRecord } from "../../api/citynexus";
import type { JourneyTwin } from "../../contracts/journeyTwin";
import { readTravelerBearer, subscribeTravelerBearer } from "../../lib/travelerSession";
import { JOURNEY_ID_SEGMENT } from "../../lib/journeyLink";
import { TERMINAL_ACTIVITY_STATES } from "../../lib/executionWindow";
import { encodeHostLine } from "./protocol.js";
import "./EdgeGuideJourney.css";

type View = {
  journey: JourneyRecord; twin: JourneyTwin; current: Activity | null;
  next: Activity | null; activities: Activity[]; cursorResolved: boolean;
};
type DeviceState = {
  serial_open: boolean; firmware: string | null;
  status: null | { pic_online: boolean; gps_fix: boolean; mode: string; alarm: number; lat?: number; lon?: number };
  event: null | { index: number; id: string; action: string };
};
const actions: Record<string, string> = {
  NEXT: "查看下一站", NEARBY: "查询附近地点", REPLAN: "申请重新规划",
  CONFIRM: "确认操作", DISRUPTION: "上报行程异常", CANCEL: "取消操作",
};
const results: Record<string, string> = {
  ACK: "PIC 已确认应用本次行程摘要",
  NACK: "设备拒绝了本次行程摘要",
  ACK_TIMEOUT: "没有收到设备确认，不能认定同步成功",
  BUSY: "设备正在处理上一项请求",
  SERIAL_UNAVAILABLE: "USB 串口不可用",
  FIRMWARE_UNSUPPORTED: "当前 ESP32 固件不支持行程协议，暂不能同步",
};

async function readView(id: string): Promise<View> {
  const [journey, first] = await Promise.all([cityNexusApi.getJourney(id), cityNexusApi.getTwin(id)]);
  if (journey.id !== id || first.journey_id !== id) throw new Error("行程标识不一致");
  if (!first.active_plan_version_id) {
    return { journey, twin: first, current: null, next: null, activities: [], cursorResolved: false };
  }
  const plan = await cityNexusApi.getPlan(first.active_plan_version_id);
  const twin = await cityNexusApi.getTwin(id);
  if (plan.journey_id !== id || twin.journey_id !== id || plan.id !== twin.active_plan_version_id)
    throw new Error("行程版本正在切换，请刷新");
  const activities = [...plan.activities].sort((a, b) => a.sequence_no - b.sequence_no);
  const cursor = twin.current_activity_id;
  const index = cursor === null
    ? activities.findIndex(a => !TERMINAL_ACTIVITY_STATES.has(a.status))
    : activities.findIndex(a => a.id === cursor);
  const cursorResolved = cursor === null || index >= 0;
  const current = index >= 0 && !TERMINAL_ACTIVITY_STATES.has(activities[index].status) ? activities[index] : null;
  const next = index >= 0
    ? activities.slice(index + 1).find(a => !TERMINAL_ACTIVITY_STATES.has(a.status)) ?? null
    : null;
  return { journey, twin, current, next, activities, cursorResolved };
}

function timeLabel(value: string | null | undefined, zone: string | undefined) {
  if (!value) return "暂无";
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return "时间无效";
  try {
    return new Intl.DateTimeFormat("zh-CN", {
      timeZone: zone, month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false,
    }).format(date);
  } catch { return value; }
}

async function gateway<T>(path: string, key: string, line?: string): Promise<T> {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), 12000);
  try {
    const response = await fetch("/api/edgeguide/" + path, {
      method: line === undefined ? "GET" : "POST",
      headers: { "X-EdgeGuide-Key": key, ...(line === undefined ? {} : { "Content-Type": "application/json" }) },
      body: line, cache: "no-store", credentials: "omit", signal: controller.signal,
    });
    if (!response.ok) throw new Error(response.status === 401 ? "网关密钥不正确" : "本地 USB 网关不可用");
    return await response.json() as T;
  } finally { window.clearTimeout(timer); }
}

export default function EdgeGuideJourney() {
  const id = (window.location.pathname.split("/")[2] || "");
  const [bearer, setBearer] = useState(readTravelerBearer);
  const [view, setView] = useState<View | null>(null);
  const [loadError, setLoadError] = useState("");
  const [loading, setLoading] = useState(false);
  const [keyInput, setKeyInput] = useState("");
  const [key, setKey] = useState("");
  const [device, setDevice] = useState<DeviceState | null>(null);
  const [deviceError, setDeviceError] = useState("");
  const [sync, setSync] = useState("");
  const [syncBusy, setSyncBusy] = useState(false);
  const generation = useRef(0);
  const lastEvent = useRef<number | null>(null);
  const loadedAt = useRef(0);
  const syncedVersion = useRef("");
  const refresh = useCallback(async () => {
    const ticket = ++generation.current;
    const session = readTravelerBearer();
    setLoadError("");
    setLoading(true);
    if (!session || !JOURNEY_ID_SEGMENT.test(id)) {
      setView(null);
      setLoadError(!session ? "请先在同一浏览器登录 CityNexus，再从行程打开设备页。" : "请从有效行程打开设备页。");
      setLoading(false);
      return null;
    }
    try {
      const fresh = await readView(id);
      if (ticket !== generation.current || readTravelerBearer() !== session) return null;
      const version = JSON.stringify([fresh.twin.active_plan_version_id, fresh.twin.current_activity_id,
        fresh.next?.id, fresh.next?.start_at, fresh.twin.context.opportunity_window]);
      if (syncedVersion.current && syncedVersion.current !== version) setSync("行程已更新，需重新同步到终端");
      loadedAt.current = Date.now();
      setView(fresh);
      return fresh;
    } catch (error) {
      if (ticket === generation.current) {
        setView(null);
        setLoadError(error instanceof Error ? error.message : "读取行程失败");
      }
      return null;
    } finally { if (ticket === generation.current) setLoading(false); }
  }, [id]);
  useEffect(() => subscribeTravelerBearer(setBearer), []);
  useEffect(() => {
    setView(null); setSync(""); syncedVersion.current = "";
    setKey(""); setKeyInput(""); setDevice(null);
    void refresh();
    return () => { generation.current++; };
  }, [bearer, refresh]);
  useEffect(() => {
    if (!key || !bearer) { setDevice(null); return; }
    let stopped = false;
    let timer: number | undefined;
    lastEvent.current = null;
    const poll = async () => {
      try {
        const fresh = await gateway<DeviceState>("state", key);
        if (stopped) return;
        setDevice(fresh); setDeviceError("");
        if (fresh.event && lastEvent.current !== null && fresh.event.index !== lastEvent.current && fresh.event.action === "NEXT")
          void refresh();
        lastEvent.current = fresh.event?.index ?? 0;
      } catch (error) {
        if (!stopped) { setDevice(null); setDeviceError(error instanceof Error ? error.message : "网关连接失败"); }
      } finally {
        if (!stopped) timer = window.setTimeout(poll, 1500);
      }
    };
    void poll();
    return () => { stopped = true; window.clearTimeout(timer); };
  }, [key, bearer, refresh]);

  const send = async () => {
    if (syncBusy || !key || !device?.status?.pic_online || !bearer) return;
    const session = readTravelerBearer();
    const linkKey = key;
    setSyncBusy(true); setSync("正在读取最新行程并发送到终端…");
    try {
      const fresh = await refresh();
      if (!fresh || session !== readTravelerBearer() || fresh.twin.projection_status !== "READY" ||
          !fresh.cursorResolved || !fresh.twin.active_plan_version_id)
        throw new Error("当前行程还没有可用的已确认执行状态");
      const w = fresh.twin.context.opportunity_window;
      const requestId = "eg-" + Date.now() + "-" + Array.from(crypto.getRandomValues(new Uint8Array(8)), n => n.toString(16).padStart(2, "0")).join("");
      const line = encodeHostLine("sync_journey", requestId, {
        journey_id: fresh.journey.id, snapshot_at: fresh.twin.snapshot_at, projection_status: "READY",
        current_activity_id: fresh.current?.id ?? null, next_activity_id: fresh.next?.id ?? null,
        next_start_at: fresh.next?.start_at ?? null, must_depart_by: w?.must_depart_by ?? null,
        next_commitment_start: w?.next_commitment_start ?? null,
      });
      const response = await gateway<{ result: string; id: string }>("send", linkKey, line);
      if (session !== readTravelerBearer()) return;
      if (response.id !== requestId) throw new Error("设备回执标识不匹配");
      if (response.result === "ACK") syncedVersion.current = JSON.stringify([
        fresh.twin.active_plan_version_id, fresh.twin.current_activity_id,
        fresh.next?.id, fresh.next?.start_at, w,
      ]);
      setSync(results[response.result] ?? "未知设备回执，不能认定同步成功");
    } catch (error) {
      if (session === readTravelerBearer()) setSync(error instanceof Error ? error.message : "同步失败");
    } finally { setSyncBusy(false); }
  };
  const windowInfo = view?.twin.context.opportunity_window;
  const zone = view?.journey.timezone;
  const state = device?.status;
  const isReady = !!(view?.cursorResolved && view?.twin.projection_status === "READY" && view?.twin.active_plan_version_id);
  return <main className="eg-journey">
    <header className="eg-head">
      <a href={JOURNEY_ID_SEGMENT.test(id) ? "/v8/" + encodeURIComponent(id) : "/revolution"}>← 返回 CityNexus</a>
      <div className="eg-kicker">CITYNEXUS / EDGEGUIDE</div>
      <a href="/edgeguide-wallet/">临时路线票夹</a>
      {isReady && JOURNEY_ID_SEGMENT.test(id) && <a href={"/edgeguide-wallet/dialog#journey="+encodeURIComponent(id)}>语音询问这趟行程</a>}
      <h1>你的旅程伴侣</h1>
      <p>{view ? view.journey.title : "从真实 CityNexus 行程读取当前活动与下一站"}</p>
      <button onClick={() => void refresh()} disabled={loading}>{loading ? "读取中…" : "刷新行程"}</button>
    </header>
    {loadError && <p className="eg-notice" role="alert">{loadError}</p>}
    {view && <>
      <section className="eg-card eg-now">
        <div className="eg-label">当前活动 · {view.twin.context.journey_status}</div>
        <h2>{view.cursorResolved ? view.current?.title ?? "暂无当前活动" : "行程位置待重新同步"}</h2>
        <p>{timeLabel(view.current?.start_at, zone)}{view.current ? " — " + timeLabel(view.current.end_at, zone) : ""}</p>
        <small>数据来源：CityNexus Journey Twin / 已确认计划</small>
      </section>
      <section className="eg-card eg-next">
        <div className="eg-label">下一站</div>
        <h2>{view.cursorResolved ? view.next?.title ?? "暂无下一项安排" : "等待最新行程"}</h2>
        <p>计划开始：{timeLabel(view.next?.start_at, zone)}</p>
        {view.next && <p>预计转场：{view.next.travel_from_prev_min} 分钟</p>}
        <div className="eg-deadline"><span>最迟出发（服务器计算）</span><strong>{timeLabel(windowInfo?.must_depart_by, zone)}</strong></div>
        <div>下一项受保护承诺：{timeLabel(windowInfo?.next_commitment_start, zone)}</div>
        {!isReady && <p className="eg-notice">当前行程状态尚未就绪，不允许写入终端。</p>}
        <small>投影状态 {view.twin.projection_status} · 快照 {timeLabel(view.twin.snapshot_at, zone)}</small>
      </section>
      <section className="eg-card">
        <h2>重要安排</h2>
        {view.twin.upcoming_commitments.length ? view.twin.upcoming_commitments.map(c =>
          <div key={c.id} className="eg-row"><span>{view.activities.find(a => a.id === c.activity_id)?.title ?? c.kind}</span>
            <small>{c.level} · {c.status}</small></div>) : <p>服务器当前未返回待保护承诺。</p>}
      </section>
    </>}
    <section className="eg-card">
      <h2>实体终端</h2>
      <p>ESP32 USB → 电脑本地网关 → CityNexus 网页</p>
      {!key ? <form onSubmit={e => { e.preventDefault(); setKey(keyInput.trim()); setKeyInput(""); setDeviceError(""); }}>
        <label htmlFor="eg-key">本地网关密钥（电脑启动时显示）</label>
        <div className="eg-connect"><input id="eg-key" type="password" value={keyInput} onChange={e => setKeyInput(e.target.value)} autoComplete="off" />
          <button disabled={!bearer || !keyInput.trim()}>连接设备</button></div>
      </form> : <button className="eg-secondary" disabled={syncBusy} onClick={() => { setKey(""); setDevice(null); setSync(""); setDeviceError(""); }}>断开网关</button>}
      {deviceError && <p role="alert">{deviceError}</p>}
      <div className="eg-row"><span>USB 网关</span><strong>{device?.serial_open ? "已连接" : "未连接"}</strong></div>
      <div className="eg-row"><span>PIC16F877A</span><strong>{state ? (state.pic_online ? "在线" : "离线") : "尚无有效业务状态"}</strong></div>
      <div className="eg-row"><span>GPS</span><strong>{state ? (state.gps_fix ? "已定位" : "未定位") : "未知"}</strong></div>
      {state?.gps_fix && state.lat !== undefined && state.lon !== undefined && <p>硬件坐标：{state.lat.toFixed(5)}, {state.lon.toFixed(5)}</p>}
      {state && <div className="eg-row"><span>PIC 风险等级</span><strong>{state.alarm}</strong></div>}
      <button className="eg-primary" disabled={!isReady || !state?.pic_online || syncBusy || !key} onClick={() => void send()}>
        {syncBusy ? "同步中…" : "同步行程到实体终端"}
      </button>
      <p role="status">{sync}</p>
      {device?.event && <div className="eg-notice">实体按键：{actions[device.event.action] ?? device.event.action}
        {device.event.action !== "NEXT" && <p><a href={"/v8/" + encodeURIComponent(id)}>在 CityNexus 中查看或确认此请求 →</a></p>}
      </div>}
      <small>只有符合业务协议的设备回执才会被视为同步成功。串口日志和 PING 不是行程确认。</small>
    </section>
    {view && <section className="eg-card"><h2>已确认计划</h2>
      {view.activities.map(a => <div className="eg-row" key={a.id}><span>{a.title}<small> · {timeLabel(a.start_at, zone)}</small></span><small>{a.status}</small></div>)}
    </section>}
  </main>;
}
