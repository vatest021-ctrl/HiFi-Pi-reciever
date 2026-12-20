#!/usr/bin/env python3
"""Create rotated backups of HiFi-Receiver configs, state, wishlist, and Navidrome SQLite DB."""

import argparse
import datetime as dt
import io
import json
import os
import shutil
import sqlite3
import sys
import tarfile
import tempfile
from pathlib import Path
from typing import Dict, List, Optional

BACKUP_PREFIX = "hifi-backup-"
BACKUP_SUFFIX = ".tar.gz"


def default_backup_dir() -> Path:
    env_dir = os.environ.get("HIFI_BACKUP_DIR")
    if env_dir:
        return Path(env_dir)
    if Path("/mnt/nvme").is_dir():
        return Path("/mnt/nvme/.backups")
    return Path.home() / ".local" / "state" / "hifi-receiver" / "backups"


def default_sources() -> List[Path]:
    home = Path.home()
    return [
        home / ".config" / "pipewire",
        home / ".config" / "wireplumber",
        home / ".config" / "hifi-receiver",
        home / ".config" / "go-librespot",
        home / ".config" / "music-grabber" / "wishlist.json",
        home / ".config" / "music-grabber" / "config.json",
        home / ".local" / "state" / "hifi-receiver",
    ]


def default_navidrome_db() -> Path:
    env_db = os.environ.get("HIFI_NAVIDROME_DB")
    if env_db:
        return Path(env_db)
    return Path("/mnt/nvme/.navidrome/navidrome.db")


def _backup_sqlite(src_db: Path, dst_db: Path) -> bool:
    if not src_db.is_file():
        return False
    dst_db.parent.mkdir(parents=True, exist_ok=True)
    src_conn = sqlite3.connect(f"file:{src_db}?mode=ro", uri=True, timeout=10.0)
    try:
        dst_conn = sqlite3.connect(str(dst_db))
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
    finally:
        src_conn.close()
    return True


def list_backups(backup_dir: Optional[Path] = None, limit: int = 20) -> List[Dict]:
    bdir = Path(backup_dir) if backup_dir is not None else default_backup_dir()
    if not bdir.is_dir():
        return []
    files = sorted(
        (p for p in bdir.iterdir() if p.is_file() and p.name.startswith(BACKUP_PREFIX) and p.name.endswith(BACKUP_SUFFIX)),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    out = []
    for p in files[:limit]:
        st = p.stat()
        out.append(
            {
                "name": p.name,
                "size_mb": round(st.st_size / (1024 * 1024), 2),
                "size_bytes": st.st_size,
                "mtime": int(st.st_mtime),
            }
        )
    return out


def prune_backups(backup_dir: Path, keep: int = 14) -> List[str]:
    if keep < 1 or not backup_dir.is_dir():
        return []
    files = sorted(
        (p for p in backup_dir.iterdir() if p.is_file() and p.name.startswith(BACKUP_PREFIX) and p.name.endswith(BACKUP_SUFFIX)),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    removed = []
    for old in files[keep:]:
        try:
            old.unlink()
            removed.append(old.name)
        except OSError:
            pass
    return removed


def create_backup(
    backup_dir: Optional[Path] = None,
    sources: Optional[List[Path]] = None,
    navidrome_db: Optional[Path] = None,
    keep: int = 14,
) -> Dict:
    bdir = Path(backup_dir) if backup_dir is not None else default_backup_dir()
    bdir.mkdir(parents=True, exist_ok=True)
    src_list = sources if sources is not None else default_sources()
    nd_db = Path(navidrome_db) if navidrome_db is not None else default_navidrome_db()

    ts = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    archive_path = bdir / f"{BACKUP_PREFIX}{ts}{BACKUP_SUFFIX}"
    tmp_archive = bdir / f".tmp-{BACKUP_PREFIX}{ts}{BACKUP_SUFFIX}"

    included: List[str] = []
    home = Path.home()

    with tempfile.TemporaryDirectory(prefix="hifi-bkp-") as tmpdir:
        tmp_root = Path(tmpdir)
        nd_snapshot = tmp_root / "navidrome.db"
        nd_ok = False
        try:
            nd_ok = _backup_sqlite(nd_db, nd_snapshot)
        except Exception as exc:
            print(f"WARN: failed to snapshot Navidrome DB: {exc}", file=sys.stderr)

        with tarfile.open(tmp_archive, "w:gz") as tar:
            for src in src_list:
                p = Path(src)
                if not p.exists():
                    continue
                try:
                    arcname = str(Path("home") / p.relative_to(home))
                except ValueError:
                    arcname = str(Path("external") / p.name)
                if "backups" in p.parts:
                    continue
                tar.add(p, arcname=arcname, recursive=True)
                included.append(arcname)

            if nd_ok and nd_snapshot.is_file():
                tar.add(nd_snapshot, arcname="navidrome/navidrome.db")
                included.append("navidrome/navidrome.db")

            manifest = json.dumps(
                {
                    "created_at": dt.datetime.now().isoformat(timespec="seconds"),
                    "included": included,
                },
                ensure_ascii=False,
                indent=2,
            ).encode("utf-8")
            info = tarfile.TarInfo(name="manifest.json")
            info.size = len(manifest)
            tar.addfile(info, io.BytesIO(manifest))

    os.chmod(tmp_archive, 0o600)
    os.replace(tmp_archive, archive_path)
    removed = prune_backups(bdir, keep=keep)

    st = archive_path.stat()
    return {
        "ok": True,
        "name": archive_path.name,
        "path": str(archive_path),
        "size_mb": round(st.st_size / (1024 * 1024), 2),
        "size_bytes": st.st_size,
        "included_count": len(included),
        "pruned": removed,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Create rotated backup of HiFi-Receiver state.")
    parser.add_argument("--keep", type=int, default=14, help="Number of latest archives to retain")
    parser.add_argument("--json", action="store_true", help="Output result as JSON")
    args = parser.parse_args(argv)

    try:
        res = create_backup(keep=args.keep)
    except Exception as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        else:
            print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(res, ensure_ascii=False))
    else:
        print(f"Backup created: {res['path']} ({res['size_mb']} MB, {res['included_count']} entries)")
        if res["pruned"]:
            print(f"Pruned old backups: {', '.join(res['pruned'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
