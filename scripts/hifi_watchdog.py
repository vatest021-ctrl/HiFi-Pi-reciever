#!/usr/bin/env python3
"""Health watchdog for HiFi-Receiver: checks services, NVMe, CPU temp, RAM, and optional Telegram alerts."""

import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

WATCHED_SERVICES = (
    "pipewire",
    "pipewire-pulse",
    "wireplumber",
    "audio-arbiter",
    "receiver-web",
    "smarthome-bridge",
    "navidrome",
    "music-grabber",
    "shairport-sync",
    "go-librespot",
    "gmediarender",
)

TEMP_WARN_C = 75.0
NVME_MIN_FREE_GB = 15.0
RAM_MIN_AVAIL_MB = 150
RESTART_COOLDOWN_SEC = 600
ALERT_COOLDOWN_SEC = 1800


def default_state_path() -> Path:
    env_p = os.environ.get("HIFI_HEALTH_PATH")
    if env_p:
        return Path(env_p)
    return Path.home() / ".local" / "state" / "hifi-receiver" / "health.json"


def default_config_path() -> Path:
    env_p = os.environ.get("HIFI_WATCHDOG_CONFIG")
    if env_p:
        return Path(env_p)
    return Path.home() / ".config" / "hifi-receiver" / "watchdog.json"


def load_json(path: Path, default: dict) -> dict:
    if not path.is_file():
        return dict(default)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else dict(default)
    except Exception:
        return dict(default)


def save_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def read_cpu_temp_c() -> Optional[float]:
    for z in ("/sys/class/thermal/thermal_zone0/temp", "/sys/class/thermal/thermal_zone1/temp"):
        p = Path(z)
        if p.is_file():
            try:
                raw = float(p.read_text(encoding="utf-8").strip())
                return round(raw / 1000.0 if raw > 200 else raw, 1)
            except Exception:
                pass
    return None


def read_ram_avail_mb() -> Optional[int]:
    meminfo = Path("/proc/meminfo")
    if not meminfo.is_file():
        return None
    try:
        for line in meminfo.read_text(encoding="utf-8").splitlines():
            if line.startswith("MemAvailable:"):
                kb = int(line.split()[1])
                return kb // 1024
    except Exception:
        pass
    return None


def default_net_check() -> Tuple[bool, str]:
    wlan = Path("/sys/class/net/wlan0")
    eth_carrier = Path("/sys/class/net/end0/carrier")
    has_eth = False
    if eth_carrier.is_file():
        try:
            has_eth = eth_carrier.read_text(encoding="utf-8").strip() == "1"
        except Exception:
            has_eth = False
    if has_eth:
        return True, "end0"
    if wlan.is_dir():
        oper = wlan / "operstate"
        try:
            state = oper.read_text(encoding="utf-8").strip().lower() if oper.is_file() else "unknown"
        except Exception:
            state = "unknown"
        if state in ("up", "unknown", "dormant"):
            return True, f"wlan0 ({state})"
        return False, f"wlan0 is {state}"
    return False, "wlan0 missing (SDIO mmc2 error?)"


def default_nvme_check(nvme_path: str = "/mnt/nvme") -> Tuple[bool, Optional[float]]:
    if not os.path.isdir(nvme_path):
        return False, None
    mounted = os.path.ismount(nvme_path)
    if not mounted:
        return False, None
    try:
        free_gb = round(shutil.disk_usage(nvme_path).free / (1024 ** 3), 1)
        return True, free_gb
    except Exception:
        return False, None


