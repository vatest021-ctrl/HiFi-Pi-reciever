#!/usr/bin/env python3
"""Smart Home bridge for HiFi-Receiver (SmartLife/Tuya + Home Assistant MQTT + HDMI-CEC).

Features:
- Amplifier auto power trigger via SmartLife plug / MQTT / webhook with idle-off hysteresis
- SmartLife Tap-to-Run IR scene trigger (e.g. projector power on/off)
- TV power & active-source control via HDMI-CEC (cec-ctl / cec-client)
- Home Assistant MQTT Auto-Discovery & command subscription (ready for HA migration)
- Local HTTP control API on 127.0.0.1:3681 for receiver_web.py
"""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request

try:
    import paho.mqtt.client as mqtt
except ImportError:
    mqtt = None

try:
    import tinytuya
except ImportError:
    tinytuya = None

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    stream=sys.stdout,
)
log = logging.getLogger("smarthome-bridge")

ARBITER_API_URL = os.environ.get("ARBITER_API_URL", "http://127.0.0.1:3680").rstrip("/")
BRIDGE_HTTP_HOST = os.environ.get("SMARTHOME_HTTP_HOST", "127.0.0.1")
BRIDGE_HTTP_PORT = int(os.environ.get("SMARTHOME_HTTP_PORT", "3681"))
SMARTHOME_CONFIG_PATH = os.environ.get(
    "SMARTHOME_CONFIG_PATH",
    os.path.expanduser("~/.config/hifi-receiver/smarthome.json"),
)

DEFAULT_CONFIG = {
    "amp": {
        "auto_trigger": True,
        "idle_off_sec": 600,
        "on_webhook": "",
        "off_webhook": "",
    },
    "smartlife": {
        "amp_plug": {
            "enabled": False,
            "mode": "lan",
            "device_id": "",
            "ip": "",
            "local_key": "",
            "version": 3.4,
            "dps": 1,
        },
        "cloud": {
            "enabled": False,
            "api_region": "eu",
            "api_key": "",
            "api_secret": "",
            "api_device_id": "",
            "home_id": "",
        },
        "scenes": {
            "projector_on": "",
            "projector_off": "",
        },
    },
    "mqtt": {
        "enabled": False,
        "host": "127.0.0.1",
        "port": 1883,
        "username": "",
        "password": "",
        "prefix": "hifi_receiver",
        "node_id": "hifi_receiver_orangepi",
        "ha_discovery": True,
    },
    "tv_cec": {
        "device": "/dev/cec0",
    },
}


