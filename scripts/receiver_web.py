#!/usr/bin/env python3
"""Web control UI server for HiFi-Receiver (Orange Pi 3B v2.1).

Exposes a mobile-friendly dashboard on :8091 for:
- 3.5mm Analog Jack volume & mute/disable
- Enabling / disabling all audio sources (Bluetooth, AirPlay, Spotify, DLNA, Kodi, Linux TCP)
- Connecting / disconnecting Bluetooth devices and releasing the active audio lock
- Switching HDMI display mode (auto, aerials, kodi, plasma, headless)
"""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    stream=sys.stdout,
)
log = logging.getLogger("receiver-web")

ARBITER_API_URL = os.environ.get("ARBITER_API_URL", "http://127.0.0.1:3680").rstrip("/")
SMARTHOME_API_URL = os.environ.get("SMARTHOME_API_URL", "http://127.0.0.1:3681").rstrip("/")
RECEIVER_WEB_HOST = os.environ.get("RECEIVER_WEB_HOST", "0.0.0.0")
RECEIVER_WEB_PORT = int(os.environ.get("RECEIVER_WEB_PORT", "8091"))
DISPLAY_MODE_BIN = os.environ.get("DISPLAY_MODE_BIN", "/usr/local/bin/display-mode")
ALLOWED_DISPLAY_MODES = ("auto", "aerials", "kodi", "plasma", "headless")
SAFE_ART_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}


def resolve_web_dir():
    env_dir = os.environ.get("RECEIVER_WEB_DIR")
    if env_dir and os.path.isdir(env_dir):
        return env_dir
    script_rel = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "web"))
    if os.path.isdir(script_rel):
        return script_rel
    system_dir = "/usr/local/share/hifi-receiver/web"
    if os.path.isdir(system_dir):
        return system_dir
    return script_rel


def forward_arbiter(path, method="GET", payload=None, arbiter_url=ARBITER_API_URL, timeout=5.0):
    url = f"{arbiter_url.rstrip('/')}{path}"
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    elif method == "POST":
        data = b"{}"
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            body = json.loads(raw)
        except Exception:
            body = {"ok": False, "error": raw or str(exc)}
        return exc.code, body
    except Exception as exc:
        return 503, {"ok": False, "error": f"Audio arbiter unavailable: {exc}"}


def parse_display_status(text):
    info = {
        "available": False,
        "hdmi": "unknown",
        "active_mode": "unknown",
        "aerials": "inactive",
        "kodi": "inactive",
        "plasma": "inactive",
    }
    for line in text.splitlines():
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        k = k.strip().lower()
        v = v.strip()
        if k == "hdmi":
            info["hdmi"] = v
            info["available"] = True
        elif k == "aerials-player":
            st = v.split(" ", 1)[0]
            info["aerials"] = st
            if st == "active":
                info["active_mode"] = "aerials"
        elif k == "kodi-gbm":
            st = v.split(" ", 1)[0]
            info["kodi"] = st
            if st == "active":
                info["active_mode"] = "kodi"
        elif k == "sddm":
            st = v.split(" ", 1)[0]
            info["plasma"] = st
            if st == "active":
                info["active_mode"] = "plasma"
    if info["available"] and info["active_mode"] == "unknown":
        info["active_mode"] = "headless"
    return info


def get_display_status(display_bin=DISPLAY_MODE_BIN):
    if not os.path.exists(display_bin):
        return {
            "available": False,
            "hdmi": "unavailable",
            "active_mode": "unavailable",
        }
    cmds = [[display_bin, "status"]] if os.geteuid() == 0 else [["sudo", "-n", display_bin, "status"], [display_bin, "status"]]
    for cmd in cmds:
        try:
            res = subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=3,
            )
            if res.returncode == 0 and res.stdout.strip():
                return parse_display_status(res.stdout)
        except Exception:
            continue
    return {"available": False, "hdmi": "unknown", "active_mode": "unknown"}


def set_display_mode(mode, display_bin=DISPLAY_MODE_BIN):
    if mode not in ALLOWED_DISPLAY_MODES:
        return False, f"Unsupported display mode: {mode}"
    if not os.path.exists(display_bin):
        return False, "display-mode script is not installed on this host"
    cmd = [display_bin, mode] if os.geteuid() == 0 else ["sudo", "-n", display_bin, mode]
    try:
        res = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=15,
        )
        if res.returncode != 0:
            err = res.stderr.strip() or res.stdout.strip() or f"exit {res.returncode}"
            return False, err
        return True, "ok"
    except Exception as exc:
        return False, str(exc)


