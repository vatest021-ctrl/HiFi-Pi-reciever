#!/usr/bin/env python3
"""Unit tests for Movies browsing, HTTP Range video streaming, DLNA SOAP casting, and Transmission RPC."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

SCRIPTS_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "scripts"))
WEB_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "web"))
TESTS_DIR = os.path.dirname(__file__)
sys.path.insert(0, SCRIPTS_DIR)
sys.path.insert(0, TESTS_DIR)

import audio_arbiter as aa  # noqa: E402
import dlna_cast as dc  # noqa: E402
import receiver_web as rw  # noqa: E402
from test_receiver_control import FakeArbiter, _http_req  # noqa: E402


class DlnaMoviesTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.movies_dir = os.path.join(self.tmpdir.name, "Movies")
        os.makedirs(os.path.join(self.movies_dir, "SciFi"), exist_ok=True)
        self.sample_path = os.path.join(self.movies_dir, "SciFi", "Dune.mp4")
        with open(self.sample_path, "wb") as fh:
            fh.write(b"0123456789ABCDEF" * 16)
        with open(os.path.join(self.movies_dir, "notes.txt"), "w", encoding="utf-8") as fh:
            fh.write("ignore me")

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_list_movies_and_parse_renderer_xml(self):
        root_ls = dc.list_movies_dir(self.movies_dir)
        self.assertTrue(root_ls["available"])
        self.assertEqual([d["name"] for d in root_ls["dirs"]], ["SciFi"])
        self.assertEqual(root_ls["files"], [])

        sub_ls = dc.list_movies_dir(self.movies_dir, "SciFi")
        self.assertEqual([f["name"] for f in sub_ls["files"]], ["Dune.mp4"])
        self.assertEqual(sub_ls["files"][0]["mime"], "video/mp4")

        with self.assertRaises(ValueError):
            dc.list_movies_dir(self.movies_dir, "../etc")

        xml = b"""<?xml version="1.0"?>
        <root xmlns="urn:schemas-upnp-org:device-1-0">
          <device>
            <friendlyName>Dangbei N3 Max</friendlyName>
            <manufacturer>Dangbei</manufacturer>
            <modelName>N3Max</modelName>
            <serviceList>
              <service>
                <serviceType>urn:schemas-upnp-org:service:AVTransport:1</serviceType>
                <controlURL>/upnp/control/AVTransport1</controlURL>
              </service>
              <service>
                <serviceType>urn:schemas-upnp-org:service:RenderingControl:1</serviceType>
                <controlURL>/upnp/control/RenderingControl1</controlURL>
              </service>
            </serviceList>
          </device>
        </root>"""
        parsed = dc.parse_renderer_description(xml, "http://192.168.1.90:49152/desc.xml")
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["name"], "Dangbei N3 Max")
        self.assertTrue(parsed["is_projector"])
        self.assertEqual(parsed["av_transport_url"], "http://192.168.1.90:49152/upnp/control/AVTransport1")

    def test_web_range_stream_dlna_cast_and_torrents_api(self):
        soap_actions = []

        class MockSoapHandler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0") or 0)
                body = self.rfile.read(length).decode("utf-8", errors="replace")
                action = self.headers.get("SOAPAction", "")
                soap_actions.append((action, body))
                resp = (
                    '<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/">'
                    '<s:Body><u:Resp xmlns:u="urn:schemas-upnp-org:service:AVTransport:1">'
                    "<CurrentTransportState>PLAYING</CurrentTransportState>"
                    "<TrackDuration>02:00:00</TrackDuration>"
                    "<RelTime>00:05:12</RelTime>"
                    "</u:Resp></s:Body></s:Envelope>"
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/xml")
                self.send_header("Content-Length", str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)

        soap_srv = ThreadingHTTPServer(("127.0.0.1", 0), MockSoapHandler)
        threading.Thread(target=soap_srv.serve_forever, daemon=True).start()
        soap_url = f"http://127.0.0.1:{soap_srv.server_address[1]}/AVTransport"

        class FakeTorrentClient:
            def __init__(self):
                self.items = []

            def list_torrents(self):
                return list(self.items)

            def add_torrent(self, uri, download_dir):
                it = {"id": 1, "name": "Test Movie", "status": "downloading", "percent": 12.5, "downloaded_mb": 100.0, "size_mb": 800.0, "rate_down_kbps": 2048.0, "download_dir": download_dir, "error": ""}
                self.items.append(it)
                return {"ok": True, "duplicate": False, "torrent": it}

            def action(self, torrent_id, act):
                return {"ok": True, "id": int(torrent_id), "action": act}

        arbiter = FakeArbiter(os.path.join(self.tmpdir.name, "prefs.json"))
        arb_srv = aa.start_http_server(arbiter, host="127.0.0.1", port=0)
        arb_url = f"http://127.0.0.1:{arb_srv.server_address[1]}"
        web_srv = rw.create_server(
            host="127.0.0.1",
            port=0,
            arbiter_url=arb_url,
            web_dir=WEB_DIR,
            display_bin="/nonexistent/display-mode",
            movies_dir=self.movies_dir,
            torrent_client=FakeTorrentClient(),
        )
        threading.Thread(target=web_srv.serve_forever, daemon=True).start()
        web_url = f"http://127.0.0.1:{web_srv.server_address[1]}"

        try:
            # 1. Movies browse
            code, mv = _http_req(f"{web_url}/api/movies?path=SciFi")
            self.assertEqual(code, 200)
            self.assertEqual([f["name"] for f in mv["files"]], ["Dune.mp4"])

            # 2. HTTP Range stream
            req = urllib.request.Request(
                f"{web_url}/api/movies/stream?path=SciFi/Dune.mp4",
                headers={"Range": "bytes=0-15"},
            )
            with urllib.request.urlopen(req, timeout=4) as resp:
                self.assertEqual(resp.status, 206)
                self.assertEqual(resp.read(), b"0123456789ABCDEF")
                self.assertTrue(resp.headers.get("Content-Range", "").startswith("bytes 0-15/"))

            # 3. DLNA cast + pause + status
            code, cast_res = _http_req(
                f"{web_url}/api/dlna/cast",
                "POST",
                {"control_url": soap_url, "path": "SciFi/Dune.mp4", "title": "Dune"},
            )
            self.assertEqual(code, 200)
            self.assertTrue(cast_res["ok"])
            self.assertIn("SetAVTransportURI", soap_actions[0][0])
            self.assertIn("/api/movies/stream?path=SciFi/Dune.mp4", soap_actions[0][1])
            self.assertIn("Play", soap_actions[1][0])

            code, st_res = _http_req(
                f"{web_url}/api/dlna/control",
                "POST",
                {"control_url": soap_url, "action": "status"},
            )
            self.assertEqual(code, 200)
            self.assertEqual(st_res["state"], "PLAYING")
            self.assertEqual(st_res["position"], "00:05:12")

            # 4. Torrents add/list/action
            code, add_t = _http_req(f"{web_url}/api/torrents/add", "POST", {"uri": "magnet:?xt=urn:btih:123456"})
            self.assertEqual(code, 200)
            self.assertTrue(add_t["ok"])
            code, list_t = _http_req(f"{web_url}/api/torrents")
            self.assertEqual(code, 200)
            self.assertEqual(len(list_t["torrents"]), 1)
            code, act_t = _http_req(f"{web_url}/api/torrents/action", "POST", {"id": 1, "action": "stop"})
            self.assertEqual(code, 200)
            self.assertEqual(act_t["action"], "stop")

            # 5. Web UI markers
            code, html = _http_req(f"{web_url}/")
            self.assertEqual(code, 200)
            self.assertIn("moviesCard", html)
            self.assertIn("dlnaRendererSelect", html)
            self.assertIn("torrentUriInput", html)
            self.assertIn("movieSearchInput", html)
            self.assertIn("/lampa/", html)
        finally:
            web_srv.shutdown()
            web_srv.server_close()
            arb_srv.shutdown()
            arb_srv.server_close()
            soap_srv.shutdown()
            soap_srv.server_close()

    def test_jackett_search_and_lampa_static_route(self):
        lampa_dir = os.path.join(self.tmpdir.name, "lampa")
        os.makedirs(lampa_dir, exist_ok=True)
        with open(os.path.join(lampa_dir, "index.html"), "w", encoding="utf-8") as fh:
            fh.write("<html><body>Lampa OK</body></html>")

        class FakeJackett(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                payload = {
                    "Results": [
                        {
                            "Title": "Dune 2021 1080p",
                            "Tracker": "Rutor",
                            "Size": 10 * 1024 ** 3,
                            "Seeders": 120,
                            "Peers": 15,
                            "MagnetUri": "magnet:?xt=urn:btih:dune1080",
                        },
                        {
                            "Title": "Dune 2021 4K HDR",
                            "Tracker": "Kinozal",
                            "Size": 25 * 1024 ** 3,
                            "Seeders": 250,
                            "Peers": 30,
                            "MagnetUri": "magnet:?xt=urn:btih:dune4k",
                        },
                    ]
                }
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        j_srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeJackett)
        threading.Thread(target=j_srv.serve_forever, daemon=True).start()
        j_url = f"http://127.0.0.1:{j_srv.server_address[1]}"

        orig_key = os.environ.get("JACKETT_API_KEY")
        os.environ["JACKETT_API_KEY"] = "testkey"

        arbiter = FakeArbiter(os.path.join(self.tmpdir.name, "prefs_j.json"))
        arb_srv = aa.start_http_server(arbiter, host="127.0.0.1", port=0)
        arb_url = f"http://127.0.0.1:{arb_srv.server_address[1]}"
        web_srv = rw.create_server(
            host="127.0.0.1",
            port=0,
            arbiter_url=arb_url,
            web_dir=WEB_DIR,
            display_bin="/nonexistent/display-mode",
            jackett_url=j_url,
            lampa_dir=lampa_dir,
        )
        threading.Thread(target=web_srv.serve_forever, daemon=True).start()
        web_url = f"http://127.0.0.1:{web_srv.server_address[1]}"

        try:
            code, res = _http_req(f"{web_url}/api/movies/search?q=Dune")
            self.assertEqual(code, 200)
            self.assertTrue(res["ok"])
            self.assertEqual(res["count"], 2)
            # Sorted by seeders descending
            self.assertEqual(res["results"][0]["title"], "Dune 2021 4K HDR")
            self.assertEqual(res["results"][0]["size_gb"], 25.0)

            code, lampa_html = _http_req(f"{web_url}/lampa/")
            self.assertEqual(code, 200)
            self.assertIn("Lampa OK", lampa_html)
            self.assertIn("jackett", rw.ALLOWED_USER_SERVICES)
        finally:
            if orig_key is None:
                os.environ.pop("JACKETT_API_KEY", None)
            else:
                os.environ["JACKETT_API_KEY"] = orig_key
            web_srv.shutdown()
            web_srv.server_close()
            arb_srv.shutdown()
            arb_srv.server_close()
            j_srv.shutdown()
            j_srv.server_close()

    def test_torrserver_resolve_and_cast_api(self):
        ts_calls = []
        soap_actions = []

        class FakeTorrServer(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                ts_calls.append(body)
                if body.get("action") == "list":
                    raw = json.dumps([
                        {
                            "hash": "abc123",
                            "title": "Matrix",
                            "file_stats": [
                                {"id": 1, "path": "Sample.mkv", "length": 100},
                                {"id": 2, "path": "The.Matrix.1999.1080p.mkv", "length": 9000000000},
                            ],
                        }
                    ]).encode("utf-8")
                else:
                    raw = json.dumps({
                        "hash": "abc123",
                        "title": "Matrix",
                        "file_stats": [
                            {"id": 1, "path": "Sample.mkv", "length": 100},
                            {"id": 2, "path": "The.Matrix.1999.1080p.mkv", "length": 9000000000},
                        ],
                    }).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        class MockSoap(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0") or 0)
                body = self.rfile.read(length).decode("utf-8", errors="replace")
                soap_actions.append((self.headers.get("SOAPAction", ""), body))
                raw = b'<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body/></s:Envelope>'
                self.send_response(200)
                self.send_header("Content-Type", "text/xml")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        ts_srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeTorrServer)
        threading.Thread(target=ts_srv.serve_forever, daemon=True).start()
        ts_url = f"http://127.0.0.1:{ts_srv.server_address[1]}"

        soap_srv = ThreadingHTTPServer(("127.0.0.1", 0), MockSoap)
        threading.Thread(target=soap_srv.serve_forever, daemon=True).start()
        soap_url = f"http://127.0.0.1:{soap_srv.server_address[1]}/AVTransport"

        arbiter = FakeArbiter(os.path.join(self.tmpdir.name, "prefs_ts.json"))
        arb_srv = aa.start_http_server(arbiter, host="127.0.0.1", port=0)
        arb_url = f"http://127.0.0.1:{arb_srv.server_address[1]}"
        web_srv = rw.create_server(
            host="127.0.0.1",
            port=0,
            arbiter_url=arb_url,
            web_dir=WEB_DIR,
            display_bin="/nonexistent/display-mode",
            torrserver_url=ts_url,
        )
        threading.Thread(target=web_srv.serve_forever, daemon=True).start()
        web_url = f"http://127.0.0.1:{web_srv.server_address[1]}"

        try:
            code, ls = _http_req(f"{web_url}/api/torrserver/list")
            self.assertEqual(code, 200)
            self.assertTrue(ls["available"])
            self.assertEqual(ls["items"][0]["file_index"], 2)
            self.assertIn("The.Matrix.1999.1080p.mkv?link=abc123&index=2&play", ls["items"][0]["stream_url"])

            code, cast_r = _http_req(
                f"{web_url}/api/torrserver/cast",
                "POST",
                {"control_url": soap_url, "uri": "magnet:?xt=urn:btih:abc123", "title": "Matrix"},
            )
            self.assertEqual(code, 200)
            self.assertEqual(cast_r["source"], "torrserver")
            self.assertIn("SetAVTransportURI", soap_actions[0][0])
            self.assertIn("link=abc123&amp;index=2&amp;play", soap_actions[0][1])
            self.assertIn("Play", soap_actions[1][0])

            code, html = _http_req(f"{web_url}/")
            self.assertEqual(code, 200)
            self.assertIn("castTorrServerBtn", html)
            self.assertIn("/api/torrserver/cast", html)
        finally:
            web_srv.shutdown()
            web_srv.server_close()
            arb_srv.shutdown()
            arb_srv.server_close()
            ts_srv.shutdown()
            ts_srv.server_close()
            soap_srv.shutdown()
            soap_srv.server_close()


if __name__ == "__main__":
    unittest.main()