def deep_merge(base, override):
    out = dict(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config(path=SMARTHOME_CONFIG_PATH):
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    for candidate in (path, "/etc/hifi-receiver/smarthome.json"):
        if candidate and os.path.isfile(candidate):
            try:
                with open(candidate, "r", encoding="utf-8") as fh:
                    cfg = deep_merge(cfg, json.load(fh))
                break
            except Exception as exc:
                log.warning("Failed loading %s: %s", candidate, exc)
    return cfg


class AmpTriggerTracker:
    """State machine turning amplifier ON immediately on sound, OFF after idle timeout."""

    def __init__(self, idle_off_sec=600):
        self.idle_off_sec = max(1, float(idle_off_sec))
        self.amp_on = False
        self.last_sound_at = None
        self.sound_active = False
        self.manual_override = None  # None (auto), "on", or "off"

    def set_manual_override(self, mode):
        if mode in (True, "on", "ON"):
            self.manual_override = "on"
            if not self.amp_on:
                self.amp_on = True
                return True
            return None
        if mode in (False, "off", "OFF"):
            self.manual_override = "off"
            self.last_sound_at = None
            if self.amp_on:
                self.amp_on = False
                return False
            return None
        self.manual_override = None
        return None

    def update(self, sound_active, now=None):
        ts = time.monotonic() if now is None else float(now)
        self.sound_active = bool(sound_active)

        if self.manual_override == "on":
            if not self.amp_on:
                self.amp_on = True
                return True
            return None
        if self.manual_override == "off":
            if self.amp_on:
                self.amp_on = False
                return False
            return None

        if self.sound_active:
            self.last_sound_at = ts
            if not self.amp_on:
                self.amp_on = True
                return True
            return None

        if self.amp_on and self.last_sound_at is not None:
            if (ts - self.last_sound_at) >= self.idle_off_sec:
                self.amp_on = False
                self.last_sound_at = None
                return False
        return None

    def pending_off_sec(self, now=None):
        if self.manual_override is not None or not self.amp_on or self.sound_active:
            return 0
        if self.last_sound_at is None:
            return 0
        ts = time.monotonic() if now is None else float(now)
        return max(0, int(round(self.idle_off_sec - (ts - self.last_sound_at))))


def build_ha_discovery_configs(prefix="hifi_receiver", node_id="hifi_receiver_orangepi"):
    """Return list of (topic, payload) pairs for Home Assistant MQTT Auto-Discovery."""
    device = {
        "identifiers": [node_id],
        "name": "HiFi-Receiver Orange Pi 3B",
        "model": "Orange Pi 3B v2.1",
        "manufacturer": "Custom HiFi-Pi",
    }
    state_topic = f"{prefix}/state"
    entries = [
        (
            f"homeassistant/sensor/{node_id}/now_playing/config",
            {
                "name": "HiFi Receiver Now Playing",
                "unique_id": f"{node_id}_now_playing",
                "state_topic": state_topic,
                "value_template": "{{ value_json.now_playing_text | default('Idle') }}",
                "json_attributes_topic": state_topic,
                "icon": "mdi:music",
                "device": device,
            },
        ),
        (
            f"homeassistant/switch/{node_id}/amplifier/config",
            {
                "name": "HiFi Amplifier Power",
                "unique_id": f"{node_id}_amp",
                "state_topic": state_topic,
                "value_template": "{{ 'ON' if value_json.amp_on else 'OFF' }}",
                "command_topic": f"{prefix}/cmd/amp",
                "payload_on": "ON",
                "payload_off": "OFF",
                "icon": "mdi:amplifier",
                "device": device,
            },
        ),
        (
            f"homeassistant/switch/{node_id}/night_limit/config",
            {
                "name": "HiFi Night Volume Limit",
                "unique_id": f"{node_id}_night",
                "state_topic": state_topic,
                "value_template": "{{ 'ON' if value_json.night_active else 'OFF' }}",
                "command_topic": f"{prefix}/cmd/night",
                "payload_on": "ON",
                "payload_off": "OFF",
                "icon": "mdi:weather-night",
                "device": device,
            },
        ),
        (
            f"homeassistant/number/{node_id}/volume/config",
            {
                "name": "HiFi Receiver Volume",
                "unique_id": f"{node_id}_volume",
                "state_topic": state_topic,
                "value_template": "{{ value_json.volume_percent }}",
                "command_topic": f"{prefix}/cmd/volume",
                "min": 0,
                "max": 100,
                "step": 1,
                "unit_of_measurement": "%",
                "icon": "mdi:volume-high",
                "device": device,
            },
        ),
        (
            f"homeassistant/button/{node_id}/release/config",
            {
                "name": "HiFi Release Channel",
                "unique_id": f"{node_id}_release",
                "command_topic": f"{prefix}/cmd/release",
                "payload_press": "PRESS",
                "icon": "mdi:eject",
                "device": device,
            },
        ),
        (
            f"homeassistant/button/{node_id}/projector_on/config",
            {
                "name": "Projector IR Power On",
                "unique_id": f"{node_id}_projector_on",
                "command_topic": f"{prefix}/cmd/projector",
                "payload_press": "on",
                "icon": "mdi:projector",
                "device": device,
            },
        ),
    ]
    for src in ("bluetooth", "airplay", "spotify", "dlna", "kodi", "linux_tcp"):
        entries.append(
            (
                f"homeassistant/switch/{node_id}/source_{src}/config",
                {
                    "name": f"HiFi Source {src}",
                    "unique_id": f"{node_id}_src_{src}",
                    "state_topic": state_topic,
                    "value_template": f"{{{{ 'ON' if '{src}' not in (value_json.disabled_sources or []) else 'OFF' }}}}",
                    "command_topic": f"{prefix}/cmd/source/{src}",
                    "payload_on": "ON",
                    "payload_off": "OFF",
                    "icon": "mdi:audio-input-stereo-minijack",
                    "device": device,
                },
            )
        )
    return entries


class SmartLifeAdapter:
    def __init__(self, cfg):
        self.cfg = cfg.get("smartlife", {})

    def is_amp_configured(self):
        plug = self.cfg.get("amp_plug") or {}
        if not plug.get("enabled"):
            return False
        if plug.get("mode") == "cloud":
            cl = self.cfg.get("cloud") or {}
            return bool(cl.get("api_key") and cl.get("api_secret") and plug.get("device_id"))
        return bool(plug.get("device_id") and plug.get("ip") and plug.get("local_key"))

    def is_cloud_configured(self):
        cl = self.cfg.get("cloud") or {}
        return bool(cl.get("enabled") and cl.get("api_key") and cl.get("api_secret"))

    def _cloud_client(self):
        if tinytuya is None:
            raise RuntimeError("tinytuya package is not installed")
        cl = self.cfg.get("cloud") or {}
        return tinytuya.Cloud(
            apiRegion=cl.get("api_region", "eu"),
            apiKey=cl.get("api_key", ""),
            apiSecret=cl.get("api_secret", ""),
            apiDeviceID=cl.get("api_device_id", ""),
        )

    def set_amp_power(self, on):
        plug = self.cfg.get("amp_plug") or {}
        if not plug.get("enabled"):
            return False, "SmartLife plug is not enabled in config"
        if tinytuya is None:
            return False, "tinytuya package is not installed"

        try:
            if plug.get("mode") == "cloud":
                cloud = self._cloud_client()
                code = plug.get("code", "switch_1")
                res = cloud.sendcommand(
                    plug["device_id"],
                    {"commands": [{"code": code, "value": bool(on)}]},
                )
                return bool(res.get("success", True)), str(res)
            dev = tinytuya.OutletDevice(
                plug["device_id"],
                plug["ip"],
                plug["local_key"],
            )
            dev.set_version(float(plug.get("version", 3.4)))
            dps = int(plug.get("dps", 1))
            if on:
                dev.turn_on(switch=dps)
            else:
                dev.turn_off(switch=dps)
            return True, "ok"
        except Exception as exc:
            return False, str(exc)

    def trigger_scene(self, scene_key):
        scenes = self.cfg.get("scenes") or {}
        scene_id = scenes.get(scene_key) or scenes.get(f"projector_{scene_key}") or scene_key
        if not scene_id:
            return False, f"Scene '{scene_key}' is not configured"
        cl = self.cfg.get("cloud") or {}
        if not cl.get("home_id") or not self.is_cloud_configured():
            return False, "SmartLife cloud/home_id is not configured"
        try:
            cloud = self._cloud_client()
            uri = f"/v1.0/homes/{cl['home_id']}/scenes/{scene_id}/trigger"
            res = cloud.cloudrequest(uri, action="POST")
            return bool(res.get("success", True)), str(res)
        except Exception as exc:
            return False, str(exc)


class CecController:
    def __init__(self, device="/dev/cec0"):
        self.device = device

    def is_available(self):
        return bool(shutil.which("cec-ctl") or shutil.which("cec-client"))

    def run_action(self, action):
        if action not in ("on", "standby", "active_source"):
            return False, f"Unsupported CEC action: {action}"
        if shutil.which("cec-ctl"):
            flag_map = {
                "on": ["--to", "0", "--image-view-on"],
                "standby": ["--to", "0", "--standby"],
                "active_source": ["--playback", "--active-source", "phys-addr=1.0.0.0"],
            }
            cmd = ["cec-ctl", "-d", self.device, *flag_map[action]]
            res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=5)
            return res.returncode == 0, (res.stderr.strip() or res.stdout.strip() or "ok")
        if shutil.which("cec-client"):
            cmd_map = {"on": "on 0", "standby": "standby 0", "active_source": "as"}
            res = subprocess.run(
                ["cec-client", "-s", "-d", "1"],
                input=cmd_map[action] + "\n",
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=6,
            )
            return res.returncode == 0, (res.stderr.strip() or res.stdout.strip() or "ok")
        return False, "Neither cec-ctl nor cec-client is installed"


