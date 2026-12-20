#!/usr/bin/env python3
"""Scan /mnt/nvme/Music for corrupt/unreadable audio files using ffprobe.

Optionally quarantines broken files to /mnt/nvme/.broken-music/ and requeues them
into music-grabber's auto-search wishlist (:8090/api/wishlist/add).
"""

import argparse
import concurrent.futures
import json
import os
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

AUDIO_EXTS = {".mp3", ".m4a", ".opus", ".flac", ".ogg", ".wav", ".aac", ".wma"}
MIN_VALID_BYTES = 1024


def default_music_root() -> Path:
    env_p = os.environ.get("HIFI_MUSIC_ROOT")
    if env_p:
        return Path(env_p)
    return Path("/mnt/nvme/Music")


def default_quarantine_dir() -> Path:
    env_p = os.environ.get("HIFI_QUARANTINE_DIR")
    if env_p:
        return Path(env_p)
    return Path("/mnt/nvme/.broken-music")


def probe_audio_file(path: Path, timeout: float = 8.0) -> Tuple[bool, str]:
    try:
        st = path.stat()
    except OSError as exc:
        return False, f"stat error: {exc}"
    if st.st_size < MIN_VALID_BYTES:
        return False, f"too small ({st.st_size} bytes)"

    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return True, "ffprobe not available"

    try:
        res = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-select_streams",
                "a:0",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return False, "ffprobe timeout"
    except Exception as exc:
        return False, f"ffprobe error: {exc}"

    if res.returncode != 0:
        err = (res.stderr or "").strip().splitlines()
        return False, err[-1][:160] if err else f"ffprobe exit {res.returncode}"

    raw_dur = (res.stdout or "").strip()
    try:
        dur = float(raw_dur)
        if dur <= 0.0:
            return False, f"invalid duration ({raw_dur})"
    except ValueError:
        return False, f"missing duration ({raw_dur or 'empty'})"
    return True, "ok"


def _default_requeue(query: str, grabber_url: str = "http://127.0.0.1:8090") -> bool:
    req = urllib.request.Request(
        f"{grabber_url.rstrip('/')}/api/wishlist/add",
        data=json.dumps({"query": query, "source_name": "Автопочинка"}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            return 200 <= resp.status < 300
    except Exception:
        return False


def scan_music_library(
    music_root: Optional[Path] = None,
    *,
    quarantine: bool = False,
    quarantine_dir: Optional[Path] = None,
    requeue: bool = False,
    grabber_url: str = "http://127.0.0.1:8090",
    probe_fn: Callable[[Path], Tuple[bool, str]] = probe_audio_file,
    requeue_fn: Callable[[str, str], bool] = _default_requeue,
    workers: int = 2,
    progress_cb: Optional[Callable[[int, int, int], None]] = None,
) -> Dict:
    root = Path(music_root) if music_root is not None else default_music_root()
    qdir = Path(quarantine_dir) if quarantine_dir is not None else default_quarantine_dir()
    if not root.is_dir():
        return {"ok": False, "error": f"Music root not found: {root}", "checked": 0, "total": 0, "broken": []}

    files: List[Path] = []
    for cur_dir, dirs, fnames in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for fn in sorted(fnames):
            if fn.startswith("."):
                continue
            p = Path(cur_dir) / fn
            if p.suffix.lower() in AUDIO_EXTS:
                files.append(p)

    total = len(files)
    checked = 0
    broken: List[Dict] = []

    def check_one(p: Path) -> Tuple[Path, bool, str]:
        ok, reason = probe_fn(p)
        return p, ok, reason

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(4, workers))) as pool:
        for p, ok, reason in pool.map(check_one, files):
            checked += 1
            if not ok:
                try:
                    rel = str(p.relative_to(root))
                except ValueError:
                    rel = p.name
                entry = {"path": str(p), "rel_path": rel, "reason": reason, "quarantined": False, "requeued": False}
                if quarantine:
                    dst = qdir / rel
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(p), str(dst))
                    entry["quarantined"] = True
                    entry["quarantine_path"] = str(dst)
                if requeue:
                    query = p.stem.strip()
                    if query:
                        entry["requeued"] = bool(requeue_fn(query, grabber_url))
                broken.append(entry)
            if progress_cb and (checked % 10 == 0 or checked == total or not ok):
                progress_cb(checked, total, len(broken))

    return {
        "ok": True,
        "music_root": str(root),
        "total": total,
        "checked": checked,
        "broken_count": len(broken),
        "broken": broken,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Audit music library for corrupt audio files.")
    parser.add_argument("--music-root", default=None, help="Path to Music folder")
    parser.add_argument("--quarantine", action="store_true", help="Move corrupt files to /mnt/nvme/.broken-music")
    parser.add_argument("--requeue", action="store_true", help="Send corrupt tracks to music-grabber wishlist")
    parser.add_argument("--grabber-url", default="http://127.0.0.1:8090", help="music-grabber base URL")
    parser.add_argument("--workers", type=int, default=2, help="Parallel ffprobe workers")
    parser.add_argument("--json", action="store_true", help="Print JSON output")
    args = parser.parse_args(argv)

    res = scan_music_library(
        music_root=Path(args.music_root) if args.music_root else None,
        quarantine=args.quarantine,
        requeue=args.requeue,
        grabber_url=args.grabber_url,
        workers=args.workers,
    )
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        if not res.get("ok"):
            print(f"ERROR: {res.get('error')}", file=sys.stderr)
            return 1
        print(f"Checked {res['checked']}/{res['total']} files · broken: {res['broken_count']}")
        for item in res["broken"]:
            flags = []
            if item["quarantined"]:
                flags.append("quarantined")
            if item["requeued"]:
                flags.append("requeued")
            suffix = f" [{' '.join(flags)}]" if flags else ""
            print(f" - {item['rel_path']}: {item['reason']}{suffix}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
