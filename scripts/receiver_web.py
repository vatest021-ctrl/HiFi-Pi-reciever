#!/usr/bin/env python3
"""Web control UI server for HiFi-Receiver (Orange Pi 3B v2.1).

Exposes a mobile-friendly dashboard on :8091 for:
- 3.5mm Analog Jack volume & mute/disable
- Enabling / disabling all audio sources (Bluetooth, AirPlay, Spotify, DLNA, Kodi, Linux TCP)
- Connecting / disconnecting Bluetooth devices and releasing the active audio lock
- Switching HDMI display mode (auto, aerials, kodi, plasma, headless)
"""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import gzip
import hmac
import json
import logging
import mimetypes
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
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
GRABBER_API_URL = os.environ.get("GRABBER_API_URL", "http://127.0.0.1:8090").rstrip("/")
KODI_RPC_URL = os.environ.get("KODI_RPC_URL", "http://127.0.0.1:8080/jsonrpc")
RADIO_DIR = os.environ.get("HIFI_RADIO_DIR", "/mnt/nvme/Radio")
MUSIC_DIR = os.environ.get("HIFI_MUSIC_DIR", "/mnt/nvme")
MOVIES_DIR = os.environ.get("HIFI_MOVIES_DIR", "/mnt/nvme/Movies")
TRANSMISSION_RPC_URL = os.environ.get("TRANSMISSION_RPC_URL", "http://127.0.0.1:9091/transmission/rpc")
TORRSERVER_URL = os.environ.get("TORRSERVER_URL", "http://127.0.0.1:8095").rstrip("/")
JACKETT_URL = os.environ.get("JACKETT_URL", "http://127.0.0.1:9117").rstrip("/")
LAMPA_DIR = os.environ.get("HIFI_LAMPA_DIR", "/usr/local/share/hifi-receiver/lampa")
EQ_CONF_PATH = os.environ.get(
    "HIFI_EQ_CONF_PATH",
    os.path.expanduser("~/.config/pipewire/pipewire.conf.d/20-hifi-eq.conf"),
)
EQ_PREFS_PATH = os.environ.get(
    "HIFI_EQ_PREFS_PATH",
    os.path.expanduser("~/.local/state/hifi-receiver/eq.json"),
)
RADIO_STATS_PATH = os.environ.get(
    "HIFI_RADIO_STATS_PATH",
    os.path.expanduser("~/.local/state/hifi-receiver/radio_stats.json"),
)
HEALTH_STATE_PATH = os.environ.get(
    "HIFI_HEALTH_PATH",
    os.path.expanduser("~/.local/state/hifi-receiver/health.json"),
)
BACKUP_DIR = os.environ.get(
    "HIFI_BACKUP_DIR",
    "/mnt/nvme/.backups" if os.path.isdir("/mnt/nvme") else os.path.expanduser("~/.local/state/hifi-receiver/backups"),
)
RADIO_QUALITY_FILENAME = ".radio_quality.json"
FAVORITES_DIR_NAME = "00. Любимые"
FAVORITES_LIMIT = 20
_RADIO_STATS_LOCK = threading.Lock()
_RECENT_STREAM_COUNTS = {}
RECEIVER_WEB_HOST = os.environ.get("RECEIVER_WEB_HOST", "0.0.0.0")
RECEIVER_WEB_PORT = int(os.environ.get("RECEIVER_WEB_PORT", "8091"))
RECEIVER_WEB_TOKEN = os.environ.get("RECEIVER_WEB_TOKEN", "").strip()
DISPLAY_MODE_BIN = os.environ.get("DISPLAY_MODE_BIN", "/usr/local/bin/display-mode")
MONITOR_SOURCE = os.environ.get("HIFI_MONITOR_SOURCE", "hifi_eq_sink.monitor")
ALLOWED_DISPLAY_MODES = ("auto", "aerials", "kodi", "plasma", "headless")
SAFE_ART_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
AUDIO_CONTENT_TYPES = {
    ".mp3": "audio/mpeg",
    ".flac": "audio/flac",
    ".m4a": "audio/mp4",
    ".alac": "audio/mp4",
    ".aac": "audio/aac",
    ".ogg": "audio/ogg",
    ".opus": "audio/opus",
    ".wav": "audio/wav",
    ".wma": "audio/x-ms-wma",
}
STREAMABLE_AUDIO_EXTS = set(AUDIO_CONTENT_TYPES.keys())
AUDIO_FILE_EXTS = STREAMABLE_AUDIO_EXTS | {".m3u", ".m3u8"}
IGNORED_MUSIC_ROOT_DIRS = {"aerials-cache", "tts-cache", "lost+found", "smarthome"}
EQ_PRESETS = {
    "flat": {"label": "Нейтральный", "bass": 0.0, "mid": 0.0, "treble": 0.0},
    "loudness": {"label": "Тонкомпенсация", "bass": 4.0, "mid": -1.5, "treble": 3.5},
    "bass": {"label": "Бас / Улица", "bass": 5.5, "mid": -1.0, "treble": 2.5},
    "voice": {"label": "Ночь / Диалоги", "bass": -4.0, "mid": 3.5, "treble": 1.0},
}

try:
    from qr_svg import render_qr_svg
except ImportError:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from qr_svg import render_qr_svg
try:
    import hifi_backup as hb_mod
except ImportError:
    hb_mod = None
try:
    import dlna_cast as dlna_mod
except ImportError:
    dlna_mod = None