class SmartHomeBridge:
    def __init__(self, cfg=None, arbiter_url=ARBITER_API_URL):
        self.cfg = cfg or load_config()
        self.arbiter_url = arbiter_url.rstrip("/")
        self.lock = threading.Lock()
        self.tracker = AmpTriggerTracker(idle_off_sec=self.cfg["amp"]["idle_off_sec"])
        self.smartlife = SmartLifeAdapter(self.cfg)
        self.cec = CecController(self.cfg.get("tv_cec", {}).get("device", "/dev/cec0"))
        self.mqtt_client = None
        self.mqtt_connected = False
        self.last_arbiter_status = {}

    def _arbiter_req(self, path, method="GET", payload=None):
        data = None
        headers = {}
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(f"{self.arbiter_url}{path}", data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=2.5) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw.strip() else {}

    def _apply_amp_transition(self, target_on):
        log.info("Amplifier power transition -> %s", "ON" if target_on else "OFF")
        if self.smartlife.is_amp_configured():
            ok, msg = self.smartlife.set_amp_power(target_on)
            if not ok:
                log.warning("SmartLife amp plug error: %s", msg)
        wh = self.cfg["amp"].get("on_webhook" if target_on else "off_webhook")
        if wh:
            try:
                urllib.request.urlopen(urllib.request.Request(wh, method="POST", data=b""), timeout=3)
            except Exception as exc:
                log.warning("Amp webhook error: %s", exc)
        if self.mqtt_client and self.mqtt_connected:
            prefix = self.cfg["mqtt"]["prefix"]
            self.mqtt_client.publish(f"{prefix}/amp/state", "ON" if target_on else "OFF", retain=True)

    def poll_once(self):
        try:
            st = self._arbiter_req("/status")
        except Exception:
            return
        output = st.get("output") or {}
        sound_active = bool(st.get("leader")) and not bool(output.get("muted"))
        with self.lock:
            self.last_arbiter_status = st
            transition = None
            if self.cfg["amp"].get("auto_trigger", True):
                transition = self.tracker.update(sound_active)
        if transition is not None:
            self._apply_amp_transition(transition)
        self._publish_mqtt_state(st)

    def _publish_mqtt_state(self, st):
        if not (self.mqtt_client and self.mqtt_connected):
            return
        prefix = self.cfg["mqtt"]["prefix"]
        np = st.get("now_playing") or {}
        np_text = "Idle"
        if np.get("active"):
            np_text = f"{np.get('artist', '')} - {np.get('title', '')}".strip(" -") or np.get("source_label", "Playing")
        payload = {
            "leader": st.get("leader"),
            "now_playing_text": np_text,
            "volume_percent": round(float((st.get("output") or {}).get("volume", 0.9)) * 100),
            "output_muted": bool((st.get("output") or {}).get("muted")),
            "night_active": bool((st.get("night_mode") or {}).get("active")),
            "amp_on": self.tracker.amp_on,
            "bt_active": bool(st.get("bt_active")),
            "disabled_sources": st.get("disabled_sources", []),
        }
        self.mqtt_client.publish(f"{prefix}/state", json.dumps(payload, ensure_ascii=False), retain=True)

    def get_status(self):
        with self.lock:
            return {
                "amp_on": self.tracker.amp_on,
                "sound_active": self.tracker.sound_active,
                "pending_off_sec": self.tracker.pending_off_sec(),
                "manual_override": self.tracker.manual_override,
                "auto_trigger": bool(self.cfg["amp"].get("auto_trigger", True)),
                "idle_off_sec": int(self.cfg["amp"].get("idle_off_sec", 600)),
                "smartlife_amp_configured": self.smartlife.is_amp_configured(),
                "smartlife_cloud_configured": self.smartlife.is_cloud_configured(),
                "scenes": sorted((self.cfg.get("smartlife") or {}).get("scenes", {}).keys()),
                "cec_available": self.cec.is_available(),
                "mqtt_enabled": bool(self.cfg["mqtt"].get("enabled")),
                "mqtt_connected": self.mqtt_connected,
            }

    def set_amp_power(self, mode):
        with self.lock:
            transition = self.tracker.set_manual_override(mode)
        if transition is not None:
            self._apply_amp_transition(transition)
        return True, self.get_status()

    def trigger_projector(self, action):
        scene_key = f"projector_{action}" if action in ("on", "off") else action
        ok, msg = self.smartlife.trigger_scene(scene_key)
        if not ok and self.mqtt_client and self.mqtt_connected:
            prefix = self.cfg["mqtt"]["prefix"]
            self.mqtt_client.publish(f"{prefix}/event/projector", action)
            return True, f"Sent via MQTT fallback ({msg})"
        return ok, msg

    def trigger_tv_cec(self, action):
        return self.cec.run_action(action)

    def start_mqtt(self):
        mcfg = self.cfg.get("mqtt") or {}
        if not mcfg.get("enabled") or mqtt is None:
            return
        client = mqtt.Client(client_id=mcfg.get("node_id", "hifi_receiver_orangepi"))
        if mcfg.get("username"):
            client.username_pw_set(mcfg["username"], mcfg.get("password", ""))
        prefix = mcfg.get("prefix", "hifi_receiver")

        def _on_connect(cl, _ud, _flags, rc):
            self.mqtt_connected = rc == 0
            if rc == 0:
                cl.subscribe(f"{prefix}/cmd/#")
                if mcfg.get("ha_discovery", True):
                    for topic, payload in build_ha_discovery_configs(prefix, mcfg["node_id"]):
                        cl.publish(topic, json.dumps(payload), retain=True)
                log.info("Connected to MQTT broker %s:%s", mcfg["host"], mcfg["port"])

        def _on_disconnect(_cl, _ud, _rc):
            self.mqtt_connected = False

        def _on_message(_cl, _ud, msg):
            topic = msg.topic
            body = msg.payload.decode("utf-8", errors="replace").strip()
            try:
                if topic == f"{prefix}/cmd/amp":
                    self.set_amp_power(body.upper() == "ON")
                elif topic == f"{prefix}/cmd/night":
                    self._arbiter_req("/night", "POST", {"force_active": body.upper() == "ON"})
                elif topic == f"{prefix}/cmd/volume":
                    self._arbiter_req("/output/volume", "POST", {"percent": float(body)})
                elif topic == f"{prefix}/cmd/release":
                    self._arbiter_req("/sources/release", "POST", {})
                elif topic == f"{prefix}/cmd/projector":
                    self.trigger_projector(body.lower())
                elif topic == f"{prefix}/cmd/tv/cec":
                    self.trigger_tv_cec(body.lower())
                elif topic == f"{prefix}/cmd/announce":
                    data = json.loads(body) if body.startswith("{") else {"text": body}
                    self._arbiter_req("/announce", "POST", data)
                elif topic.startswith(f"{prefix}/cmd/source/"):
                    src = topic.rsplit("/", 1)[-1]
                    self._arbiter_req("/sources/toggle", "POST", {"source": src, "enabled": body.upper() == "ON"})
            except Exception as exc:
                log.warning("MQTT command error on %s: %s", topic, exc)

        client.on_connect = _on_connect
        client.on_disconnect = _on_disconnect
        client.on_message = _on_message
        try:
            client.connect_async(mcfg["host"], int(mcfg.get("port", 1883)), keepalive=60)
            client.loop_start()
            self.mqtt_client = client
        except Exception as exc:
            log.warning("MQTT connection error: %s", exc)