def default_is_active(service: str) -> str:
    if not shutil.which("systemctl"):
        return "unknown"
    try:
        res = subprocess.run(
            ["systemctl", "--user", "is-active", f"{service}.service"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=3,
        )
        return res.stdout.strip() or ("active" if res.returncode == 0 else "inactive")
    except Exception:
        return "unknown"


def default_restart_service(service: str) -> bool:
    if not shutil.which("systemctl"):
        return False
    try:
        res = subprocess.run(
            ["systemctl", "--user", "restart", f"{service}.service"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15,
        )
        return res.returncode == 0
    except Exception:
        return False


def default_send_telegram(token: str, chat_id: str, message: str) -> bool:
    if not token or not chat_id:
        return False
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = urllib.parse.urlencode({"chat_id": chat_id, "text": message}).encode("utf-8")
    req = urllib.request.Request(url, data=payload, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            return 200 <= resp.status < 300
    except Exception:
        return False


def run_check(
    *,
    state_path: Optional[Path] = None,
    config_path: Optional[Path] = None,
    services: Tuple[str, ...] = WATCHED_SERVICES,
    now_ts: Optional[float] = None,
    is_active_fn: Callable[[str], str] = default_is_active,
    restart_fn: Callable[[str], bool] = default_restart_service,
    temp_fn: Callable[[], Optional[float]] = read_cpu_temp_c,
    ram_fn: Callable[[], Optional[int]] = read_ram_avail_mb,
    nvme_fn: Callable[[], Tuple[bool, Optional[float]]] = default_nvme_check,
    net_fn: Callable[[], Tuple[bool, str]] = default_net_check,
    notify_fn: Callable[[str, str, str], bool] = default_send_telegram,
    auto_restart: bool = True,
) -> Dict:
    st_path = Path(state_path) if state_path is not None else default_state_path()
    cfg_path = Path(config_path) if config_path is not None else default_config_path()
    now = time.time() if now_ts is None else now_ts

    prev = load_json(st_path, {"events": [], "last_restarts": {}, "last_alerts": {}})
    cfg = load_json(
        cfg_path,
        {
            "temp_warn_c": TEMP_WARN_C,
            "nvme_min_free_gb": NVME_MIN_FREE_GB,
            "ram_min_avail_mb": RAM_MIN_AVAIL_MB,
            "telegram_bot_token": "",
            "telegram_chat_id": "",
        },
    )

    last_restarts: Dict[str, float] = dict(prev.get("last_restarts") or {})
    last_alerts: Dict[str, float] = dict(prev.get("last_alerts") or {})
    events: List[dict] = list(prev.get("events") or [])
    alerts: List[dict] = []
    svc_states: Dict[str, str] = {}
    restarted: List[str] = []

    def add_alert(key: str, level: str, msg: str) -> None:
        alerts.append({"key": key, "level": level, "message": msg})
        if key not in last_alerts or now - float(last_alerts[key]) >= ALERT_COOLDOWN_SEC:
            last_alerts[key] = now
            events.insert(
                0,
                {
                    "ts": int(now),
                    "time": dt.datetime.fromtimestamp(now).strftime("%Y-%m-%d %H:%M:%S"),
                    "level": level,
                    "message": msg,
                },
            )
            tok = str(cfg.get("telegram_bot_token") or "").strip()
            cid = str(cfg.get("telegram_chat_id") or "").strip()
            if tok and cid:
                notify_fn(tok, cid, f"[HiFi-Receiver] {msg}")

    for svc in services:
        st = is_active_fn(svc)
        svc_states[svc] = st
        if st in ("active", "activating", "reloading", "unknown"):
            continue
        if auto_restart and (svc not in last_restarts or now - float(last_restarts[svc]) >= RESTART_COOLDOWN_SEC):
            ok = restart_fn(svc)
            last_restarts[svc] = now
            if ok:
                restarted.append(svc)
                svc_states[svc] = "restarted"
                add_alert(f"svc:{svc}", "warn", f"Сервис {svc} был {st} — перезапущен автоматически")
            else:
                add_alert(f"svc:{svc}", "error", f"Сервис {svc} ({st}) не удалось перезапустить")
        else:
            add_alert(f"svc:{svc}", "error", f"Сервис {svc} не активен ({st})")

    nvme_ok, nvme_free = nvme_fn()
    nvme_min = float(cfg.get("nvme_min_free_gb") or NVME_MIN_FREE_GB)
    if not nvme_ok:
        add_alert("nvme:unmounted", "error", "NVMe (/mnt/nvme) не примонтирован или недоступен")
    elif nvme_free is not None and nvme_free < nvme_min:
        add_alert("nvme:low", "warn", f"Мало места на NVMe: {nvme_free} ГБ (порог {nvme_min} ГБ)")

    temp_c = temp_fn()
    temp_warn = float(cfg.get("temp_warn_c") or TEMP_WARN_C)
    if temp_c is not None and temp_c >= temp_warn:
        add_alert("cpu:temp", "warn", f"Высокая температура CPU: {temp_c} °C")

    ram_avail = ram_fn()
    ram_min = int(cfg.get("ram_min_avail_mb") or RAM_MIN_AVAIL_MB)
    if ram_avail is not None and ram_avail < ram_min:
        add_alert("ram:low", "warn", f"Мало свободной RAM: {ram_avail} МБ (порог {ram_min} МБ)")

    net_ok, net_detail = net_fn()
    if not net_ok:
        add_alert("net:down", "error", f"Сеть недоступна: {net_detail}")

    overall = "ok"
    if any(a["level"] == "error" for a in alerts):
        overall = "error"
    elif alerts:
        overall = "warn"

    state = {
        "ok": overall == "ok",
        "status": overall,
        "checked_at": int(now),
        "checked_time": dt.datetime.fromtimestamp(now).strftime("%Y-%m-%d %H:%M:%S"),
        "cpu_temp_c": temp_c,
        "ram_avail_mb": ram_avail,
        "nvme_mounted": nvme_ok,
        "nvme_free_gb": nvme_free,
        "net_ok": net_ok,
        "net_detail": net_detail,
        "services": svc_states,
        "restarted": restarted,
        "alerts": alerts,
        "events": events[:20],
        "telegram_configured": bool(cfg.get("telegram_bot_token") and cfg.get("telegram_chat_id")),
        "last_restarts": last_restarts,
        "last_alerts": last_alerts,
    }
    save_json(st_path, state)
    return state


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="HiFi-Receiver health watchdog.")
    parser.add_argument("--no-restart", action="store_true", help="Do not auto-restart failed services")
    parser.add_argument("--json", action="store_true", help="Print status as JSON")
    args = parser.parse_args(argv)

    res = run_check(auto_restart=not args.no_restart)
    if args.json:
        print(json.dumps(res, ensure_ascii=False))
    else:
        print(f"Health: {res['status']} ({res['checked_time']}) · alerts={len(res['alerts'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
