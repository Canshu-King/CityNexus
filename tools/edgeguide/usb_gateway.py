"""CityNexus EdgeGuide local USB gateway. No demo data, no cloud credentials.
Run: python tools/edgeguide/usb_gateway.py --port COM6
Requires pyserial. HTTP listens on loopback; use the opt-in Vite proxy.
"""
from __future__ import annotations
import argparse
import hmac
import json
import os
import re
import secrets
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MAX_LINE = 2048
ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
ACTIONS = {"NEXT", "NEARBY", "REPLAN", "CONFIRM", "DISRUPTION", "CANCEL"}
TIME_KEYS = ("snapshot_at", "next_start_at", "must_depart_by", "next_commitment_start")
ID_KEYS = ("journey_id", "current_activity_id", "next_activity_id")


def valid_id(value):
    return isinstance(value, str) and ID.fullmatch(value) is not None


def valid_time(value):
    if not isinstance(value, str) or len(value) > 40:
        return False
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt.tzinfo is not None
    except ValueError:
        return False


def host_message(obj):
    if not isinstance(obj, dict) or obj.get("v") != 1 or not valid_id(obj.get("id")):
        raise ValueError("invalid request")
    kind = obj.get("type")
    result = {"v": 1, "type": kind, "id": obj["id"]}
    if kind == "get_status":
        return result
    if kind != "sync_journey":
        raise ValueError("unsupported command")
    j = obj.get("journey")
    if not isinstance(j, dict) or j.get("projection_status") != "READY":
        raise ValueError("journey projection is not ready")
    clean = {"projection_status": "READY"}
    for k in ID_KEYS:
        v = j.get(k)
        if v is not None and not valid_id(v):
            raise ValueError("invalid journey identifier")
        if k == "journey_id" and v is None:
            raise ValueError("missing journey identifier")
        clean[k] = v
    for k in TIME_KEYS:
        v = j.get(k)
        if v is not None and not valid_time(v):
            raise ValueError("invalid journey timestamp")
        if k == "snapshot_at" and v is None:
            raise ValueError("missing snapshot timestamp")
        clean[k] = v
    clean["sent_at_epoch_s"] = int(time.time())
    result["journey"] = clean
    return result


def device_message(line):
    if len(line) > MAX_LINE:
        return None
    try:
        m = json.loads(line)
    except (ValueError, UnicodeError):
        return None
    if not isinstance(m, dict) or m.get("v") != 1:
        return None
    kind = m.get("type")
    if kind == "hello" and isinstance(m.get("firmware"), str) and 0 < len(m["firmware"]) <= 80:
        return {"v": 1, "type": kind, "firmware": m["firmware"]}
    if kind == "ack" and valid_id(m.get("id")) and type(m.get("ok")) is bool:
        out = {"v": 1, "type": kind, "id": m["id"], "ok": m["ok"]}
        for key in ("pic_applied", "esp_received"):
            if type(m.get(key)) is bool:
                out[key] = m[key]
        if isinstance(m.get("code"), str) and re.fullmatch(r"[A-Z0-9_]{1,32}", m["code"]):
            out["code"] = m["code"]
        return out
    if kind == "event" and valid_id(m.get("id")) and isinstance(m.get("action"), str) and m["action"] in ACTIONS:
        return {"v": 1, "type": kind, "id": m["id"], "action": m["action"]}
    if kind != "status":
        return None
    if (type(m.get("seq")) is not int or not 0 <= m["seq"] <= 9007199254740991
            or type(m.get("pic_online")) is not bool or type(m.get("gps_fix")) is not bool
            or not isinstance(m.get("mode"), str) or not re.fullmatch(r"[A-Z0-9_-]{1,24}", m["mode"])
            or type(m.get("alarm")) is not int or not 0 <= m["alarm"] <= 3):
        return None
    out = {k: m[k] for k in ("v", "type", "seq", "pic_online", "gps_fix", "mode", "alarm")}
    if "lat" in m or "lon" in m:
        lat, lon = m.get("lat"), m.get("lon")
        if (not m["gps_fix"] or type(lat) not in (int, float)
                or type(lon) not in (int, float) or not -90 <= lat <= 90 or not -180 <= lon <= 180):
            return None
        out.update(lat=lat, lon=lon)
    return out