def make_web_handler(
    arbiter_url=ARBITER_API_URL,
    smarthome_url=SMARTHOME_API_URL,
    web_dir=None,
    display_bin=DISPLAY_MODE_BIN,
):
    resolved_dir = web_dir or resolve_web_dir()

    class ReceiverWebHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def _send_json(self, code, payload):
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self):
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length <= 0:
                return {}
            body = self.rfile.read(length).decode("utf-8", errors="replace")
            return json.loads(body) if body.strip() else {}

        def _serve_html(self, filename):
            html_path = os.path.join(resolved_dir, filename)
            try:
                with open(html_path, "rb") as fh:
                    raw = fh.read()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            except FileNotFoundError:
                self._send_json(404, {"error": f"UI not found at {html_path}"})

        def _serve_artwork(self, query_str):
            params = urllib.parse.parse_qs(query_str)
            art_url = (params.get("url") or [""])[0].strip()
            if not art_url:
                self._send_json(400, {"error": "Missing url parameter"})
                return
            parsed = urllib.parse.urlparse(art_url)
            if parsed.scheme == "file":
                real = os.path.realpath(urllib.parse.unquote(parsed.path))
                allowed_roots = ("/tmp/", "/var/tmp/", "/private/tmp/")
                ext = os.path.splitext(real)[1].lower()
                if not any(real.startswith(r) for r in allowed_roots) or ext not in SAFE_ART_EXTS:
                    self._send_json(403, {"error": "Artwork file path not allowed"})
                    return
                try:
                    with open(real, "rb") as fh:
                        raw = fh.read(5 * 1024 * 1024)
                    ctype = "image/png" if ext == ".png" else "image/webp" if ext == ".webp" else "image/jpeg"
                    self.send_response(200)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Cache-Control", "max-age=60")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                except FileNotFoundError:
                    self._send_json(404, {"error": "Artwork not found"})
                return

            if parsed.scheme not in ("http", "https"):
                self._send_json(400, {"error": "Unsupported artwork scheme"})
                return
            try:
                req = urllib.request.Request(art_url, headers={"User-Agent": "HiFi-Receiver/1.0"})
                with urllib.request.urlopen(req, timeout=4.0) as resp:
                    ctype = resp.headers.get("Content-Type", "image/jpeg")
                    if not ctype.lower().startswith("image/"):
                        self._send_json(415, {"error": "Upstream is not an image"})
                        return
                    raw = resp.read(5 * 1024 * 1024)
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Cache-Control", "max-age=120")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            except Exception as exc:
                self._send_json(502, {"error": f"Artwork fetch failed: {exc}"})

        def _get_smarthome_status(self):
            code, sh = forward_arbiter("/status", method="GET", arbiter_url=smarthome_url, timeout=0.6)
            if code == 200 and isinstance(sh, dict):
                sh["available"] = True
                return sh
            return {"available": False, "amp_on": False}

        def do_GET(self):
            parts = self.path.split("?", 1)
            path = parts[0]
            query_str = parts[1] if len(parts) > 1 else ""
            if path in ("/", "/index.html"):
                self._serve_html("index.html")
                return
            if path in ("/now-playing", "/now-playing.html"):
                self._serve_html("now-playing.html")
                return
            if path == "/api/artwork":
                self._serve_artwork(query_str)
                return
            if path == "/health":
                self._send_json(200, {"ok": True})
                return
            if path == "/api/status":
                code, status = forward_arbiter("/status", method="GET", arbiter_url=arbiter_url)
                if code == 200:
                    status["display"] = get_display_status(display_bin)
                    status["smarthome"] = self._get_smarthome_status()
                    self._send_json(200, {"ok": True, "status": status})
                else:
                    self._send_json(code, status)
                return
            if path == "/api/smarthome/status":
                sh = self._get_smarthome_status()
                self._send_json(200, {"ok": True, "smarthome": sh})
                return
            self._send_json(404, {"error": "Not found"})

        def do_POST(self):
            path = self.path.split("?", 1)[0]
            try:
                body = self._read_json()
            except json.JSONDecodeError as exc:
                self._send_json(400, {"ok": False, "error": f"Invalid JSON: {exc}"})
                return

            arbiter_routes = {
                "/api/output/mute": ("/output/mute", 5.0),
                "/api/output/volume": ("/output/volume", 5.0),
                "/api/sources/toggle": ("/sources/toggle", 6.0),
                "/api/sources/select": ("/sources/select", 6.0),
                "/api/sources/control": ("/sources/control", 4.0),
                "/api/sources/release": ("/sources/release", 5.0),
                "/api/night": ("/night", 5.0),
                "/api/announce": ("/announce", 35.0),
                "/api/bt/disconnect": ("/bt/disconnect", 5.0),
                "/api/bt/connect": ("/bt/connect", 5.0),
            }
            if path in arbiter_routes:
                target_path, tmo = arbiter_routes[path]
                code, resp = forward_arbiter(
                    target_path,
                    method="POST",
                    payload=body,
                    arbiter_url=arbiter_url,
                    timeout=tmo,
                )
                if code == 200 and isinstance(resp.get("status"), dict):
                    resp["status"]["display"] = get_display_status(display_bin)
                    resp["status"]["smarthome"] = self._get_smarthome_status()
                self._send_json(code, resp)
                return

            bridge_routes = {
                "/api/smarthome/amp": "/amp/power",
                "/api/smarthome/projector": "/projector/scene",
                "/api/tv/cec": "/tv/cec",
            }
            if path in bridge_routes:
                code, resp = forward_arbiter(
                    bridge_routes[path],
                    method="POST",
                    payload=body,
                    arbiter_url=smarthome_url,
                    timeout=8.0,
                )
                self._send_json(code, resp)
                return

            if path == "/api/display":
                mode = str(body.get("mode", "")).strip()
                ok, msg = set_display_mode(mode, display_bin=display_bin)
                disp = get_display_status(display_bin)
                self._send_json(
                    200 if ok else 400,
                    {"ok": ok, "error": None if ok else msg, "display": disp},
                )
                return

            self._send_json(404, {"error": "Not found"})

    return ReceiverWebHandler


def create_server(
    host=RECEIVER_WEB_HOST,
    port=RECEIVER_WEB_PORT,
    arbiter_url=ARBITER_API_URL,
    smarthome_url=SMARTHOME_API_URL,
    web_dir=None,
    display_bin=DISPLAY_MODE_BIN,
):
    handler = make_web_handler(
        arbiter_url=arbiter_url,
        smarthome_url=smarthome_url,
        web_dir=web_dir,
        display_bin=display_bin,
    )
    return ThreadingHTTPServer((host, port), handler)


def main():
    server = create_server()
    log.info(
        "HiFi-Receiver Web UI listening on http://%s:%d (arbiter: %s)",
        RECEIVER_WEB_HOST,
        server.server_address[1],
        ARBITER_API_URL,
    )
    server.serve_forever()


if __name__ == "__main__":
    main()