def load_health_state(health_path=HEALTH_STATE_PATH):
    if not health_path or not os.path.isfile(health_path):
        return None
    try:
        with open(health_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def get_backups_list(backup_dir=BACKUP_DIR, limit=10):
    if hb_mod is not None:
        return hb_mod.list_backups(backup_dir=backup_dir, limit=limit)
    if not backup_dir or not os.path.isdir(backup_dir):
        return []
    out = []
    for fn in sorted(os.listdir(backup_dir), reverse=True):
        if fn.startswith("hifi-backup-") and fn.endswith(".tar.gz"):
            fp = os.path.join(backup_dir, fn)
            if os.path.isfile(fp):
                st = os.stat(fp)
                out.append(
                    {
                        "name": fn,
                        "size_mb": round(st.st_size / (1024 * 1024), 2),
                        "size_bytes": st.st_size,
                        "mtime": int(st.st_mtime),
                    }
                )
        if len(out) >= limit:
            break
    return out
ALLOWED_USER_SERVICES = (
    "audio-arbiter",
    "receiver-web",
    "smarthome-bridge",
    "navidrome",
    "jackett",
    "shairport-sync",
    "go-librespot",
    "gmediarender",
)
KODI_ACTION_MAP = {
    "up": ("Input.Up", {}),
    "down": ("Input.Down", {}),
    "left": ("Input.Left", {}),
    "right": ("Input.Right", {}),
    "select": ("Input.Select", {}),
    "back": ("Input.Back", {}),
    "home": ("Input.Home", {}),
    "context": ("Input.ContextMenu", {}),
    "play_pause": ("Input.ExecuteAction", {"action": "playpause"}),
    "stop": ("Input.ExecuteAction", {"action": "stop"}),
    "vol_up": ("Input.ExecuteAction", {"action": "volumeup"}),
    "vol_down": ("Input.ExecuteAction", {"action": "volumedown"}),
    "scan_audio": ("AudioLibrary.Scan", {}),
}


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
    cmds = [[display_bin, "status"]] if os.geteuid() == 0 else [[display_bin, "status"], ["sudo", "-n", display_bin, "status"]]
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


def _dir_size_mb(path):
    if not path or not os.path.isdir(path):
        return 0.0
    total = 0
    for root, _dirs, files in os.walk(path):
        for fn in files:
            try:
                total += os.path.getsize(os.path.join(root, fn))
            except OSError:
                pass
    return round(total / (1024 * 1024), 1)


def collect_system_metrics(
    tts_cache_dir="/mnt/nvme/tts-cache",
    aerials_cache_dir="/mnt/nvme/aerials-cache",
):
    """Collect lightweight Linux / macOS-safe system telemetry (CPU temp, RAM, disks)."""
    metrics = {
        "cpu_temp_c": None,
        "load_1m": None,
        "load_5m": None,
        "ram_total_mb": None,
        "ram_used_mb": None,
        "ram_used_pct": None,
        "uptime_sec": None,
        "root_free_gb": None,
        "nvme_mounted": os.path.isdir("/mnt/nvme"),
        "nvme_free_gb": None,
        "tts_cache_mb": _dir_size_mb(tts_cache_dir),
        "aerials_cache_mb": _dir_size_mb(aerials_cache_dir),
    }
    try:
        l1, l5, _l15 = os.getloadavg()
        metrics["load_1m"] = round(l1, 2)
        metrics["load_5m"] = round(l5, 2)
    except Exception:
        pass

    for tpath in ("/sys/class/thermal/thermal_zone0/temp", "/sys/class/hwmon/hwmon0/temp1_input"):
        if os.path.isfile(tpath):
            try:
                with open(tpath, "r", encoding="utf-8") as fh:
                    raw = float(fh.read().strip())
                metrics["cpu_temp_c"] = round(raw / 1000.0 if raw > 200 else raw, 1)
                break
            except Exception:
                pass

    if os.path.isfile("/proc/meminfo"):
        try:
            mem = {}
            with open("/proc/meminfo", "r", encoding="utf-8") as fh:
                for line in fh:
                    parts = line.split(":", 1)
                    if len(parts) == 2:
                        val = parts[1].strip().split(" ", 1)[0]
                        mem[parts[0].strip()] = int(val)
            tot_kb = mem.get("MemTotal", 0)
            avail_kb = mem.get("MemAvailable", mem.get("MemFree", 0))
            if tot_kb > 0:
                used_kb = max(0, tot_kb - avail_kb)
                metrics["ram_total_mb"] = round(tot_kb / 1024)
                metrics["ram_used_mb"] = round(used_kb / 1024)
                metrics["ram_used_pct"] = round((used_kb / tot_kb) * 100, 1)
        except Exception:
            pass

    if os.path.isfile("/proc/uptime"):
        try:
            with open("/proc/uptime", "r", encoding="utf-8") as fh:
                metrics["uptime_sec"] = int(float(fh.read().split()[0]))
        except Exception:
            pass

    try:
        du_root = shutil.disk_usage("/")
        metrics["root_free_gb"] = round(du_root.free / (1024**3), 1)
    except Exception:
        pass
    if os.path.isdir("/mnt/nvme"):
        try:
            du_nvme = shutil.disk_usage("/mnt/nvme")
            metrics["nvme_free_gb"] = round(du_nvme.free / (1024**3), 1)
        except Exception:
            pass
    return metrics


def get_services_status():
    if not shutil.which("systemctl"):
        return [{"name": svc, "active": "unknown"} for svc in ALLOWED_USER_SERVICES]
    out = []
    for svc in ALLOWED_USER_SERVICES:
        state = "unknown"
        try:
            res = subprocess.run(
                ["systemctl", "--user", "is-active", f"{svc}.service"],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=2,
            )
            state = res.stdout.strip() or ("active" if res.returncode == 0 else "inactive")
        except Exception:
            pass
        out.append({"name": svc, "active": state})
    return out


def restart_user_service(service_name):
    if service_name not in ALLOWED_USER_SERVICES:
        return False, f"Service not allowed: {service_name}"
    if not shutil.which("systemctl"):
        return False, "systemctl not available on this host"
    res = subprocess.run(
        ["systemctl", "--user", "restart", f"{service_name}.service"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=10,
    )
    if res.returncode != 0:
        return False, res.stderr.strip() or f"exit {res.returncode}"
    return True, "restarted"


def get_service_logs(service_name, lines=60):
    if service_name not in ALLOWED_USER_SERVICES:
        return False, f"Service not allowed: {service_name}", []
    if not shutil.which("journalctl"):
        return False, "journalctl not available on this host", []
    n_lines = max(10, min(200, int(lines)))
    cmds = [
        ["journalctl", f"_SYSTEMD_USER_UNIT={service_name}.service", "-n", str(n_lines), "--no-pager"],
        ["journalctl", "--user", "-u", f"{service_name}.service", "-n", str(n_lines), "--no-pager"],
    ]
    last_err = "Failed reading logs"
    for cmd in cmds:
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=5)
        if res.returncode == 0:
            lines_out = [ln for ln in res.stdout.splitlines() if ln.strip() and ln.strip() != "-- No entries --"]
            if lines_out:
                return True, "ok", lines_out
        else:
            last_err = res.stderr.strip() or last_err
    return True, "ok", []


def parse_radio_stations(radio_dir=RADIO_DIR):
    """Scan .m3u/.m3u8/.strm playlists recursively in radio_dir and return station entries."""
    stations = []
    if not radio_dir or not os.path.isdir(radio_dir):
        return stations
    seen = set()
    real_root = os.path.realpath(radio_dir)
    for cur_root, dirnames, filenames in os.walk(real_root):
        dirnames[:] = sorted(
            [
                d
                for d in dirnames
                if not d.startswith(".") and d.lower() != FAVORITES_DIR_NAME.lower()
            ],
            key=lambda s: s.lower(),
        )
        rel_dir = os.path.relpath(cur_root, real_root)
        folder_cat = "" if rel_dir in (".", "") else rel_dir.replace("\\", "/")
        for fname in sorted(filenames, key=lambda s: s.lower()):
            if fname.startswith("."):
                continue
            fpath = os.path.join(cur_root, fname)
            if not os.path.isfile(fpath):
                continue
            rel_source = fname if not folder_cat else f"{folder_cat}/{fname}"
            ext = os.path.splitext(fname)[1].lower()
            if ext in (".m3u", ".m3u8"):
                try:
                    with open(fpath, "r", encoding="utf-8", errors="replace") as fh:
                        pending_name = None
                        pending_group = None
                        for raw in fh:
                            line = raw.strip()
                            if not line:
                                continue
                            if line.startswith("#EXTINF:"):
                                pending_name = line.split(",", 1)[1].strip() if "," in line else None
                                gm = re.search(r'group-title="([^"]+)"', line)
                                pending_group = gm.group(1).strip() if gm else None
                                continue
                            if line.startswith("#"):
                                continue
                            title = pending_name or os.path.splitext(fname)[0]
                            cat = pending_group or folder_cat or "Общее"
                            pending_name = None
                            pending_group = None
                            if line not in seen:
                                seen.add(line)
                                stations.append(
                                    {
                                        "name": title,
                                        "url": line,
                                        "source": rel_source,
                                        "category": cat,
                                    }
                                )
                except Exception:
                    pass
            elif ext == ".strm":
                try:
                    with open(fpath, "r", encoding="utf-8", errors="replace") as fh:
                        lines = [ln.strip() for ln in fh.read().splitlines() if ln.strip()]
                    url = lines[0] if lines else ""
                    if url and url not in seen:
                        seen.add(url)
                        stations.append(
                            {
                                "name": os.path.splitext(fname)[0],
                                "url": url,
                                "source": rel_source,
                                "category": folder_cat or "Общее",
                            }
                        )
                except Exception:
                    pass
    return stations


def load_radio_stats(stats_path=RADIO_STATS_PATH):
    """Load persisted radio station play counters keyed by stream URL."""
    if not stats_path:
        return {}
    try:
        with open(stats_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return data
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        pass
    return {}


def load_radio_quality(radio_dir=RADIO_DIR):
    """Load pre-probed stream quality metadata (.radio_quality.json) keyed by URL."""
    if not radio_dir:
        return {}
    qpath = os.path.join(radio_dir, RADIO_QUALITY_FILENAME)
    try:
        with open(qpath, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return data
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        pass
    return {}


def _safe_strm_filename(name):
    cleaned = re.sub(r'[\\/:*?"<>|]+', " ", str(name or "Station")).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned or "Station"


def enrich_radio_stations(
    stations,
    stats_path=RADIO_STATS_PATH,
    radio_dir=RADIO_DIR,
    fav_limit=FAVORITES_LIMIT,
):
    """Attach play counts and audio quality metadata to stations."""
    stats = load_radio_stats(stats_path)
    quality_map = load_radio_quality(radio_dir)
    enriched = []
    for st in stations:
        item = dict(st)
        url = item.get("url", "")
        entry = stats.get(url, {}) if isinstance(stats, dict) else {}
        item["plays"] = int(entry.get("plays", 0) or 0)
        item["last_played"] = float(entry.get("last_played", 0.0) or 0.0)
        q = quality_map.get(url, {}) if isinstance(quality_map, dict) else {}
        if isinstance(q, dict) and q:
            item["quality"] = q.get("label") or ""
            item["quality_tier"] = q.get("tier") or "std"
            item["codec"] = q.get("codec") or ""
            item["bitrate_kbps"] = int(q.get("bitrate_kbps") or 0)
            item["sample_rate"] = int(q.get("sample_rate") or 0)
            item["channels"] = int(q.get("channels") or 0)
        else:
            item["quality"] = ""
            item["quality_tier"] = "std"
            item["codec"] = ""
            item["bitrate_kbps"] = 0
            item["sample_rate"] = 0
            item["channels"] = 0
        enriched.append(item)

    played = [s for s in enriched if s["plays"] > 0]
    played.sort(key=lambda s: (-s["plays"], -s["last_played"], (s.get("name") or "").lower()))
    return enriched, played[:fav_limit]


def sync_favorites_folder(stations, stats_path=RADIO_STATS_PATH, radio_dir=RADIO_DIR, fav_limit=FAVORITES_LIMIT):
    """Mirror top-played stations into <radio_dir>/00. Любимые for Kodi."""
    if not radio_dir or not os.path.isdir(radio_dir) or not os.access(radio_dir, os.W_OK):
        return
    _enriched, favs = enrich_radio_stations(
        stations, stats_path=stats_path, radio_dir=radio_dir, fav_limit=fav_limit
    )
    fav_dir = os.path.join(radio_dir, FAVORITES_DIR_NAME)
    if not favs:
        return
    os.makedirs(fav_dir, exist_ok=True)
    expected = {}
    for idx, st in enumerate(favs, start=1):
        fname = f"{idx:02d}. {_safe_strm_filename(st.get('name'))}.strm"
        expected[fname] = st["url"] + "\n"
    for old_name in os.listdir(fav_dir):
        if old_name.endswith(".strm") and old_name not in expected:
            try:
                os.remove(os.path.join(fav_dir, old_name))
            except OSError:
                pass
    for fname, content in expected.items():
        fpath = os.path.join(fav_dir, fname)
        try:
            with open(fpath, "w", encoding="utf-8") as fh:
                fh.write(content)
        except OSError:
            pass


def record_radio_play(
    url,
    name="",
    stats_path=RADIO_STATS_PATH,
    radio_dir=RADIO_DIR,
    debounce_sec=0.0,
):
    """Increment play count for url cleanly and sync Kodi favorites folder."""
    if not url or not stats_path:
        return
    now = time.monotonic()
    with _RADIO_STATS_LOCK:
        if debounce_sec > 0:
            prev = _RECENT_STREAM_COUNTS.get(url, 0.0)
            if now - prev < debounce_sec:
                return
            _RECENT_STREAM_COUNTS[url] = now

        stats = load_radio_stats(stats_path)
        entry = stats.get(url) if isinstance(stats.get(url), dict) else {}
        plays = int(entry.get("plays", 0) or 0) + 1
        stats[url] = {
            "plays": plays,
            "last_played": time.time(),
            "name": (name or entry.get("name") or "").strip(),
        }
        os.makedirs(os.path.dirname(os.path.abspath(stats_path)), exist_ok=True)
        tmp_path = f"{stats_path}.tmp.{os.getpid()}"
        with open(tmp_path, "w", encoding="utf-8") as fh:
            json.dump(stats, fh, ensure_ascii=False, indent=2)
        os.replace(tmp_path, stats_path)

    if radio_dir:
        try:
            stations = parse_radio_stations(radio_dir)
            sync_favorites_folder(stations, stats_path=stats_path, radio_dir=radio_dir)
        except Exception:
            pass


_RADIO_NP_LOCK = threading.Lock()
_RADIO_NP_CACHE = {}
_RADIO_NP_INFLIGHT = set()
_RR_STATIONS_MAP = {"ts": 0.0, "by_url": {}}
_RR_NOW_MAP = {"ts": 0.0, "by_id": {}}


def _clean_station_label(name):
    return re.sub(r"^\d+\.\s*", "", str(name or "")).strip()


def split_artist_title(raw_title):
    """Split radio StreamTitle like 'Artist - Song' into (artist, title)."""
    txt = str(raw_title or "").strip()
    if not txt or txt in ("-", "—", "unknown", "Unknown"):
        return "", ""
    for sep in (" — ", " – ", " - "):
        if sep in txt:
            left, right = txt.split(sep, 1)
            if left.strip() and right.strip():
                return left.strip(), right.strip()
    return "", txt


def parse_icy_metadata_block(raw_bytes):
    """Decode ICY metadata bytes (UTF-8 or cp1251) into track, artist, and image URL."""
    cleaned = bytes(raw_bytes or b"").rstrip(b"\x00")
    if not cleaned:
        return {"raw_title": "", "artist": "", "title": "", "art_url": ""}
    try:
        text = cleaned.decode("utf-8")
    except UnicodeDecodeError:
        text = cleaned.decode("cp1251", errors="replace")

    raw_title = ""
    m_title = re.search(r"StreamTitle='(.*?)';(?:\s*[A-Za-z_]+=|$)", text)
    if not m_title:
        m_title = re.search(r"StreamTitle='([^']*)'", text)
    if m_title:
        raw_title = m_title.group(1).strip()

    art_url = ""
    m_url = re.search(r"StreamUrl='(.*?)';(?:\s*[A-Za-z_]+=|$)", text)
    if not m_url:
        m_url = re.search(r"StreamUrl='([^']*)'", text)
    if m_url:
        cand = m_url.group(1).strip()
        p = urllib.parse.urlparse(cand)
        if p.scheme in ("http", "https") and p.path.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
            art_url = cand

    artist, title = split_artist_title(raw_title)
    return {"raw_title": raw_title, "artist": artist, "title": title, "art_url": art_url}


def _read_exact(stream, n):
    chunks = []
    remaining = n
    while remaining > 0:
        part = stream.read(remaining)
        if not part:
            break
        chunks.append(part)
        remaining -= len(part)
    return b"".join(chunks)


def fetch_icy_now_playing(url, timeout=4.0):
    """Fetch a single Icecast/SHOUTcast ICY metadata block from a live stream."""
    if not url or ".m3u8" in url.lower():
        return {}
    req = urllib.request.Request(
        url,
        headers={"Icy-MetaData": "1", "User-Agent": "HiFi-Receiver/1.0"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        icy_name = (resp.headers.get("icy-name") or "").strip()
        try:
            metaint = int(resp.headers.get("icy-metaint") or 0)
        except ValueError:
            metaint = 0
        if metaint <= 0 or metaint > 512000:
            return {"icy_name": icy_name, "raw_title": "", "artist": "", "title": "", "art_url": ""}
        audio_skip = _read_exact(resp, metaint)
        if len(audio_skip) < metaint:
            return {"icy_name": icy_name, "raw_title": "", "artist": "", "title": "", "art_url": ""}
        len_byte = resp.read(1)
        if not len_byte:
            return {"icy_name": icy_name, "raw_title": "", "artist": "", "title": "", "art_url": ""}
        meta_len = len_byte[0] * 16
        raw_meta = _read_exact(resp, meta_len) if meta_len > 0 else b""
    parsed = parse_icy_metadata_block(raw_meta)
    parsed["icy_name"] = icy_name
    return parsed


def _fetch_json_gzip(url, timeout=4.0):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    return json.loads(raw.decode("utf-8", errors="replace"))


def fetch_record_now_playing(url, timeout=4.0):
    """Resolve current track/artist/cover for Radio Record stations via public API."""
    if "radiorecord.hostingradio.ru" not in url and "air.unmixed.ru/record" not in url:
        return {}
    now = time.time()
    by_url = _RR_STATIONS_MAP["by_url"]
    if not by_url or (now - _RR_STATIONS_MAP["ts"] > 3600):
        data = _fetch_json_gzip("https://www.radiorecord.ru/api/stations/", timeout=max(float(timeout), 8.0))
        mapping = {}
        for st in (data.get("result") or {}).get("stations") or []:
            sid = st.get("id")
            if not sid:
                continue
            for key in ("stream_320", "stream_128", "stream_96", "stream_64", "stream_hls"):
                su = (st.get(key) or "").strip()
                if su:
                    mapping[su] = sid
                    mapping[su.replace("https://", "http://")] = sid
                    mapping[su.replace("http://", "https://")] = sid
            if st.get("prefix") == "record":
                mapping["https://air.unmixed.ru/record320"] = sid
        if mapping:
            _RR_STATIONS_MAP["by_url"] = mapping
            _RR_STATIONS_MAP["ts"] = now
            by_url = mapping

    sid = by_url.get(url)
    if not sid:
        return {}

    by_id = _RR_NOW_MAP["by_id"]
    if not by_id or (now - _RR_NOW_MAP["ts"] > 8.0):
        ndata = _fetch_json_gzip("https://www.radiorecord.ru/api/stations/now/", timeout=max(float(timeout), 6.0))
        parsed_map = {}
        for entry in ndata.get("result") or []:
            eid = entry.get("id")
            tr = entry.get("track") or {}
            artist = str(tr.get("artist") or "").strip()
            song = str(tr.get("song") or "").strip()
            img = str(tr.get("image600") or tr.get("image200") or "").strip()
            if not img.startswith(("http://", "https://")):
                img = ""
            if eid is not None:
                parsed_map[eid] = {
                    "artist": artist,
                    "title": song,
                    "raw_title": f"{artist} - {song}" if artist and song else song,
                    "art_url": img,
                    "icy_name": "Radio Record",
                }
        if parsed_map:
            _RR_NOW_MAP["by_id"] = parsed_map
            _RR_NOW_MAP["ts"] = now
            by_id = parsed_map

    return dict(by_id.get(sid) or {})


def get_radio_now_playing(
    url,
    radio_dir=RADIO_DIR,
    nonblocking=False,
    cache_ttl=6.0,
    timeout=4.0,
    icy_fn=None,
    record_fn=None,
):
    """Resolve live radio artist/title/cover with short TTL cache and optional async refresh."""
    stations = parse_radio_stations(radio_dir)
    match = next((s for s in stations if s["url"] == url), None)
    station_label = _clean_station_label(match["name"]) if match else ""
    now = time.monotonic()

    with _RADIO_NP_LOCK:
        cached = _RADIO_NP_CACHE.get(url)
        if cached and (now - cached["ts"] < cache_ttl):
            res = dict(cached["data"])
            if station_label:
                res["station"] = station_label
            return res

    def _compute():
        res = {
            "url": url,
            "station": station_label,
            "artist": "",
            "title": "",
            "raw_title": "",
            "art_url": "",
            "icy_name": "",
        }
        try:
            rr = (record_fn or fetch_record_now_playing)(url, timeout=timeout)
            if rr and (rr.get("title") or rr.get("artist")):
                res.update({k: rr.get(k, "") for k in ("artist", "title", "raw_title", "art_url", "icy_name")})
            else:
                icy = (icy_fn or fetch_icy_now_playing)(url, timeout=timeout)
                if icy:
                    res.update({k: icy.get(k, "") for k in ("artist", "title", "raw_title", "art_url", "icy_name")})
        except Exception:
            pass
        if not res["station"] and res["icy_name"]:
            res["station"] = res["icy_name"]
        with _RADIO_NP_LOCK:
            _RADIO_NP_CACHE[url] = {"ts": time.monotonic(), "data": dict(res)}
            _RADIO_NP_INFLIGHT.discard(url)
        return res

    if nonblocking:
        with _RADIO_NP_LOCK:
            if url not in _RADIO_NP_INFLIGHT:
                _RADIO_NP_INFLIGHT.add(url)
                threading.Thread(target=_compute, daemon=True).start()
            if cached:
                res = dict(cached["data"])
                if station_label:
                    res["station"] = station_label
                return res
        return {
            "url": url,
            "station": station_label,
            "artist": "",
            "title": "",
            "raw_title": "",
            "art_url": "",
            "icy_name": "",
        }

    return _compute()


def enrich_status_with_radio_metadata(status, radio_dir=RADIO_DIR, icy_fn=None, record_fn=None):
    """Augment Kodi HTTP radio now_playing status with live artist, track, station, and cover art."""
    if not isinstance(status, dict):
        return status
    np = status.get("now_playing")
    if not isinstance(np, dict) or not np.get("active"):
        return status
    if np.get("source") != "kodi":
        return status
    stream_url = str(np.get("stream_url") or "").strip()
    if not stream_url.startswith(("http://", "https://")):
        return status

    info = get_radio_now_playing(
        stream_url,
        radio_dir=radio_dir,
        nonblocking=True,
        icy_fn=icy_fn,
        record_fn=record_fn,
    )
    station = info.get("station") or ""
    if station:
        np["station"] = station
        np["source_label"] = f"Радио · {station}"
        if not np.get("album"):
            np["album"] = station

    if info.get("artist") and info.get("title"):
        np["artist"] = info["artist"]
        np["title"] = info["title"]
    elif info.get("title") and (
        not np.get("title")
        or str(np.get("title")).startswith("http")
        or str(np.get("title")).endswith(".strm")
        or np.get("title") == "Kodi"
    ):
        np["title"] = info["title"]
    elif station and (
        not np.get("title")
        or str(np.get("title")).startswith("http")
        or str(np.get("title")).endswith(".strm")
        or np.get("title") == "Kodi"
    ):
        np["title"] = station

    if info.get("art_url") and not np.get("art_url"):
        np["art_url"] = info["art_url"]
    return status


def kodi_rpc_call(method, params=None, kodi_url=KODI_RPC_URL, timeout=2.5):
    payload = {"jsonrpc": "2.0", "method": method, "id": 1}
    if params is not None:
        payload["params"] = params
    req = urllib.request.Request(
        kodi_url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw) if raw.strip() else {}


def _safe_subpath(root_dir, rel_path):
    real_root = os.path.realpath(root_dir)
    clean_rel = (rel_path or "").strip().lstrip("/\\")
    target = os.path.realpath(os.path.join(real_root, clean_rel)) if clean_rel else real_root
    if target != real_root and not target.startswith(real_root + os.sep):
        raise ValueError("Path escapes music root")
    norm_rel = "" if target == real_root else os.path.relpath(target, real_root)
    return real_root, target, norm_rel


def list_music_dir(music_dir=MUSIC_DIR, rel_path=""):
    if not music_dir or not os.path.isdir(music_dir):
        return {"available": False, "path": "", "parent": None, "dirs": [], "files": []}
    real_root, target, norm_rel = _safe_subpath(music_dir, rel_path)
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
        if not norm_rel and name in IGNORED_MUSIC_ROOT_DIRS:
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
            if ext in AUDIO_FILE_EXTS:
                try:
                    st = os.stat(full)
                    sz = round(st.st_size / (1024 * 1024), 1)
                    mtime = st.st_mtime
                except OSError:
                    sz = 0.0
                    mtime = 0.0
                files.append(
                    {
                        "name": name,
                        "rel_path": rel_item,
                        "ext": ext.lstrip("."),
                        "size_mb": sz,
                        "mtime": mtime,
                        "streamable": ext in STREAMABLE_AUDIO_EXTS,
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


def collect_music_tracks(music_dir=MUSIC_DIR, rel_path="", limit=500):
    """Collect playable audio files inside a file or directory (recursively)."""
    if not music_dir or not os.path.isdir(music_dir):
        return []
    real_root, target, norm_rel = _safe_subpath(music_dir, rel_path)
    if not os.path.exists(target):
        raise ValueError("Path not found")
    tracks = []

    def _add_file(full_path, name):
        ext = os.path.splitext(name)[1].lower()
        if ext not in STREAMABLE_AUDIO_EXTS:
            return
        rel_item = os.path.relpath(full_path, real_root)
        folder = os.path.dirname(rel_item)
        try:
            sz = round(os.path.getsize(full_path) / (1024 * 1024), 1)
        except OSError:
            sz = 0.0
        tracks.append(
            {
                "name": name,
                "rel_path": rel_item,
                "folder": "" if folder in (".", "") else folder,
                "ext": ext.lstrip("."),
                "size_mb": sz,
            }
        )

    if os.path.isfile(target):
        _add_file(target, os.path.basename(target))
        return tracks

    for cur_root, dirnames, filenames in os.walk(target):
        rel_cur = "" if cur_root == real_root else os.path.relpath(cur_root, real_root)
        dirnames[:] = sorted(
            [
                d
                for d in dirnames
                if not d.startswith(".") and (rel_cur or d not in IGNORED_MUSIC_ROOT_DIRS)
            ],
            key=lambda s: s.lower(),
        )
        for fname in sorted(filenames, key=lambda s: s.lower()):
            if fname.startswith("."):
                continue
            _add_file(os.path.join(cur_root, fname), fname)
            if len(tracks) >= limit:
                return tracks
    return tracks


def parse_byte_range(range_header, total_size):
    """Parse an HTTP Range header into inclusive (start, end) or None."""
    if not range_header:
        return None
    raw = str(range_header).strip()
    if not raw.lower().startswith("bytes="):
        raise ValueError("Unsupported Range unit")
    spec = raw[6:].strip()
    if not spec or "," in spec or "-" not in spec:
        raise ValueError("Unsupported Range specification")
    if total_size <= 0:
        raise ValueError("Empty resource")
    start_s, end_s = spec.split("-", 1)
    start_s, end_s = start_s.strip(), end_s.strip()
    if not start_s:
        if not end_s:
            raise ValueError("Invalid suffix Range")
        suffix = int(end_s)
        if suffix <= 0:
            raise ValueError("Invalid suffix length")
        start = max(0, total_size - suffix)
        end = total_size - 1
    else:
        start = int(start_s)
        end = total_size - 1 if not end_s else min(int(end_s), total_size - 1)
    if start < 0 or start >= total_size or end < start:
        raise ValueError("Range out of bounds")
    return start, end


def build_live_stream_cmd(monitor_source=MONITOR_SOURCE):
    """Build ffmpeg command that captures PipeWire monitor as live MP3 stream."""
    return [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-fflags",
        "+nobuffer",
        "-flags",
        "low_delay",
        "-f",
        "pulse",
        "-i",
        monitor_source,
        "-ac",
        "2",
        "-ar",
        "44100",
        "-c:a",
        "libmp3lame",
        "-b:a",
        "192k",
        "-flush_packets",
        "1",
        "-f",
        "mp3",
        "pipe:1",
    ]


def build_radio_stream_cmd(url):
    """Build ffmpeg command that relays/transcodes internet radio URL to MP3."""
    return [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-reconnect",
        "1",
        "-reconnect_streamed",
        "1",
        "-reconnect_delay_max",
        "2",
        "-i",
        url,
        "-vn",
        "-ac",
        "2",
        "-ar",
        "44100",
        "-c:a",
        "libmp3lame",
        "-b:a",
        "192k",
        "-flush_packets",
        "1",
        "-f",
        "mp3",
        "pipe:1",
    ]


def render_pipewire_eq_conf(bass=0.0, mid=0.0, treble=0.0):
    b = max(-12.0, min(12.0, float(bass)))
    m = max(-12.0, min(12.0, float(mid)))
    t = max(-12.0, min(12.0, float(treble)))
    return f"""# PipeWire 3-band stereo parametric equalizer targeting 3.5mm Analog RK809
context.modules = [
  {{
    name = libpipewire-module-filter-chain
    args = {{
      node.description = "HiFi-Receiver (3.5mm Analog + EQ)"
      media.name       = "HiFi-Receiver EQ"
      filter.graph = {{
        nodes = [
          {{ type = builtin name = eq_bass_l   label = bq_lowshelf  control = {{ "Freq" = 105.0  "Q" = 0.70 "Gain" = {b:.1f} }} }}
          {{ type = builtin name = eq_bass_r   label = bq_lowshelf  control = {{ "Freq" = 105.0  "Q" = 0.70 "Gain" = {b:.1f} }} }}
          {{ type = builtin name = eq_mid_l    label = bq_peaking   control = {{ "Freq" = 1000.0 "Q" = 1.20 "Gain" = {m:.1f} }} }}
          {{ type = builtin name = eq_mid_r    label = bq_peaking   control = {{ "Freq" = 1000.0 "Q" = 1.20 "Gain" = {m:.1f} }} }}
          {{ type = builtin name = eq_treble_l label = bq_highshelf control = {{ "Freq" = 8000.0 "Q" = 0.70 "Gain" = {t:.1f} }} }}
          {{ type = builtin name = eq_treble_r label = bq_highshelf control = {{ "Freq" = 8000.0 "Q" = 0.70 "Gain" = {t:.1f} }} }}
        ]
        links = [
          {{ output = "eq_bass_l:Out"   input = "eq_mid_l:In" }}
          {{ output = "eq_mid_l:Out"    input = "eq_treble_l:In" }}
          {{ output = "eq_bass_r:Out"   input = "eq_mid_r:In" }}
          {{ output = "eq_mid_r:Out"    input = "eq_treble_r:In" }}
        ]
        inputs  = [ "eq_bass_l:In" "eq_bass_r:In" ]
        outputs = [ "eq_treble_l:Out" "eq_treble_r:Out" ]
      }}
      capture.props = {{
        node.name        = "hifi_eq_sink"
        media.class      = "Audio/Sink"
        audio.position   = [ "FL" "FR" ]
        priority.session = 1800
        session.suspend-timeout-seconds = 0
      }}
      playback.props = {{
        node.name        = "effect_output.hifi_eq"
        audio.position   = [ "FL" "FR" ]
        target.object    = "alsa_output.platform-sound.stereo-fallback"
        stream.dont-remix = true
        node.passive     = true
      }}
    }}
  }}
]
"""


def load_eq_state(prefs_path=EQ_PREFS_PATH):
    state = {"enabled": True, "preset": "flat", "bass": 0.0, "mid": 0.0, "treble": 0.0}
    try:
        with open(prefs_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        state["enabled"] = bool(data.get("enabled", True))
        state["preset"] = str(data.get("preset", "custom"))
        state["bass"] = max(-12.0, min(12.0, float(data.get("bass", 0.0))))
        state["mid"] = max(-12.0, min(12.0, float(data.get("mid", 0.0))))
        state["treble"] = max(-12.0, min(12.0, float(data.get("treble", 0.0))))
    except FileNotFoundError:
        pass
    except Exception as exc:
        log.warning("Failed reading EQ prefs %s: %s", prefs_path, exc)
    state["presets"] = EQ_PRESETS
    return state


def apply_eq_settings(
    bass=None,
    mid=None,
    treble=None,
    preset=None,
    enabled=None,
    prefs_path=EQ_PREFS_PATH,
    conf_path=EQ_CONF_PATH,
    restart_pw=False,
):
    cur = load_eq_state(prefs_path)
    if enabled is not None:
        cur["enabled"] = bool(enabled)
    if preset and preset in EQ_PRESETS:
        p = EQ_PRESETS[preset]
        cur["preset"] = preset
        cur["bass"], cur["mid"], cur["treble"] = p["bass"], p["mid"], p["treble"]
    else:
        if bass is not None:
            cur["bass"] = round(max(-12.0, min(12.0, float(bass))), 1)
            cur["preset"] = "custom"
        if mid is not None:
            cur["mid"] = round(max(-12.0, min(12.0, float(mid))), 1)
            cur["preset"] = "custom"
        if treble is not None:
            cur["treble"] = round(max(-12.0, min(12.0, float(treble))), 1)
            cur["preset"] = "custom"

    os.makedirs(os.path.dirname(prefs_path), exist_ok=True)
    tmp_p = f"{prefs_path}.tmp"
    with open(tmp_p, "w", encoding="utf-8") as fh:
        json.dump(
            {k: cur[k] for k in ("enabled", "preset", "bass", "mid", "treble")},
            fh,
            indent=2,
        )
    os.replace(tmp_p, prefs_path)

    b, m, t = (
        (cur["bass"], cur["mid"], cur["treble"])
        if cur["enabled"]
        else (0.0, 0.0, 0.0)
    )
    os.makedirs(os.path.dirname(conf_path), exist_ok=True)
    tmp_c = f"{conf_path}.tmp"
    with open(tmp_c, "w", encoding="utf-8") as fh:
        fh.write(render_pipewire_eq_conf(b, m, t))
    os.replace(tmp_c, conf_path)

    live_applied = False
    if shutil.which("pw-dump") and shutil.which("pw-cli"):
        try:
            out = subprocess.check_output(["pw-dump", "Node"], text=True, stderr=subprocess.DEVNULL, timeout=3)
            for obj in json.loads(out):
                nname = ((obj.get("info") or {}).get("props") or {}).get("node.name")
                if nname == "hifi_eq_sink":
                    params_json = json.dumps(
                        {
                            "params": [
                                "eq_bass_l:Gain", b, "eq_bass_r:Gain", b,
                                "eq_mid_l:Gain", m, "eq_mid_r:Gain", m,
                                "eq_treble_l:Gain", t, "eq_treble_r:Gain", t,
                            ]
                        }
                    )
                    res = subprocess.run(
                        ["pw-cli", "set-param", str(obj["id"]), "Props", params_json],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=3,
                    )
                    live_applied = res.returncode == 0
                    break
        except Exception:
            pass

    if restart_pw and shutil.which("systemctl"):
        subprocess.run(
            ["systemctl", "--user", "restart", "pipewire", "pipewire-pulse", "wireplumber"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
        )

    cur["live_applied"] = live_applied
    cur["presets"] = EQ_PRESETS
    return cur


class HeadlessBoardPlayer:
    """Fallback local audio player (cvlc over PipeWire) when Kodi is not running."""

    def __init__(self, sock_path=None, popen_fn=subprocess.Popen):
        if sock_path is None:
            runtime_dir = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
            sock_path = os.path.join(runtime_dir, "hifi-vlc.sock")
        self.sock_path = sock_path
        self.popen_fn = popen_fn
        self._proc = None
        self._lock = threading.Lock()

    def is_running(self):
        with self._lock:
            return self._proc is not None and self._proc.poll() is None and os.path.exists(self.sock_path)

    def _ensure_started(self):
        if self._proc is not None and self._proc.poll() is None and os.path.exists(self.sock_path):
            return
        if self.popen_fn is subprocess.Popen and not shutil.which("cvlc"):
            raise RuntimeError("cvlc not installed for headless playback")
        if os.path.exists(self.sock_path):
            try:
                os.unlink(self.sock_path)
            except OSError:
                pass
        env = os.environ.copy()
        if hasattr(os, "getuid"):
            env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
        self._proc = self.popen_fn(
            [
                "cvlc",
                "-I",
                "dummy",
                "--extraintf",
                "oldrc:dbus",
                "--rc-unix",
                self.sock_path,
                "--rc-fake-tty",
                "--no-video",
                "--aout=pulse",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
        )
        for _ in range(30):
            if os.path.exists(self.sock_path):
                return
            if self._proc.poll() is not None:
                raise RuntimeError(f"cvlc exited with code {self._proc.returncode}")
            time.sleep(0.1)
        raise RuntimeError("Timed out waiting for headless player socket")

    def _send_commands(self, commands):
        payload = "".join(f"{cmd}\n" for cmd in commands).encode("utf-8")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(2.0)
            sock.connect(self.sock_path)
            sock.sendall(payload)

    def _expand_target(self, target):
        if os.path.isdir(target):
            items = []
            for root_dir, dirs, files in os.walk(target):
                dirs.sort(key=str.lower)
                for fn in sorted(files, key=str.lower):
                    if fn.startswith("."):
                        continue
                    ext = os.path.splitext(fn)[1].lower()
                    if ext in STREAMABLE_AUDIO_EXTS:
                        items.append(os.path.join(root_dir, fn))
            return items
        return [target]

    def play_item(self, target, mode="replace"):
        items = self._expand_target(target)
        if not items:
            raise ValueError("No playable audio files found")
        with self._lock:
            self._ensure_started()
            cmds = []
            if mode == "replace":
                cmds.append("clear")
                cmds.append(f"add {items[0]}")
                for extra in items[1:]:
                    cmds.append(f"enqueue {extra}")
            else:
                for it in items:
                    cmds.append(f"enqueue {it}")
            self._send_commands(cmds)
        return len(items)

    def control(self, action):
        act_map = {
            "play_pause": ["pause"],
            "stop": ["stop", "clear"],
            "next": ["next"],
            "right": ["next"],
            "previous": ["prev"],
            "left": ["prev"],
            "vol_up": ["volup 1"],
            "up": ["volup 1"],
            "vol_down": ["voldown 1"],
            "down": ["voldown 1"],
        }
        cmds = act_map.get(action)
        if not cmds:
            return False
        with self._lock:
            if not (self._proc is not None and self._proc.poll() is None and os.path.exists(self.sock_path)):
                return False
            self._send_commands(cmds)
            return True


class SleepTimerManager:
    """In-memory sleep timer that pauses playback, releases audio lock, and optionally powers off amp."""

    def __init__(self, on_expire=None):
        self._lock = threading.Lock()
        self._target_ts = None
        self._turn_off_amp = True
        self._timer = None
        self._on_expire = on_expire

    def _fire(self, turn_off_amp):
        with self._lock:
            self._target_ts = None
            self._timer = None
        if self._on_expire is not None:
            try:
                self._on_expire(turn_off_amp)
            except Exception as exc:
                log.warning("Sleep timer expire callback failed: %s", exc)

    def set_timer(self, minutes, turn_off_amp=True):
        mins = float(minutes or 0)
        if mins < 0 or mins > 720:
            raise ValueError("Minutes must be between 0 and 720")
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            if mins <= 0:
                self._target_ts = None
                self._turn_off_amp = True
                return self._state_unlocked()
            delay = mins * 60.0
            self._target_ts = time.time() + delay
            self._turn_off_amp = bool(turn_off_amp)
            t = threading.Timer(delay, self._fire, args=(self._turn_off_amp,))
            t.daemon = True
            self._timer = t
            t.start()
            return self._state_unlocked()

    def _state_unlocked(self):
        if self._target_ts is None:
            return {"active": False, "remaining_sec": 0, "target_ts": None, "turn_off_amp": self._turn_off_amp}
        rem_f = self._target_ts - time.time()
        return {
            "active": rem_f > 0,
            "remaining_sec": max(0, int(round(rem_f))),
            "target_ts": self._target_ts,
            "turn_off_amp": self._turn_off_amp,
        }

    def get_state(self):
        with self._lock:
            return self._state_unlocked()

    def cancel(self):
        return self.set_timer(0)


def make_web_handler(
    arbiter_url=ARBITER_API_URL,
    smarthome_url=SMARTHOME_API_URL,
    grabber_url=GRABBER_API_URL,
    web_dir=None,
    display_bin=DISPLAY_MODE_BIN,
    kodi_url=KODI_RPC_URL,
    radio_dir=RADIO_DIR,
    music_dir=MUSIC_DIR,
    movies_dir=MOVIES_DIR,
    transmission_rpc_url=TRANSMISSION_RPC_URL,
    torrserver_url=TORRSERVER_URL,
    jackett_url=JACKETT_URL,
    lampa_dir=LAMPA_DIR,
    eq_prefs_path=EQ_PREFS_PATH,
    eq_conf_path=EQ_CONF_PATH,
    radio_stats_path=RADIO_STATS_PATH,
    health_path=HEALTH_STATE_PATH,
    backup_dir=BACKUP_DIR,
    monitor_source=MONITOR_SOURCE,
    popen_fn=subprocess.Popen,
    board_player=None,
    sleep_timer=None,
    torrent_client=None,
    api_token=RECEIVER_WEB_TOKEN,
):
    resolved_dir = web_dir or resolve_web_dir()
    required_token = (api_token or "").strip()
    local_player = board_player or HeadlessBoardPlayer(popen_fn=popen_fn)
    torrents = torrent_client or (dlna_mod.TransmissionClient(rpc_url=transmission_rpc_url) if dlna_mod is not None else None)
    torrserver = dlna_mod.TorrServerClient(base_url=torrserver_url) if dlna_mod is not None else None
    dlna_cache = {"ts": 0.0, "renderers": []}

    def _default_sleep_expire(turn_off_amp):
        try:
            local_player.control("stop")
        except Exception:
            pass
        try:
            kodi_rpc_call("Player.Stop", {"playerid": 0}, kodi_url=kodi_url, timeout=1.5)
        except Exception:
            pass
        forward_arbiter("/sources/control", "POST", {"action": "pause"}, arbiter_url=arbiter_url, timeout=2.0)
        forward_arbiter("/sources/release", "POST", {}, arbiter_url=arbiter_url, timeout=2.0)
        if turn_off_amp:
            forward_arbiter("/amp/power", "POST", {"on": False}, arbiter_url=smarthome_url, timeout=4.0)

    sleep_mgr = sleep_timer or SleepTimerManager(on_expire=_default_sleep_expire)

    class ReceiverWebHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def _send_json(self, code, payload, head_only=False):
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            if not head_only:
                self.wfile.write(raw)

        def _read_json(self):
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length <= 0:
                return {}
            body = self.rfile.read(length).decode("utf-8", errors="replace")
            return json.loads(body) if body.strip() else {}

        def _serve_html(self, filename, content_type="text/html; charset=utf-8", cache_control="no-store", head_only=False):
            html_path = os.path.join(resolved_dir, filename)
            try:
                with open(html_path, "rb") as fh:
                    raw = fh.read()
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Cache-Control", cache_control)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                if not head_only:
                    self.wfile.write(raw)
            except FileNotFoundError:
                self._send_json(404, {"error": f"UI not found at {html_path}"}, head_only=head_only)

        def _terminate_proc(self, proc):
            if proc is None:
                return
            try:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=1.5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=1.0)
            except Exception:
                pass
            for pipe in (getattr(proc, "stdout", None), getattr(proc, "stderr", None)):
                if pipe is not None:
                    try:
                        pipe.close()
                    except Exception:
                        pass

        def _stream_subprocess_audio(self, cmd, head_only=False, content_type="audio/mpeg"):
            if popen_fn is subprocess.Popen and not shutil.which(cmd[0]):
                self._send_json(503, {"ok": False, "error": f"{cmd[0]} not installed"}, head_only=head_only)
                return
            if head_only:
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Cache-Control", "no-store, no-cache")
                self.send_header("Accept-Ranges", "none")
                self.send_header("Connection", "close")
                self.end_headers()
                return

            env = os.environ.copy()
            if hasattr(os, "getuid"):
                env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")

            proc = None
            try:
                proc = popen_fn(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    bufsize=0,
                    env=env,
                )
                read_fn = getattr(proc.stdout, "read1", proc.stdout.read)
                first_chunk = read_fn(4096)
                if not first_chunk:
                    err_msg = ""
                    if proc.stderr is not None:
                        try:
                            err_msg = proc.stderr.read(400).decode("utf-8", errors="replace").strip()
                        except Exception:
                            err_msg = ""
                    self._send_json(
                        502,
                        {"ok": False, "error": err_msg or "Audio stream unavailable"},
                    )
                    return

                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Cache-Control", "no-store, no-cache")
                self.send_header("Accept-Ranges", "none")
                self.send_header("Connection", "close")
                self.end_headers()

                self.wfile.write(first_chunk)
                self.wfile.flush()
                while True:
                    chunk = read_fn(16384)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            except Exception as exc:
                log.warning("Stream subprocess error: %s", exc)
            finally:
                self._terminate_proc(proc)

        def _serve_audio_file(self, query_str, head_only=False):
            self._serve_media_file(music_dir, query_str, STREAMABLE_AUDIO_EXTS, AUDIO_CONTENT_TYPES, head_only=head_only)

        def _serve_movie_file(self, query_str, head_only=False):
            if dlna_mod is None:
                self._send_json(503, {"ok": False, "error": "DLNA module not available"}, head_only=head_only)
                return
            self._serve_media_file(movies_dir, query_str, dlna_mod.VIDEO_FILE_EXTS, dlna_mod.VIDEO_CONTENT_TYPES, head_only=head_only)

        def _serve_media_file(self, base_dir, query_str, allowed_exts, mime_map, head_only=False):
            params = urllib.parse.parse_qs(query_str)
            rel = (params.get("path") or [""])[0]
            try:
                _root, full_path, _norm = _safe_subpath(base_dir, rel)
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)}, head_only=head_only)
                return
            if not os.path.isfile(full_path):
                self._send_json(404, {"ok": False, "error": "Media file not found"}, head_only=head_only)
                return
            ext = os.path.splitext(full_path)[1].lower()
            if ext not in allowed_exts:
                self._send_json(400, {"ok": False, "error": "Unsupported media format"}, head_only=head_only)
                return

            total_size = os.path.getsize(full_path)
            ctype = mime_map[ext]
            range_hdr = self.headers.get("Range")
            try:
                byte_range = parse_byte_range(range_hdr, total_size)
            except ValueError:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{total_size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            if byte_range is not None:
                start, end = byte_range
                length = end - start + 1
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{end}/{total_size}")
            else:
                start, length = 0, total_size
                self.send_response(200)

            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Length", str(length))
            self.end_headers()
            if head_only or length <= 0:
                return

            try:
                with open(full_path, "rb") as fh:
                    fh.seek(start)
                    remaining = length
                    while remaining > 0:
                        chunk = fh.read(min(131072, remaining))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        remaining -= len(chunk)
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass

        def _serve_radio_stream(self, query_str, head_only=False):
            params = urllib.parse.parse_qs(query_str)
            url = (params.get("url") or [""])[0].strip()
            if not url:
                self._send_json(400, {"ok": False, "error": "Missing url parameter"}, head_only=head_only)
                return
            parsed = urllib.parse.urlparse(url)
            if parsed.scheme not in ("http", "https"):
                self._send_json(400, {"ok": False, "error": "Unsupported radio URL scheme"}, head_only=head_only)
                return
            stations = parse_radio_stations(radio_dir)
            by_url = {s["url"]: s for s in stations}
            if url not in by_url:
                self._send_json(403, {"ok": False, "error": "Radio station not configured"}, head_only=head_only)
                return
            if not head_only:
                record_radio_play(
                    url,
                    name=by_url[url].get("name", ""),
                    stats_path=radio_stats_path,
                    radio_dir=radio_dir,
                    debounce_sec=10.0,
                )
            self._stream_subprocess_audio(build_radio_stream_cmd(url), head_only=head_only)

        def _serve_live_stream(self, head_only=False):
            self._stream_subprocess_audio(build_live_stream_cmd(monitor_source), head_only=head_only)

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

        def do_HEAD(self):
            parts = self.path.split("?", 1)
            path = parts[0]
            query_str = parts[1] if len(parts) > 1 else ""
            if path == "/api/files/stream":
                self._serve_audio_file(query_str, head_only=True)
                return
            if path == "/api/movies/stream":
                self._serve_movie_file(query_str, head_only=True)
                return
            if path == "/api/radio/stream":
                self._serve_radio_stream(query_str, head_only=True)
                return
            if path == "/api/stream/live":
                self._serve_live_stream(head_only=True)
                return
            if path == "/health":
                self._send_json(200, {"ok": True}, head_only=True)
                return
            if path == "/i18n.js":
                self._serve_html("i18n.js", content_type="application/javascript; charset=utf-8", cache_control="no-cache", head_only=True)
                return
            self._send_json(404, {"error": "Not found"}, head_only=True)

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
            if path == "/i18n.js":
                self._serve_html("i18n.js", content_type="application/javascript; charset=utf-8", cache_control="no-cache")
                return
            if path == "/lampa":
                self.send_response(302)
                self.send_header("Location", "/lampa/")
                self.end_headers()
                return
            if path.startswith("/lampa/"):
                if not lampa_dir or not os.path.isdir(lampa_dir):
                    self._send_json(404, {"ok": False, "error": "Lampa UI not installed"})
                    return
                rel_asset = path[len("/lampa/"):] or "index.html"
                try:
                    _root, full_asset, _norm = _safe_subpath(lampa_dir, rel_asset)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                    return
                if os.path.isdir(full_asset):
                    full_asset = os.path.join(full_asset, "index.html")
                if not os.path.isfile(full_asset):
                    self._send_json(404, {"ok": False, "error": "Asset not found"})
                    return
                ctype, _enc = mimetypes.guess_type(full_asset)
                ctype = ctype or "application/octet-stream"
                if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
                    ctype = f"{ctype}; charset=utf-8"
                with open(full_asset, "rb") as fh:
                    raw = fh.read()
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Cache-Control", "public, max-age=3600")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return
            if path == "/api/movies/search":
                if dlna_mod is None:
                    self._send_json(503, {"ok": False, "error": "DLNA module not available"})
                    return
                params = urllib.parse.parse_qs(query_str)
                q = (params.get("q") or [""])[0].strip()
                if not q:
                    self._send_json(400, {"ok": False, "error": "Empty search query"})
                    return
                res = dlna_mod.search_jackett(q, jackett_url=jackett_url)
                self._send_json(200, res)
                return
            if path == "/api/artwork":
                self._serve_artwork(query_str)
                return
            if path == "/api/files/stream":
                self._serve_audio_file(query_str, head_only=False)
                return
            if path == "/api/movies/stream":
                self._serve_movie_file(query_str, head_only=False)
                return
            if path == "/api/movies":
                if dlna_mod is None:
                    self._send_json(503, {"ok": False, "error": "DLNA module not available"})
                    return
                params = urllib.parse.parse_qs(query_str)
                rel = (params.get("path") or [""])[0]
                try:
                    listing = dlna_mod.list_movies_dir(movies_dir, rel)
                    self._send_json(200, {"ok": True, **listing})
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                return
            if path == "/api/dlna/renderers":
                if dlna_mod is None:
                    self._send_json(503, {"ok": False, "error": "DLNA module not available"})
                    return
                params = urllib.parse.parse_qs(query_str)
                force = (params.get("refresh") or ["0"])[0] in ("1", "true", "yes")
                now_ts = time.time()
                if force or now_ts - dlna_cache["ts"] > 15.0:
                    dlna_cache["renderers"] = dlna_mod.discover_renderers(timeout=2.0)
                    dlna_cache["ts"] = now_ts
                self._send_json(200, {"ok": True, "renderers": dlna_cache["renderers"]})
                return
            if path == "/api/torrents":
                if torrents is None:
                    self._send_json(503, {"ok": False, "error": "Transmission client not available"})
                    return
                try:
                    self._send_json(200, {"ok": True, "available": True, "torrents": torrents.list_torrents()})
                except Exception as exc:
                    self._send_json(200, {"ok": True, "available": False, "torrents": [], "error": str(exc)})
                return
            if path == "/api/torrserver/list":
                if torrserver is None:
                    self._send_json(503, {"ok": False, "error": "TorrServer client not available"})
                    return
                try:
                    self._send_json(200, {"ok": True, "available": True, "url": torrserver.base_url, "items": torrserver.list_torrents()})
                except Exception as exc:
                    self._send_json(200, {"ok": True, "available": False, "url": torrserver.base_url, "items": [], "error": str(exc)})
                return
            if path == "/api/radio/stream":
                self._serve_radio_stream(query_str, head_only=False)
                return
            if path == "/api/stream/live":
                self._serve_live_stream(head_only=False)
                return
            if path == "/api/files/tracks":
                params = urllib.parse.parse_qs(query_str)
                rel = (params.get("path") or [""])[0]
                try:
                    tracks = collect_music_tracks(music_dir, rel)
                    self._send_json(200, {"ok": True, "path": rel, "tracks": tracks})
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                return
            if path == "/health":
                self._send_json(200, {"ok": True})
                return
            if path == "/api/wishlist":
                code, resp = forward_arbiter("/api/wishlist", method="GET", arbiter_url=grabber_url, timeout=4.0)
                self._send_json(code, resp)
                return
            if path == "/api/grabber/status":
                code, resp = forward_arbiter("/api/status", method="GET", arbiter_url=grabber_url, timeout=3.0)
                self._send_json(code, resp)
                return
            if path == "/api/sleep":
                self._send_json(200, {"ok": True, "sleep": sleep_mgr.get_state()})
                return
            if path == "/api/status":
                code, status = forward_arbiter("/status", method="GET", arbiter_url=arbiter_url)
                if code == 200:
                    status["display"] = get_display_status(display_bin)
                    status["smarthome"] = self._get_smarthome_status()
                    enrich_status_with_radio_metadata(status, radio_dir=radio_dir)
                    self._send_json(200, {"ok": True, "status": status})
                else:
                    self._send_json(code, status)
                return
            if path == "/api/smarthome/status":
                sh = self._get_smarthome_status()
                self._send_json(200, {"ok": True, "smarthome": sh})
                return
            if path == "/api/system":
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "system": collect_system_metrics(),
                        "services": get_services_status(),
                        "health": load_health_state(health_path),
                        "backups": get_backups_list(backup_dir),
                    },
                )
                return
            if path == "/api/services/logs":
                params = urllib.parse.parse_qs(query_str)
                svc = (params.get("service") or [""])[0].strip()
                lines_arg = (params.get("lines") or ["60"])[0]
                ok, msg, log_lines = get_service_logs(svc, lines=lines_arg)
                self._send_json(
                    200 if ok else 400,
                    {"ok": ok, "service": svc, "error": None if ok else msg, "lines": log_lines},
                )
                return
            if path == "/api/radio":
                stations = parse_radio_stations(radio_dir)
                enriched, favorites = enrich_radio_stations(
                    stations, stats_path=radio_stats_path, radio_dir=radio_dir
                )
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "radio_dir": radio_dir,
                        "stations": enriched,
                        "favorites": favorites,
                    },
                )
                return
            if path == "/api/radio/nowplaying":
                params = urllib.parse.parse_qs(query_str)
                url = (params.get("url") or [""])[0].strip()
                if not url:
                    self._send_json(400, {"ok": False, "error": "Missing url parameter"})
                    return
                parsed_u = urllib.parse.urlparse(url)
                if parsed_u.scheme not in ("http", "https"):
                    self._send_json(400, {"ok": False, "error": "Unsupported radio URL scheme"})
                    return
                allowed = {s["url"] for s in parse_radio_stations(radio_dir)}
                if url not in allowed:
                    self._send_json(403, {"ok": False, "error": "Radio station not configured"})
                    return
                info = get_radio_now_playing(url, radio_dir=radio_dir, nonblocking=False)
                self._send_json(200, {"ok": True, **info})
                return
            if path == "/api/files":
                params = urllib.parse.parse_qs(query_str)
                rel = (params.get("path") or [""])[0]
                try:
                    listing = list_music_dir(music_dir, rel)
                    self._send_json(200, {"ok": True, **listing})
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                return
            if path == "/api/eq":
                self._send_json(200, {"ok": True, "eq": load_eq_state(eq_prefs_path)})
                return
            if path == "/api/qr":
                params = urllib.parse.parse_qs(query_str)
                text = (params.get("text") or [""])[0]
                if not text:
                    self._send_json(400, {"ok": False, "error": "Missing text parameter"})
                    return
                try:
                    svg = render_qr_svg(text).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "image/svg+xml; charset=utf-8")
                    self.send_header("Cache-Control", "max-age=300")
                    self.send_header("Content-Length", str(len(svg)))
                    self.end_headers()
                    self.wfile.write(svg)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                return
            self._send_json(404, {"error": "Not found"})

        def _is_authorized(self):
            if not required_token:
                return True
            auth = (self.headers.get("Authorization") or "").strip()
            candidate = ""
            if auth.lower().startswith("bearer "):
                candidate = auth[7:].strip()
            if not candidate:
                candidate = (self.headers.get("X-API-Token") or "").strip()
            if not candidate:
                qs = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                candidate = (qs.get("token") or [""])[0].strip()
            return bool(candidate) and hmac.compare_digest(candidate, required_token)

        def do_POST(self):
            path = self.path.split("?", 1)[0]
            if not self._is_authorized():
                self._send_json(401, {"ok": False, "error": "Unauthorized"})
                return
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
                    enrich_status_with_radio_metadata(resp["status"], radio_dir=radio_dir)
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

            if path in ("/api/wishlist/add", "/api/wishlist/retry", "/api/wishlist/delete"):
                code, resp = forward_arbiter(
                    path,
                    method="POST",
                    payload=body,
                    arbiter_url=grabber_url,
                    timeout=6.0,
                )
                self._send_json(code, resp)
                return

            if path == "/api/sleep":
                try:
                    st = sleep_mgr.set_timer(
                        minutes=body.get("minutes", 0),
                        turn_off_amp=bool(body.get("turn_off_amp", True)),
                    )
                    self._send_json(200, {"ok": True, "sleep": st})
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                return

            if path == "/api/dlna/cast":
                if dlna_mod is None:
                    self._send_json(503, {"ok": False, "error": "DLNA module not available"})
                    return
                control_url = str(body.get("control_url", "")).strip()
                if not control_url:
                    self._send_json(400, {"ok": False, "error": "Missing DLNA control_url"})
                    return
                media_url = str(body.get("media_url", "")).strip()
                title = str(body.get("title", "")).strip()
                mime_type = str(body.get("mime", "")).strip()
                if not media_url:
                    rel = str(body.get("path", "")).strip()
                    if not rel:
                        self._send_json(400, {"ok": False, "error": "Missing movie path or media_url"})
                        return
                    try:
                        _root, full_path, norm_rel = _safe_subpath(movies_dir, rel)
                    except ValueError as exc:
                        self._send_json(400, {"ok": False, "error": str(exc)})
                        return
                    if not os.path.isfile(full_path):
                        self._send_json(404, {"ok": False, "error": "Movie file not found"})
                        return
                    target_host = urllib.parse.urlparse(control_url).hostname or ""
                    local_ip = dlna_mod.get_local_ip_for_target(target_host, fallback="127.0.0.1")
                    port = self.server.server_address[1]
                    quoted = urllib.parse.quote(norm_rel)
                    media_url = f"http://{local_ip}:{port}/api/movies/stream?path={quoted}"
                    title = title or os.path.splitext(os.path.basename(full_path))[0]
                    mime_type = mime_type or dlna_mod.video_mime_type(full_path)
                try:
                    res = dlna_mod.cast_media(control_url, media_url, title=title, mime_type=mime_type or "video/mp4")
                    self._send_json(200, res)
                except Exception as exc:
                    self._send_json(502, {"ok": False, "error": f"DLNA cast error: {exc}"})
                return

            if path == "/api/dlna/control":
                if dlna_mod is None:
                    self._send_json(503, {"ok": False, "error": "DLNA module not available"})
                    return
                control_url = str(body.get("control_url", "")).strip()
                action = str(body.get("action", "")).strip()
                position = str(body.get("position", "")).strip()
                try:
                    res = dlna_mod.control_renderer(control_url, action, position=position)
                    self._send_json(200, res)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(502, {"ok": False, "error": f"DLNA control error: {exc}"})
                return

            if path == "/api/torrserver/cast":
                if dlna_mod is None or torrserver is None:
                    self._send_json(503, {"ok": False, "error": "TorrServer/DLNA module not available"})
                    return
                control_url = str(body.get("control_url", "")).strip()
                if not control_url:
                    self._send_json(400, {"ok": False, "error": "Missing DLNA control_url"})
                    return
                stream_url = str(body.get("stream_url", "")).strip()
                title = str(body.get("title", "")).strip()
                mime = str(body.get("mime", "")).strip()
                try:
                    if not stream_url:
                        uri = str(body.get("uri", "")).strip()
                        prep = torrserver.resolve_and_prepare(uri, title=title)
                        stream_url = prep["stream_url"]
                        title = prep["title"]
                        mime = prep["mime"]
                    res = dlna_mod.cast_media(control_url, stream_url, title=title or "TorrServer", mime_type=mime or "video/x-matroska")
                    self._send_json(200, {**res, "stream_url": stream_url, "source": "torrserver"})
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(502, {"ok": False, "error": f"TorrServer cast error: {exc}"})
                return

            if path == "/api/torrents/add":
                if torrents is None:
                    self._send_json(503, {"ok": False, "error": "Transmission client not available"})
                    return
                uri = str(body.get("uri", "")).strip()
                try:
                    os.makedirs(movies_dir, exist_ok=True)
                    res = torrents.add_torrent(uri, download_dir=movies_dir)
                    self._send_json(200, res)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(502, {"ok": False, "error": f"Transmission error: {exc}"})
                return

            if path == "/api/torrents/action":
                if torrents is None:
                    self._send_json(503, {"ok": False, "error": "Transmission client not available"})
                    return
                try:
                    res = torrents.action(body.get("id"), str(body.get("action", "")))
                    self._send_json(200, res)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(502, {"ok": False, "error": f"Transmission error: {exc}"})
                return

            if path == "/api/backup/run":
                if hb_mod is None:
                    self._send_json(503, {"ok": False, "error": "Backup module not available"})
                    return
                try:
                    keep = max(1, min(60, int(body.get("keep", 14) or 14)))
                    b_res = hb_mod.create_backup(backup_dir=backup_dir, keep=keep)
                    self._send_json(
                        200,
                        {"ok": True, "backup": b_res, "backups": get_backups_list(backup_dir)},
                    )
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/services/restart":
                svc = str(body.get("service", "")).strip()
                ok, msg = restart_user_service(svc)
                self._send_json(
                    200 if ok else 400,
                    {"ok": ok, "service": svc, "message": msg, "services": get_services_status()},
                )
                return

            if path == "/api/kodi/rpc":
                action = str(body.get("action", "")).strip()
                if action not in KODI_ACTION_MAP:
                    self._send_json(400, {"ok": False, "error": f"Unsupported Kodi action: {action}"})
                    return
                method, params = KODI_ACTION_MAP[action]
                try:
                    res = kodi_rpc_call(method, params=params, kodi_url=kodi_url)
                    self._send_json(200, {"ok": True, "result": res.get("result"), "backend": "kodi"})
                except Exception as exc:
                    if local_player.control(action):
                        self._send_json(200, {"ok": True, "result": "OK", "backend": "vlc"})
                    else:
                        self._send_json(502, {"ok": False, "error": f"Kodi RPC error: {exc}"})
                return

            if path == "/api/radio/play":
                url = str(body.get("url", "")).strip()
                if not url:
                    self._send_json(400, {"ok": False, "error": "Missing station URL"})
                    return
                parsed_u = urllib.parse.urlparse(url)
                if parsed_u.scheme not in ("http", "https", "rtsp", "rtmp") and not os.path.isfile(url):
                    self._send_json(400, {"ok": False, "error": "Invalid radio URL"})
                    return
                forward_arbiter("/sources/select", "POST", {"source": "kodi"}, arbiter_url=arbiter_url, timeout=3.0)
                backend = "kodi"
                result_val = None
                try:
                    res = kodi_rpc_call("Player.Open", {"item": {"file": url}}, kodi_url=kodi_url)
                    result_val = res.get("result")
                except Exception as exc:
                    try:
                        local_player.play_item(url, mode="replace")
                        backend = "vlc"
                        result_val = "OK"
                    except Exception as vlc_exc:
                        self._send_json(502, {"ok": False, "error": f"Player error: {vlc_exc} (Kodi: {exc})"})
                        return
                record_radio_play(
                    url,
                    name=str(body.get("name", "")).strip(),
                    stats_path=radio_stats_path,
                    radio_dir=radio_dir,
                )
                self._send_json(200, {"ok": True, "result": result_val, "backend": backend})
                return

            if path == "/api/files/play":
                rel = str(body.get("path", "")).strip()
                mode = str(body.get("mode", "replace")).strip()
                if mode not in ("replace", "queue"):
                    self._send_json(400, {"ok": False, "error": "Unsupported mode"})
                    return
                try:
                    _root, full_path, _norm = _safe_subpath(music_dir, rel)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                    return
                if not os.path.exists(full_path):
                    self._send_json(404, {"ok": False, "error": "File or folder not found"})
                    return
                item = {"directory": full_path} if os.path.isdir(full_path) else {"file": full_path}
                if mode == "replace":
                    forward_arbiter("/sources/select", "POST", {"source": "kodi"}, arbiter_url=arbiter_url, timeout=3.0)
                    method = "Player.Open"
                    params = {"item": item}
                else:
                    method = "Playlist.Add"
                    params = {"playlistid": 0, "item": item}
                try:
                    res = kodi_rpc_call(method, params=params, kodi_url=kodi_url)
                    self._send_json(200, {"ok": True, "result": res.get("result"), "mode": mode, "backend": "kodi"})
                except Exception as exc:
                    try:
                        count = local_player.play_item(full_path, mode=mode)
                        self._send_json(200, {"ok": True, "result": "OK", "mode": mode, "backend": "vlc", "count": count})
                    except Exception as vlc_exc:
                        self._send_json(502, {"ok": False, "error": f"Player error: {vlc_exc} (Kodi: {exc})"})
                return

            if path == "/api/eq":
                try:
                    eq_state = apply_eq_settings(
                        bass=body.get("bass"),
                        mid=body.get("mid"),
                        treble=body.get("treble"),
                        preset=body.get("preset"),
                        enabled=body.get("enabled"),
                        prefs_path=eq_prefs_path,
                        conf_path=eq_conf_path,
                        restart_pw=bool(body.get("restart_pw", False)),
                    )
                    self._send_json(200, {"ok": True, "eq": eq_state})
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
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
    grabber_url=GRABBER_API_URL,
    web_dir=None,
    display_bin=DISPLAY_MODE_BIN,
    kodi_url=KODI_RPC_URL,
    radio_dir=RADIO_DIR,
    music_dir=MUSIC_DIR,
    movies_dir=MOVIES_DIR,
    transmission_rpc_url=TRANSMISSION_RPC_URL,
    torrserver_url=TORRSERVER_URL,
    jackett_url=JACKETT_URL,
    lampa_dir=LAMPA_DIR,
    eq_prefs_path=EQ_PREFS_PATH,
    eq_conf_path=EQ_CONF_PATH,
    radio_stats_path=RADIO_STATS_PATH,
    health_path=HEALTH_STATE_PATH,
    backup_dir=BACKUP_DIR,
    monitor_source=MONITOR_SOURCE,
    popen_fn=subprocess.Popen,
    board_player=None,
    sleep_timer=None,
    torrent_client=None,
    api_token=RECEIVER_WEB_TOKEN,
):
    handler = make_web_handler(
        arbiter_url=arbiter_url,
        smarthome_url=smarthome_url,
        grabber_url=grabber_url,
        web_dir=web_dir,
        display_bin=display_bin,
        kodi_url=kodi_url,
        radio_dir=radio_dir,
        music_dir=music_dir,
        movies_dir=movies_dir,
        transmission_rpc_url=transmission_rpc_url,
        torrserver_url=torrserver_url,
        jackett_url=jackett_url,
        lampa_dir=lampa_dir,
        eq_prefs_path=eq_prefs_path,
        eq_conf_path=eq_conf_path,
        radio_stats_path=radio_stats_path,
        health_path=health_path,
        backup_dir=backup_dir,
        monitor_source=monitor_source,
        popen_fn=popen_fn,
        board_player=board_player,
        sleep_timer=sleep_timer,
        torrent_client=torrent_client,
        api_token=api_token,
    )
    srv = ThreadingHTTPServer((host, port), handler)
    srv.daemon_threads = True
    return srv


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
