"""Narrow private-hotspot relay for the existing EdgeGuide replacement screen."""
import argparse
import hmac
import http.client
import ipaddress
import os
import re
import secrets
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = "/edgeguide-wallet/"
SCREEN = ROOT + "screen"
SESSION = "edgeguide_screen_access"
POST = frozenset(ROOT + s for s in (
    "dialog-screen-arm", "dialog-screen-page", "dialog-screen-record", "dialog-select",
    "dialog-chat", "dialog-chat-preference", "dialog-stop", "dialog-compass"))
LOCAL = "127.0.0.1:8769"
RE = re.compile(r"[A-Za-z0-9_-]{32}")

def local_address(s):
    a = ipaddress.IPv4Address(s)
    if not any(a in ipaddress.IPv4Network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
        raise argparse.ArgumentTypeError("Use the private Wi-Fi IPv4 address")
    return str(a)

def make_handler(bind, port, phone, token):
    origin = f"http://{bind}:{port}"
    host = origin.removeprefix("http://")
    class H(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass  # Never log the pairing link, location, or conversation.
        def packet(self, status, body, content="application/json; charset=utf-8", headers=()):
            self.send_response(status)
            self.send_header("Content-Type", content)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            for k, v in headers:
                self.send_header(k, v)
            self.end_headers()
            if body:
                self.wfile.write(body)
        def forward(self):
            self.connection.settimeout(7)
            if self.client_address[0] not in (phone, bind) or self.headers.get("Host") != host:
                return self.packet(403, b'{"error":"Private replacement screen"}')
            if self.command == "GET" and self.path.startswith("/open/") and hmac.compare_digest(self.path[6:], token):
                return self.packet(303, b"", headers=(("Location", SCREEN),
                    ("Set-Cookie", f"{SESSION}={token}; Path=/; Max-Age=14400; HttpOnly; SameSite=Lax")))
            c = SimpleCookie()
            try:
                c.load(self.headers.get("Cookie", ""))
            except Exception:
                return self.packet(403, b'{"error":"Screen access required"}')
            if SESSION not in c or not hmac.compare_digest(c[SESSION].value, token):
                return self.packet(403, b'{"error":"Open the private pairing link first"}')
            body = None
            hdr = {"Host": LOCAL}
            sid = c.get("edgeguide_sid")
            if sid and RE.fullmatch(sid.value):
                hdr["Cookie"] = "edgeguide_sid=" + sid.value
            if self.command == "GET":
                if self.path != SCREEN and not re.fullmatch(ROOT + r"dialog-events\?after=[0-9]{1,12}", self.path):
                    return self.packet(404, b'{"error":"Screen route not available"}')
            else:
                if self.path not in POST:
                    return self.packet(404, b'{"error":"Screen control not available"}')
                if self.headers.get("Origin") != origin or self.headers.get("X-EdgeGuide") != "1":
                    return self.packet(403, b'{"error":"Same-origin screen control required"}')
                length = self.headers.get("Content-Length", "")
                if not length.isdecimal() or not 0 < int(length) <= 2500:
                    return self.packet(400, b'{"error":"Invalid request length"}')
                body = self.rfile.read(int(length))
                hdr.update(Origin="http://" + LOCAL, **{"Content-Type": "application/json", "X-EdgeGuide": "1"})
            conn = http.client.HTTPConnection("127.0.0.1", 8769, timeout=6)
            try:
                conn.request(self.command, self.path, body, hdr)
                q = conn.getresponse()
                raw = q.read(1_500_001)
                if len(raw) > 1_500_000:
                    return self.packet(502, b'{"error":"Screen response too large"}')
                if self.command=="GET" and self.path==SCREEN and q.status==200:
                    # Keep the wallet session and server-side feature markers while allowing
                    # the on-disk replacement display to be refreshed independently.
                    template=Path(__file__).with_name("screen.html").read_bytes()
                    markers=re.findall(br'<meta name="edgeguide-(?:bilingual-demo|k1-toggle|asr-language)" content="(?:enabled|auto)">',raw)
                    raw=template.replace(b'</head>',b''.join(markers)+b'</head>',1)
                cookie = q.getheader("Set-Cookie", "")
                headers = (("Set-Cookie", cookie),) if re.match(r"^edgeguide_sid=[A-Za-z0-9_-]{32};", cookie) else ()
                return self.packet(q.status, raw, q.getheader("Content-Type", "application/json"), headers)
            except (OSError, http.client.HTTPException):
                return self.packet(503, b'{"error":"EdgeGuide computer not ready"}')
            finally:
                conn.close()
        do_GET = do_POST = forward
    return H

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--bind", required=True, type=local_address)
    p.add_argument("--phone", required=True, type=local_address)
    p.add_argument("--port", type=int, default=8771)
    a = p.parse_args()
    if ipaddress.IPv4Address(a.phone) not in ipaddress.IPv4Network(a.bind + "/24", strict=False) or a.bind == a.phone:
        p.error("Use the phone address from the same private hotspot")
    token = os.environ.get("EDGEGUIDE_PHONE_ACCESS_TOKEN") or secrets.token_urlsafe(24)
    if not RE.fullmatch(token):p.error("Invalid private link token")
    with ThreadingHTTPServer((a.bind, a.port), make_handler(a.bind, a.port, a.phone, token)) as server:
        print(f"http://{a.bind}:{a.port}/open/{token}", flush=True)
        server.serve_forever()

if __name__ == "__main__":
    main()
