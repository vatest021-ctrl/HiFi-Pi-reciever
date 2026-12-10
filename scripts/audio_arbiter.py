#!/usr/bin/env python3
"""Audio arbiter for HiFi-Receiver on Orange Pi 3B v2.1.

Policy:
1. Active-channel lock: whichever source starts playing first keeps ownership
   until paused/stopped (>3s grace) or disconnected.
2. Competing sources attempting to play while a leader is active are muted in
   PipeWire and gracefully paused via their native API/D-Bus/UPnP/JSON-RPC.
3. No auto-resume of previously displaced sources.
4. Any connected source that stays idle/paused for 60 seconds is disconnected
   or stopped (freeing Bluetooth discoverability, AirPlay session, etc.).
"""

import json
import logging
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

import dbus
import dbus.mainloop.glib
from gi.repository import GLib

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
ANALOG_SINK_VOLUME = 0.90

LIBRESPOT_API = "http://127.0.0.1:3678"
KODI_RPC_URL = "http://127.0.0.1:8080/jsonrpc"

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


class AudioArbiter:
    def __init__(self, sys_bus, sess_bus):
        self.sys_bus = sys_bus
        self.sess_bus = sess_bus
        self.lock = threading.Lock()

        self.leader = None
        self.leader_last_active = 0.0
        self.last_pause_sent = {}
        self.muted_by_arbiter = set()
        self.bt_idle_since = {}
        self.airplay_idle_since = None
        self.spotify_idle_since = None
        self.dlna_idle_since = None
        self.dlna_ctrl_url = None
        self.reconcile_pending = False
        self.ignore_pw_until = 0.0

    def schedule_reconcile(self):
        if time.monotonic() < self.ignore_pw_until:
            return
        if not self.reconcile_pending:
            self.reconcile_pending = True
            GLib.timeout_add(120, self._run_scheduled_reconcile)

    def _run_scheduled_reconcile(self):
        self.reconcile_pending = False
        self.reconcile()
        return False

    def _pw_dump(self):
        try:
            out = subprocess.check_output(
                ["pw-dump", "Node"], text=True, stderr=subprocess.DEVNULL, timeout=5
            )
            return json.loads(out)
        except Exception as exc:
            log.warning("pw-dump Node failed: %s", exc)
            return None

    def _set_mute(self, node_id, mute):
        val = "1" if mute else "0"
        self.ignore_pw_until = time.monotonic() + 0.35
        try:
            subprocess.run(
                ["wpctl", "set-mute", str(node_id), val],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2,
            )
        except Exception as exc:
            log.warning("wpctl set-mute %s %s failed: %s", node_id, val, exc)

    def _ensure_sink_volume(self, objs):
        for obj in objs:
            if obj.get("type") != "PipeWire:Interface:Node":
                continue
            info = obj.get("info") or {}
            props = info.get("props") or {}
            if props.get("node.name") != ANALOG_SINK_NAME:
                continue
            sid = obj.get("id")
            for p in (info.get("params") or {}).get("Props", []):
                if not isinstance(p, dict):
                    continue
                if bool(p.get("mute", False)):
                    subprocess.run(
                        ["wpctl", "set-mute", str(sid), "0"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=2,
                    )
                vols = p.get("channelVolumes")
                if isinstance(vols, list) and vols:
                    # channelVolumes is cubic-mapped linear gain in PipeWire (0.90^3 ~= 0.729)
                    target_lin = ANALOG_SINK_VOLUME ** 3
                    if abs(float(vols[0]) - target_lin) > 0.03:
                        self.ignore_pw_until = time.monotonic() + 0.35
                        subprocess.run(
                            ["wpctl", "set-volume", str(sid), f"{ANALOG_SINK_VOLUME:.2f}"],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            timeout=2,
                        )
                break
            break

    def _classify_node(self, props):
        app = (props.get("application.name") or "").strip()
        binary = (props.get("application.process.binary") or "").strip()
        node_name = (props.get("node.name") or "").strip()
        target = (props.get("target.object") or "").strip()

        if target in IGNORED_TARGETS:
            return None

        app_low = app.lower()
        bin_low = binary.lower()
        node_low = node_name.lower()

        if app_low in IGNORED_APPS or bin_low in IGNORED_APPS:
            return None
        if "canberra" in app_low or "notification" in app_low:
            return None

        if node_low.startswith("bluez_input.") or props.get("device.api") == "bluez5":
            return "bluetooth"
        if app_low == "shairport sync" or node_low == "shairport sync":
            return "airplay"
        if "go-librespot" in app_low or "go-librespot" in bin_low:
            return "spotify"
        if "gmediarender" in app_low or "gmediarender" in bin_low:
            return "dlna"
        if "kodi" in app_low or "kodi" in bin_low:
            return "kodi"
        if props.get("pulse.server.type") == "tcp":
            host = props.get("application.process.host") or "remote"
            return f"linux_tcp:{host}"
        return f"app:{app or binary or node_name}"

    def _get_shairport_dbus(self):
        """Return (bus_obj, is_active, player_state) for Shairport Sync."""
        for bus in (self.sess_bus, self.sys_bus):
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
            st = http_json(f"{LIBRESPOT_API}/status", timeout=1.0)
            return st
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
        """Return (connected_devices, active_transports_by_dev, players_by_dev)."""
        connected = []
        active_devs = set()
        players = {}
        try:
            om = dbus.Interface(
                self.sys_bus.get_object("org.bluez", "/"),
                "org.freedesktop.DBus.ObjectManager",
            )
            objs = om.GetManagedObjects()
            for path, ifaces in objs.items():
                spath = str(path)
                if "org.bluez.Device1" in ifaces:
                    if bool(ifaces["org.bluez.Device1"].get("Connected", False)):
                        connected.append(spath)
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
        return connected, active_devs, players

    def _pause_source(self, source):
        now = time.monotonic()
        if now - self.last_pause_sent.get(source, 0.0) < SUPPRESS_COOLDOWN_SEC:
            return
        self.last_pause_sent[source] = now
        log.info("Sending Pause to competing source: %s", source)

        if source == "bluetooth":
            _, _, players = self._get_bt_state()
            for dev, ppaths in players.items():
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
                    timeout=1.5,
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
            except Exception:
                pass

    def _disconnect_bt_device(self, dev_path):
        try:
            dev = dbus.Interface(
                self.sys_bus.get_object("org.bluez", dev_path),
                "org.bluez.Device1",
            )
            dev.Disconnect()
            log.info("Disconnected idle Bluetooth device after 60s: %s", dev_path)
        except Exception as exc:
            log.warning("Failed disconnecting idle BT device %s: %s", dev_path, exc)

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

    def reconcile(self):
        with self.lock:
            now = time.monotonic()
            objs = self._pw_dump()
            if objs is None:
                return
            self._ensure_sink_volume(objs)

            bt_connected, bt_active_devs, _ = self._get_bt_state()
            sp_status = self._get_spotify_status()
            dlna_state = self._get_dlna_state() if any(
                "gmediarender" in (o.get("info", {}).get("props", {}).get("application.name", "").lower())
                for o in objs
                if o.get("type") == "PipeWire:Interface:Node"
            ) else ""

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
                    playing = self._is_airplay_playing(pw_state == "running")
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
                    {"id": nid, "playing": playing, "muted": muted, "pw_state": pw_state}
                )

            playing_sources = {
                src for src, nodes in streams.items() if any(n["playing"] for n in nodes)
            }

            # Evaluate current leader
            if self.leader is not None:
                if self.leader in playing_sources:
                    self.leader_last_active = now
                else:
                    # If disconnected completely or grace expired -> release channel
                    leader_absent = self.leader not in streams or (
                        self.leader == "bluetooth" and not bt_connected
                    )
                    if leader_absent or (now - self.leader_last_active >= PAUSE_GRACE_SEC):
                        log.info("Channel released by leader: %s", self.leader)
                        self.leader = None

            # Assign new leader only when channel is free
            if self.leader is None:
                # Never auto-resume streams that were previously muted by arbiter
                candidates = [
                    s for s in playing_sources
                    if not all(n["id"] in self.muted_by_arbiter for n in streams[s])
                ]
                if candidates:
                    self.leader = sorted(candidates)[0]
                    self.leader_last_active = now
                    log.info("New active audio leader: %s", self.leader)

            # Enforce mute/unmute & pause on competing streams
            active_node_ids = set()
            for src, nodes in streams.items():
                for n in nodes:
                    nid = n["id"]
                    active_node_ids.add(nid)
                    if src == self.leader:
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
                        # Leader is None: clear stale arbiter mutes once a stream stops playing
                        if not n["playing"] and nid in self.muted_by_arbiter:
                            self._set_mute(nid, False)
                            self.muted_by_arbiter.discard(nid)

            self.muted_by_arbiter &= active_node_ids
            self._check_idle_timeouts(now, bt_connected, bt_active_devs, sp_status, dlna_state)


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
                    if "on sink-input" in line:
                        arbiter.schedule_reconcile()
                proc.wait()
            except Exception as exc:
                log.warning("pactl subscribe error: %s", exc)
            time.sleep(2)

    t = threading.Thread(target=_runner, daemon=True)
    t.start()


def main():
    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    sys_bus = dbus.SystemBus()
    sess_bus = dbus.SessionBus()

    arbiter = AudioArbiter(sys_bus, sess_bus)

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
    log.info("Audio Arbiter started (active-channel lock, 60s idle disconnect)")
    GLib.MainLoop().run()


if __name__ == "__main__":
    main()
