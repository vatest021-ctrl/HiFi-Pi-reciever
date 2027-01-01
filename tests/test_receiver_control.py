#!/usr/bin/env python3
"""Automated unit & integration tests for audio_arbiter, bt_throttle, and receiver_web."""

import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.request

SCRIPTS_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "scripts"))
WEB_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "web"))
sys.path.insert(0, SCRIPTS_DIR)

import audio_arbiter as aa  # noqa: E402
import bt_throttle as bt  # noqa: E402
import receiver_web as rw  # noqa: E402


def _make_sink_node(node_id=10, volume=0.90, muted=False):
    return {
        "id": node_id,
        "type": "PipeWire:Interface:Node",
        "info": {
            "props": {"node.name": aa.ANALOG_SINK_NAME},
            "params": {
                "Props": [
                    {
                        "mute": muted,
                        "channelVolumes": [volume**3, volume**3],
                    }
                ]
            },
        },
    }


def _make_stream_node(node_id, app_name, node_name="", binary="", state="running", muted=False, props_extra=None):
    props = {
        "media.class": "Stream/Output/Audio",
        "application.name": app_name,
        "node.name": node_name or app_name,
        "application.process.binary": binary,
    }
    if props_extra:
        props.update(props_extra)
    return {
        "id": node_id,
        "type": "PipeWire:Interface:Node",
        "info": {
            "state": state,
            "props": props,
            "params": {"Props": [{"mute": muted}]},
        },
    }


class FakeArbiter(aa.AudioArbiter):
    def __init__(self, prefs_path):
        self.fake_nodes = [_make_sink_node(10, volume=0.90, muted=False)]
        self.fake_bt_connected = []
        self.fake_bt_active = set()
        self.fake_bt_devices = []
        self.fake_ap_active = False
        self.fake_ap_state = ""
        self.fake_sp_status = None
        self.fake_dlna_state = ""

        self.wpctl_calls = []
        self.service_calls = []
        self.paused_calls = []
        self.bt_disconnect_calls = []
        self.bt_connect_calls = []
        super().__init__(sys_bus=None, sess_bus=None, prefs_path=prefs_path)

    def _pw_dump(self):
        return self.fake_nodes

    def _wpctl(self, *args):
        self.wpctl_calls.append(args)
        if args[0] == "set-mute" and len(args) >= 3:
            nid = int(args[1])
            val = args[2] == "1"
            for obj in self.fake_nodes:
                if obj["id"] == nid:
                    for p in obj["info"]["params"]["Props"]:
                        if "mute" in p:
                            p["mute"] = val
        elif args[0] == "set-volume" and len(args) >= 3:
            vol = float(args[2])
            for obj in self.fake_nodes:
                if obj["info"]["props"].get("node.name") == aa.ANALOG_SINK_NAME:
                    for p in obj["info"]["params"]["Props"]:
                        if "channelVolumes" in p:
                            p["channelVolumes"] = [vol**3, vol**3]
        return True

    def _set_service_enabled(self, unit_name, enabled):
        self.service_calls.append((unit_name, enabled))
        return True

    def _get_bt_state(self):
        return (
            list(self.fake_bt_connected),
            set(self.fake_bt_active),
            {},
            [dict(d) for d in self.fake_bt_devices],
        )

    def _get_shairport_dbus(self):
        return None, None, self.fake_ap_active, self.fake_ap_state

    def _get_spotify_status(self):
        return self.fake_sp_status

    def _get_dlna_state(self):
        return self.fake_dlna_state

    def _pause_source(self, source):
        self.paused_calls.append(source)

    def _disconnect_bt_device(self, dev_path):
        self.bt_disconnect_calls.append(dev_path)
        if dev_path in self.fake_bt_connected:
            self.fake_bt_connected.remove(dev_path)
        self.fake_bt_active.discard(dev_path)
        for d in self.fake_bt_devices:
            if d["path"] == dev_path:
                d["connected"] = False
                d["playing"] = False
        return True

    def _connect_bt_device(self, dev_path):
        self.bt_connect_calls.append(dev_path)
        if dev_path not in self.fake_bt_connected:
            self.fake_bt_connected.append(dev_path)
        for d in self.fake_bt_devices:
            if d["path"] == dev_path:
                d["connected"] = True
        return True


