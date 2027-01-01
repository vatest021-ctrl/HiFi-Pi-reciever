#!/usr/bin/env python3
"""Unit tests for rotated backups, health watchdog, and reliability endpoints in receiver_web."""

import os
import sqlite3
import sys
import tarfile
import tempfile
import threading
import time
import unittest
from pathlib import Path

SCRIPTS_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "scripts"))
WEB_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "web"))
TESTS_DIR = os.path.dirname(__file__)
sys.path.insert(0, SCRIPTS_DIR)
sys.path.insert(0, TESTS_DIR)

import audio_arbiter as aa  # noqa: E402
import check_media_health as cmh  # noqa: E402
import hifi_backup as hb  # noqa: E402
import hifi_watchdog as hw  # noqa: E402
import receiver_web as rw  # noqa: E402
from test_receiver_control import FakeArbiter, _http_req  # noqa: E402


class ReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_backup_sqlite_snapshot_and_rotation(self):
        cfg_file = self.root / "eq.json"
        cfg_file.write_text('{"preset":"flat"}', encoding="utf-8")

        nd_db = self.root / "navidrome.db"
        conn = sqlite3.connect(str(nd_db))
        conn.execute("CREATE TABLE tracks (id INTEGER PRIMARY KEY, title TEXT)")
        conn.execute("INSERT INTO tracks (title) VALUES ('Song 1')")
        conn.commit()
        conn.close()

        backup_dir = self.root / "backups"
        backup_dir.mkdir()
        # Seed 3 old archives to verify rotation keeps only latest 2
        for i in range(3):
            old = backup_dir / f"hifi-backup-2026010{i + 1}-000000.tar.gz"
            old.write_bytes(b"old")
            ts = time.time() - (1000 - i * 10)
            os.utime(old, (ts, ts))

        res = hb.create_backup(backup_dir=backup_dir, sources=[cfg_file], navidrome_db=nd_db, keep=2)
        self.assertTrue(res["ok"])
        self.assertEqual(len(res["pruned"]), 2)

        archives = hb.list_backups(backup_dir=backup_dir)
        self.assertEqual(len(archives), 2)
        self.assertEqual(archives[0]["name"], res["name"])

        with tarfile.open(res["path"], "r:gz") as tar:
            names = tar.getnames()
            self.assertIn("manifest.json", names)
            self.assertIn("navidrome/navidrome.db", names)
            self.assertTrue(any(n.endswith("eq.json") for n in names))

    def test_watchdog_restart_alerts_and_telegram_cooldown(self):
        state_path = self.root / "health.json"
        cfg_path = self.root / "watchdog.json"
        cfg_path.write_text(
            '{"temp_warn_c": 75, "nvme_min_free_gb": 10, "ram_min_avail_mb": 150, '
            '"telegram_bot_token": "tok", "telegram_chat_id": "123"}',
            encoding="utf-8",
        )
        restarted = []
        sent = []

        def fake_active(svc):
            return "failed" if svc == "navidrome" else "active"

        def fake_restart(svc):
            restarted.append(svc)
            return True

        res1 = hw.run_check(
            state_path=state_path,
            config_path=cfg_path,
            services=("audio-arbiter", "navidrome"),
            now_ts=1000.0,
            is_active_fn=fake_active,
            restart_fn=fake_restart,
            temp_fn=lambda: 79.2,
            ram_fn=lambda: 120,
            nvme_fn=lambda: (False, None),
            net_fn=lambda: (False, "wlan0 missing"),
            notify_fn=lambda tok, cid, msg: sent.append((tok, cid, msg)) or True,
        )
        self.assertEqual(res1["status"], "error")
        self.assertEqual(restarted, ["navidrome"])
        self.assertEqual(len(sent), 5)  # svc, nvme, temp, ram, net

        # Second check 60s later should respect restart & alert cooldowns
        res2 = hw.run_check(
            state_path=state_path,
            config_path=cfg_path,
            services=("audio-arbiter", "navidrome"),
            now_ts=1060.0,
            is_active_fn=fake_active,
            restart_fn=fake_restart,
            temp_fn=lambda: 79.2,
            ram_fn=lambda: 120,
            nvme_fn=lambda: (False, None),
            net_fn=lambda: (False, "wlan0 missing"),
            notify_fn=lambda tok, cid, msg: sent.append((tok, cid, msg)) or True,
        )
        self.assertEqual(restarted, ["navidrome"])
        self.assertEqual(len(sent), 5)
        self.assertEqual(res2["status"], "error")
        self.assertFalse(res2["net_ok"])

    def test_receiver_web_system_health_and_manual_backup(self):
        health_path = self.root / "health.json"
        backup_dir = self.root / "backups"
        health_path.write_text(
            '{"status":"ok","checked_time":"2026-12-20 13:20:00","alerts":[],"telegram_configured":false}',
            encoding="utf-8",
        )
        arbiter = FakeArbiter(str(self.root / "prefs.json"))
        arb_srv = aa.start_http_server(arbiter, host="127.0.0.1", port=0)
        arb_url = f"http://127.0.0.1:{arb_srv.server_address[1]}"
        web_srv = rw.create_server(
            host="127.0.0.1",
            port=0,
            arbiter_url=arb_url,
            web_dir=WEB_DIR,
            display_bin="/nonexistent/display-mode",
            health_path=str(health_path),
            backup_dir=str(backup_dir),
        )
        threading.Thread(target=web_srv.serve_forever, daemon=True).start()
        web_url = f"http://127.0.0.1:{web_srv.server_address[1]}"

        try:
            code, sys_res = _http_req(f"{web_url}/api/system")
            self.assertEqual(code, 200)
            self.assertEqual(sys_res["health"]["status"], "ok")
            self.assertEqual(sys_res["backups"], [])

            code, bkp_res = _http_req(f"{web_url}/api/backup/run", "POST", {"keep": 5})
            self.assertEqual(code, 200)
            self.assertTrue(bkp_res["backup"]["ok"])
            self.assertEqual(len(bkp_res["backups"]), 1)

            code, html = _http_req(f"{web_url}/")
            self.assertEqual(code, 200)
            self.assertIn("reliabilityCard", html)
            self.assertIn("runBackupBtn", html)
            self.assertIn("/api/backup/run", html)
        finally:
            web_srv.shutdown()
            web_srv.server_close()
            arb_srv.shutdown()
            arb_srv.server_close()

    def test_media_health_quarantine_and_requeue(self):
        music_root = self.root / "Music"
        (music_root / "YM").mkdir(parents=True)
        good_file = music_root / "YM" / "Artist - Good Song.mp3"
        bad_file = music_root / "YM" / "Artist - Broken Song.m4a"
        good_file.write_bytes(b"G" * 2048)
        bad_file.write_bytes(b"bad")
        q_dir = self.root / "quarantine"
        requeued = []

        def fake_probe(p):
            return (False, "invalid file") if p == bad_file else (True, "ok")

        res = cmh.scan_music_library(
            music_root=music_root,
            quarantine=True,
            quarantine_dir=q_dir,
            requeue=True,
            probe_fn=fake_probe,
            requeue_fn=lambda q, _u: requeued.append(q) or True,
            workers=1,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["total"], 2)
        self.assertEqual(res["broken_count"], 1)
        self.assertTrue(good_file.exists())
        self.assertFalse(bad_file.exists())
        self.assertTrue((q_dir / "YM" / "Artist - Broken Song.m4a").exists())
        self.assertEqual(requeued, ["Artist - Broken Song"])

    def test_sleep_timer_and_grabber_status_proxy(self):
        fired = []
        timer = rw.SleepTimerManager(on_expire=lambda off_amp: fired.append(off_amp))
        st_on = timer.set_timer(minutes=0.005, turn_off_amp=True)  # 0.3s
        self.assertTrue(st_on["active"])
        self.assertTrue(st_on["turn_off_amp"])
        time.sleep(0.55)
        self.assertEqual(fired, [True])
        self.assertFalse(timer.get_state()["active"])

        # Cancel test
        timer.set_timer(minutes=30, turn_off_amp=False)
        st_off = timer.cancel()
        self.assertFalse(st_off["active"])

        import json
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        class FakeGrabber(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                raw = json.dumps({"ok": True, "jobs": [{"status": "running", "percent": 42}], "speed_bps": 1048576}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        g_srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeGrabber)
        threading.Thread(target=g_srv.serve_forever, daemon=True).start()
        g_url = f"http://127.0.0.1:{g_srv.server_address[1]}"

        arbiter = FakeArbiter(str(self.root / "prefs_sleep.json"))
        arb_srv = aa.start_http_server(arbiter, host="127.0.0.1", port=0)
        arb_url = f"http://127.0.0.1:{arb_srv.server_address[1]}"
        web_srv = rw.create_server(
            host="127.0.0.1",
            port=0,
            arbiter_url=arb_url,
            grabber_url=g_url,
            web_dir=WEB_DIR,
            display_bin="/nonexistent/display-mode",
        )
        threading.Thread(target=web_srv.serve_forever, daemon=True).start()
        web_url = f"http://127.0.0.1:{web_srv.server_address[1]}"

        try:
            code, s_res = _http_req(f"{web_url}/api/sleep", "POST", {"minutes": 30, "turn_off_amp": True})
            self.assertEqual(code, 200)
            self.assertTrue(s_res["sleep"]["active"])
            code, s_get = _http_req(f"{web_url}/api/sleep")
            self.assertEqual(code, 200)
            self.assertTrue(s_get["sleep"]["active"])
            code, s_cancel = _http_req(f"{web_url}/api/sleep", "POST", {"minutes": 0})
            self.assertEqual(code, 200)
            self.assertFalse(s_cancel["sleep"]["active"])

            code, gp = _http_req(f"{web_url}/api/grabber/status")
            self.assertEqual(code, 200)
            self.assertEqual(gp["jobs"][0]["percent"], 42)

            code, html = _http_req(f"{web_url}/")
            self.assertEqual(code, 200)
            self.assertIn("sleepTimerCard", html)
            self.assertIn("grabberProgressCard", html)
        finally:
            web_srv.shutdown()
            web_srv.server_close()
            arb_srv.shutdown()
            arb_srv.server_close()
            g_srv.shutdown()
            g_srv.server_close()


if __name__ == "__main__":
    unittest.main()