class Bridge:
    def __init__(self, serial_port):
        self.serial = serial_port
        self.lock = threading.Condition()
        self.writer = threading.Lock()
        self.firmware = None
        self.status = None
        self.status_at = 0.0
        self.event = None
        self.event_index = 0
        self.pending = None
        self.reply = None
        self.failed = False

    def ingest(self, line):
        m = device_message(line)
        if m is None:
            return
        with self.lock:
            if m["type"] == "hello":
                self.firmware = m["firmware"]
                self.status = None
                self.status_at = 0.0
            elif m["type"] == "status":
                self.status, self.status_at = m, time.monotonic()
            elif m["type"] == "event":
                if self.event is None or self.event["id"] != m["id"]:
                    self.event_index += 1
                    self.event = {**m, "index": self.event_index}
            elif m["type"] == "ack" and self.pending == m["id"]:
                self.reply = m
            self.lock.notify_all()

    def read_loop(self):
        buffer = bytearray()
        dropping = False
        try:
            while True:
                chunk = self.serial.read(256)
                for ch in chunk:
                    if ch == 10:
                        if not dropping and buffer:
                            self.ingest(bytes(buffer).rstrip(b"\r"))
                        buffer.clear()
                        dropping = False
                    elif not dropping:
                        if len(buffer) >= MAX_LINE:
                            buffer.clear()
                            dropping = True
                        else:
                            buffer.append(ch)
        except Exception:
            with self.lock:
                self.failed = True
                self.lock.notify_all()

    def state(self):
        with self.lock:
            age = time.monotonic() - self.status_at
            fresh = self.status is not None and age <= 10 and not self.failed
            return {"serial_open": not self.failed and bool(self.serial.is_open),
                    "firmware": self.firmware,
                    "status": self.status if fresh else None,
                    "status_age_s": round(age, 1) if self.status is not None else None,
                    "event": self.event}

    def request(self, raw):
        msg = host_message(raw)
        line = (json.dumps(msg, separators=(",", ":"), allow_nan=False) + "\n").encode("ascii")
        if len(line) > MAX_LINE:
            raise ValueError("request too long")
        if not self.writer.acquire(blocking=False):
            return {"result": "BUSY", "id": msg["id"]}
        try:
            with self.lock:
                if self.failed or not self.serial.is_open:
                    return {"result": "SERIAL_UNAVAILABLE", "id": msg["id"]}
                # The shipped D1 console does not speak this contract. Never send it
                # commands until the business firmware identifies itself explicitly.
                if self.firmware != "EdgeGuide-CityNexus-R1":
                    return {"result": "FIRMWARE_UNSUPPORTED", "id": msg["id"]}
                self.pending, self.reply = msg["id"], None
            try:
                count = self.serial.write(line)
                if count != len(line):
                    raise OSError("short serial write")
            except Exception:
                with self.lock:
                    self.failed = True
                return {"result": "SERIAL_UNAVAILABLE", "id": msg["id"]}
            with self.lock:
                self.lock.wait_for(lambda: self.reply is not None or self.failed, timeout=8)
                if self.reply is None:
                    return {"result": "ACK_TIMEOUT", "id": msg["id"]}
                # Firmware contract requires a positive ACK only after PIC applies
                # the matching journey update. USB write success is not an ACK.
                applied = self.reply.get("pic_applied") is True
                ok = self.reply["ok"] and (msg["type"] != "sync_journey" or applied)
                return {"result": "ACK" if ok else "NACK", "id": msg["id"],
                        "pic_applied": applied, "esp_received": True, "code": self.reply.get("code")}
        finally:
            with self.lock:
                self.pending, self.reply = None, None
            self.writer.release()


def handler_for(bridge, key):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass  # never log bearer, gateway key or journey data

        def reply(self, code, payload):
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def authorized(self):
            supplied = self.headers.get("X-EdgeGuide-Key", "")
            return hmac.compare_digest(supplied.encode("utf-8"), key.encode("utf-8"))

        def do_GET(self):
            if not self.authorized():
                return self.reply(401, {"error": "GATEWAY_KEY_REQUIRED"})
            if self.path != "/api/edgeguide/state":
                return self.reply(404, {"error": "NOT_FOUND"})
            return self.reply(200, bridge.state())

        def do_POST(self):
            if not self.authorized():
                return self.reply(401, {"error": "GATEWAY_KEY_REQUIRED"})
            if self.path != "/api/edgeguide/send":
                return self.reply(404, {"error": "NOT_FOUND"})
            if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                return self.reply(415, {"error": "JSON_REQUIRED"})
            try:
                n = int(self.headers.get("Content-Length", "0"))
                if not 0 < n <= MAX_LINE:
                    raise ValueError("invalid content length")
                self.connection.settimeout(5)
                body = json.loads(self.rfile.read(n))
                result = bridge.request(body)
            except (ValueError, OSError):
                return self.reply(400, {"error": "INVALID_REQUEST"})
            return self.reply(200, result)
    return Handler


def main():
    parser = argparse.ArgumentParser(description="EdgeGuide local USB gateway")
    parser.add_argument("--port", default="COM6", help="e.g. COM6")
    parser.add_argument("--no-device", action="store_true", help="do not claim the serial port")
    parser.add_argument("--http-port", type=int, default=8766)
    args = parser.parse_args()
    if args.no_device:
        class Disconnected:
            is_open = False
            def close(self):
                pass
        link = Disconnected()
        bridge = Bridge(link)
    else:
        import serial
        link = serial.Serial(port=None, baudrate=115200, timeout=0.2, write_timeout=1)
        link.port = args.port
        link.dtr = False
        link.rts = False
        link.open()
        bridge = Bridge(link)
        threading.Thread(target=bridge.read_loop, daemon=True).start()
    key = os.environ.get("CITYNEXUS_EDGEGUIDE_KEY") or secrets.token_urlsafe(24)
    if not os.environ.get("CITYNEXUS_EDGEGUIDE_KEY"):
        print("EdgeGuide gateway key: " + key, flush=True)
    print("Listening only on 127.0.0.1:" + str(args.http_port), flush=True)
    server = ThreadingHTTPServer(("127.0.0.1", args.http_port), handler_for(bridge, key))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        link.close()


if __name__ == "__main__":
    main()