def make_bridge_handler(bridge):
    class BridgeHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def _send_json(self, code, payload):
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self):
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length <= 0:
                return {}
            body = self.rfile.read(length).decode("utf-8", errors="replace")
            return json.loads(body) if body.strip() else {}

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path in ("/status", "/health"):
                self._send_json(200, bridge.get_status())
                return
            self._send_json(404, {"error": "Not found"})

        def do_POST(self):
            path = self.path.split("?", 1)[0]
            try:
                body = self._read_json()
                if path == "/amp/power":
                    ok, st = bridge.set_amp_power(body.get("on"))
                    self._send_json(200 if ok else 400, {"ok": ok, "status": st})
                elif path == "/projector/scene":
                    ok, msg = bridge.trigger_projector(str(body.get("action", "on")))
                    self._send_json(200 if ok else 400, {"ok": ok, "message": msg, "status": bridge.get_status()})
                elif path == "/tv/cec":
                    ok, msg = bridge.trigger_tv_cec(str(body.get("action", "on")))
                    self._send_json(200 if ok else 400, {"ok": ok, "message": msg, "status": bridge.get_status()})
                else:
                    self._send_json(404, {"error": "Not found"})
            except Exception as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})

    return BridgeHandler


def start_http_server(bridge, host=BRIDGE_HTTP_HOST, port=BRIDGE_HTTP_PORT):
    srv = ThreadingHTTPServer((host, port), make_bridge_handler(bridge))
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    log.info("SmartHome Bridge HTTP API listening on http://%s:%d", host, srv.server_address[1])
    return srv


def main():
    bridge = SmartHomeBridge()
    bridge.start_mqtt()
    start_http_server(bridge)
    while True:
        bridge.poll_once()
        time.sleep(2)


if __name__ == "__main__":
    main()
