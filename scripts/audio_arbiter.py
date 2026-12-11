#!/usr/bin/env python3
"""Audio arbiter & local control API for HiFi-Receiver on Orange Pi 3B v2.1.

Policy:
1. Active-channel lock: whichever source starts playing first keeps ownership
   until paused/stopped (>3s grace) or disconnected.
2. Competing sources attempting to play while a leader is active are muted in
   PipeWire and gracefully paused via their native API/D-Bus/UPnP/JSON-RPC.
3. No auto-resume of previously displaced sources.
4. Any connected source that stays idle/paused for 60 seconds is disconnected
   or stopped (freeing Bluetooth discoverability, AirPlay session, etc.).
5. User can enable/disable audio sources, manage Bluetooth connections,
   control 3.5mm analog output mute/volume without forced volume resets, and
   expose BT-active state for download throttling via local HTTP API (:3680).
"""

import asyncio
from datetime import datetime
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import wave
import xml.etree.ElementTree as ET

try:
    import dbus
    import dbus.mainloop.glib
    from gi.repository import GLib
except ImportError:  # Allows running unit tests outside target Linux host
    dbus = None
    GLib = None

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    stream=sys.stdout,
)
log = logging.getLogger("audio-arbiter")

PAUSE_GRACE_SEC = 3.0
IDLE_DISCONNECT_SEC = 60.0
SUPPRESS_COOLDOWN_SEC = 2.0
ANALOG_SINK_NAME = "alsa_output.platform-sound.stereo-fallback"
ANALOG_SINK_LABEL = "3.5mm Jack (Analog RK809)"
ANALOG_SINK_VOLUME = 0.90

LIBRESPOT_API = os.environ.get("LIBRESPOT_API", "http://127.0.0.1:3678")
KODI_RPC_URL = os.environ.get("KODI_RPC_URL", "http://127.0.0.1:8080/jsonrpc")
ARBITER_HTTP_HOST = os.environ.get("ARBITER_HTTP_HOST", "127.0.0.1")
ARBITER_HTTP_PORT = int(os.environ.get("ARBITER_HTTP_PORT", "3680"))
ARBITER_PREFS_PATH = os.environ.get(
    "ARBITER_PREFS_PATH",
    os.path.expanduser("~/.local/state/hifi-receiver/arbiter_prefs.json"),
)

BT_THROTTLE_RATE_LIMIT = "500K"
TTS_VOICE = os.environ.get("HIFI_TTS_VOICE", "ru-RU-SvetlanaNeural")
TTS_RATE = os.environ.get("HIFI_TTS_RATE", "+0%")

SOURCE_LABELS = {
    "bluetooth": "Bluetooth",
    "airplay": "AirPlay 2",
    "spotify": "Spotify Connect",
    "dlna": "UPnP / DLNA",
    "kodi": "Kodi",
    "linux_tcp": "Linux Pulse (TCP)",
}

SOURCE_ORDER = ("bluetooth", "airplay", "spotify", "dlna", "kodi", "linux_tcp")

SOURCE_SERVICES = {
    "airplay": "shairport-sync.service",
    "spotify": "go-librespot.service",
    "dlna": "gmediarender.service",
}

IGNORED_APPS = {
    "plasmashell",
    "kwin_wayland",
    "kded6",
    "systemsettings",
    "xdg-desktop-portal-kde",
    "discovernotifier",
    "org_kde_powerdevil",
    "speech-dispatcher",
    "wpctl",
    "pactl",
    "pavucontrol",
    "canberra",
    "libcanberra",
    "pw-play",
    "paplay",
    "aplay",
    "piper",
    "espeak-ng",
    "hifi-announce",
}

IGNORED_TARGETS = {
    "auto_null",
    "alsa_output.platform-hdmi-sound.stereo-fallback",
}


def http_json(url, payload=None, timeout=1.5):
    data = None
    headers = {}
    method = "GET"
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
        method = "POST"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read().decode("utf-8", errors="replace")
        return json.loads(body) if body.strip() else {}


def http_post_empty(url, timeout=1.5):
    req = urllib.request.Request(url, data=b"", method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        resp.read()


def canonical_source_id(src):
    if src and src.startswith("linux_tcp:"):
        return "linux_tcp"
    return src


def _parse_time_minutes(hhmm, fallback=0):
    try:
        parts = str(hhmm).strip().split(":", 1)
        h = int(parts[0])
        m = int(parts[1])
        if 0 <= h <= 23 and 0 <= m <= 59:
            return h * 60 + m
    except Exception:
        pass
    return fallback


def _parse_hhmmss_ms(val):
    if not val:
        return 0
    try:
        parts = [float(p) for p in str(val).strip().split(":")]
        if len(parts) == 3:
            sec = parts[0] * 3600 + parts[1] * 60 + parts[2]
        elif len(parts) == 2:
            sec = parts[0] * 60 + parts[1]
        elif len(parts) == 1:
            sec = parts[0]
        else:
            return 0
        return max(0, int(sec * 1000))
    except Exception:
        return 0


def _generate_chime_wav(path, sample_rate=44100):
    """Write a soft dual-tone notification chime WAV file."""
    tones = ((523.25, 0.22), (659.25, 0.36))
    frames = bytearray()
    for freq, dur in tones:
        n_samples = int(sample_rate * dur)
        for i in range(n_samples):
            t = i / sample_rate
            attack = min(1.0, t / 0.015)
            decay = math.exp(-4.5 * t)
            amp = int(12000 * attack * decay * math.sin(2.0 * math.pi * freq * t))
            frames.extend(struct.pack("<h", max(-32767, min(32767, amp))))
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(frames))


