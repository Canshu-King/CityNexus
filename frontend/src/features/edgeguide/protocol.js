// EdgeGuide phone <-> ESP32 BLE protocol r1. PIC UART remains a separate binary link.
export const SERVICE_UUID = "6e400001-b5a3-f393-e0a9-e50e24dcca9e";
export const RX_UUID = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"; // phone writes to ESP32
export const TX_UUID = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"; // ESP32 notifies phone
export const MAX_LINE = 2048;

function validId(value) { return typeof value==="string" && /^[A-Za-z0-9_-]{1,80}$/.test(value); }

export function decodeDeviceLine(line) {
  if (typeof line!=="string" || line.length>MAX_LINE) return null;
  let m;
  try { m=JSON.parse(line); } catch { return null; }
  if (!m || Array.isArray(m) || typeof m!=="object" || m.v!==1) return null;
  if (m.type==="status") {
    if (!Number.isSafeInteger(m.seq) || m.seq<0 || typeof m.pic_online!=="boolean" || typeof m.gps_fix!=="boolean" || typeof m.mode!=="string" || !/^[A-Z0-9_-]{1,24}$/.test(m.mode) || !Number.isInteger(m.alarm) || m.alarm<0 || m.alarm>3) return null;
    const hasPosition=m.lat!==undefined || m.lon!==undefined;
    if (hasPosition && (!m.gps_fix || !Number.isFinite(m.lat) || !Number.isFinite(m.lon) || Math.abs(m.lat)>90 || Math.abs(m.lon)>180)) return null;
    return {v:1,type:"status",seq:m.seq,pic_online:m.pic_online,gps_fix:m.gps_fix,mode:m.mode,alarm:m.alarm,...(hasPosition?{lat:m.lat,lon:m.lon}:{})};
  }
  if (m.type==="hello" && typeof m.firmware==="string" && m.firmware.length>0 && m.firmware.length<=80) return {v:1,type:"hello",firmware:m.firmware};
  if (m.type==="event" && validId(m.id) && ["NEXT","NEARBY","REPLAN","CONFIRM","DISRUPTION","CANCEL"].includes(m.action)) return {v:1,type:"event",id:m.id,action:m.action};
  if (m.type==="ack" && validId(m.id) && typeof m.ok==="boolean") return {v:1,type:"ack",id:m.id,ok:m.ok};
  return null;
}

export function createLineFramer(onLine) {
  let pending="", dropping=false;
  return {
    push(chunk) {
      for (const ch of chunk) {
        if (ch==="\n") {
          if (!dropping && pending.trim()) onLine(pending.replace(/\r$/,""));
          pending=""; dropping=false;
        } else if (!dropping) {
          if (pending.length>=MAX_LINE) { pending=""; dropping=true; }
          else pending+=ch;
        }
      }
    },
    reset() { pending=""; dropping=false; },
  };
}

export function encodeHostLine(type,id,snapshot) {
  if (!validId(id)) throw new Error("Invalid EdgeGuide request ID");
  if (type==="get_status") return JSON.stringify({v:1,type,id})+"\n";
  if (type!=="sync_journey" || !snapshot || snapshot.projection_status!=="READY" || !validId(snapshot.journey_id)) throw new Error("Invalid or unavailable journey snapshot");
  const optionalId=(v)=>v==null?null:(validId(v)?v: (()=>{throw new Error("Invalid activity ID");})());
  const optionalTime=(v)=> {
    if(v==null)return null;
    if(typeof v!=="string" || v.length>40 || !Number.isFinite(Date.parse(v))) throw new Error("Invalid timestamp");
    return v;
  };
  const time=optionalTime(snapshot.snapshot_at);
  if(!time)throw new Error("Missing snapshot timestamp");
  const msg={v:1,type,id,journey:{
    journey_id:snapshot.journey_id,snapshot_at:time,projection_status:"READY",
    current_activity_id:optionalId(snapshot.current_activity_id),
    next_activity_id:optionalId(snapshot.next_activity_id),
    next_start_at:optionalTime(snapshot.next_start_at),
    must_depart_by:optionalTime(snapshot.must_depart_by),
    next_commitment_start:optionalTime(snapshot.next_commitment_start)
  }};
  const line=JSON.stringify(msg)+"\n";
  if(line.length>MAX_LINE)throw new Error("Snapshot exceeds EdgeGuide frame limit");
  return line;
}
