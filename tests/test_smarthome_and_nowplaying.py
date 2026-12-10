#!/usr/bin/env python3
"""Tests for SmartHome bridge, Night Cap, PipeWire ducking, source selection, and Now Playing UI."""

from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import sys
import tempfile
import threading
import unittest
import urllib.request

SCRIPTS_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "scripts"))
WEB_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "web"))
TESTS_DIR = os.path.dirname(__file__)
sys.path.insert(0, SCRIPTS_DIR)
sys.path.insert(0, TESTS_DIR)

import audio_arbiter as aa  # noqa: E402
import receiver_web as rw  # noqa: E402
import smarthome_bridge as sh  # noqa: E402
from test_receiver_control import FakeArbiter, _http_req, _make_sink_node, _make_stream_node  # noqa: E402


class RichFakeArbiter(FakeArbiter):
    def __init__(self, prefs_path):
        super().__init__(prefs_path)
        self.announce_error = None
        self.announced_calls = []

    def _play_notification_audio(self, text=None, audio_path=None, audio_url=None, chime=True):
        self.announced_calls.append({"text": text, "audio_path": audio_path, "chime": chime})
        if self.announce_error:
            raise self.announce_error


class SmartHomeAndNowPlayingTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.prefs_path = os.path.join(self.tmpdir.name, "arbiter_prefs.json")
        self.arbiter = RichFakeArbiter(self.prefs_path)

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_night_window_and_volume_clamp(self):
        self.arbiter.set_night_mode(enabled=True, max_volume=0.45, start="23:00", end="08:00", force_active=False)
        self.assertTrue(self.arbiter.is_night_active(datetime(2026, 12, 10, 23, 30)))
        self.assertTrue(self.arbiter.is_night_active(datetime(2026, 12, 11, 4, 15)))
        self.assertFalse(self.arbiter.is_night_active(datetime(2026, 12, 10, 14, 0)))

        # Force night active & verify set_output_volume clamps to 0.45
        st = self.arbiter.set_night_mode(force_active=True, max_volume=0.45)
        self.assertTrue(st["night_mode"]["active"])
        st = self.arbiter.set_output_volume(0.90)
        self.assertAlmostEqual(st["output"]["volume"], 0.45, places=2)

    def test_source_selection_and_spotify_now_playing_metadata(self):
        self.arbiter.fake_sp_status = {
            "stopped": False,
            "paused": False,
            "track": {
                "name": "Starlight",
                "artist_names": ["Muse"],
                "album_name": "Black Holes",
                "album_cover_url": "https://example.com/cover.jpg",
                "duration": 240000,
                "position": 15000,
            },
        }
        self.arbiter.fake_nodes = [
            _make_sink_node(10),
            _make_stream_node(31, "go-librespot", binary="go-librespot"),
        ]
        # Disabled initially -> selecting should re-enable and promote spotify
        self.arbiter.set_source_enabled("spotify", False)
        st = self.arbiter.select_source("spotify")
        self.assertEqual(st["leader"], "spotify")
        self.assertTrue(st["now_playing"]["active"])
        self.assertEqual(st["now_playing"]["title"], "Starlight")
        self.assertEqual(st["now_playing"]["artist"], "Muse")
        self.assertEqual(st["now_playing"]["art_url"], "https://example.com/cover.jpg")
        self.assertEqual(st["now_playing"]["duration_ms"], 240000)

    def test_announce_ducking_restores_volume_even_on_error(self):
        self.arbiter.fake_sp_status = {"stopped": False, "paused": False, "track": {"name": "Track"}}
        self.arbiter.fake_nodes = [
            _make_sink_node(10, volume=0.80),
            _make_stream_node(44, "go-librespot", binary="go-librespot"),
        ]
        self.arbiter.reconcile()
        self.arbiter.wpctl_calls.clear()

        # Normal announcement
        self.arbiter.announce(text="Открыта калитка", duck_volume=0.20, chime=True)
        self.assertIn(("set-volume", "44", "0.20"), self.arbiter.wpctl_calls)
        self.assertIn(("set-volume", "44", "1.00"), self.arbiter.wpctl_calls)
        self.assertFalse(self.arbiter.get_status()["ducking_active"])

        # Simulate playback failure -> still restores stream volume to 1.00
        self.arbiter.wpctl_calls.clear()
        self.arbiter.announce_error = RuntimeError("pw-play missing")
        with self.assertRaises(RuntimeError):
            self.arbiter.announce(text="Тест сбоя", duck_volume=0.20, chime=True)
        self.assertIn(("set-volume", "44", "1.00"), self.arbiter.wpctl_calls)
        self.assertFalse(self.arbiter.get_status()["ducking_active"])

    def test_amp_trigger_tracker_hysteresis_and_ha_discovery(self):
        tr = sh.AmpTriggerTracker(idle_off_sec=600)
        self.assertIsNone(tr.update(False, now=100))
        self.assertFalse(tr.amp_on)

        # Sound starts -> turns ON immediately
        self.assertEqual(tr.update(True, now=105), True)
        self.assertTrue(tr.amp_on)

        # Brief pause < 600s -> stays ON (last sound was at 105, elapsed=145 -> 455s left)
        self.assertIsNone(tr.update(False, now=200))
        self.assertTrue(tr.amp_on)
        self.assertEqual(tr.pending_off_sec(now=250), 455)

        # Still silent after 600s -> turns OFF
        self.assertEqual(tr.update(False, now=801), False)
        self.assertFalse(tr.amp_on)

        # HA MQTT discovery payload sanity
        configs = dict(sh.build_ha_discovery_configs())
        self.assertIn("homeassistant/switch/hifi_receiver_orangepi/amplifier/config", configs)
        self.assertIn("homeassistant/sensor/hifi_receiver_orangepi/now_playing/config", configs)

    def test_now_playing_page_artwork_proxy_and_bridge_http(self):
        # Fake upstream image server for /api/artwork proxy test
        class ImgHandler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                if self.path == "/cover.png":
                    payload = b"\x89PNG\r\n\x1a\nfake"
                    self.send_response(200)
                    self.send_header("Content-Type", "image/png")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                else:
                    self.send_response(404)
                    self.end_headers()

        img_srv = ThreadingHTTPServer(("127.0.0.1", 0), ImgHandler)
        threading.Thread(target=img_srv.serve_forever, daemon=True).start()
        img_url = f"http://127.0.0.1:{img_srv.server_address[1]}/cover.png"

        arb_srv = aa.start_http_server(self.arbiter, host="127.0.0.1", port=0)
        arb_url = f"http://127.0.0.1:{arb_srv.server_address[1]}"

        bridge = sh.SmartHomeBridge(arbiter_url=arb_url)
        br_srv = sh.start_http_server(bridge, host="127.0.0.1", port=0)
        br_url = f"http://127.0.0.1:{br_srv.server_address[1]}"

        web_srv = rw.create_server(
            host="127.0.0.1",
            port=0,
            arbiter_url=arb_url,
            smarthome_url=br_url,
            web_dir=WEB_DIR,
            display_bin="/nonexistent/display-mode",
        )
        threading.Thread(target=web_srv.serve_forever, daemon=True).start()
        web_url = f"http://127.0.0.1:{web_srv.server_address[1]}"

        try:
            code, np_html = _http_req(f"{web_url}/now-playing")
            self.assertEqual(code, 200)
            for theme in ("glass", "vinyl", "studio", "hub"):
                self.assertIn(f'data-theme="{theme}"', np_html)

            with urllib.request.urlopen(f"{web_url}/api/artwork?url={img_url}", timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                self.assertEqual(resp.headers.get("Content-Type"), "image/png")
                self.assertTrue(resp.read().startswith(b"\x89PNG"))

            code, resp = _http_req(f"{web_url}/api/smarthome/amp", "POST", {"on": True})
            self.assertEqual(code, 200)
            self.assertTrue(resp["status"]["amp_on"])

            code, resp = _http_req(f"{web_url}/api/night", "POST", {"force_active": True, "max_percent": 40})
            self.assertEqual(code, 200)
            self.assertAlmostEqual(resp["status"]["night_mode"]["max_volume"], 0.40, places=2)
        finally:
            web_srv.shutdown()
            web_srv.server_close()
            br_srv.shutdown()
            br_srv.server_close()
            arb_srv.shutdown()
            arb_srv.server_close()
            img_srv.shutdown()
            img_srv.server_close()


if __name__ == "__main__":
    unittest.main()