class AudioArbiter:
    def __init__(self, sys_bus=None, sess_bus=None, prefs_path=None, tts_cache_dir=None):
        self.sys_bus = sys_bus
        self.sess_bus = sess_bus
        self.prefs_path = prefs_path or ARBITER_PREFS_PATH
        self.tts_cache_dir = tts_cache_dir
        self.lock = threading.Lock()
        self.snapshot_lock = threading.Lock()
        self.announce_lock = threading.Lock()

        self.leader = None
        self.leader_last_active = 0.0
        self.preferred_source = None
        self.preferred_until = 0.0
        self.last_pause_sent = {}
        self.muted_by_arbiter = set()
        self.stream_first_seen = {}
        self.bt_idle_since = {}
        self.airplay_idle_since = None
        self.spotify_idle_since = None
        self.dlna_idle_since = None
        self.dlna_ctrl_url = None
        self.reconcile_pending = False
        self.ignore_pw_until = 0.0
        self.ducking_active = False

        self.disabled_sources = set()
        self.output_muted = False
        self.night_limit_enabled = True
        self.night_limit_max = 0.45
        self.night_start = "23:00"
        self.night_end = "08:00"
        self.night_force_active = False
        self._load_prefs()

        self.last_output_info = {
            "id": None,
            "name": ANALOG_SINK_NAME,
            "label": ANALOG_SINK_LABEL,
            "volume": ANALOG_SINK_VOLUME,
            "muted": self.output_muted,
            "disabled": self.output_muted,
            "available": False,
        }
        self.last_now_playing = {
            "active": False,
            "source": None,
            "source_label": "",
            "title": "",
            "artist": "",
            "album": "",
            "art_url": "",
            "duration_ms": 0,
            "position_ms": 0,
            "playing": False,
        }
        self.last_snapshot = self._build_snapshot({}, False, set(), [], {}, None, "")

    def _load_prefs(self):
        try:
            with open(self.prefs_path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            disabled = data.get("disabled_sources", [])
            if isinstance(disabled, list):
                self.disabled_sources = {
                    str(s) for s in disabled if str(s) in SOURCE_LABELS
                }
            self.output_muted = bool(data.get("output_muted", False))
            if "night_limit_enabled" in data:
                self.night_limit_enabled = bool(data["night_limit_enabled"])
            if "night_limit_max" in data:
                self.night_limit_max = max(0.10, min(1.0, float(data["night_limit_max"])))
            if isinstance(data.get("night_start"), str):
                self.night_start = data["night_start"]
            if isinstance(data.get("night_end"), str):
                self.night_end = data["night_end"]
            if "night_force_active" in data:
                self.night_force_active = bool(data["night_force_active"])
        except FileNotFoundError:
            pass
        except Exception as exc:
            log.warning("Failed loading arbiter prefs from %s: %s", self.prefs_path, exc)

    def _save_prefs(self):
        try:
            parent = os.path.dirname(self.prefs_path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            tmp_path = f"{self.prefs_path}.tmp"
            payload = {
                "disabled_sources": sorted(self.disabled_sources),
                "output_muted": self.output_muted,
                "night_limit_enabled": self.night_limit_enabled,
                "night_limit_max": round(self.night_limit_max, 2),
                "night_start": self.night_start,
                "night_end": self.night_end,
                "night_force_active": self.night_force_active,
            }
            with open(tmp_path, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2, sort_keys=True)
            os.replace(tmp_path, self.prefs_path)
        except Exception as exc:
            log.warning("Failed saving arbiter prefs to %s: %s", self.prefs_path, exc)

    def is_night_active(self, now_dt=None):
        if self.night_force_active:
            return True
        if not self.night_limit_enabled:
            return False
        dt = now_dt or datetime.now()
        cur = dt.hour * 60 + dt.minute
        start = _parse_time_minutes(self.night_start, 23 * 60)
        end = _parse_time_minutes(self.night_end, 8 * 60)
        if start == end:
            return False
        if start < end:
            return start <= cur < end
        return cur >= start or cur < end

    def effective_max_volume(self, now_dt=None):
        if self.is_night_active(now_dt):
            return self.night_limit_max
        return 1.0

    def _is_source_disabled(self, src):
        if not src:
            return False
        return src in self.disabled_sources or canonical_source_id(src) in self.disabled_sources

    def schedule_reconcile(self):
        if GLib is None:
            return
        if time.monotonic() < self.ignore_pw_until:
            return
        if not self.reconcile_pending:
            self.reconcile_pending = True
            GLib.timeout_add(120, self._run_scheduled_reconcile)

    def _run_scheduled_reconcile(self):
        self.reconcile_pending = False
        self.reconcile()
        return False

    def _run_cmd(self, cmd, timeout=3):
        return subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
        )

    def _pw_dump(self):
        try:
            out = subprocess.check_output(
                ["pw-dump", "Node"], text=True, stderr=subprocess.DEVNULL, timeout=5
            )
            return json.loads(out)
        except Exception as exc:
            log.warning("pw-dump Node failed: %s", exc)
            return None

    def _wpctl(self, *args):
        self.ignore_pw_until = time.monotonic() + 0.35
        try:
            res = self._run_cmd(["wpctl", *args], timeout=2)
            return res.returncode == 0
        except Exception as exc:
            log.warning("wpctl %s failed: %s", " ".join(args), exc)
            return False

    def _set_mute(self, node_id, mute):
        val = "1" if mute else "0"
        self._wpctl("set-mute", str(node_id), val)

    def _service_active(self, unit_name):
        try:
            res = self._run_cmd(["systemctl", "--user", "is-active", unit_name], timeout=2)
            return res.stdout.strip() == "active"
        except Exception:
            return False

    def _set_service_enabled(self, unit_name, enabled):
        action = "start" if enabled else "stop"
        try:
            res = self._run_cmd(["systemctl", "--user", action, unit_name], timeout=5)
            if res.returncode != 0:
                log.warning(
                    "systemctl --user %s %s failed: %s",
                    action,
                    unit_name,
                    res.stderr.strip(),
                )
                return False
            return True
        except Exception as exc:
            log.warning("systemctl --user %s %s error: %s", action, unit_name, exc)
            return False

    def _inspect_and_sync_analog_output(self, objs):
        info_out = {
            "id": None,
            "name": ANALOG_SINK_NAME,
            "label": ANALOG_SINK_LABEL,
            "volume": self.last_output_info.get("volume", ANALOG_SINK_VOLUME),
            "muted": self.output_muted,
            "disabled": self.output_muted,
            "available": False,
        }
        for obj in objs:
            if obj.get("type") != "PipeWire:Interface:Node":
                continue
            info = obj.get("info") or {}
            props = info.get("props") or {}
            if props.get("node.name") != ANALOG_SINK_NAME:
                continue
            sid = obj.get("id")
            info_out["id"] = sid
            info_out["available"] = True
            for p in (info.get("params") or {}).get("Props", []):
                if not isinstance(p, dict):
                    continue
                if "mute" in p:
                    hw_muted = bool(p.get("mute", False))
                    if hw_muted != self.output_muted:
                        self._set_mute(sid, self.output_muted)
                    info_out["muted"] = self.output_muted
                vols = p.get("channelVolumes")
                if isinstance(vols, list) and vols:
                    try:
                        # PipeWire channelVolumes stores cubic-mapped linear gain
                        lin = max(0.0, float(vols[0]))
                        cur_vol = round(lin ** (1.0 / 3.0), 2)
                        max_vol = self.effective_max_volume()
                        if not self.ducking_active and cur_vol > max_vol + 0.02:
                            self._wpctl("set-volume", str(sid), f"{max_vol:.2f}")
                            cur_vol = round(max_vol, 2)
                        info_out["volume"] = cur_vol
                    except (TypeError, ValueError):
                        pass
                break
            break
        self.last_output_info = info_out
        return info_out

    def _classify_node(self, props):
        app = (props.get("application.name") or "").strip()
        binary = (props.get("application.process.binary") or "").strip()
        node_name = (props.get("node.name") or "").strip()
        target = (props.get("target.object") or "").strip()
        role = (props.get("media.role") or "").strip().lower()

        if target in IGNORED_TARGETS or role == "notification":
            return None

        app_low = app.lower()
        bin_low = binary.lower()
        node_low = node_name.lower()

        if app_low in IGNORED_APPS or bin_low in IGNORED_APPS:
            return None
        if "canberra" in app_low or "notification" in app_low:
            return None
        if node_low.startswith("effect_output.") or "hifi_eq" in node_low:
            return None

        if node_low.startswith("bluez_input.") or props.get("device.api") == "bluez5":
            return "bluetooth"
        if app_low == "shairport sync" or node_low == "shairport sync":
            return "airplay"
        if "go-librespot" in app_low or "go-librespot" in bin_low:
            return "spotify"
        if "gmediarender" in app_low or "gmediarender" in bin_low:
            return "dlna"
        if "kodi" in app_low or "kodi" in bin_low or "vlc" in app_low or "vlc" in bin_low:
            return "kodi"
        if props.get("pulse.server.type") == "tcp":
            host = props.get("application.process.host") or "remote"
            return f"linux_tcp:{host}"
        return f"app:{app or binary or node_name}"

    def _get_shairport_dbus(self):
        """Return (bus, dest, is_active, player_state) for Shairport Sync."""
        for bus in (self.sess_bus, self.sys_bus):
            if bus is None:
                continue
            try:
                names = bus.list_names()
                dest = next(
                    (n for n in names if n.startswith("org.gnome.ShairportSync")),
                    None,
                )
                if not dest:
                    continue
                obj = bus.get_object(dest, "/org/gnome/ShairportSync")
                props = dbus.Interface(obj, "org.freedesktop.DBus.Properties")
                active = bool(props.Get("org.gnome.ShairportSync", "Active"))
                rc_state = ""
                try:
                    rc_state = str(
                        props.Get("org.gnome.ShairportSync.RemoteControl", "PlayerState")
                    )
                except Exception:
                    pass
                return bus, dest, active, rc_state
            except Exception:
                continue
        return None, None, False, ""

    def _is_airplay_playing(self, node_running):
        _, _, active, rc_state = self._get_shairport_dbus()
        if active:
            if rc_state and rc_state.lower() in ("paused", "stopped"):
                return False
            return True
        return False

    def _get_spotify_status(self):
        try:
            return http_json(f"{LIBRESPOT_API}/status", timeout=1.0)
        except Exception:
            return None

    def _get_dlna_ctrl_url(self):
        if self.dlna_ctrl_url:
            return self.dlna_ctrl_url
        try:
            out = subprocess.check_output(
                ["ss", "-tln"], text=True, stderr=subprocess.DEVNULL, timeout=2
            )
            m = re.search(r"(\S+):49494\s", out)
            if not m:
                return None
            ip = m.group(1).strip("[]")
            if ip in ("0.0.0.0", "*", "::"):
                ip = "127.0.0.1"
            desc_url = f"http://{ip}:49494/description.xml"
            with urllib.request.urlopen(desc_url, timeout=1.5) as resp:
                xml_data = resp.read()
            root = ET.fromstring(xml_data)
            for svc in root.iter():
                if svc.tag.endswith("service"):
                    stype = ""
                    curl = ""
                    for child in svc:
                        if child.tag.endswith("serviceType"):
                            stype = child.text or ""
                        elif child.tag.endswith("controlURL"):
                            curl = child.text or ""
                    if "AVTransport" in stype and curl:
                        if not curl.startswith("/"):
                            curl = "/" + curl
                        self.dlna_ctrl_url = f"http://{ip}:49494{curl}"
                        return self.dlna_ctrl_url
        except Exception:
            pass
        return None

    def _dlna_soap(self, action):
        url = self._get_dlna_ctrl_url()
        if not url:
            return None
        body = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
            "<s:Body>"
            f'<u:{action} xmlns:u="urn:schemas-upnp-org:service:AVTransport:1">'
            "<InstanceID>0</InstanceID>"
            f"</u:{action}>"
            "</s:Body>"
            "</s:Envelope>"
        ).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            headers={
                "Content-Type": 'text/xml; charset="utf-8"',
                "SOAPAction": f'"urn:schemas-upnp-org:service:AVTransport:1#{action}"',
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=1.5) as resp:
                return resp.read().decode("utf-8", errors="replace")
        except Exception:
            self.dlna_ctrl_url = None
            return None

    def _get_dlna_state(self):
        xml_resp = self._dlna_soap("GetTransportInfo")
        if not xml_resp:
            return ""
        m = re.search(r"<CurrentTransportState>([^<]+)</CurrentTransportState>", xml_resp)
        return m.group(1).strip() if m else ""

    def _get_bt_state(self):
        """Return (connected_devices, active_transports_by_dev, players_by_dev, devices_list)."""
        connected = []
        active_devs = set()
        players = {}
        raw_devices = {}
        if self.sys_bus is None:
            return connected, active_devs, players, []
        try:
            om = dbus.Interface(
                self.sys_bus.get_object("org.bluez", "/"),
                "org.freedesktop.DBus.ObjectManager",
            )
            objs = om.GetManagedObjects()
            for path, ifaces in objs.items():
                spath = str(path)
                if "org.bluez.Device1" in ifaces:
                    dev = ifaces["org.bluez.Device1"]
                    is_conn = bool(dev.get("Connected", False))
                    if is_conn:
                        connected.append(spath)
                    raw_devices[spath] = {
                        "path": spath,
                        "address": str(dev.get("Address", "")),
                        "name": str(dev.get("Alias") or dev.get("Name") or dev.get("Address") or spath),
                        "connected": is_conn,
                        "paired": bool(dev.get("Paired", False)),
                        "trusted": bool(dev.get("Trusted", False)),
                    }
                if "org.bluez.MediaTransport1" in ifaces:
                    mt = ifaces["org.bluez.MediaTransport1"]
                    if str(mt.get("State", "")) == "active":
                        active_devs.add(str(mt.get("Device", "")))
                if "org.bluez.MediaPlayer1" in ifaces:
                    mp = ifaces["org.bluez.MediaPlayer1"]
                    dev = str(mp.get("Device", ""))
                    if dev:
                        players.setdefault(dev, []).append(spath)
        except Exception as exc:
            log.warning("BlueZ query failed: %s", exc)

        devices_list = []
        for spath, item in raw_devices.items():
            item["playing"] = spath in active_devs
            devices_list.append(item)
        devices_list.sort(key=lambda d: (not d["connected"], not d["paired"], d["name"].lower()))
        return connected, active_devs, players, devices_list

    def _pause_source(self, source):
        now = time.monotonic()
        if now - self.last_pause_sent.get(source, 0.0) < SUPPRESS_COOLDOWN_SEC:
            return
        self.last_pause_sent[source] = now
        log.info("Sending Pause to competing/disabled source: %s", source)

        if source == "bluetooth" and self.sys_bus is not None:
            _, _, players, _ = self._get_bt_state()
            for _dev, ppaths in players.items():
                for pp in ppaths:
                    try:
                        mp = dbus.Interface(
                            self.sys_bus.get_object("org.bluez", pp),
                            "org.bluez.MediaPlayer1",
                        )
                        mp.Pause()
                    except Exception:
                        pass
        elif source == "spotify":
            try:
                http_post_empty(f"{LIBRESPOT_API}/player/pause", timeout=1.5)
            except Exception:
                pass
        elif source == "airplay":
            bus, dest, active, _ = self._get_shairport_dbus()
            if bus and dest and active:
                try:
                    obj = bus.get_object(dest, "/org/gnome/ShairportSync")
                    rc = dbus.Interface(obj, "org.gnome.ShairportSync.RemoteControl")
                    rc.Pause()
                except Exception:
                    pass
        elif source == "dlna":
            self._dlna_soap("Pause")
        elif source == "kodi":
            try:
                res = http_json(
                    KODI_RPC_URL,
                    {"jsonrpc": "2.0", "method": "Player.GetActivePlayers", "id": 1},
                    timeout=1.0,
                )
                for p in res.get("result", []):
                    pid = p.get("playerid")
                    if pid is not None:
                        http_json(
                            KODI_RPC_URL,
                            {
                                "jsonrpc": "2.0",
                                "method": "Player.PlayPause",
                                "params": {"playerid": pid, "play": False},
                                "id": 2,
                            },
                            timeout=1.5,
                        )
                return
            except Exception:
                pass
            mp, _props = self._get_vlc_mpris()
            if mp is not None:
                try:
                    mp.Pause()
                except Exception:
                    pass

    def _disconnect_bt_device(self, dev_path):
        if self.sys_bus is None:
            return False
        try:
            dev = dbus.Interface(
                self.sys_bus.get_object("org.bluez", dev_path),
                "org.bluez.Device1",
            )
            dev.Disconnect()
            log.info("Disconnected Bluetooth device: %s", dev_path)
            return True
        except Exception as exc:
            log.warning("Failed disconnecting BT device %s: %s", dev_path, exc)
            return False

    def _connect_bt_device(self, dev_path):
        if self.sys_bus is None:
            return False
        try:
            dev = dbus.Interface(
                self.sys_bus.get_object("org.bluez", dev_path),
                "org.bluez.Device1",
            )
            dev.Connect()
            log.info("Connected Bluetooth device: %s", dev_path)
            return True
        except Exception as exc:
            log.warning("Failed connecting BT device %s: %s", dev_path, exc)
            return False

    def _drop_airplay(self):
        bus, dest, active, _ = self._get_shairport_dbus()
        if bus and dest and active:
            try:
                obj = bus.get_object(dest, "/org/gnome/ShairportSync")
                iface = dbus.Interface(obj, "org.gnome.ShairportSync")
                iface.DropSession()
                log.info("Dropped idle AirPlay session after 60s")
            except Exception as exc:
                log.warning("DropSession failed: %s", exc)

    def _check_idle_timeouts(self, now, bt_connected, bt_active_devs, sp_status, dlna_state):
        # 1. Bluetooth 60s idle disconnect
        for dev in list(self.bt_idle_since.keys()):
            if dev not in bt_connected:
                self.bt_idle_since.pop(dev, None)
        for dev in bt_connected:
            is_bt_playing = (dev in bt_active_devs) and (self.leader == "bluetooth")
            if is_bt_playing:
                self.bt_idle_since[dev] = None
            else:
                if self.bt_idle_since.get(dev) is None:
                    self.bt_idle_since[dev] = now
                elif now - self.bt_idle_since[dev] >= IDLE_DISCONNECT_SEC:
                    self._disconnect_bt_device(dev)
                    self.bt_idle_since[dev] = None

        # 2. AirPlay 60s idle drop
        _, _, ap_active, ap_rc_state = self._get_shairport_dbus()
        ap_playing = ap_active and (self.leader == "airplay") and (
            ap_rc_state.lower() not in ("paused", "stopped")
        )
        if ap_active and not ap_playing:
            if self.airplay_idle_since is None:
                self.airplay_idle_since = now
            elif now - self.airplay_idle_since >= IDLE_DISCONNECT_SEC:
                self._drop_airplay()
                self.airplay_idle_since = None
        else:
            self.airplay_idle_since = None

        # 3. Spotify 60s idle stop
        if sp_status and not sp_status.get("stopped", True):
            sp_playing = (not sp_status.get("paused", True)) and (self.leader == "spotify")
            if not sp_playing:
                if self.spotify_idle_since is None:
                    self.spotify_idle_since = now
                elif now - self.spotify_idle_since >= IDLE_DISCONNECT_SEC:
                    try:
                        http_post_empty(f"{LIBRESPOT_API}/player/stop", timeout=1.5)
                        log.info("Stopped idle Spotify session after 60s")
                    except Exception:
                        pass
                    self.spotify_idle_since = None
            else:
                self.spotify_idle_since = None
        else:
            self.spotify_idle_since = None

        # 4. DLNA 60s idle stop
        if dlna_state == "PAUSED_PLAYBACK" or (dlna_state == "PLAYING" and self.leader != "dlna"):
            if self.dlna_idle_since is None:
                self.dlna_idle_since = now
            elif now - self.dlna_idle_since >= IDLE_DISCONNECT_SEC:
                self._dlna_soap("Stop")
                log.info("Stopped idle DLNA renderer after 60s")
                self.dlna_idle_since = None
        else:
            self.dlna_idle_since = None

    def _get_airplay_metadata(self):
        for bus in (self.sess_bus, self.sys_bus):
            if bus is None:
                continue
            try:
                names = bus.list_names()
                dest = next(
                    (n for n in names if n.startswith("org.mpris.MediaPlayer2.ShairportSync")),
                    None,
                )
                if not dest:
                    continue
                obj = bus.get_object(dest, "/org/mpris/MediaPlayer2")
                props = dbus.Interface(obj, "org.freedesktop.DBus.Properties")
                meta = props.Get("org.mpris.MediaPlayer2.Player", "Metadata")
                title = str(meta.get("xesam:title", ""))
                artist_val = meta.get("xesam:artist", [])
                if isinstance(artist_val, (list, tuple)):
                    artist = ", ".join(str(a) for a in artist_val if a)
                else:
                    artist = str(artist_val or "")
                album = str(meta.get("xesam:album", ""))
                art_url = str(meta.get("mpris:artUrl", ""))
                dur_us = int(meta.get("mpris:length", 0) or 0)
                pos_us = 0
                try:
                    pos_us = int(props.Get("org.mpris.MediaPlayer2.Player", "Position") or 0)
                except Exception:
                    pass
                return {
                    "title": title,
                    "artist": artist,
                    "album": album,
                    "art_url": art_url,
                    "duration_ms": max(0, dur_us // 1000),
                    "position_ms": max(0, pos_us // 1000),
                }
            except Exception:
                continue
        return {}

    def _get_bt_metadata(self, bt_players):
        if self.sys_bus is None or not bt_players:
            return {}
        for _dev, ppaths in bt_players.items():
            for pp in ppaths:
                try:
                    obj = self.sys_bus.get_object("org.bluez", pp)
                    props = dbus.Interface(obj, "org.freedesktop.DBus.Properties")
                    all_props = props.GetAll("org.bluez.MediaPlayer1")
                    track = all_props.get("Track") or {}
                    if not track:
                        continue
                    return {
                        "title": str(track.get("Title", "")),
                        "artist": str(track.get("Artist", "")),
                        "album": str(track.get("Album", "")),
                        "art_url": "",
                        "duration_ms": int(track.get("Duration", 0) or 0),
                        "position_ms": int(all_props.get("Position", 0) or 0),
                    }
                except Exception:
                    continue
        return {}

    def _get_dlna_metadata(self):
        xml_resp = self._dlna_soap("GetPositionInfo")
        if not xml_resp:
            return {}
        dur_m = re.search(r"<TrackDuration>([^<]*)</TrackDuration>", xml_resp)
        pos_m = re.search(r"<RelTime>([^<]*)</RelTime>", xml_resp)
        meta_m = re.search(r"<TrackMetaData>([\s\S]*?)</TrackMetaData>", xml_resp)
        title = ""
        artist = ""
        album = ""
        art_url = ""
        if meta_m:
            didl_raw = (
                meta_m.group(1)
                .replace("&lt;", "<")
                .replace("&gt;", ">")
                .replace("&amp;", "&")
                .replace("&quot;", '"')
            )
            try:
                root = ET.fromstring(didl_raw)
                for elem in root.iter():
                    tag = elem.tag.split("}", 1)[-1].lower()
                    txt = (elem.text or "").strip()
                    if not txt:
                        continue
                    if tag == "title" and not title:
                        title = txt
                    elif tag == "artist" and not artist:
                        artist = txt
                    elif tag == "album" and not album:
                        album = txt
                    elif tag == "albumarturi" and not art_url:
                        art_url = txt
            except Exception:
                pass
        return {
            "title": title,
            "artist": artist,
            "album": album,
            "art_url": art_url,
            "duration_ms": _parse_hhmmss_ms(dur_m.group(1) if dur_m else ""),
            "position_ms": _parse_hhmmss_ms(pos_m.group(1) if pos_m else ""),
        }

    def _get_vlc_mpris(self):
        if self.sess_bus is None:
            return None, None
        try:
            names = self.sess_bus.list_names()
            dest = next(
                (n for n in names if n == "org.mpris.MediaPlayer2.vlc" or n.startswith("org.mpris.MediaPlayer2.vlc.")),
                None,
            )
            if not dest:
                return None, None
            obj = self.sess_bus.get_object(dest, "/org/mpris/MediaPlayer2")
            return (
                dbus.Interface(obj, "org.mpris.MediaPlayer2.Player"),
                dbus.Interface(obj, "org.freedesktop.DBus.Properties"),
            )
        except Exception:
            return None, None

    def _get_vlc_now_playing(self):
        _mp, props = self._get_vlc_mpris()
        if props is None:
            return {}
        try:
            pb = str(props.Get("org.mpris.MediaPlayer2.Player", "PlaybackStatus") or "")
            if pb.lower() == "stopped":
                return {}
            meta = props.Get("org.mpris.MediaPlayer2.Player", "Metadata") or {}
            title = str(meta.get("xesam:title") or meta.get("vlc:nowplaying") or "")
            artist_val = meta.get("xesam:artist") or []
            artist = ", ".join(str(a) for a in artist_val) if isinstance(artist_val, (list, tuple)) else str(artist_val)
            file_url = str(meta.get("xesam:url") or "")
            if not title and file_url:
                base = os.path.basename(urllib.parse.unquote(urllib.parse.urlparse(file_url).path))
                title = os.path.splitext(base)[0] if base else file_url
            if file_url.startswith(("http://", "https://")) and not artist:
                for sep in (" — ", " – ", " - "):
                    if sep in title:
                        left, right = title.split(sep, 1)
                        if left.strip() and right.strip():
                            artist, title = left.strip(), right.strip()
                            break
            pos_us = 0
            try:
                pos_us = int(props.Get("org.mpris.MediaPlayer2.Player", "Position") or 0)
            except Exception:
                pass
            dur_us = int(meta.get("mpris:length") or 0)
            return {
                "title": title,
                "artist": artist,
                "album": str(meta.get("xesam:album") or ""),
                "art_url": str(meta.get("mpris:artUrl") or ""),
                "stream_url": file_url if file_url.startswith(("http://", "https://")) else "",
                "duration_ms": dur_us // 1000 if dur_us > 0 else 0,
                "position_ms": pos_us // 1000 if pos_us > 0 else 0,
                "playing": pb.lower() == "playing",
            }
        except Exception:
            return {}

    def _get_kodi_now_playing(self):
        try:
            players_res = http_json(
                KODI_RPC_URL,
                {"jsonrpc": "2.0", "method": "Player.GetActivePlayers", "id": 1},
                timeout=1.0,
            )
            players = players_res.get("result") or []
            if not players:
                return {}
            pid = players[0].get("playerid")
            item_res = http_json(
                KODI_RPC_URL,
                {
                    "jsonrpc": "2.0",
                    "method": "Player.GetItem",
                    "params": {
                        "playerid": pid,
                        "properties": ["title", "artist", "album", "thumbnail", "duration", "file"],
                    },
                    "id": 2,
                },
                timeout=1.0,
            )
            prop_res = http_json(
                KODI_RPC_URL,
                {
                    "jsonrpc": "2.0",
                    "method": "Player.GetProperties",
                    "params": {"playerid": pid, "properties": ["time", "totaltime", "speed"]},
                    "id": 3,
                },
                timeout=1.0,
            )
            item = (item_res.get("result") or {}).get("item") or {}
            props = prop_res.get("result") or {}
            artist_val = item.get("artist") or []
            artist = ", ".join(str(a) for a in artist_val) if isinstance(artist_val, list) else str(artist_val)
            title = str(item.get("title") or item.get("label") or "")
            file_url = str(item.get("file") or "")
            if file_url.startswith(("http://", "https://")) and not artist:
                for sep in (" — ", " – ", " - "):
                    if sep in title:
                        left, right = title.split(sep, 1)
                        if left.strip() and right.strip():
                            artist, title = left.strip(), right.strip()
                            break
            thumb = str(item.get("thumbnail") or "")
            if thumb.startswith("image://"):
                kodi_base = KODI_RPC_URL.rsplit("/jsonrpc", 1)[0]
                thumb = f"{kodi_base}/image/{urllib.parse.quote(thumb, safe='')}"

            def _kodi_t_ms(obj):
                if not isinstance(obj, dict):
                    return 0
                return (
                    int(obj.get("hours", 0)) * 3600
                    + int(obj.get("minutes", 0)) * 60
                    + int(obj.get("seconds", 0))
                ) * 1000 + int(obj.get("milliseconds", 0))

            return {
                "title": title,
                "artist": artist,
                "album": str(item.get("album") or ""),
                "art_url": thumb,
                "stream_url": file_url if file_url.startswith(("http://", "https://")) else "",
                "duration_ms": _kodi_t_ms(props.get("totaltime")) or int(item.get("duration", 0) or 0) * 1000,
                "position_ms": _kodi_t_ms(props.get("time")),
                "playing": int(props.get("speed", 1) or 0) != 0,
            }
        except Exception:
            return self._get_vlc_now_playing()

    def _collect_now_playing(self, streams, bt_devices, bt_players, sp_status, dlna_state, ap_active):
        src = self.leader
        if not src:
            return {
                "active": False,
                "source": None,
                "source_label": "",
                "title": "",
                "artist": "",
                "album": "",
                "art_url": "",
                "duration_ms": 0,
                "position_ms": 0,
                "playing": False,
            }
        canon = canonical_source_id(src)
        meta = {}
        playing = any(n.get("playing") for n in streams.get(src, []))

        if canon == "spotify" and isinstance(sp_status, dict):
            tr = sp_status.get("track") or {}
            artists = tr.get("artist_names") or []
            meta = {
                "title": str(tr.get("name") or ""),
                "artist": ", ".join(str(a) for a in artists) if isinstance(artists, list) else str(artists or ""),
                "album": str(tr.get("album_name") or ""),
                "art_url": str(tr.get("album_cover_url") or ""),
                "duration_ms": int(tr.get("duration", 0) or 0),
                "position_ms": int(tr.get("position", 0) or 0),
            }
        elif canon == "airplay" and ap_active:
            meta = self._get_airplay_metadata()
        elif canon == "bluetooth":
            meta = self._get_bt_metadata(bt_players)
            if not meta.get("artist"):
                conn = next((d for d in bt_devices if d.get("connected")), None)
                if conn:
                    meta.setdefault("title", conn.get("name") or "Bluetooth Audio")
                    meta["artist"] = conn.get("name") or ""
        elif canon == "dlna":
            meta = self._get_dlna_metadata()
            playing = dlna_state in ("PLAYING", "TRANSITIONING") or playing
        elif canon == "kodi":
            meta = self._get_kodi_now_playing()
            if "playing" in meta:
                playing = bool(meta["playing"])

        if not meta.get("title"):
            node_title = ""
            for n in streams.get(src, []):
                mn = str(n.get("media_name") or "").strip()
                if mn and mn.lower() not in ("playback", "audiostream", "audio stream"):
                    node_title = mn
                    break
            if node_title:
                meta["title"] = node_title
            if canon == "linux_tcp" and not meta.get("artist") and ":" in src:
                meta["artist"] = src.split(":", 1)[1]

        return {
            "active": True,
            "source": src,
            "source_label": SOURCE_LABELS.get(canon, src),
            "title": str(meta.get("title") or SOURCE_LABELS.get(canon, src)),
            "artist": str(meta.get("artist") or ""),
            "album": str(meta.get("album") or ""),
            "art_url": str(meta.get("art_url") or ""),
            "stream_url": str(meta.get("stream_url") or ""),
            "duration_ms": int(meta.get("duration_ms", 0) or 0),
            "position_ms": int(meta.get("position_ms", 0) or 0),
            "playing": playing,
        }

    def _control_source(self, source, action):
        """Send transport control (play_pause, pause, next, previous) to a source."""
        canon = canonical_source_id(source)
        if canon == "spotify":
            ep_map = {
                "play_pause": "/player/playpause",
                "pause": "/player/pause",
                "next": "/player/next",
                "previous": "/player/prev",
            }
            ep = ep_map.get(action)
            if ep:
                http_post_empty(f"{LIBRESPOT_API}{ep}", timeout=1.5)
                return True
        elif canon == "airplay":
            bus, dest, active, _ = self._get_shairport_dbus()
            if bus and dest and active:
                obj = bus.get_object(dest, "/org/gnome/ShairportSync")
                rc = dbus.Interface(obj, "org.gnome.ShairportSync.RemoteControl")
                fn_map = {
                    "play_pause": rc.PlayPause,
                    "pause": rc.Pause,
                    "next": rc.Next,
                    "previous": rc.Previous,
                }
                fn = fn_map.get(action)
                if fn:
                    fn()
                    return True
        elif canon == "bluetooth" and self.sys_bus is not None:
            _, _, players, _ = self._get_bt_state()
            for _dev, ppaths in players.items():
                for pp in ppaths:
                    obj = self.sys_bus.get_object("org.bluez", pp)
                    mp = dbus.Interface(obj, "org.bluez.MediaPlayer1")
                    if action == "play_pause":
                        props = dbus.Interface(obj, "org.freedesktop.DBus.Properties")
                        st = str(props.Get("org.bluez.MediaPlayer1", "Status")).lower()
                        if st == "playing":
                            mp.Pause()
                        else:
                            mp.Play()
                        return True
                    fn_map = {"pause": mp.Pause, "next": mp.Next, "previous": mp.Previous}
                    fn = fn_map.get(action)
                    if fn:
                        fn()
                        return True
        elif canon == "dlna":
            soap_map = {"play_pause": "Pause", "pause": "Pause", "next": "Next", "previous": "Previous"}
            act = soap_map.get(action)
            if act:
                self._dlna_soap(act)
                return True
        elif canon == "kodi":
            try:
                res = http_json(
                    KODI_RPC_URL,
                    {"jsonrpc": "2.0", "method": "Player.GetActivePlayers", "id": 1},
                    timeout=1.0,
                )
                for p in res.get("result", []):
                    pid = p.get("playerid")
                    if pid is None:
                        continue
                    if action in ("play_pause", "pause"):
                        params = {"playerid": pid}
                        if action == "pause":
                            params["play"] = False
                        http_json(
                            KODI_RPC_URL,
                            {"jsonrpc": "2.0", "method": "Player.PlayPause", "params": params, "id": 2},
                            timeout=1.5,
                        )
                        return True
                    if action in ("next", "previous"):
                        http_json(
                            KODI_RPC_URL,
                            {
                                "jsonrpc": "2.0",
                                "method": "Player.GoTo",
                                "params": {"playerid": pid, "to": action},
                                "id": 2,
                            },
                            timeout=1.5,
                        )
                        return True
                return False
            except Exception:
                mp, _props = self._get_vlc_mpris()
                if mp is None:
                    return False
                fn_map = {
                    "play_pause": mp.PlayPause,
                    "pause": mp.Pause,
                    "next": mp.Next,
                    "previous": mp.Previous,
                }
                fn = fn_map.get(action)
                if fn:
                    fn()
                    return True
        return False

    def _build_snapshot(
        self,
        streams,
        ap_active,
        bt_active_devs,
        bt_devices,
        service_states,
        sp_status,
        dlna_state,
    ):
        bt_connected_any = any(d["connected"] for d in bt_devices)
        bt_playing = bool(bt_active_devs) or any(
            n["playing"] for n in streams.get("bluetooth", [])
        )
        bt_active = bt_playing or (self.leader == "bluetooth" and bt_connected_any)

        sources = []
        for sid in SOURCE_ORDER:
            enabled = sid not in self.disabled_sources
            playing = False
            connected = False
            if sid == "linux_tcp":
                tcp_nodes = [
                    n for s, nodes in streams.items() if canonical_source_id(s) == "linux_tcp" for n in nodes
                ]
                connected = bool(tcp_nodes)
                playing = any(n["playing"] for n in tcp_nodes)
                active_leader = canonical_source_id(self.leader) == "linux_tcp"
            else:
                nodes = streams.get(sid, [])
                playing = any(n["playing"] for n in nodes)
                active_leader = self.leader == sid
                if sid == "bluetooth":
                    connected = bt_connected_any
                elif sid == "airplay":
                    connected = ap_active or bool(nodes)
                elif sid == "spotify":
                    connected = bool(sp_status and not sp_status.get("stopped", True)) or bool(nodes)
                elif sid == "dlna":
                    connected = (dlna_state in ("PLAYING", "PAUSED_PLAYBACK", "TRANSITIONING")) or bool(nodes)
                else:
                    connected = bool(nodes)

            entry = {
                "id": sid,
                "label": SOURCE_LABELS[sid],
                "enabled": enabled,
                "connected": connected,
                "playing": playing,
                "active_leader": active_leader,
                "service": SOURCE_SERVICES.get(sid),
            }
            if sid in SOURCE_SERVICES:
                entry["service_active"] = bool(service_states.get(sid, enabled))
            sources.append(entry)

        return {
            "leader": self.leader,
            "bt_active": bt_active,
            "bt_playing": bt_playing,
            "bt_connected": bt_connected_any,
            "throttle_downloads": bt_active,
            "recommended_concurrency": 1 if bt_active else 3,
            "recommended_rate_limit": BT_THROTTLE_RATE_LIMIT if bt_active else "",
            "output": dict(self.last_output_info),
            "night_mode": {
                "enabled": self.night_limit_enabled,
                "active": self.is_night_active(),
                "force_active": self.night_force_active,
                "max_volume": round(self.night_limit_max, 2),
                "effective_max_volume": round(self.effective_max_volume(), 2),
                "start": self.night_start,
                "end": self.night_end,
            },
            "now_playing": dict(self.last_now_playing),
            "ducking_active": self.ducking_active,
            "sources": sources,
            "bt_devices": list(bt_devices),
            "disabled_sources": sorted(self.disabled_sources),
            "streams": {
                k: [{"id": n["id"], "playing": n["playing"], "muted": n["muted"]} for n in v]
                for k, v in streams.items()
            },
        }

    def get_status(self):
        with self.snapshot_lock:
            return json.loads(json.dumps(self.last_snapshot))

    def set_output_muted(self, muted):
        with self.lock:
            self.output_muted = bool(muted)
            self._save_prefs()
            sid = self.last_output_info.get("id")
            if sid is not None:
                self._set_mute(sid, self.output_muted)
            self.last_output_info["muted"] = self.output_muted
            self.last_output_info["disabled"] = self.output_muted
            with self.snapshot_lock:
                self.last_snapshot["output"] = dict(self.last_output_info)
            return self.get_status()

    def set_output_volume(self, volume):
        try:
            vol = max(0.0, min(1.0, float(volume)))
        except (TypeError, ValueError):
            raise ValueError("Invalid volume value")
        with self.lock:
            max_vol = self.effective_max_volume()
            vol = min(vol, max_vol)
            sid = self.last_output_info.get("id")
            target = str(sid) if sid is not None else "@DEFAULT_AUDIO_SINK@"
            self._wpctl("set-volume", target, f"{vol:.2f}")
            self.last_output_info["volume"] = round(vol, 2)
            with self.snapshot_lock:
                self.last_snapshot["output"] = dict(self.last_output_info)
            return self.get_status()

    def set_night_mode(self, enabled=None, max_volume=None, start=None, end=None, force_active=None):
        with self.lock:
            if enabled is not None:
                self.night_limit_enabled = bool(enabled)
            if max_volume is not None:
                self.night_limit_max = max(0.10, min(1.0, float(max_volume)))
            if isinstance(start, str) and ":" in start:
                self.night_start = start.strip()
            if isinstance(end, str) and ":" in end:
                self.night_end = end.strip()
            if force_active is not None:
                self.night_force_active = bool(force_active)
            self._save_prefs()
        self.reconcile()
        return self.get_status()

    def _clear_source_arbiter_mutes(self, source_id):
        snap_streams = (self.last_snapshot or {}).get("streams") or {}
        for s_key, nodes in snap_streams.items():
            if canonical_source_id(s_key) == source_id:
                for n in nodes:
                    nid = n.get("id")
                    if nid is not None:
                        self.muted_by_arbiter.discard(nid)

    def select_source(self, source_id, bt_path=None):
        if source_id not in SOURCE_LABELS:
            raise ValueError(f"Unknown source: {source_id}")
        with self.lock:
            if source_id in self.disabled_sources:
                self.disabled_sources.discard(source_id)
                self._save_prefs()
                if source_id in SOURCE_SERVICES:
                    self._set_service_enabled(SOURCE_SERVICES[source_id], True)
            self._clear_source_arbiter_mutes(source_id)

            if self.leader is not None and canonical_source_id(self.leader) != source_id:
                prev = self.leader
                self._pause_source(prev)
                if prev == "airplay":
                    self._drop_airplay()
                elif prev == "dlna":
                    self._dlna_soap("Stop")
                elif prev == "bluetooth":
                    connected, _, _, _ = self._get_bt_state()
                    for dev in connected:
                        if dev != bt_path:
                            self._disconnect_bt_device(dev)
                self.leader = None

            if source_id == "bluetooth" and bt_path:
                connected, _, _, _ = self._get_bt_state()
                for dev in connected:
                    if dev != bt_path:
                        self._disconnect_bt_device(dev)
                self._connect_bt_device(bt_path)

            self.preferred_source = source_id
            self.preferred_until = time.monotonic() + 8.0
            log.info("Source selected via control API: %s", source_id)
        self.reconcile()
        return self.get_status()

    def control_playback(self, action, source_id=None):
        allowed = {"play_pause", "pause", "next", "previous"}
        if action not in allowed:
            raise ValueError(f"Unsupported playback action: {action}")
        with self.lock:
            target = source_id or self.leader
            if not target:
                return False, self.get_status()
            ok = self._control_source(target, action)
        self.reconcile()
        return ok, self.get_status()

    def _resolve_tts_cache_dir(self):
        if self.tts_cache_dir:
            return self.tts_cache_dir
        env_dir = os.environ.get("HIFI_TTS_CACHE_DIR")
        if env_dir:
            return env_dir
        if os.path.isdir("/mnt/nvme"):
            return "/mnt/nvme/tts-cache"
        return os.path.expanduser("~/.cache/hifi-receiver/tts")

    def _run_edge_tts_mp3(self, text, mp3_path, voice, rate):
        """Synthesize MP3 using edge-tts CLI or Python package."""
        edge_bin = shutil.which("edge-tts")
        if edge_bin:
            res = self._run_cmd(
                [
                    edge_bin,
                    "--voice",
                    voice,
                    f"--rate={rate}",
                    "--text",
                    text,
                    "--write-media",
                    mp3_path,
                ],
                timeout=15,
            )
            return res.returncode == 0 and os.path.isfile(mp3_path) and os.path.getsize(mp3_path) > 512

        try:
            import edge_tts  # type: ignore

            asyncio.run(edge_tts.Communicate(text, voice, rate=rate).save(mp3_path))
            return os.path.isfile(mp3_path) and os.path.getsize(mp3_path) > 512
        except Exception as exc:
            log.warning("edge-tts synthesis failed: %s", exc)
            return False

    def _synthesize_tts_wav(self, clean_text, tmpdir, voice=None, rate=None):
        """Return WAV path for TTS using NVMe cache + edge-tts (SvetlanaNeural) with offline fallback."""
        v = (voice or TTS_VOICE).strip()
        r = (rate or TTS_RATE).strip()
        cache_dir = self._resolve_tts_cache_dir()
        cache_key = hashlib.sha256(f"{v}|{r}|{clean_text}".encode("utf-8")).hexdigest()[:24] + ".wav"
        cached_wav = os.path.join(cache_dir, cache_key)

        if os.path.isfile(cached_wav) and os.path.getsize(cached_wav) > 1024:
            log.info("TTS cache hit (%s): %s", v, cache_key)
            return cached_wav

        tts_wav = os.path.join(tmpdir, "tts.wav")
        mp3_path = os.path.join(tmpdir, "tts.mp3")

        try:
            if self._run_edge_tts_mp3(clean_text, mp3_path, v, r):
                if shutil.which("ffmpeg"):
                    self._run_cmd(
                        ["ffmpeg", "-y", "-loglevel", "error", "-i", mp3_path, "-ar", "44100", "-ac", "2", tts_wav],
                        timeout=20,
                    )
                if os.path.isfile(tts_wav) and os.path.getsize(tts_wav) > 1024:
                    try:
                        os.makedirs(cache_dir, exist_ok=True)
                        tmp_cache = f"{cached_wav}.tmp"
                        shutil.copyfile(tts_wav, tmp_cache)
                        os.replace(tmp_cache, cached_wav)
                    except Exception as exc:
                        log.warning("Failed caching TTS WAV to %s: %s", cached_wav, exc)
                    return tts_wav
        except Exception as exc:
            log.warning("edge-tts pipeline failed: %s", exc)

        # Offline fallback (do not write robotic fallback into neural cache)
        piper_bin = shutil.which("piper")
        piper_model = os.environ.get("PIPER_MODEL_PATH", "")
        if piper_bin and piper_model and os.path.isfile(piper_model):
            subprocess.run(
                [piper_bin, "--model", piper_model, "--output_file", tts_wav],
                input=clean_text,
                text=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=15,
            )
        elif shutil.which("espeak-ng"):
            self._run_cmd(["espeak-ng", "-v", "ru", "-w", tts_wav, clean_text], timeout=15)
        return tts_wav if os.path.isfile(tts_wav) and os.path.getsize(tts_wav) > 0 else None

    def _play_notification_audio(self, text=None, audio_path=None, audio_url=None, chime=True, voice=None):
        """Play notification chime/file/TTS via PipeWire Notification role."""
        with tempfile.TemporaryDirectory(prefix="hifi-ann-") as tmpdir:
            if chime:
                chime_wav = os.path.join(tmpdir, "chime.wav")
                _generate_chime_wav(chime_wav)
                if shutil.which("pw-play"):
                    self._run_cmd(
                        ["pw-play", "--properties", "media.role=Notification", chime_wav],
                        timeout=6,
                    )

            src_file = audio_path
            if audio_url and not src_file:
                dl_path = os.path.join(tmpdir, "ann_input")
                req = urllib.request.Request(audio_url, headers={"User-Agent": "HiFi-Receiver/1.0"})
                with urllib.request.urlopen(req, timeout=5) as resp:
                    with open(dl_path, "wb") as out_fh:
                        out_fh.write(resp.read(15 * 1024 * 1024))
                src_file = dl_path

            if src_file and os.path.isfile(src_file):
                wav_path = os.path.join(tmpdir, "ann.wav")
                if src_file.lower().endswith(".wav"):
                    wav_path = src_file
                elif shutil.which("ffmpeg"):
                    self._run_cmd(
                        ["ffmpeg", "-y", "-loglevel", "error", "-i", src_file, "-ar", "44100", "-ac", "2", wav_path],
                        timeout=20,
                    )
                if os.path.isfile(wav_path) and shutil.which("pw-play"):
                    self._run_cmd(
                        ["pw-play", "--properties", "media.role=Notification", wav_path],
                        timeout=30,
                    )

            if text and str(text).strip():
                clean_text = str(text).strip()[:400]
                tts_wav = self._synthesize_tts_wav(clean_text, tmpdir, voice=voice)
                if tts_wav and os.path.isfile(tts_wav) and shutil.which("pw-play"):
                    self._run_cmd(
                        ["pw-play", "--properties", "media.role=Notification", tts_wav],
                        timeout=30,
                    )

    def announce(self, text=None, audio_path=None, audio_url=None, duck_volume=0.20, chime=True, voice=None):
        """Temporarily duck music streams, play notification/TTS, and restore volume."""
        if not any([text and str(text).strip(), audio_path, audio_url, chime]):
            raise ValueError("Nothing to announce")
        duck_vol = max(0.0, min(1.0, float(duck_volume)))

        with self.announce_lock:
            ducked_streams = []
            prev_sink_vol = None
            sid = None
            sink_was_ducked = False
            with self.lock:
                self.ducking_active = True
                snap = self.last_snapshot
                sid = (snap.get("output") or {}).get("id")
                prev_sink_vol = (snap.get("output") or {}).get("volume", ANALOG_SINK_VOLUME)
                for _src, nodes in (snap.get("streams") or {}).items():
                    for n in nodes:
                        if n.get("playing") and not n.get("muted"):
                            ducked_streams.append(n["id"])
                for nid in ducked_streams:
                    self._wpctl("set-volume", str(nid), f"{duck_vol:.2f}")
                if not ducked_streams and snap.get("leader") is not None and sid is not None and prev_sink_vol > duck_vol:
                    self._wpctl("set-volume", str(sid), f"{duck_vol:.2f}")
                    sink_was_ducked = True
                with self.snapshot_lock:
                    self.last_snapshot["ducking_active"] = True

            try:
                self._play_notification_audio(
                    text=text,
                    audio_path=audio_path,
                    audio_url=audio_url,
                    chime=chime,
                    voice=voice,
                )
            finally:
                with self.lock:
                    for nid in ducked_streams:
                        self._wpctl("set-volume", str(nid), "1.00")
                    if sink_was_ducked and sid is not None and prev_sink_vol is not None:
                        self._wpctl("set-volume", str(sid), f"{prev_sink_vol:.2f}")
                        self.last_output_info["volume"] = round(prev_sink_vol, 2)
                    self.ducking_active = False
                    with self.snapshot_lock:
                        self.last_snapshot["ducking_active"] = False
                        self.last_snapshot["output"] = dict(self.last_output_info)
        return self.get_status()

    def set_source_enabled(self, source_id, enabled):
        if source_id not in SOURCE_LABELS:
            raise ValueError(f"Unknown source: {source_id}")
        enabled = bool(enabled)
        with self.lock:
            if enabled:
                self.disabled_sources.discard(source_id)
                self._clear_source_arbiter_mutes(source_id)
            else:
                self.disabled_sources.add(source_id)
            self._save_prefs()

            if source_id in SOURCE_SERVICES:
                self._set_service_enabled(SOURCE_SERVICES[source_id], enabled)

            if not enabled:
                if source_id == "bluetooth":
                    connected, _, _, _ = self._get_bt_state()
                    self._pause_source("bluetooth")
                    for dev in connected:
                        self._disconnect_bt_device(dev)
                elif source_id in ("kodi", "airplay", "spotify", "dlna"):
                    self._pause_source(source_id)

                if canonical_source_id(self.leader) == source_id:
                    log.info("Leader released because source disabled: %s", self.leader)
                    self.leader = None

        self.reconcile()
        return self.get_status()

    def release_leader(self):
        with self.lock:
            if self.leader is not None:
                prev = self.leader
                self._pause_source(prev)
                if prev == "airplay":
                    self._drop_airplay()
                elif prev == "dlna":
                    self._dlna_soap("Stop")
                elif prev == "bluetooth":
                    connected, _, _, _ = self._get_bt_state()
                    for dev in connected:
                        self._disconnect_bt_device(dev)
                self.leader = None
                log.info("Leader manually released: %s", prev)
        self.reconcile()
        return self.get_status()

    def disconnect_bt(self, dev_path):
        if not dev_path:
            raise ValueError("Missing Bluetooth device path")
        with self.lock:
            ok = self._disconnect_bt_device(dev_path)
            if self.leader == "bluetooth":
                self.leader = None
        self.reconcile()
        return ok, self.get_status()

    def connect_bt(self, dev_path):
        if not dev_path:
            raise ValueError("Missing Bluetooth device path")
        with self.lock:
            if "bluetooth" in self.disabled_sources:
                self.disabled_sources.discard("bluetooth")
                self._save_prefs()
            ok = self._connect_bt_device(dev_path)
        self.reconcile()
        return ok, self.get_status()

    def reconcile(self):
        with self.lock:
            now = time.monotonic()
            objs = self._pw_dump()
            if objs is None:
                return
            self._inspect_and_sync_analog_output(objs)

            bt_connected, bt_active_devs, bt_players, bt_devices = self._get_bt_state()
            if "bluetooth" in self.disabled_sources and bt_connected:
                self._pause_source("bluetooth")
                for dev in bt_connected:
                    self._disconnect_bt_device(dev)
                bt_connected = []
                bt_active_devs = set()

            _, _, ap_active, ap_rc_state = self._get_shairport_dbus()
            sp_status = self._get_spotify_status()
            has_dlna_node = any(
                "gmediarender" in (o.get("info", {}).get("props", {}).get("application.name", "").lower())
                for o in objs
                if o.get("type") == "PipeWire:Interface:Node"
            )
            dlna_state = self._get_dlna_state() if has_dlna_node else ""

            streams = {}
            for obj in objs:
                if obj.get("type") != "PipeWire:Interface:Node":
                    continue
                info = obj.get("info") or {}
                props = info.get("props") or {}
                if props.get("media.class") != "Stream/Output/Audio":
                    continue

                src = self._classify_node(props)
                if not src:
                    continue

                nid = obj.get("id")
                pw_state = info.get("state", "")
                muted = False
                for p in (info.get("params") or {}).get("Props", []):
                    if isinstance(p, dict) and "mute" in p:
                        muted = bool(p["mute"])

                # Determine true active playback per source
                if src == "airplay":
                    playing = ap_active and (
                        not ap_rc_state or ap_rc_state.lower() not in ("paused", "stopped")
                    )
                elif src == "bluetooth":
                    playing = (pw_state == "running") and bool(bt_active_devs)
                elif src == "spotify":
                    if sp_status is not None:
                        playing = (not sp_status.get("stopped", True)) and (
                            not sp_status.get("paused", True)
                        )
                    else:
                        playing = pw_state == "running"
                elif src == "dlna":
                    playing = (pw_state == "running") and (
                        dlna_state in ("PLAYING", "TRANSITIONING", "")
                    )
                else:
                    playing = pw_state == "running"

                streams.setdefault(src, []).append(
                    {
                        "id": nid,
                        "playing": playing,
                        "muted": muted,
                        "pw_state": pw_state,
                        "media_name": str(props.get("media.name") or ""),
                        "app_name": str(props.get("application.name") or ""),
                    }
                )

            playing_sources = {
                src
                for src, nodes in streams.items()
                if any(n["playing"] for n in nodes) and not self._is_source_disabled(src)
            }

            for src in list(self.stream_first_seen.keys()):
                if src not in playing_sources:
                    self.stream_first_seen.pop(src, None)
            for src in playing_sources:
                self.stream_first_seen.setdefault(src, now)

            # Evaluate current leader
            if self.leader is not None:
                if self._is_source_disabled(self.leader):
                    log.info("Channel released because leader is disabled: %s", self.leader)
                    self.leader = None
                elif self.leader in playing_sources:
                    self.leader_last_active = now
                else:
                    leader_absent = self.leader not in streams or (
                        self.leader == "bluetooth" and not bt_connected
                    )
                    if leader_absent or (now - self.leader_last_active >= PAUSE_GRACE_SEC):
                        log.info("Channel released by leader: %s", self.leader)
                        self.leader = None

            # Assign new leader only when channel is free (oldest playing candidate wins)
            if self.leader is None:
                candidates = [
                    s for s in playing_sources
                    if not all(n["id"] in self.muted_by_arbiter for n in streams[s])
                ]
                if candidates:
                    if self.preferred_source and now <= self.preferred_until:
                        pref_match = [
                            s for s in candidates if canonical_source_id(s) == self.preferred_source
                        ]
                        if pref_match:
                            self.leader = pref_match[0]
                            self.preferred_source = None
                        else:
                            self.leader = min(
                                candidates,
                                key=lambda s: (self.stream_first_seen.get(s, now), s),
                            )
                    else:
                        self.preferred_source = None
                        self.leader = min(
                            candidates,
                            key=lambda s: (self.stream_first_seen.get(s, now), s),
                        )
                    self.leader_last_active = now
                    log.info("New active audio leader: %s", self.leader)

            # Enforce mute/unmute & pause on competing/disabled streams
            active_node_ids = set()
            for src, nodes in streams.items():
                src_disabled = self._is_source_disabled(src)
                for n in nodes:
                    nid = n["id"]
                    active_node_ids.add(nid)
                    if src_disabled:
                        if not n["muted"]:
                            self._set_mute(nid, True)
                            self.muted_by_arbiter.add(nid)
                        if n["playing"]:
                            self._pause_source(src)
                    elif src == self.leader:
                        if n["muted"] or nid in self.muted_by_arbiter:
                            self._set_mute(nid, False)
                            self.muted_by_arbiter.discard(nid)
                    elif self.leader is not None:
                        if n["playing"]:
                            if not n["muted"]:
                                self._set_mute(nid, True)
                                self.muted_by_arbiter.add(nid)
                            self._pause_source(src)
                    else:
                        if not n["playing"] and nid in self.muted_by_arbiter:
                            self._set_mute(nid, False)
                            self.muted_by_arbiter.discard(nid)

            self.muted_by_arbiter &= active_node_ids
            self._check_idle_timeouts(now, bt_connected, bt_active_devs, sp_status, dlna_state)

            service_states = {
                sid: (sid not in self.disabled_sources)
                for sid in SOURCE_SERVICES
            }
            self.last_now_playing = self._collect_now_playing(
                streams,
                bt_devices,
                bt_players,
                sp_status,
                dlna_state,
                ap_active,
            )
            snapshot = self._build_snapshot(
                streams,
                ap_active,
                bt_active_devs,
                bt_devices,
                service_states,
                sp_status,
                dlna_state,
            )
            with self.snapshot_lock:
                self.last_snapshot = snapshot


def make_http_handler(arbiter):
    class ArbiterHTTPHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def _send_json(self, status_code, payload):
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status_code)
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
                self._send_json(200, arbiter.get_status())
                return
            self._send_json(404, {"error": "Not found"})

        def do_POST(self):
            path = self.path.split("?", 1)[0]
            try:
                body = self._read_json()
                if path == "/output/mute":
                    status = arbiter.set_output_muted(bool(body.get("muted", False)))
                    self._send_json(200, {"ok": True, "status": status})
                elif path == "/output/volume":
                    if "percent" in body:
                        vol = float(body["percent"]) / 100.0
                    else:
                        vol = float(body["volume"])
                    status = arbiter.set_output_volume(vol)
                    self._send_json(200, {"ok": True, "status": status})
                elif path == "/sources/toggle":
                    src = str(body.get("source", ""))
                    enabled = bool(body.get("enabled", True))
                    status = arbiter.set_source_enabled(src, enabled)
                    self._send_json(200, {"ok": True, "status": status})
                elif path == "/sources/select":
                    src = str(body.get("source", ""))
                    bt_path = body.get("bt_path")
                    status = arbiter.select_source(src, bt_path=bt_path)
                    self._send_json(200, {"ok": True, "status": status})
                elif path == "/sources/control":
                    action = str(body.get("action", ""))
                    src = body.get("source")
                    ok, status = arbiter.control_playback(action, source_id=src)
                    self._send_json(200 if ok else 400, {"ok": ok, "status": status})
                elif path == "/sources/release":
                    status = arbiter.release_leader()
                    self._send_json(200, {"ok": True, "status": status})
                elif path == "/night":
                    max_v = body.get("max_volume")
                    if max_v is None and "max_percent" in body:
                        max_v = float(body["max_percent"]) / 100.0
                    status = arbiter.set_night_mode(
                        enabled=body.get("enabled"),
                        max_volume=max_v,
                        start=body.get("start"),
                        end=body.get("end"),
                        force_active=body.get("force_active"),
                    )
                    self._send_json(200, {"ok": True, "status": status})
                elif path == "/announce":
                    status = arbiter.announce(
                        text=body.get("text"),
                        audio_path=body.get("file"),
                        audio_url=body.get("url"),
                        duck_volume=body.get("duck_volume", 0.20),
                        chime=bool(body.get("chime", True)),
                        voice=body.get("voice"),
                    )
                    self._send_json(200, {"ok": True, "status": status})
                elif path == "/bt/disconnect":
                    ok, status = arbiter.disconnect_bt(str(body.get("path", "")))
                    self._send_json(200 if ok else 400, {"ok": ok, "status": status})
                elif path == "/bt/connect":
                    ok, status = arbiter.connect_bt(str(body.get("path", "")))
                    self._send_json(200 if ok else 400, {"ok": ok, "status": status})
                else:
                    self._send_json(404, {"error": "Not found"})
            except (KeyError, ValueError, json.JSONDecodeError) as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
            except Exception as exc:
                log.exception("HTTP API error on %s", path)
                self._send_json(500, {"ok": False, "error": str(exc)})

    return ArbiterHTTPHandler


def start_http_server(arbiter, host=ARBITER_HTTP_HOST, port=ARBITER_HTTP_PORT):
    server = ThreadingHTTPServer((host, port), make_http_handler(arbiter))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    log.info("Audio Arbiter HTTP API listening on http://%s:%d", host, server.server_address[1])
    return server


def start_pactl_subscribe(arbiter):
    def _runner():
        while True:
            try:
                proc = subprocess.Popen(
                    ["pactl", "subscribe"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                )
                for line in proc.stdout:
                    if "on sink-input" in line or "on sink" in line:
                        arbiter.schedule_reconcile()
                proc.wait()
            except Exception as exc:
                log.warning("pactl subscribe error: %s", exc)
            time.sleep(2)

    t = threading.Thread(target=_runner, daemon=True)
    t.start()


def main():
    if dbus is None or GLib is None:
        raise RuntimeError("python3-dbus and python3-gi are required on target host")
    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    sys_bus = dbus.SystemBus()
    sess_bus = dbus.SessionBus()

    arbiter = AudioArbiter(sys_bus, sess_bus)
    start_http_server(arbiter)

    sys_bus.add_signal_receiver(
        lambda *args, **kwargs: arbiter.schedule_reconcile(),
        dbus_interface="org.freedesktop.DBus.Properties",
        signal_name="PropertiesChanged",
        bus_name="org.bluez",
    )
    sess_bus.add_signal_receiver(
        lambda *args, **kwargs: arbiter.schedule_reconcile(),
        dbus_interface="org.freedesktop.DBus.Properties",
        signal_name="PropertiesChanged",
    )

    start_pactl_subscribe(arbiter)

    def _tick():
        arbiter.reconcile()
        return True

    GLib.timeout_add_seconds(1, _tick)
    arbiter.reconcile()
    log.info("Audio Arbiter started (active-channel lock, 60s idle disconnect, HTTP API)")
    GLib.MainLoop().run()


if __name__ == "__main__":
    main()
