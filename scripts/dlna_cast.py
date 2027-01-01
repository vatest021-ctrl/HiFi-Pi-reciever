#!/usr/bin/env python3
"""Lightweight DLNA MediaRenderer discovery/casting and Transmission RPC client."""

import html
import json
import os
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Dict, List, Optional, Tuple

VIDEO_CONTENT_TYPES = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mkv": "video/x-matroska",
    ".avi": "video/x-msvideo",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".ts": "video/mp2t",
    ".m2ts": "video/mp2t",
    ".wmv": "video/x-ms-wmv",
    ".mpg": "video/mpeg",
    ".mpeg": "video/mpeg",
    ".flv": "video/x-flv",
}
VIDEO_FILE_EXTS = set(VIDEO_CONTENT_TYPES.keys())


def video_mime_type(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    return VIDEO_CONTENT_TYPES.get(ext, "application/octet-stream")


def _safe_subpath(root_dir: str, rel_path: str = "") -> Tuple[str, str, str]:
    real_root = os.path.realpath(root_dir)
    cleaned = (rel_path or "").strip().replace("\\", "/").lstrip("/")
    if not cleaned:
        return real_root, real_root, ""
    if "\x00" in cleaned:
        raise ValueError("Invalid path")
    parts = [p for p in cleaned.split("/") if p and p != "."]
    if any(p == ".." for p in parts):
        raise ValueError("Path traversal is not allowed")
    candidate = os.path.realpath(os.path.join(real_root, *parts))
    if candidate != real_root and not candidate.startswith(real_root + os.sep):
        raise ValueError("Path escapes root directory")
    norm_rel = os.path.relpath(candidate, real_root)
    return real_root, candidate, "" if norm_rel == "." else norm_rel


def list_movies_dir(movies_dir: str, rel_path: str = "") -> Dict:
    if not movies_dir or not os.path.isdir(movies_dir):
        return {"available": False, "path": "", "parent": None, "dirs": [], "files": []}
    real_root, target, norm_rel = _safe_subpath(movies_dir, rel_path)
    if not os.path.isdir(target):
        raise ValueError("Directory not found")
    parent = None
    if norm_rel:
        p = os.path.dirname(norm_rel)
        parent = "" if p in (".", "") else p

    dirs = []
    files = []
    for name in sorted(os.listdir(target), key=lambda s: s.lower()):
        if name.startswith("."):
            continue
        full = os.path.join(target, name)
        rel_item = name if not norm_rel else os.path.join(norm_rel, name)
        if os.path.isdir(full):
            try:
                dir_mtime = os.path.getmtime(full)
            except OSError:
                dir_mtime = 0.0
            dirs.append({"name": name, "rel_path": rel_item, "mtime": dir_mtime})
        elif os.path.isfile(full):
            ext = os.path.splitext(name)[1].lower()
            if ext in VIDEO_FILE_EXTS:
                try:
                    st = os.stat(full)
                    sz_mb = round(st.st_size / (1024 * 1024), 1)
                    mtime = st.st_mtime
                except OSError:
                    sz_mb = 0.0
                    mtime = 0.0
                files.append(
                    {
                        "name": name,
                        "rel_path": rel_item,
                        "ext": ext.lstrip("."),
                        "mime": video_mime_type(name),
                        "size_mb": sz_mb,
                        "mtime": mtime,
                    }
                )
    return {
        "available": True,
        "root": real_root,
        "path": norm_rel,
        "parent": parent,
        "dirs": dirs,
        "files": files,
    }


def get_local_ip_for_target(target_host: str, fallback: str = "127.0.0.1") -> str:
    host = (target_host or "").strip()
    if not host:
        return fallback
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect((host, 80))
            return sock.getsockname()[0]
    except OSError:
        return fallback


def _xml_local_tag(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


def parse_renderer_description(xml_bytes: bytes, location_url: str) -> Optional[Dict]:
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return None

    friendly_name = ""
    manufacturer = ""
    model_name = ""
    av_transport_url = ""
    rendering_control_url = ""

    for elem in root.iter():
        tag = _xml_local_tag(elem.tag)
        txt = (elem.text or "").strip()
        if tag == "friendlyName" and not friendly_name and txt:
            friendly_name = txt
        elif tag == "manufacturer" and not manufacturer and txt:
            manufacturer = txt
        elif tag == "modelName" and not model_name and txt:
            model_name = txt
        elif tag == "service":
            svc_type = ""
            ctrl_url = ""
            for child in elem:
                ctag = _xml_local_tag(child.tag)
                ctxt = (child.text or "").strip()
                if ctag == "serviceType":
                    svc_type = ctxt
                elif ctag == "controlURL":
                    ctrl_url = ctxt
            if ctrl_url:
                resolved = urllib.parse.urljoin(location_url, ctrl_url)
                if "AVTransport" in svc_type and not av_transport_url:
                    av_transport_url = resolved
                elif "RenderingControl" in svc_type and not rendering_control_url:
                    rendering_control_url = resolved

    if not av_transport_url:
        return None

    parsed = urllib.parse.urlparse(location_url)
    host = parsed.hostname or ""
    low_name = f"{friendly_name} {model_name}".lower()
    is_audio_self = "hifi-receiver" in low_name
    return {
        "name": friendly_name or model_name or host or "DLNA Renderer",
        "manufacturer": manufacturer,
        "model": model_name,
        "host": host,
        "location": location_url,
        "av_transport_url": av_transport_url,
        "rendering_control_url": rendering_control_url,
        "is_self": is_audio_self,
        "is_projector": any(k in low_name for k in ("dangbei", "projector", "n3")),
    }


def discover_renderers(timeout: float = 2.0, include_self: bool = False) -> List[Dict]:
    msg = (
        "M-SEARCH * HTTP/1.1\r\n"
        "HOST: 239.255.255.250:1900\r\n"
        'MAN: "ssdp:discover"\r\n'
        "MX: 2\r\n"
        "ST: urn:schemas-upnp-org:device:MediaRenderer:1\r\n\r\n"
    ).encode("utf-8")

    locations = []
    seen = set()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        sock.settimeout(timeout)
        sock.sendto(msg, ("239.255.255.250", 1900))
        while True:
            try:
                data, _addr = sock.recvfrom(4096)
            except socket.timeout:
                break
            text = data.decode("utf-8", errors="ignore")
            loc = ""
            for line in text.splitlines():
                if line.lower().startswith("location:"):
                    loc = line.split(":", 1)[1].strip()
                    break
            if loc and loc not in seen:
                seen.add(loc)
                locations.append(loc)
    except OSError:
        pass
    finally:
        sock.close()

    renderers = []
    for loc in locations:
        try:
            with urllib.request.urlopen(loc, timeout=2.5) as resp:
                xml_data = resp.read(262144)
        except Exception:
            continue
        info = parse_renderer_description(xml_data, loc)
        if not info:
            continue
        if info["is_self"] and not include_self:
            continue
        renderers.append(info)

    renderers.sort(key=lambda r: (0 if r["is_projector"] else 1, r["name"].lower()))
    return renderers


def build_didl_metadata(media_url: str, title: str, mime_type: str = "video/mp4") -> str:
    safe_title = html.escape(title or "Video", quote=True)
    safe_url = html.escape(media_url, quote=True)
    safe_mime = html.escape(mime_type or "video/mp4", quote=True)
    upnp_class = "object.item.audioItem.musicTrack" if safe_mime.startswith("audio/") else "object.item.videoItem.movie"
    return (
        '<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">'
        '<item id="0" parentID="-1" restricted="1">'
        f"<dc:title>{safe_title}</dc:title>"
        f"<upnp:class>{upnp_class}</upnp:class>"
        f'<res protocolInfo="http-get:*:{safe_mime}:DLNA.ORG_OP=01;DLNA.ORG_CI=0">{safe_url}</res>'
        "</item></DIDL-Lite>"
    )


def send_av_transport(control_url: str, action: str, params: Optional[Dict[str, str]] = None, timeout: float = 5.0) -> str:
    parsed = urllib.parse.urlparse(control_url or "")
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("Invalid DLNA control URL")

    service = "urn:schemas-upnp-org:service:AVTransport:1"
    inner = "".join(
        f"<{k}>{html.escape(str(v), quote=False)}</{k}>" for k, v in (params or {}).items()
    )
    envelope = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
        's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
        "<s:Body>"
        f'<u:{action} xmlns:u="{service}">{inner}</u:{action}>'
        "</s:Body></s:Envelope>"
    ).encode("utf-8")

    req = urllib.request.Request(
        control_url,
        data=envelope,
        headers={
            "Content-Type": 'text/xml; charset="utf-8"',
            "SOAPAction": f'"{service}#{action}"',
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read(131072).decode("utf-8", errors="replace")


def cast_media(
    control_url: str,
    media_url: str,
    title: str = "Movie",
    mime_type: str = "video/mp4",
    timeout: float = 5.0,
) -> Dict:
    meta = build_didl_metadata(media_url, title, mime_type=mime_type)
    send_av_transport(
        control_url,
        "SetAVTransportURI",
        {"InstanceID": "0", "CurrentURI": media_url, "CurrentURIMetaData": meta},
        timeout=timeout,
    )
    send_av_transport(
        control_url,
        "Play",
        {"InstanceID": "0", "Speed": "1"},
        timeout=timeout,
    )
    return {"ok": True, "media_url": media_url, "title": title, "mime": mime_type}


def control_renderer(control_url: str, action: str, position: str = "", timeout: float = 5.0) -> Dict:
    act = (action or "").strip().lower()
    if act == "play":
        send_av_transport(control_url, "Play", {"InstanceID": "0", "Speed": "1"}, timeout=timeout)
        return {"ok": True, "action": "play"}
    if act == "pause":
        send_av_transport(control_url, "Pause", {"InstanceID": "0"}, timeout=timeout)
        return {"ok": True, "action": "pause"}
    if act == "stop":
        send_av_transport(control_url, "Stop", {"InstanceID": "0"}, timeout=timeout)
        return {"ok": True, "action": "stop"}
    if act == "seek":
        target = (position or "").strip()
        if not re.match(r"^\d{1,2}:\d{2}:\d{2}$", target):
            raise ValueError("Seek position must be HH:MM:SS")
        send_av_transport(
            control_url,
            "Seek",
            {"InstanceID": "0", "Unit": "REL_TIME", "Target": target},
            timeout=timeout,
        )
        return {"ok": True, "action": "seek", "position": target}
    if act == "status":
        tx = send_av_transport(control_url, "GetTransportInfo", {"InstanceID": "0"}, timeout=timeout)
        pos = send_av_transport(control_url, "GetPositionInfo", {"InstanceID": "0"}, timeout=timeout)
        return {"ok": True, "action": "status", **_parse_dlna_status(tx, pos)}
    raise ValueError(f"Unsupported DLNA action: {action}")


def _extract_xml_value(xml_text: str, tag_name: str) -> str:
    m = re.search(rf"<(?:\w+:)?{tag_name}>(.*?)</(?:\w+:)?{tag_name}>", xml_text, re.DOTALL | re.IGNORECASE)
    return html.unescape(m.group(1).strip()) if m else ""


def _parse_dlna_status(transport_xml: str, position_xml: str) -> Dict:
    return {
        "state": _extract_xml_value(transport_xml, "CurrentTransportState"),
        "duration": _extract_xml_value(position_xml, "TrackDuration"),
        "position": _extract_xml_value(position_xml, "RelTime"),
        "uri": _extract_xml_value(position_xml, "TrackURI"),
    }


TRANSMISSION_STATUS_MAP = {
    0: "stopped",
    1: "check_wait",
    2: "checking",
    3: "download_wait",
    4: "downloading",
    5: "seed_wait",
    6: "seeding",
}


class TransmissionClient:
    """Minimal dependency-free Transmission JSON-RPC client."""

    def __init__(self, rpc_url: str = "http://127.0.0.1:9091/transmission/rpc", timeout: float = 4.0):
        self.rpc_url = rpc_url
        self.timeout = timeout
        self._session_id = ""

    def call(self, method: str, arguments: Optional[Dict] = None) -> Dict:
        payload = json.dumps({"method": method, "arguments": arguments or {}}).encode("utf-8")
        for attempt in range(2):
            headers = {"Content-Type": "application/json"}
            if self._session_id:
                headers["X-Transmission-Session-Id"] = self._session_id
            req = urllib.request.Request(self.rpc_url, data=payload, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                if exc.code == 409 and attempt == 0:
                    self._session_id = exc.headers.get("X-Transmission-Session-Id", "")
                    continue
                raise
        raise RuntimeError("Transmission RPC session negotiation failed")

    def list_torrents(self) -> List[Dict]:
        res = self.call(
            "torrent-get",
            {
                "fields": [
                    "id",
                    "name",
                    "status",
                    "percentDone",
                    "rateDownload",
                    "rateUpload",
                    "eta",
                    "totalSize",
                    "downloadedEver",
                    "downloadDir",
                    "errorString",
                ]
            },
        )
        raw_list = (res.get("arguments") or {}).get("torrents") or []
        out = []
        for t in raw_list:
            out.append(
                {
                    "id": t.get("id"),
                    "name": t.get("name") or "Torrent",
                    "status": TRANSMISSION_STATUS_MAP.get(t.get("status"), "unknown"),
                    "percent": round(float(t.get("percentDone") or 0.0) * 100.0, 1),
                    "rate_down_kbps": round(float(t.get("rateDownload") or 0) / 1024.0, 1),
                    "eta_sec": int(t.get("eta") or -1),
                    "size_mb": round(float(t.get("totalSize") or 0) / (1024 * 1024), 1),
                    "downloaded_mb": round(float(t.get("downloadedEver") or 0) / (1024 * 1024), 1),
                    "download_dir": t.get("downloadDir") or "",
                    "error": t.get("errorString") or "",
                }
            )
        return out

    def add_torrent(self, uri: str, download_dir: str) -> Dict:
        cleaned = (uri or "").strip()
        if not cleaned or not cleaned.startswith(("magnet:", "http://", "https://")):
            raise ValueError("URI must start with magnet:, http://, or https://")
        res = self.call(
            "torrent-add",
            {"filename": cleaned, "download-dir": download_dir},
        )
        args = res.get("arguments") or {}
        if "torrent-added" in args:
            return {"ok": True, "duplicate": False, "torrent": args["torrent-added"]}
        if "torrent-duplicate" in args:
            return {"ok": True, "duplicate": True, "torrent": args["torrent-duplicate"]}
        raise RuntimeError(res.get("result") or "Failed to add torrent")

    def action(self, torrent_id: int, action: str) -> Dict:
        tid = int(torrent_id)
        act = (action or "").strip().lower()
        if act == "start":
            self.call("torrent-start", {"ids": [tid]})
        elif act == "stop":
            self.call("torrent-stop", {"ids": [tid]})
        elif act == "remove":
            self.call("torrent-remove", {"ids": [tid], "delete-local-data": False})
        elif act == "remove_data":
            self.call("torrent-remove", {"ids": [tid], "delete-local-data": True})
        else:
            raise ValueError(f"Unsupported torrent action: {action}")
        return {"ok": True, "id": tid, "action": act}


def load_jackett_api_key(config_path: Optional[str] = None) -> str:
    env_key = os.environ.get("JACKETT_API_KEY", "").strip()
    if env_key:
        return env_key
    candidates = [config_path] if config_path else [
        os.path.expanduser("~/.config/Jackett/ServerConfig.json"),
    ]
    for path in candidates:
        if not path or not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            key = str(data.get("APIKey") or "").strip()
            if key:
                return key
        except Exception:
            pass
    return ""


def search_jackett(
    query: str,
    jackett_url: str = "http://127.0.0.1:9117",
    api_key: Optional[str] = None,
    limit: int = 25,
    timeout: float = 12.0,
) -> Dict:
    q = (query or "").strip()
    if not q:
        raise ValueError("Empty search query")
    key = (api_key if api_key is not None else load_jackett_api_key()).strip()
    if not key:
        return {"ok": False, "error": "Jackett API key not found", "results": [], "configured": False}

    base = jackett_url.rstrip("/")
    params = urllib.parse.urlencode({"apikey": key, "Query": q})
    url = f"{base}/api/v2.0/indexers/all/results?{params}"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception as exc:
        return {"ok": False, "error": f"Jackett error: {exc}", "results": [], "configured": True}

    raw_items = data.get("Results") or []
    results = []
    for it in raw_items:
        dl_uri = str(it.get("MagnetUri") or it.get("Link") or "").strip()
        if not dl_uri:
            continue
        size_bytes = int(it.get("Size") or 0)
        results.append(
            {
                "title": str(it.get("Title") or "Untitled").strip(),
                "tracker": str(it.get("Tracker") or "").strip(),
                "size_mb": round(size_bytes / (1024 * 1024), 1) if size_bytes > 0 else 0.0,
                "size_gb": round(size_bytes / (1024 ** 3), 2) if size_bytes > 0 else 0.0,
                "seeders": int(it.get("Seeders") or 0),
                "peers": int(it.get("Peers") or 0),
                "uri": dl_uri,
                "is_magnet": dl_uri.startswith("magnet:"),
                "publish_date": str(it.get("PublishDate") or "")[:10],
            }
        )
    results.sort(key=lambda r: (r["seeders"], r["size_mb"]), reverse=True)
    return {
        "ok": True,
        "configured": True,
        "query": q,
        "count": len(results),
        "results": results[:limit],
    }


class TorrServerClient:
    """Minimal dependency-free TorrServer MatriX HTTP API client."""

    def __init__(self, base_url: Optional[str] = None, timeout: float = 8.0):
        default_url = os.environ.get("TORRSERVER_URL", "http://127.0.0.1:8095")
        self.base_url = (base_url or default_url).rstrip("/")
        self.timeout = timeout

    def _post(self, path: str, payload: Dict) -> Dict:
        url = f"{self.base_url}{path}"
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw.strip() else {}

    def _pick_video_file(self, info: Dict) -> Tuple[int, str, str]:
        stats = info.get("file_stats") or []
        if not stats and isinstance(info.get("data"), str):
            try:
                parsed = json.loads(info["data"])
                stats = ((parsed.get("TorrServer") or {}).get("Files")) or []
            except Exception:
                stats = []
        video_candidates = []
        for f in stats:
            fpath = str(f.get("path") or "")
            ext = os.path.splitext(fpath)[1].lower()
            if ext in VIDEO_FILE_EXTS:
                video_candidates.append((int(f.get("length") or 0), int(f.get("id") or 1), os.path.basename(fpath)))
        if video_candidates:
            video_candidates.sort(key=lambda x: x[0], reverse=True)
            _sz, fid, fname = video_candidates[0]
            return fid, fname, video_mime_type(fname)
        if stats:
            f0 = stats[0]
            fname = os.path.basename(str(f0.get("path") or "video.mkv")) or "video.mkv"
            return int(f0.get("id") or 1), fname, video_mime_type(fname)
        title = str(info.get("title") or "video.mkv").strip()
        fname = title if os.path.splitext(title)[1].lower() in VIDEO_FILE_EXTS else f"{title}.mkv"
        return 1, fname, video_mime_type(fname)

    def stream_url(self, torrent_hash: str, filename: str, file_index: int = 1) -> str:
        safe_name = urllib.parse.quote(filename or "video.mkv")
        q = urllib.parse.urlencode({"link": torrent_hash, "index": str(file_index)})
        return f"{self.base_url}/stream/{safe_name}?{q}&play"

    def resolve_and_prepare(self, uri: str, title: str = "", save_to_db: bool = True) -> Dict:
        cleaned = (uri or "").strip()
        if not cleaned or not cleaned.startswith(("magnet:", "http://", "https://")):
            raise ValueError("URI must start with magnet:, http://, or https://")
        info = self._post(
            "/torrents",
            {"action": "add", "link": cleaned, "title": title or "", "save_to_db": bool(save_to_db)},
        )
        t_hash = str(info.get("hash") or "").strip()
        if not t_hash:
            raise RuntimeError("TorrServer did not return a torrent hash")

        if not info.get("file_stats"):
            import time as _t
            for _ in range(4):
                _t.sleep(0.8)
                try:
                    polled = self._post("/torrents", {"action": "get", "hash": t_hash})
                    if polled.get("file_stats") or polled.get("data"):
                        info = polled
                        break
                except Exception:
                    break

        file_id, filename, mime = self._pick_video_file(info)
        return {
            "hash": t_hash,
            "title": str(info.get("title") or title or filename).strip(),
            "filename": filename,
            "file_index": file_id,
            "mime": mime,
            "stream_url": self.stream_url(t_hash, filename, file_id),
        }

    def list_torrents(self) -> List[Dict]:
        url = f"{self.base_url}/torrents"
        req = urllib.request.Request(
            url,
            data=json.dumps({"action": "list"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            data = json.loads(raw) if raw.strip() else []
        out = []
        if isinstance(data, list):
            for it in data:
                h = str(it.get("hash") or "").strip()
                if not h:
                    continue
                fid, fname, mime = self._pick_video_file(it)
                out.append(
                    {
                        "hash": h,
                        "title": str(it.get("title") or fname).strip(),
                        "filename": fname,
                        "file_index": fid,
                        "mime": mime,
                        "stream_url": self.stream_url(h, fname, fid),
                    }
                )
        return out