def _http_req(url, method="GET", payload=None):
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=3) as resp:
        raw = resp.read().decode("utf-8")
        ctype = resp.headers.get("Content-Type", "")
        if "application/json" in ctype:
            return resp.status, json.loads(raw)
        return resp.status, raw


class ReceiverControlTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.prefs_path = os.path.join(self.tmpdir.name, "arbiter_prefs.json")
        self.arbiter = FakeArbiter(self.prefs_path)

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_manual_volume_not_overwritten_and_mute_persists(self):
        self.arbiter.reconcile()
        self.arbiter.set_output_volume(0.55)
        self.arbiter.reconcile()
        st = self.arbiter.get_status()
        self.assertAlmostEqual(st["output"]["volume"], 0.55, places=2)
        self.assertFalse(st["output"]["muted"])

        # Mute via arbiter & confirm persistence across restart
        self.arbiter.set_output_muted(True)
        self.arbiter.reconcile()
        self.assertTrue(self.arbiter.get_status()["output"]["muted"])

        restarted = FakeArbiter(self.prefs_path)
        restarted.reconcile()
        self.assertTrue(restarted.get_status()["output"]["muted"])
        self.assertIn(("set-mute", "10", "1"), restarted.wpctl_calls)

    def test_source_toggle_and_bt_disconnect(self):
        dev_path = "/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF"
        self.arbiter.fake_bt_connected = [dev_path]
        self.arbiter.fake_bt_active = {dev_path}
        self.arbiter.fake_bt_devices = [
            {
                "path": dev_path,
                "address": "AA:BB:CC:DD:EE:FF",
                "name": "Galaxy S23 Ultra",
                "connected": True,
                "paired": True,
                "playing": True,
            }
        ]
        self.arbiter.fake_nodes = [
            _make_sink_node(10),
            _make_stream_node(21, "PipeWire", node_name="bluez_input.AA_BB_CC_DD_EE_FF", props_extra={"device.api": "bluez5"}),
        ]
        self.arbiter.reconcile()
        st = self.arbiter.get_status()
        self.assertEqual(st["leader"], "bluetooth")
        self.assertTrue(st["bt_active"])
        self.assertTrue(st["throttle_downloads"])
        self.assertEqual(st["recommended_concurrency"], 1)

        # Disable airplay stops user service and persists
        st = self.arbiter.set_source_enabled("airplay", False)
        self.assertIn(("shairport-sync.service", False), self.arbiter.service_calls)
        ap_entry = next(s for s in st["sources"] if s["id"] == "airplay")
        self.assertFalse(ap_entry["enabled"])

        # Disable bluetooth drops connection and clears throttle
        st = self.arbiter.set_source_enabled("bluetooth", False)
        self.assertIn(dev_path, self.arbiter.bt_disconnect_calls)
        self.assertIsNone(st["leader"])
        self.assertFalse(st["bt_active"])
        self.assertFalse(st["throttle_downloads"])

    def test_http_api_web_ui_and_bt_throttle_integration(self):
        arb_srv = aa.start_http_server(self.arbiter, host="127.0.0.1", port=0)
        arb_port = arb_srv.server_address[1]
        arb_url = f"http://127.0.0.1:{arb_port}"

        web_srv = rw.create_server(
            host="127.0.0.1",
            port=0,
            arbiter_url=arb_url,
            web_dir=WEB_DIR,
            display_bin="/nonexistent/display-mode",
        )
        web_thread = threading.Thread(target=web_srv.serve_forever, daemon=True)
        web_thread.start()
        web_url = f"http://127.0.0.1:{web_srv.server_address[1]}"

        try:
            # 1. Index HTML
            code, html = _http_req(f"{web_url}/")
            self.assertEqual(code, 200)
            self.assertIn("HiFi-Receiver", html)
            self.assertIn("3.5mm Jack", html)

            # 2. Volume + mute + source toggle via Web API -> Arbiter API
            code, resp = _http_req(f"{web_url}/api/output/volume", "POST", {"percent": 72})
            self.assertEqual(code, 200)
            self.assertAlmostEqual(resp["status"]["output"]["volume"], 0.72, places=2)

            code, resp = _http_req(f"{web_url}/api/sources/toggle", "POST", {"source": "spotify", "enabled": False})
            self.assertEqual(code, 200)
            self.assertIn(("go-librespot.service", False), self.arbiter.service_calls)

            # 3. BT throttle helper reacts to live arbiter HTTP state
            dev_path = "/org/bluez/hci0/dev_11_22_33"
            self.arbiter.fake_bt_connected = [dev_path]
            self.arbiter.fake_bt_active = {dev_path}
            self.arbiter.fake_bt_devices = [
                {
                    "path": dev_path,
                    "address": "11:22:33",
                    "name": "Phone",
                    "connected": True,
                    "paired": True,
                    "playing": True,
                }
            ]
            self.arbiter.fake_nodes = [
                _make_sink_node(10),
                _make_stream_node(30, "BlueZ", node_name="bluez_input.11_22_33"),
            ]
            self.arbiter.reconcile()

            th = bt.query_throttle_state(status_url=f"{arb_url}/status")
            self.assertTrue(th.throttled)
            self.assertEqual(th.max_workers, 1)
            self.assertEqual(th.rate_limit, "500K")

            gate = bt.AdaptiveDownloadGate(status_url=f"{arb_url}/status", cache_ttl=0.0)
            with gate.acquire() as st_acq:
                self.assertTrue(st_acq.throttled)
                self.assertEqual(st_acq.max_workers, 1)

            # Release channel -> BT no longer active -> unthrottled
            code, resp = _http_req(f"{web_url}/api/sources/release", "POST", {})
            self.assertEqual(code, 200)
            th2 = bt.query_throttle_state(status_url=f"{arb_url}/status")
            self.assertFalse(th2.throttled)
            self.assertEqual(th2.max_workers, 3)
            self.assertIsNone(th2.rate_limit)
        finally:
            web_srv.shutdown()
            web_srv.server_close()
            arb_srv.shutdown()
            arb_srv.server_close()

    def test_parse_display_status(self):
        sample = "\n".join(
            [
                "default-target: multi-user.target",
                "hdmi: connected",
                "display-auto: enabled",
                "aerials-player: active (enabled: disabled)",
                "kodi-gbm: inactive (enabled: disabled)",
                "sddm: inactive (enabled: disabled)",
            ]
        )
        parsed = rw.parse_display_status(sample)
        self.assertTrue(parsed["available"])
        self.assertEqual(parsed["hdmi"], "connected")
        self.assertEqual(parsed["active_mode"], "aerials")

    def test_web_ui_theme_accessibility_and_token_support(self):
        with open(os.path.join(WEB_DIR, "index.html"), "r", encoding="utf-8") as fh:
            html = fh.read()
        with open(os.path.join(WEB_DIR, "now-playing.html"), "r", encoding="utf-8") as fh:
            np_html = fh.read()

        # Light / dark / auto theme
        self.assertIn('data-theme="light"', html)
        self.assertIn("prefers-color-scheme: light", html)
        self.assertIn("themeToggle", html)
        self.assertIn("hifi_theme", html)
        # Accessibility basics
        self.assertIn('role="tablist"', html)
        self.assertIn('role="tab"', html)
        self.assertIn('role="tabpanel"', html)
        self.assertIn("focus-visible", html)
        self.assertIn("pointer: coarse", html)
        self.assertNotIn("maximum-scale", html)
        self.assertNotIn("maximum-scale", np_html)
        # Confirmation, offline and token flows
        self.assertIn("confirmDialog", html)
        self.assertIn("offlineBanner", html)
        self.assertIn("miniVolumeSlider", html)
        self.assertIn("authDialog", html)
        self.assertIn("hifi_api_token", html)
        self.assertIn("Authorization", html)
        self.assertIn("hifi_api_token", np_html)
        # i18n switcher and script
        self.assertIn("langSelect", html)
        self.assertIn("/i18n.js", html)
        self.assertIn("langSelect", np_html)
        self.assertIn("/i18n.js", np_html)
        i18n_path = os.path.join(WEB_DIR, "i18n.js")
        self.assertTrue(os.path.isfile(i18n_path))
        # License and hero image
        repo_root = os.path.abspath(os.path.join(WEB_DIR, ".."))
        self.assertTrue(os.path.isfile(os.path.join(repo_root, "LICENSE")))
        self.assertTrue(os.path.isfile(os.path.join(repo_root, "docs", "hero.png")))

    def test_i18n_js_served_by_web_server(self):
        arb_srv = aa.start_http_server(self.arbiter, host="127.0.0.1", port=0)
        web_srv = rw.create_server(
            host="127.0.0.1",
            port=0,
            arbiter_url=f"http://127.0.0.1:{arb_srv.server_address[1]}",
            web_dir=WEB_DIR,
            display_bin="/nonexistent/display-mode",
        )
        threading.Thread(target=web_srv.serve_forever, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{web_srv.server_address[1]}/i18n.js"
            with urllib.request.urlopen(url, timeout=5.0) as resp:
                self.assertEqual(resp.status, 200)
                self.assertIn("javascript", resp.headers.get("Content-Type", ""))
                body = resp.read().decode("utf-8")
                self.assertIn("hifiI18n", body)
        finally:
            web_srv.shutdown()
            web_srv.server_close()
            arb_srv.shutdown()
            arb_srv.server_close()

    def test_optional_api_token_auth(self):
        arb_srv = aa.start_http_server(self.arbiter, host="127.0.0.1", port=0)
        arb_port = arb_srv.server_address[1]
        arb_url = f"http://127.0.0.1:{arb_port}"

        web_srv = rw.create_server(
            host="127.0.0.1",
            port=0,
            arbiter_url=arb_url,
            web_dir=WEB_DIR,
            display_bin="/nonexistent/display-mode",
            api_token="secret-pin-42",
        )
        web_port = web_srv.server_address[1]
        threading.Thread(target=web_srv.serve_forever, daemon=True).start()
        web_url = f"http://127.0.0.1:{web_port}"

        try:
            # Missing token -> 401
            req_no_auth = urllib.request.Request(
                f"{web_url}/api/output/mute",
                data=json.dumps({"muted": True}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req_no_auth, timeout=5.0)
            self.assertEqual(ctx.exception.code, 401)
            ctx.exception.close()

            # Bearer token -> 200
            req_bearer = urllib.request.Request(
                f"{web_url}/api/output/mute",
                data=json.dumps({"muted": True}).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Authorization": "Bearer secret-pin-42",
                },
                method="POST",
            )
            with urllib.request.urlopen(req_bearer, timeout=5.0) as resp:
                self.assertEqual(resp.status, 200)

            # Query token -> 200
            req_qs = urllib.request.Request(
                f"{web_url}/api/output/mute?token=secret-pin-42",
                data=json.dumps({"muted": False}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req_qs, timeout=5.0) as resp:
                self.assertEqual(resp.status, 200)
        finally:
            web_srv.shutdown()
            web_srv.server_close()
            arb_srv.shutdown()
            arb_srv.server_close()


if __name__ == "__main__":
    unittest.main()
