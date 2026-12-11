#!/usr/bin/env python3
"""Tests for SmartHome bridge, Night Cap, PipeWire ducking, source selection, and Now Playing UI."""

from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.request

SCRIPTS_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "scripts"))
GRABBER_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "music-grabber"))
WEB_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "web"))
TESTS_DIR = os.path.dirname(__file__)
sys.path.insert(0, SCRIPTS_DIR)
sys.path.insert(0, GRABBER_DIR)
sys.path.insert(0, TESTS_DIR)

import audio_arbiter as aa  # noqa: E402
import downloader as mg_dl  # noqa: E402
import receiver_web as rw  # noqa: E402
import smarthome_bridge as sh  # noqa: E402
from test_receiver_control import FakeArbiter, _http_req, _make_sink_node, _make_stream_node  # noqa: E402


class RichFakeArbiter(FakeArbiter):
    def __init__(self, prefs_path, tts_cache_dir=None):
        super().__init__(prefs_path)
        self.tts_cache_dir = tts_cache_dir
        self.announce_error = None
        self.announced_calls = []

    def _play_notification_audio(self, text=None, audio_path=None, audio_url=None, chime=True, voice=None):
        self.announced_calls.append(
            {"text": text, "audio_path": audio_path, "chime": chime, "voice": voice}
        )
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

    def test_edge_tts_nvme_cache_and_offline_fallback(self):
        cache_dir = os.path.join(self.tmpdir.name, "tts-cache")
        tts_calls = []
        fallback_calls = []

        class CacheTestArbiter(FakeArbiter):
            def _run_edge_tts_mp3(self, text, mp3_path, voice, rate):
                tts_calls.append((text, voice, rate))
                if text == "offline_phrase":
                    return False
                with open(mp3_path, "wb") as fh:
                    fh.write(b"ID3" + b"\x00" * 1024)
                return True

            def _run_cmd(self, cmd, timeout=3):
                if cmd and cmd[0] == "ffmpeg":
                    out_wav = cmd[-1]
                    with open(out_wav, "wb") as fh:
                        fh.write(b"RIFF" + b"\x00" * 2048)
                    return type("Res", (), {"returncode": 0, "stdout": "", "stderr": ""})()
                if cmd and cmd[0] == "espeak-ng":
                    fallback_calls.append(cmd[-1])
                    out_wav = cmd[cmd.index("-w") + 1]
                    with open(out_wav, "wb") as fh:
                        fh.write(b"RIFF" + b"\x00" * 1500)
                    return type("Res", (), {"returncode": 0, "stdout": "", "stderr": ""})()
                return super()._run_cmd(cmd, timeout=timeout)

        arb = CacheTestArbiter(self.prefs_path)
        arb.tts_cache_dir = cache_dir

        with tempfile.TemporaryDirectory() as tmp1, tempfile.TemporaryDirectory() as tmp2:
            import unittest.mock as mock

            with mock.patch("shutil.which", side_effect=lambda name: f"/usr/bin/{name}" if name in ("ffmpeg", "espeak-ng") else None):
                # 1. First synthesis uses edge-tts SvetlanaNeural & writes cache
                wav1 = arb._synthesize_tts_wav("Калитка открыта", tmp1)
                self.assertIsNotNone(wav1)
                self.assertEqual(len(tts_calls), 1)
                self.assertEqual(tts_calls[0][1], "ru-RU-SvetlanaNeural")
                self.assertEqual(len(os.listdir(cache_dir)), 1)

                # 2. Second synthesis hits NVMe cache without calling edge-tts again
                wav2 = arb._synthesize_tts_wav("Калитка открыта", tmp2)
                self.assertTrue(wav2.startswith(cache_dir))
                self.assertEqual(len(tts_calls), 1)

                # 3. Offline phrase falls back to espeak-ng and does NOT poison cache
                wav3 = arb._synthesize_tts_wav("offline_phrase", tmp2)
                self.assertIsNotNone(wav3)
                self.assertEqual(fallback_calls, ["offline_phrase"])
                self.assertEqual(len(os.listdir(cache_dir)), 1)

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

    def test_system_metrics_kodi_remote_and_radio_endpoints(self):
        radio_dir = os.path.join(self.tmpdir.name, "Radio")
        os.makedirs(os.path.join(radio_dir, "01. Pop"), exist_ok=True)
        with open(os.path.join(radio_dir, "top40.m3u"), "w", encoding="utf-8") as fh:
            fh.write('#EXTM3U\n#EXTINF:-1 group-title="Global",Europa Plus\nhttps://stream.example.com/europa\n')
        with open(os.path.join(radio_dir, "01. Pop", "Record.strm"), "w", encoding="utf-8") as fh:
            fh.write("https://stream.example.com/record\n")
        with open(os.path.join(radio_dir, rw.RADIO_QUALITY_FILENAME), "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "https://stream.example.com/europa": {
                        "codec": "MP3",
                        "bitrate_kbps": 320,
                        "sample_rate": 44100,
                        "channels": 2,
                        "label": "MP3 320 kbps",
                        "tier": "hq",
                    }
                },
                fh,
            )

        kodi_calls = []

        class KodiHandler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                kodi_calls.append(body)
                resp = json.dumps({"jsonrpc": "2.0", "id": body.get("id", 1), "result": "OK"}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)

        kodi_srv = ThreadingHTTPServer(("127.0.0.1", 0), KodiHandler)
        threading.Thread(target=kodi_srv.serve_forever, daemon=True).start()
        kodi_url = f"http://127.0.0.1:{kodi_srv.server_address[1]}/jsonrpc"

        arb_srv = aa.start_http_server(self.arbiter, host="127.0.0.1", port=0)
        arb_url = f"http://127.0.0.1:{arb_srv.server_address[1]}"

        radio_stats = os.path.join(self.tmpdir.name, "radio_stats.json")
        web_srv = rw.create_server(
            host="127.0.0.1",
            port=0,
            arbiter_url=arb_url,
            web_dir=WEB_DIR,
            display_bin="/nonexistent/display-mode",
            kodi_url=kodi_url,
            radio_dir=radio_dir,
            radio_stats_path=radio_stats,
        )
        threading.Thread(target=web_srv.serve_forever, daemon=True).start()
        web_url = f"http://127.0.0.1:{web_srv.server_address[1]}"

        try:
            code, sys_data = _http_req(f"{web_url}/api/system")
            self.assertEqual(code, 200)
            self.assertIn("system", sys_data)
            self.assertIn("services", sys_data)
            self.assertIsNotNone(sys_data["system"]["root_free_gb"])

            code, rad_data = _http_req(f"{web_url}/api/radio")
            self.assertEqual(code, 200)
            by_name = {s["name"]: s for s in rad_data["stations"]}
            self.assertIn("Europa Plus", by_name)
            self.assertIn("Record", by_name)
            self.assertEqual(by_name["Europa Plus"]["category"], "Global")
            self.assertEqual(by_name["Europa Plus"]["quality"], "MP3 320 kbps")
            self.assertEqual(by_name["Europa Plus"]["quality_tier"], "hq")
            self.assertEqual(by_name["Record"]["category"], "01. Pop")

            repo_radio_dir = os.path.abspath(os.path.join(WEB_DIR, "..", "config", "radio"))
            repo_stations = rw.parse_radio_stations(repo_radio_dir)
            self.assertGreaterEqual(len(repo_stations), 250)
            self.assertEqual(len(repo_stations), 251)
            cats = {s["category"] for s in repo_stations}
            self.assertEqual(len(cats), 13)
            self.assertIn("12. Новости и Разговорное", cats)
            self.assertIn("13. Чилл-миксы и Каверы", cats)
            rr_count = sum(1 for s in repo_stations if s["category"] == "02. Радио Рекорд")
            self.assertEqual(rr_count, 117)
            enriched_repo, _ = rw.enrich_radio_stations(repo_stations, stats_path=None, radio_dir=repo_radio_dir)
            self.assertTrue(all(s["quality"] and s["bitrate_kbps"] > 0 for s in enriched_repo))

            code, kodi_res = _http_req(f"{web_url}/api/kodi/rpc", "POST", {"action": "scan_audio"})
            self.assertEqual(code, 200)
            self.assertEqual(kodi_calls[-1]["method"], "AudioLibrary.Scan")

            # Play Europa Plus x1 and Record x2 -> favorites ranked & 00. Любимые synced without stealing canonical categories
            for st_name, st_url in [
                ("Europa Plus", "https://stream.example.com/europa"),
                ("Record", "https://stream.example.com/record"),
                ("Record", "https://stream.example.com/record"),
            ]:
                code, play_res = _http_req(
                    f"{web_url}/api/radio/play",
                    "POST",
                    {"url": st_url, "name": st_name},
                )
                self.assertEqual(code, 200)
            self.assertEqual(kodi_calls[-1]["method"], "Player.Open")
            self.assertEqual(kodi_calls[-1]["params"]["item"]["file"], "https://stream.example.com/record")

            code, rad_data2 = _http_req(f"{web_url}/api/radio")
            self.assertEqual(code, 200)
            self.assertEqual(len(rad_data2["stations"]), 2)
            self.assertEqual(
                [(f["name"], f["plays"]) for f in rad_data2["favorites"]],
                [("Record", 2), ("Europa Plus", 1)],
            )
            fav_files = sorted(os.listdir(os.path.join(radio_dir, rw.FAVORITES_DIR_NAME)))
            self.assertEqual(fav_files, ["01. Record.strm", "02. Europa Plus.strm"])
        finally:
            web_srv.shutdown()
            web_srv.server_close()
            arb_srv.shutdown()
            arb_srv.server_close()
            kodi_srv.shutdown()
            kodi_srv.server_close()

    def test_eq_nvme_browser_and_qr_endpoints(self):
        music_dir = os.path.join(self.tmpdir.name, "nvme")
        os.makedirs(os.path.join(music_dir, "Rock"), exist_ok=True)
        os.makedirs(os.path.join(music_dir, "aerials-cache"), exist_ok=True)
        with open(os.path.join(music_dir, "Rock", "song.flac"), "wb") as fh:
            fh.write(b"fLaC" + b"\x00" * 1024)
        with open(os.path.join(music_dir, "readme.txt"), "w", encoding="utf-8") as fh:
            fh.write("ignore non-audio")

        eq_prefs = os.path.join(self.tmpdir.name, "eq.json")
        eq_conf = os.path.join(self.tmpdir.name, "20-hifi-eq.conf")

        kodi_calls = []

        class KodiHandler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                kodi_calls.append(body)
                resp = json.dumps({"jsonrpc": "2.0", "id": body.get("id", 1), "result": "OK"}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)

        kodi_srv = ThreadingHTTPServer(("127.0.0.1", 0), KodiHandler)
        threading.Thread(target=kodi_srv.serve_forever, daemon=True).start()
        kodi_url = f"http://127.0.0.1:{kodi_srv.server_address[1]}/jsonrpc"

        arb_srv = aa.start_http_server(self.arbiter, host="127.0.0.1", port=0)
        arb_url = f"http://127.0.0.1:{arb_srv.server_address[1]}"

        web_srv = rw.create_server(
            host="127.0.0.1",
            port=0,
            arbiter_url=arb_url,
            web_dir=WEB_DIR,
            display_bin="/nonexistent/display-mode",
            kodi_url=kodi_url,
            music_dir=music_dir,
            eq_prefs_path=eq_prefs,
            eq_conf_path=eq_conf,
        )
        threading.Thread(target=web_srv.serve_forever, daemon=True).start()
        web_url = f"http://127.0.0.1:{web_srv.server_address[1]}"

        try:
            # 1. EQ preset + custom + disable
            code, eq_res = _http_req(f"{web_url}/api/eq", "POST", {"preset": "bass"})
            self.assertEqual(code, 200)
            self.assertEqual(eq_res["eq"]["bass"], 5.5)
            with open(eq_conf, "r", encoding="utf-8") as fh:
                conf_txt = fh.read()
            self.assertIn('"Gain" = 5.5', conf_txt)
            self.assertIn("hifi_eq_sink", conf_txt)

            code, eq_res2 = _http_req(f"{web_url}/api/eq", "POST", {"enabled": False})
            self.assertEqual(code, 200)
            with open(eq_conf, "r", encoding="utf-8") as fh:
                self.assertIn('"Gain" = 0.0', fh.read())

            # 2. NVMe music browser + traversal block + queue
            code, ls_root = _http_req(f"{web_url}/api/files")
            self.assertEqual(code, 200)
            self.assertEqual([d["name"] for d in ls_root["dirs"]], ["Rock"])
            self.assertEqual(ls_root["files"], [])

            code, ls_rock = _http_req(f"{web_url}/api/files?path=Rock")
            self.assertEqual(code, 200)
            self.assertEqual([f["name"] for f in ls_rock["files"]], ["song.flac"])

            with self.assertRaises(urllib.error.HTTPError) as ctx:
                _http_req(f"{web_url}/api/files?path=../../etc")
            self.assertEqual(ctx.exception.code, 400)

            code, q_res = _http_req(f"{web_url}/api/files/play", "POST", {"path": "Rock/song.flac", "mode": "queue"})
            self.assertEqual(code, 200)
            self.assertEqual(kodi_calls[-1]["method"], "Playlist.Add")

            # 3. QR SVG generation (Receiver URL & Wi-Fi payload)
            with urllib.request.urlopen(f"{web_url}/api/qr?text=http://192.168.1.129:8091/", timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                self.assertIn("image/svg+xml", resp.headers.get("Content-Type", ""))
                svg = resp.read().decode("utf-8")
                self.assertTrue(svg.startswith("<svg "))
                self.assertIn("<rect ", svg)

            with urllib.request.urlopen(f"{web_url}/api/qr?text=WIFI:T:WPA;S:MyHomeWiFi;P:SuperPass123;;", timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                self.assertIn("<svg ", resp.read().decode("utf-8"))
        finally:
            web_srv.shutdown()
            web_srv.server_close()
            arb_srv.shutdown()
            arb_srv.server_close()
            kodi_srv.shutdown()
            kodi_srv.server_close()

    def test_browser_audio_streaming_files_radio_and_live(self):
        # Range parser unit checks
        self.assertIsNone(rw.parse_byte_range(None, 100))
        self.assertEqual(rw.parse_byte_range("bytes=10-19", 100), (10, 19))
        self.assertEqual(rw.parse_byte_range("bytes=80-", 100), (80, 99))
        self.assertEqual(rw.parse_byte_range("bytes=-15", 100), (85, 99))
        with self.assertRaises(ValueError):
            rw.parse_byte_range("bytes=200-300", 100)

        music_dir = os.path.join(self.tmpdir.name, "music_root")
        os.makedirs(os.path.join(music_dir, "Rock", "Live"), exist_ok=True)
        os.makedirs(os.path.join(music_dir, "aerials-cache"), exist_ok=True)
        payload = b"ID3" + bytes(range(256)) * 2  # 515 bytes
        track_a = os.path.join(music_dir, "Rock", "01_intro.mp3")
        track_b = os.path.join(music_dir, "Rock", "Live", "02_encore.opus")
        with open(track_a, "wb") as fh:
            fh.write(payload)
        with open(track_b, "wb") as fh:
            fh.write(b"OggS" + b"\x01" * 100)
        with open(os.path.join(music_dir, "aerials-cache", "clip.mp3"), "wb") as fh:
            fh.write(b"ignore")

        radio_dir = os.path.join(self.tmpdir.name, "radio")
        os.makedirs(radio_dir, exist_ok=True)
        allowed_radio = "https://stream.example.com/europa.aacp"
        with open(os.path.join(radio_dir, "01. Europa.strm"), "w", encoding="utf-8") as fh:
            fh.write(allowed_radio + "\n")

        popen_calls = []

        class FakeProc:
            def __init__(self, cmd, data_bytes):
                self.cmd = cmd
                self.stdout = io.BytesIO(data_bytes)
                self.stderr = io.BytesIO(b"upstream failure" if not data_bytes else b"")
                self.terminated = False
                self._rc = None if data_bytes else 1

            def poll(self):
                return self._rc

            def terminate(self):
                self.terminated = True
                self._rc = 0

            def wait(self, timeout=None):
                return self._rc or 0

            def kill(self):
                self._rc = -9

        def fake_popen(cmd, **kwargs):
            popen_calls.append(cmd)
            if "test_monitor.monitor" in cmd:
                return FakeProc(cmd, b"MP3LIVE" * 20)
            if allowed_radio in cmd:
                return FakeProc(cmd, b"MP3RADIO" * 20)
            return FakeProc(cmd, b"")

        arb_srv = aa.start_http_server(self.arbiter, host="127.0.0.1", port=0)
        arb_url = f"http://127.0.0.1:{arb_srv.server_address[1]}"
        web_srv = rw.create_server(
            host="127.0.0.1",
            port=0,
            arbiter_url=arb_url,
            web_dir=WEB_DIR,
            display_bin="/nonexistent/display-mode",
            radio_dir=radio_dir,
            music_dir=music_dir,
            radio_stats_path=os.path.join(self.tmpdir.name, "stream_stats.json"),
            monitor_source="test_monitor.monitor",
            popen_fn=fake_popen,
        )
        threading.Thread(target=web_srv.serve_forever, daemon=True).start()
        web_url = f"http://127.0.0.1:{web_srv.server_address[1]}"

        try:
            # 1. Recursive track list
            code, tracks_res = _http_req(f"{web_url}/api/files/tracks?path=Rock")
            self.assertEqual(code, 200)
            self.assertEqual(
                [t["rel_path"] for t in tracks_res["tracks"]],
                ["Rock/01_intro.mp3", "Rock/Live/02_encore.opus"],
            )

            # 2. Full file stream + HEAD + Byte Range 206 + invalid Range 416 + traversal block
            with urllib.request.urlopen(f"{web_url}/api/files/stream?path=Rock/01_intro.mp3", timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                self.assertEqual(resp.headers.get("Content-Type"), "audio/mpeg")
                self.assertEqual(resp.headers.get("Accept-Ranges"), "bytes")
                self.assertEqual(resp.read(), payload)

            head_req = urllib.request.Request(f"{web_url}/api/files/stream?path=Rock/Live/02_encore.opus", method="HEAD")
            with urllib.request.urlopen(head_req, timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                self.assertEqual(resp.headers.get("Content-Type"), "audio/opus")
                self.assertEqual(int(resp.headers.get("Content-Length")), 104)

            range_req = urllib.request.Request(
                f"{web_url}/api/files/stream?path=Rock/01_intro.mp3",
                headers={"Range": "bytes=3-18"},
            )
            with urllib.request.urlopen(range_req, timeout=3) as resp:
                self.assertEqual(resp.status, 206)
                self.assertEqual(resp.headers.get("Content-Range"), f"bytes 3-18/{len(payload)}")
                self.assertEqual(resp.read(), payload[3:19])

            bad_range_req = urllib.request.Request(
                f"{web_url}/api/files/stream?path=Rock/01_intro.mp3",
                headers={"Range": "bytes=9999-10000"},
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(bad_range_req, timeout=3)
            self.assertEqual(ctx.exception.code, 416)

            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(f"{web_url}/api/files/stream?path=../../etc/passwd", timeout=3)
            self.assertEqual(ctx.exception.code, 400)

            # 3. Radio stream proxy (configured station succeeds, unconfigured URL rejected)
            q_url = urllib.parse.quote(allowed_radio, safe="")
            with urllib.request.urlopen(f"{web_url}/api/radio/stream?url={q_url}", timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                self.assertEqual(resp.headers.get("Content-Type"), "audio/mpeg")
                self.assertEqual(resp.read(), b"MP3RADIO" * 20)
            self.assertIn(allowed_radio, popen_calls[-1])

            evil_url = urllib.parse.quote("http://169.254.169.254/latest/meta-data/", safe="")
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(f"{web_url}/api/radio/stream?url={evil_url}", timeout=3)
            self.assertEqual(ctx.exception.code, 403)

            # 4. Live monitor stream
            with urllib.request.urlopen(f"{web_url}/api/stream/live", timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                self.assertEqual(resp.headers.get("Content-Type"), "audio/mpeg")
                self.assertEqual(resp.read(), b"MP3LIVE" * 20)
            self.assertIn("test_monitor.monitor", popen_calls[-1])

            # 5. HTML exposes browser audio player controls
            code, html = _http_req(f"{web_url}/")
            self.assertEqual(code, 200)
            self.assertIn("webLiveBtn", html)
            self.assertIn("webAudio", html)
            self.assertIn("/api/stream/live", html)
            self.assertIn("/api/radio/stream", html)
            self.assertIn("/api/files/stream", html)
            self.assertIn("__favorites__", html)
            self.assertIn("Любимые", html)
            self.assertIn("scrollTopBtn", html)
            self.assertIn("/api/radio/nowplaying", html)
        finally:
            web_srv.shutdown()
            web_srv.server_close()
            arb_srv.shutdown()
            arb_srv.server_close()

    def test_radio_icy_now_playing_and_status_enrichment(self):
        # Unit checks: apostrophes, UTF-8 & cp1251, non-image StreamUrl filtering
        p1 = rw.parse_icy_metadata_block(
            b"StreamTitle='Spoon - Don't You Evah';StreamUrl='http://img.radioparadise.com/covers/l/11971.jpg';"
        )
        self.assertEqual(p1["artist"], "Spoon")
        self.assertEqual(p1["title"], "Don't You Evah")
        self.assertEqual(p1["art_url"], "http://img.radioparadise.com/covers/l/11971.jpg")

        p2 = rw.parse_icy_metadata_block(
            "StreamTitle='Пикник - Большая Игра';StreamUrl='http://example.com/page';".encode("cp1251")
        )
        self.assertEqual(p2["artist"], "Пикник")
        self.assertEqual(p2["title"], "Большая Игра")
        self.assertEqual(p2["art_url"], "")

        class MockIcyHandler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                meta = b"StreamTitle='\xd0\x9f\xd0\xb8\xd0\xba\xd0\xbd\xd0\xb8\xd0\xba - \xd0\x91\xd0\xbe\xd0\xbb\xd1\x8c\xd1\x88\xd0\xb0\xd1\x8f \xd0\x98\xd0\xb3\xd1\x80\xd0\xb0';StreamUrl='https://example.com/cover.jpg';"
                pad_len = ((len(meta) + 15) // 16) * 16
                meta_padded = meta.ljust(pad_len, b"\x00")
                payload = b"A" * 16 + bytes([pad_len // 16]) + meta_padded
                self.send_response(200)
                self.send_header("Content-Type", "audio/mpeg")
                self.send_header("icy-name", "NASHE Radio")
                self.send_header("icy-metaint", "16")
                self.end_headers()
                self.wfile.write(payload)

        icy_srv = ThreadingHTTPServer(("127.0.0.1", 0), MockIcyHandler)
        threading.Thread(target=icy_srv.serve_forever, daemon=True).start()
        icy_url = f"http://127.0.0.1:{icy_srv.server_address[1]}/nashe"

        radio_dir = os.path.join(self.tmpdir.name, "radio_icy")
        os.makedirs(os.path.join(radio_dir, "04. Rock"), exist_ok=True)
        with open(os.path.join(radio_dir, "04. Rock", "01. Наше Радио.strm"), "w", encoding="utf-8") as fh:
            fh.write(icy_url + "\n")

        # Mock Kodi returning active radio stream
        class KodiItemHandler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                m = body.get("method")
                if m == "Player.GetActivePlayers":
                    res = [{"playerid": 0, "type": "audio"}]
                elif m == "Player.GetItem":
                    res = {"item": {"label": "01. Наше Радио.strm", "title": "", "artist": [], "file": icy_url}}
                elif m == "Player.GetProperties":
                    res = {"time": {"hours": 0, "minutes": 0, "seconds": 5}, "totaltime": {}, "speed": 1}
                else:
                    res = "OK"
                raw = json.dumps({"jsonrpc": "2.0", "id": body.get("id", 1), "result": res}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        kodi_srv = ThreadingHTTPServer(("127.0.0.1", 0), KodiItemHandler)
        threading.Thread(target=kodi_srv.serve_forever, daemon=True).start()
        orig_kodi_url = aa.KODI_RPC_URL
        aa.KODI_RPC_URL = f"http://127.0.0.1:{kodi_srv.server_address[1]}/jsonrpc"

        self.arbiter.fake_nodes = [
            _make_sink_node(10),
            _make_stream_node(51, "Kodi", binary="kodi.bin"),
        ]
        self.arbiter.reconcile()

        arb_srv = aa.start_http_server(self.arbiter, host="127.0.0.1", port=0)
        arb_url = f"http://127.0.0.1:{arb_srv.server_address[1]}"
        web_srv = rw.create_server(
            host="127.0.0.1",
            port=0,
            arbiter_url=arb_url,
            web_dir=WEB_DIR,
            display_bin="/nonexistent/display-mode",
            radio_dir=radio_dir,
        )
        threading.Thread(target=web_srv.serve_forever, daemon=True).start()
        web_url = f"http://127.0.0.1:{web_srv.server_address[1]}"

        try:
            # 1. Explicit /api/radio/nowplaying for browser player
            q = urllib.parse.quote(icy_url, safe="")
            code, np_res = _http_req(f"{web_url}/api/radio/nowplaying?url={q}")
            self.assertEqual(code, 200)
            self.assertEqual(np_res["station"], "Наше Радио")
            self.assertEqual(np_res["artist"], "Пикник")
            self.assertEqual(np_res["title"], "Большая Игра")
            self.assertEqual(np_res["art_url"], "https://example.com/cover.jpg")

            # Unconfigured URL rejected
            bad_q = urllib.parse.quote("http://127.0.0.1/other", safe="")
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                _http_req(f"{web_url}/api/radio/nowplaying?url={bad_q}")
            self.assertEqual(ctx.exception.code, 403)

            # 2. /api/status enriches Kodi radio stream_url automatically from cache
            code, st_res = _http_req(f"{web_url}/api/status")
            self.assertEqual(code, 200)
            np = st_res["status"]["now_playing"]
            self.assertTrue(np["active"])
            self.assertEqual(np["station"], "Наше Радио")
            self.assertEqual(np["artist"], "Пикник")
            self.assertEqual(np["title"], "Большая Игра")
            self.assertEqual(np["source_label"], "Радио · Наше Радио")
            self.assertEqual(np["art_url"], "https://example.com/cover.jpg")

            # 3. Generic PipeWire / Linux TCP stream fallback populates media.name
            self.arbiter.release_leader()
            self.arbiter.fake_nodes = [
                _make_sink_node(10),
                _make_stream_node(
                    61,
                    "mpv",
                    binary="mpv",
                    props_extra={"media.name": "Chill Lounge Mix.mp3"},
                ),
            ]
            self.arbiter.reconcile()
            code, st_res2 = _http_req(f"{web_url}/api/status")
            self.assertEqual(code, 200)
            np2 = st_res2["status"]["now_playing"]
            self.assertTrue(np2["active"])
            self.assertEqual(np2["title"], "Chill Lounge Mix.mp3")

            # 4. Web UI includes sticky now-playing dock
            code, html = _http_req(f"{web_url}/")
            self.assertEqual(code, 200)
            self.assertIn("playerDock", html)
            self.assertIn("miniStateBadge", html)
            self.assertIn("player-dock.is-active", html)
        finally:
            aa.KODI_RPC_URL = orig_kodi_url
            web_srv.shutdown()
            web_srv.server_close()
            arb_srv.shutdown()
            arb_srv.server_close()
            kodi_srv.shutdown()
            kodi_srv.server_close()
            icy_srv.shutdown()
            icy_srv.server_close()

    def test_music_grabber_wishlist_persistence_dedupe_and_search(self):
        wl_path = os.path.join(self.tmpdir.name, "wishlist.json")
        music_root = os.path.join(self.tmpdir.name, "Music")
        os.makedirs(os.path.join(music_root, "YandexMusic"), exist_ok=True)
        existing_song = os.path.join(music_root, "YandexMusic", "Пикник - Большая Игра.mp3")
        with open(existing_song, "wb") as fh:
            fh.write(b"ID3" + b"\x00" * 64)

        self.assertEqual(mg_dl.detect_source("search:Кино - Кукушка"), "search")
        mgr = mg_dl.DownloadManager(wishlist_path=wl_path, music_root=music_root, start_worker=False)

        item, created = mgr.add_wishlist_item(
            artist="Пикник",
            title="Большая Игра",
            station="Наше Радио",
            source_name="Радио · Наше Радио",
        )
        self.assertTrue(created)
        self.assertEqual(item["query"], "Пикник - Большая Игра")
        self.assertEqual(item["status"], "queued")
        jobs = mgr.list_jobs()
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["source"], "search")
        self.assertEqual(jobs[0]["wishlist_id"], item["id"])

        # Deduplicates normalized query
        same_item, created2 = mgr.add_wishlist_item(query="пикник — большая игра!")
        self.assertFalse(created2)
        self.assertEqual(same_item["id"], item["id"])

        # Persistence across restarts
        mgr_reloaded = mg_dl.DownloadManager(wishlist_path=wl_path, music_root=music_root, start_worker=False)
        self.assertEqual(len(mgr_reloaded.list_wishlist()), 1)
        self.assertEqual(mgr_reloaded.list_wishlist()[0]["id"], item["id"])

        # Existing track detection prevents re-download
        via, resolved_path = mgr._run_search(mgr._q.get_nowait())
        self.assertEqual(via, "existing")
        self.assertEqual(resolved_path, existing_song)

        # Retry errors & delete operations
        item_err, created_err = mgr.add_wishlist_item(query="Ария - Беспечный ангел", auto_enqueue=False)
        self.assertTrue(created_err)
        mgr._update_wishlist_item(item_err["id"], status="error", error="network timeout")
        self.assertEqual(mgr.retry_wishlist_errors(), 1)
        reloaded = {x["id"]: x for x in mgr.list_wishlist()}
        self.assertEqual(reloaded[item_err["id"]]["status"], "queued")

        mgr._update_wishlist_item(item["id"], status="downloaded", resolved_via="existing")
        self.assertEqual(mgr.clear_done_wishlist(), 1)
        self.assertTrue(mgr.remove_wishlist_item(item_err["id"]))
        self.assertEqual(mgr.list_wishlist(), [])

    def test_receiver_web_wishlist_proxy_and_ui_elements(self):
        fake_wl = []

        class GrabberHandler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, obj):
                raw = json.dumps(obj).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                if self.path == "/api/wishlist":
                    self._send(200, {"ok": True, "items": list(fake_wl)})
                    return
                self._send(404, {"ok": False})

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                if self.path == "/api/wishlist/add":
                    it = {"id": f"w{len(fake_wl) + 1}", "query": body.get("query", ""), "status": "queued"}
                    fake_wl.insert(0, it)
                    self._send(200, {"ok": True, "item": it, "created": True, "items": list(fake_wl)})
                    return
                if self.path == "/api/wishlist/retry":
                    self._send(200, {"ok": True, "retried": 1, "items": list(fake_wl)})
                    return
                if self.path == "/api/wishlist/delete":
                    target_id = body.get("id")
                    fake_wl[:] = [x for x in fake_wl if x["id"] != target_id]
                    self._send(200, {"ok": True, "removed": 1, "items": list(fake_wl)})
                    return
                self._send(404, {"ok": False})

        grab_srv = ThreadingHTTPServer(("127.0.0.1", 0), GrabberHandler)
        threading.Thread(target=grab_srv.serve_forever, daemon=True).start()
        grab_url = f"http://127.0.0.1:{grab_srv.server_address[1]}"

        arb_srv = aa.start_http_server(self.arbiter, host="127.0.0.1", port=0)
        arb_url = f"http://127.0.0.1:{arb_srv.server_address[1]}"
        web_srv = rw.create_server(
            host="127.0.0.1",
            port=0,
            arbiter_url=arb_url,
            grabber_url=grab_url,
            web_dir=WEB_DIR,
            display_bin="/nonexistent/display-mode",
        )
        threading.Thread(target=web_srv.serve_forever, daemon=True).start()
        web_url = f"http://127.0.0.1:{web_srv.server_address[1]}"

        try:
            code, add_res = _http_req(
                f"{web_url}/api/wishlist/add",
                "POST",
                {"query": "Кино - Группа крови", "station": "Наше Радио"},
            )
            self.assertEqual(code, 200)
            self.assertTrue(add_res["created"])
            self.assertEqual(add_res["item"]["query"], "Кино - Группа крови")

            code, list_res = _http_req(f"{web_url}/api/wishlist")
            self.assertEqual(code, 200)
            self.assertEqual(len(list_res["items"]), 1)

            code, retry_res = _http_req(f"{web_url}/api/wishlist/retry", "POST", {})
            self.assertEqual(code, 200)
            self.assertEqual(retry_res["retried"], 1)

            code, del_res = _http_req(f"{web_url}/api/wishlist/delete", "POST", {"id": "w1"})
            self.assertEqual(code, 200)
            self.assertEqual(del_res["items"], [])

            code, html = _http_req(f"{web_url}/")
            self.assertEqual(code, 200)
            self.assertIn("boardWishlistBtn", html)
            self.assertIn("webWishlistBtn", html)
            self.assertIn("wishlistCard", html)
            self.assertIn("/api/wishlist/add", html)
            self.assertIn("navidromeLink", html)
            self.assertIn("navidrome", rw.ALLOWED_USER_SERVICES)
        finally:
            web_srv.shutdown()
            web_srv.server_close()
            arb_srv.shutdown()
            arb_srv.server_close()
            grab_srv.shutdown()
            grab_srv.server_close()

    def test_headless_board_player_fallback_when_kodi_offline(self):
        music_dir = os.path.join(self.tmpdir.name, "nvme_music")
        os.makedirs(os.path.join(music_dir, "Album"), exist_ok=True)
        track1 = os.path.join(music_dir, "Album", "01.flac")
        with open(track1, "wb") as fh:
            fh.write(b"fLaC\x00\x00")

        class FakeBoardPlayer:
            def __init__(self):
                self.played = []
                self.controls = []

            def play_item(self, target, mode="replace"):
                self.played.append((target, mode))
                return 1

            def control(self, action):
                self.controls.append(action)
                return True

        fake_player = FakeBoardPlayer()
        arb_srv = aa.start_http_server(self.arbiter, host="127.0.0.1", port=0)
        arb_url = f"http://127.0.0.1:{arb_srv.server_address[1]}"
        web_srv = rw.create_server(
            host="127.0.0.1",
            port=0,
            arbiter_url=arb_url,
            web_dir=WEB_DIR,
            display_bin="/nonexistent/display-mode",
            kodi_url="http://127.0.0.1:9/jsonrpc",
            music_dir=music_dir,
            board_player=fake_player,
        )
        threading.Thread(target=web_srv.serve_forever, daemon=True).start()
        web_url = f"http://127.0.0.1:{web_srv.server_address[1]}"

        try:
            code, res_file = _http_req(f"{web_url}/api/files/play", "POST", {"path": "Album/01.flac", "mode": "replace"})
            self.assertEqual(code, 200)
            self.assertEqual(res_file["backend"], "vlc")
            self.assertEqual(fake_player.played[-1], (os.path.realpath(track1), "replace"))

            code, res_rad = _http_req(f"{web_url}/api/radio/play", "POST", {"url": "https://stream.example.com/live", "name": "Live"})
            self.assertEqual(code, 200)
            self.assertEqual(res_rad["backend"], "vlc")
            self.assertEqual(fake_player.played[-1], ("https://stream.example.com/live", "replace"))

            code, res_ctrl = _http_req(f"{web_url}/api/kodi/rpc", "POST", {"action": "play_pause"})
            self.assertEqual(code, 200)
            self.assertEqual(res_ctrl["backend"], "vlc")
            self.assertEqual(fake_player.controls, ["play_pause"])
        finally:
            web_srv.shutdown()
            web_srv.server_close()
            arb_srv.shutdown()
            arb_srv.server_close()


if __name__ == "__main__":
    unittest.main()
