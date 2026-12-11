import concurrent.futures
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

for _cand in ("/usr/local/bin", str(Path(__file__).resolve().parent.parent / "scripts")):
    if os.path.isdir(_cand) and _cand not in sys.path:
        sys.path.append(_cand)

try:
    from bt_throttle import AdaptiveDownloadGate, query_throttle_state
except ImportError:  # pragma: no cover
    class AdaptiveDownloadGate:
        def __init__(self, normal_workers=3, **_kw):
            self.normal_workers = normal_workers

        def acquire(self, **_kw):
            from contextlib import nullcontext
            return nullcontext(type("T", (), {"throttled": False, "max_workers": self.normal_workers, "rate_limit": None})())

    def query_throttle_state(**_kw):
        return type("T", (), {"throttled": False, "max_workers": 3, "rate_limit": None})()

BT_GATE_YT = AdaptiveDownloadGate(normal_workers=2)
BT_GATE_YM = AdaptiveDownloadGate(normal_workers=6)

CONFIG_DIR = Path.home() / ".config" / "music-grabber"
CONFIG_FILE = CONFIG_DIR / "config.json"
COOKIES_FILE = CONFIG_DIR / "youtube_cookies.txt"
MUSIC_ROOT = Path("/mnt/nvme/Music")
VENV_BIN = Path.home() / ".local" / "share" / "music-grabber" / "venv" / "bin"
AUDIO_EXTS = ("mp3", "m4a", "opus", "flac", "ogg", "wav")
VALID_FORMATS = {"original", "mp3", "m4a", "opus", "flac"}


def sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip()
    return cleaned[:120] or "Unknown"


def load_config() -> Dict[str, str]:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    if CONFIG_FILE.exists():
        try:
            return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"yandex_token": "", "default_format": "original"}


def save_config(
    yandex_token: Optional[str] = None,
    youtube_cookies: Optional[str] = None,
    default_format: Optional[str] = None,
) -> Dict[str, str]:
    cfg = load_config()
    if yandex_token is not None:
        cfg["yandex_token"] = yandex_token.strip()
    if default_format in VALID_FORMATS:
        cfg["default_format"] = default_format
    CONFIG_FILE.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
    os.chmod(CONFIG_FILE, 0o600)
    if youtube_cookies is not None:
        txt = youtube_cookies.strip()
        if txt:
            COOKIES_FILE.write_text(txt + "\n", encoding="utf-8")
            os.chmod(COOKIES_FILE, 0o600)
        elif COOKIES_FILE.exists():
            COOKIES_FILE.unlink()
    return cfg


def detect_source(url: str) -> str:
    u = url.strip().lower()
    if u.startswith("ym:") or "music.yandex." in u:
        return "yandex"
    if "open.spotify.com" in u or u.startswith("spotify:"):
        return "spotify"
    if any(d in u for d in ("youtube.com", "youtu.be", "music.youtube.com")):
        return "youtube"
    return "youtube"


def trigger_kodi_scan() -> bool:
    try:
        req = urllib.request.Request(
            "http://127.0.0.1:8080/jsonrpc",
            data=json.dumps({"jsonrpc": "2.0", "method": "AudioLibrary.Scan", "id": 1}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=2.5) as resp:
            if resp.status == 200:
                return True
    except Exception:
        pass
    try:
        res = subprocess.run(
            ["kodi-send", "--action=UpdateLibrary(music)"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        return res.returncode == 0
    except Exception:
        return False


@dataclass
class Job:
    id: str
    url: str
    source: str
    fmt: str
    status: str = "queued"
    created_at: float = field(default_factory=time.time)
    finished_at: Optional[float] = None
    logs: List[str] = field(default_factory=list)
    error: str = ""
    total: int = 0
    done: int = 0
    skipped: int = 0
    downloaded: int = 0
    errors: int = 0
    percent: float = 0.0
    active_tracks: List[str] = field(default_factory=list)
    _log_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def log(self, line: str) -> None:
        msg = line.rstrip("\r\n")
        if not msg:
            return
        with self._log_lock:
            self.logs.append(msg)
            if len(self.logs) > 200:
                self.logs = self.logs[-200:]

    def add_active(self, title: str) -> None:
        with self._log_lock:
            if title not in self.active_tracks:
                self.active_tracks.append(title)

    def remove_active(self, title: str) -> None:
        with self._log_lock:
            if title in self.active_tracks:
                self.active_tracks.remove(title)

    def set_progress(
        self,
        *,
        total: Optional[int] = None,
        done: Optional[int] = None,
        skipped: Optional[int] = None,
        downloaded: Optional[int] = None,
        errors: Optional[int] = None,
        percent: Optional[float] = None,
    ) -> None:
        with self._log_lock:
            if total is not None:
                self.total = total
            if done is not None:
                self.done = done
            if skipped is not None:
                self.skipped = skipped
            if downloaded is not None:
                self.downloaded = downloaded
            if errors is not None:
                self.errors = errors
            if percent is not None:
                self.percent = round(max(0.0, min(100.0, percent)), 1)
            elif self.total > 0:
                self.percent = round((self.done / self.total) * 100.0, 1)

    def to_dict(self) -> dict:
        with self._log_lock:
            return {
                "id": self.id,
                "url": self.url,
                "source": self.source,
                "fmt": self.fmt,
                "status": self.status,
                "created_at": self.created_at,
                "finished_at": self.finished_at,
                "logs": list(self.logs[-50:]),
                "error": self.error,
                "total": self.total,
                "done": self.done,
                "skipped": self.skipped,
                "downloaded": self.downloaded,
                "errors": self.errors,
                "percent": self.percent,
                "active_tracks": list(self.active_tracks),
            }


class DownloadManager:
    def __init__(self) -> None:
        self._q: "queue.Queue[Job]" = queue.Queue()
        self._jobs: List[Job] = []
        self._lock = threading.Lock()
        self._worker = threading.Thread(target=self._run_loop, daemon=True)
        self._worker.start()

    def enqueue(self, url: str, fmt: str = "original", source: Optional[str] = None) -> Job:
        fmt = fmt if fmt in VALID_FORMATS else "original"
        src = source if source in {"youtube", "spotify", "yandex"} else detect_source(url)
        job = Job(id=uuid.uuid4().hex[:8], url=url.strip(), source=src, fmt=fmt)
        with self._lock:
            self._jobs.insert(0, job)
            if len(self._jobs) > 30:
                self._jobs = self._jobs[:30]
        self._q.put(job)
        return job

    def list_jobs(self) -> List[dict]:
        with self._lock:
            return [j.to_dict() for j in self._jobs]

    def _run_loop(self) -> None:
        while True:
            job = self._q.get()
            try:
                job.status = "running"
                job.log(f"[{job.source.upper()}] Старт: {job.url} (формат: {job.fmt})")
                if job.source == "youtube":
                    self._run_youtube(job)
                elif job.source == "spotify":
                    self._run_spotify(job)
                elif job.source == "yandex":
                    self._run_yandex(job)
                job.set_progress(percent=100.0)
                with job._log_lock:
                    job.active_tracks.clear()
                job.status = "done"
                job.log("Готово. Запускаю обновление библиотеки Kodi...")
                trigger_kodi_scan()
            except Exception as exc:
                with job._log_lock:
                    job.active_tracks.clear()
                job.status = "error"
                job.error = str(exc)
                job.log(f"ОШИБКА: {exc}")
            finally:
                job.finished_at = time.time()
                self._q.task_done()

    def _stream_cmd(self, cmd: List[str], job: Job, cwd: Optional[str] = None) -> int:
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            cwd=cwd,
            env=env,
        )
        assert proc.stdout is not None
        for raw in proc.stdout:
            line = raw.rstrip("\r\n")
            m_dest = re.search(r"Destination:\s+(.+)", line)
            if m_dest:
                with job._log_lock:
                    job.active_tracks = [Path(m_dest.group(1)).name]
            m_item = re.search(r"Downloading item (\d+) of (\d+)", line)
            if m_item:
                cur_n, tot_n = int(m_item.group(1)), int(m_item.group(2))
                job.set_progress(total=tot_n, done=max(0, cur_n - 1), downloaded=max(0, cur_n - 1))
            m_pct = re.search(r"\[download\]\s+(\d+(?:\.\d+)?)%", line)
            if m_pct and job.total <= 1:
                job.set_progress(percent=float(m_pct.group(1)))
            job.log(line)
        return proc.wait()

    def _build_ytdlp_base(self, job: Job, out_template: str, archive_file: Optional[Path] = None, single: bool = False) -> List[str]:
        th = query_throttle_state(normal_workers=2)
        cmd = [
            str(VENV_BIN / "yt-dlp"),
            "--newline",
            "--socket-timeout",
            "8",
            "--retries",
            "4",
            "--fragment-retries",
            "4",
            "-x",
            "--audio-quality",
            "0",
            "--embed-thumbnail",
            "--add-metadata",
            "--js-runtimes",
            "node",
            "--no-overwrites",
            "--concurrent-fragments",
            "1" if th.throttled else "4",
            "-o",
            out_template,
        ]
        if th.throttled and th.rate_limit:
            cmd.extend(["--limit-rate", th.rate_limit])
        if single:
            cmd.append("--no-playlist")
        else:
            cmd.append("--ignore-errors")
        if archive_file is not None:
            cmd.extend(["--download-archive", str(archive_file)])
        if job.fmt != "original":
            cmd.extend(["--audio-format", job.fmt])
        if COOKIES_FILE.exists() and COOKIES_FILE.stat().st_size > 0:
            cmd.extend(["--cookies", str(COOKIES_FILE)])
        return cmd

    def _run_youtube(self, job: Job) -> None:
        import yt_dlp

        out_dir = MUSIC_ROOT / "YouTube"
        out_dir.mkdir(parents=True, exist_ok=True)

        # Fast low-RAM path for playlists: expand via --flat-playlist and run 3 in-process YoutubeDL workers with quickjs
        if "list=" in job.url:
            job.log("Получаю список треков плейлиста YouTube...")
            probe_opts = {
                "quiet": True,
                "no_warnings": True,
                "extract_flat": "in_playlist",
                "socket_timeout": 8,
            }
            if COOKIES_FILE.exists() and COOKIES_FILE.stat().st_size > 0:
                probe_opts["cookiefile"] = str(COOKIES_FILE)
            try:
                with yt_dlp.YoutubeDL(probe_opts) as ydl:
                    info = ydl.extract_info(job.url, download=False) or {}
            except Exception as exc:
                info = {}
                job.log(f"Не удалось быстро раскрыть плейлист ({exc}), пробую обычный режим...")

            entries = info.get("entries") or []
            if info.get("_type") == "playlist" and entries:
                pl_title = sanitize_filename(info.get("title") or "Playlist")
                target_dir = out_dir / pl_title
                target_dir.mkdir(parents=True, exist_ok=True)
                archive_file = target_dir / ".ytdlp_archive.txt"
                archived_ids = set()
                if archive_file.exists():
                    for line in archive_file.read_text(encoding="utf-8", errors="ignore").splitlines():
                        parts = line.strip().split()
                        if len(parts) >= 2:
                            archived_ids.add(parts[1])

                existing_stems = {
                    p.stem for p in target_dir.iterdir()
                    if p.is_file() and p.suffix.lower().lstrip(".") in AUDIO_EXTS
                }
                existing_norm = {re.sub(r"\W+", "", s).lower() for s in existing_stems}

                items = []
                skipped = 0
                for idx, e in enumerate(entries, 1):
                    if not e:
                        continue
                    vid = str(e.get("id") or "").strip()
                    title = str(e.get("title") or vid or f"Track_{idx}").strip()
                    if title in ("[Deleted video]", "[Private video]"):
                        continue
                    eurl = str(e.get("url") or "").strip()
                    if not eurl and vid:
                        eurl = f"https://www.youtube.com/watch?v={vid}"
                    if not eurl:
                        continue
                    norm_t = re.sub(r"\W+", "", title).lower()
                    if (
                        (vid and vid in archived_ids)
                        or (title in existing_stems)
                        or (sanitize_filename(title) in existing_stems)
                        or (norm_t and norm_t in existing_norm)
                    ):
                        skipped += 1
                    else:
                        items.append((vid, title, eurl))

                total = skipped + len(items)
                job.set_progress(total=total, done=skipped, skipped=skipped, downloaded=0, errors=0)
                job.log(f"Плейлист '{pl_title}': всего {total}, уже на диске: {skipped}, к скачиванию: {len(items)} (потоков: 2, node)")
                if not items:
                    job.log("Все треки плейлиста уже скачаны.")
                    return

                counter_lock = threading.Lock()
                archive_lock = threading.Lock()
                done_count = skipped
                downloaded_count = 0
                error_count = 0

                class QuietLogger:
                    def debug(self, msg): pass
                    def warning(self, msg): pass
                    def error(self, msg): pass

                def try_yandex_fallback(title_str: str) -> Optional[Path]:
                    tok = load_config().get("yandex_token", "").strip()
                    if not tok:
                        return None
                    try:
                        from yandex_music import Client
                        ym = Client(tok).init()
                        clean_q = re.sub(r"[\(\[\{].*?[\)\]\}]", " ", title_str)
                        clean_q = re.sub(r"\s+", " ", clean_q).strip() or title_str
                        res = ym.search(clean_q, type_="track")
                        if not (res and res.tracks and res.tracks.results):
                            return None
                        for cand in res.tracks.results[:5]:
                            if getattr(cand, "available", False):
                                infos = cand.get_download_info(get_direct_links=True)
                                if infos:
                                    best = sorted(
                                        infos,
                                        key=lambda x: (1 if x.codec == "flac" else 0, x.bitrate_in_kbps or 0),
                                        reverse=True,
                                    )[0]
                                    ext = (best.codec or "mp3").lower()
                                    artists = ", ".join(a.name for a in (cand.artists or []) if a.name) or "Unknown Artist"
                                    t_name = cand.title or title_str
                                    dest = target_dir / f"{sanitize_filename(title_str)}.{ext}"
                                    best.download(str(dest))
                                    cover = cand.download_cover_bytes(size="600x600") if cand.cover_uri else None
                                    self._tag_file(dest, cand, artists, t_name, cover)
                                    return dest
                    except Exception:
                        return None
                    return None

                def make_ydl_opts(use_web_safari: bool = False, bt_throttled: bool = False) -> dict:
                    pps = [
                        {
                            "key": "FFmpegExtractAudio",
                            "preferredcodec": "best" if job.fmt == "original" else job.fmt,
                            "preferredquality": "0",
                        },
                        {"key": "FFmpegThumbnailsConvertor", "format": "png", "when": "before_dl"},
                        {"key": "FFmpegMetadata", "add_metadata": True},
                        {"key": "EmbedThumbnail", "already_have_thumbnail": False},
                    ]
                    opts = {
                        "quiet": True,
                        "no_warnings": True,
                        "logger": QuietLogger(),
                        "noplaylist": True,
                        "format": "bestaudio/best",
                        "outtmpl": str(target_dir / "%(title)s.%(ext)s"),
                        "overwrites": False,
                        "writethumbnail": True,
                        "socket_timeout": 8,
                        "retries": 2,
                        "fragment_retries": 3,
                        "source_address": "0.0.0.0",
                        "concurrent_fragment_downloads": 1 if bt_throttled else 3,
                        "postprocessors": pps,
                    }
                    if bt_throttled:
                        opts["ratelimit"] = 512000
                    if use_web_safari:
                        opts["extractor_args"] = {"youtube": {"player_client": ["web_safari"]}}
                    else:
                        opts["js_runtimes"] = {"node": {}}
                    if COOKIES_FILE.exists() and COOKIES_FILE.stat().st_size > 0:
                        opts["cookiefile"] = str(COOKIES_FILE)
                    return opts

                def download_yt_one(item):
                    nonlocal done_count, downloaded_count, error_count
                    vid, title, eurl = item
                    last_err = ""
                    ok = False
                    via = ""
                    try:
                        with BT_GATE_YT.acquire() as bt_state:
                            job.add_active(title)
                            for use_safari in (False, True):
                                try:
                                    with yt_dlp.YoutubeDL(make_ydl_opts(use_web_safari=use_safari, bt_throttled=bt_state.throttled)) as ydl:
                                        rc = ydl.download([eurl])
                                    if rc == 0:
                                        ok = True
                                        via = "web_safari" if use_safari else "yt"
                                        break
                                    last_err = f"код {rc}"
                                except Exception as exc:
                                    last_err = str(exc)

                            if not ok:
                                ym_dest = try_yandex_fallback(title)
                                if ym_dest is not None:
                                    ok = True
                                    via = "yandex"

                        if ok:
                            if vid:
                                with archive_lock:
                                    with archive_file.open("a", encoding="utf-8") as af:
                                        af.write(f"youtube {vid}\n")
                            with counter_lock:
                                done_count += 1
                                downloaded_count += 1
                                job.set_progress(done=done_count, downloaded=downloaded_count)
                                tag = f" ({via})" if via != "yt" else ""
                                job.log(f"[{done_count}/{total}] Готово{tag}: {title}")
                        else:
                            with counter_lock:
                                done_count += 1
                                error_count += 1
                                job.set_progress(done=done_count, errors=error_count)
                                job.log(f"[{done_count}/{total}] Ошибка {title}: {last_err}")
                    except Exception as exc:
                        with counter_lock:
                            done_count += 1
                            error_count += 1
                            job.set_progress(done=done_count, errors=error_count)
                            job.log(f"[{done_count}/{total}] Ошибка {title}: {exc}")
                    finally:
                        job.remove_active(title)

                with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                    list(pool.map(download_yt_one, items))

                job.log(f"Итого скачано: {downloaded_count}, пропущено: {skipped}, ошибок: {error_count}")
                return

        cmd = self._build_ytdlp_base(
            job,
            str(out_dir / "%(playlist_title|Singles)s" / "%(title)s.%(ext)s"),
            single=False,
        )
        cmd.append(job.url)
        rc = self._stream_cmd(cmd, job)
        if rc not in (0, 1):
            raise RuntimeError(f"yt-dlp завершился с кодом {rc}")
        if rc == 1:
            job.log("Предупреждение: часть элементов плейлиста была пропущена из-за ошибок доступа/сети.")

    def _run_spotify(self, job: Job) -> None:
        out_dir = MUSIC_ROOT / "Spotify"
        out_dir.mkdir(parents=True, exist_ok=True)
        fmt = "mp3" if job.fmt == "original" else job.fmt
        th = query_throttle_state(normal_workers=4)
        cmd = [
            str(VENV_BIN / "spotdl"),
            "download",
            job.url,
            "--format",
            fmt,
            "--bitrate",
            "320k" if fmt in {"mp3", "m4a", "opus"} else "auto",
            "--threads",
            "1" if th.throttled else "4",
            "--overwrite",
            "skip",
            "--simple-tui",
            "--output",
            str(out_dir / "{album-artist}" / "{album}" / "{artists} - {title}.{output-ext}"),
        ]
        if COOKIES_FILE.exists() and COOKIES_FILE.stat().st_size > 0:
            cmd.extend(["--cookie-file", str(COOKIES_FILE)])
        rc = self._stream_cmd(cmd, job, cwd=str(out_dir))
        if rc != 0:
            raise RuntimeError(f"spotdl завершился с кодом {rc}")

    def _run_yandex(self, job: Job) -> None:
        from yandex_music import Client

        cfg = load_config()
        token = cfg.get("yandex_token", "").strip()
        if not token:
            raise RuntimeError("Не задан токен Яндекс Музыки. Укажите его в Настройках.")

        job.log("Получаю список треков из Яндекс Музыки...")
        client = Client(token).init()
        tracks, folder_name = self._resolve_yandex_tracks(client, job.url)
        if not tracks:
            raise RuntimeError("Не удалось найти треки по этой ссылке Яндекс Музыки.")

        target_dir = MUSIC_ROOT / "YandexMusic" / sanitize_filename(folder_name)
        target_dir.mkdir(parents=True, exist_ok=True)
        for tmp_file in target_dir.glob(".tmp_*"):
            tmp_file.unlink(missing_ok=True)

        total = len(tracks)
        pending = []
        skipped = 0
        for track in tracks:
            artists = ", ".join(a.name for a in (track.artists or []) if a.name) or "Unknown Artist"
            title = track.title or f"Track_{track.id}"
            base_name = sanitize_filename(f"{artists} - {title}")
            if any((target_dir / f"{base_name}.{ext}").exists() for ext in AUDIO_EXTS):
                skipped += 1
            else:
                pending.append((track, artists, title, base_name))

        job.set_progress(total=total, done=skipped, skipped=skipped, downloaded=0, errors=0)
        job.log(f"Всего треков: {total}, уже на диске: {skipped}, к скачиванию: {len(pending)}")
        if not pending:
            job.log("Все треки уже на месте.")
            return

        counter_lock = threading.Lock()
        done_count = skipped
        downloaded_count = 0
        error_count = 0

        def fetch_best_info(trk, artists_str, title_str):
            if getattr(trk, "available", True):
                try:
                    infos = trk.get_download_info(get_direct_links=True)
                    if infos:
                        return trk, infos
                except Exception:
                    pass
            try:
                res = client.search(f"{artists_str} {title_str}", type_="track")
                if res and res.tracks and res.tracks.results:
                    for cand in res.tracks.results[:5]:
                        if getattr(cand, "available", False):
                            c_infos = cand.get_download_info(get_direct_links=True)
                            if c_infos:
                                return cand, c_infos
            except Exception:
                pass
            return trk, []

        def download_one(item):
            nonlocal done_count, downloaded_count, error_count
            track, artists, title, base_name = item
            try:
                with BT_GATE_YM.acquire():
                    job.add_active(base_name)
                    use_track, infos = fetch_best_info(track, artists, title)
                    if not infos:
                        with counter_lock:
                            done_count += 1
                            error_count += 1
                            job.set_progress(done=done_count, errors=error_count)
                            job.log(f"[{done_count}/{total}] Недоступен: {base_name}")
                        return

                    best = sorted(
                        infos,
                        key=lambda x: (1 if x.codec == "flac" else 0, x.bitrate_in_kbps or 0),
                        reverse=True,
                    )[0]
                    src_ext = (best.codec or "mp3").lower()
                    target_ext = src_ext if job.fmt == "original" else job.fmt
                    if target_ext == "aac":
                        target_ext = "m4a"
                    final_path = target_dir / f"{base_name}.{target_ext}"

                    raw_path = target_dir / f".tmp_{uuid.uuid4().hex[:6]}_{base_name}.{src_ext}"
                    best.download(str(raw_path))

                    cover_bytes = None
                    try:
                        if use_track.cover_uri:
                            cover_bytes = use_track.download_cover_bytes(size="600x600")
                    except Exception:
                        cover_bytes = None

                    if src_ext == target_ext:
                        raw_path.replace(final_path)
                    elif src_ext == "aac" and target_ext == "m4a":
                        subprocess.run(
                            ["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw_path), "-c:a", "copy", str(final_path)],
                            check=True,
                        )
                        raw_path.unlink(missing_ok=True)
                    else:
                        conv_cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw_path)]
                        if target_ext == "mp3":
                            conv_cmd.extend(["-c:a", "libmp3lame", "-b:a", "320k"])
                        elif target_ext == "m4a":
                            conv_cmd.extend(["-c:a", "aac", "-b:a", "256k"])
                        elif target_ext == "opus":
                            conv_cmd.extend(["-c:a", "libopus", "-b:a", "192k"])
                        elif target_ext == "flac":
                            conv_cmd.extend(["-c:a", "flac"])
                        conv_cmd.append(str(final_path))
                        subprocess.run(conv_cmd, check=True)
                        raw_path.unlink(missing_ok=True)

                    self._tag_file(final_path, use_track, artists, title, cover_bytes)

                    with counter_lock:
                        done_count += 1
                        downloaded_count += 1
                        job.set_progress(done=done_count, downloaded=downloaded_count)
                        job.log(f"[{done_count}/{total}] Готово: {final_path.name} ({src_ext} {best.bitrate_in_kbps}kbps)")
            except Exception as exc:
                with counter_lock:
                    done_count += 1
                    error_count += 1
                    job.set_progress(done=done_count, errors=error_count)
                    job.log(f"[{done_count}/{total}] Ошибка {base_name}: {exc}")
            finally:
                job.remove_active(base_name)

        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(download_one, pending))

        job.log(f"Итого скачано новых: {downloaded_count}, пропущено: {skipped}, ошибок/недоступно: {error_count}")

    def _fetch_tracks_batched(self, client, items):
        ids = []
        for item in items:
            tid = getattr(item, "track_id", None) or getattr(item, "id", None)
            if tid:
                ids.append(tid)
        out = []
        for i in range(0, len(ids), 100):
            out.extend(client.tracks(ids[i : i + 100]) or [])
        return out

    def _resolve_yandex_tracks(self, client, url: str):
        u = url.strip()
        if u.lower() == "ym:likes" or "/likes" in u.lower():
            short_tracks = client.users_likes_tracks()
            tracks = self._fetch_tracks_batched(client, short_tracks or [])
            return tracks, "Мне нравится"

        parsed = urllib.parse.urlparse(u)
        path = parsed.path.strip("/")

        m = re.search(r"album/(\d+)/track/(\d+)", path)
        if m:
            tracks = client.tracks([f"{m.group(2)}:{m.group(1)}"])
            album_name = tracks[0].albums[0].title if tracks and tracks[0].albums else "Singles"
            return tracks, album_name

        m = re.search(r"track/(\d+)", path)
        if m:
            tracks = client.tracks([m.group(1)])
            return tracks, "Singles"

        m = re.search(r"album/(\d+)", path)
        if m:
            album = client.albums_with_tracks(m.group(1))
            tracks = [t for vol in (album.volumes or []) for t in vol] if album else []
            return tracks, (album.title if album and album.title else f"Album_{m.group(1)}")

        m = re.search(r"users/([^/]+)/playlists/(\d+)", path)
        if m:
            pl = client.users_playlists(m.group(2), m.group(1))
            if isinstance(pl, list):
                pl = pl[0] if pl else None
            tracks = self._fetch_tracks_batched(client, pl.tracks or []) if pl else []
            return tracks, (pl.title if pl and pl.title else f"Playlist_{m.group(2)}")

        m = re.search(r"playlists/([0-9a-zA-Z._-]+)", path)
        if m:
            pl = client.playlist(m.group(1))
            tracks = self._fetch_tracks_batched(client, pl.tracks or []) if pl else []
            return tracks, (pl.title if pl and pl.title else "Playlist")

        m = re.search(r"artist/(\d+)", path)
        if m:
            res = client.artists_tracks(m.group(1), page=0, page_size=50)
            tracks = res.tracks if res and res.tracks else []
            artist_name = tracks[0].artists[0].name if tracks and tracks[0].artists else f"Artist_{m.group(1)}"
            return tracks, artist_name

        return [], "Unknown"

    def _tag_file(self, path: Path, track, artists: str, title: str, cover_bytes: Optional[bytes]) -> None:
        from mutagen import File as MutagenFile
        from mutagen.flac import Picture
        from mutagen.id3 import APIC, TALB, TIT2, TPE1, TDRC
        from mutagen.mp4 import MP4, MP4Cover

        album = track.albums[0].title if track.albums else ""
        year = str(track.albums[0].year) if track.albums and getattr(track.albums[0], "year", None) else ""
        ext = path.suffix.lower()
        try:
            if ext == ".mp3":
                audio = MutagenFile(str(path), easy=False)
                if audio is not None:
                    if audio.tags is None:
                        audio.add_tags()
                    audio.tags["TIT2"] = TIT2(encoding=3, text=title)
                    audio.tags["TPE1"] = TPE1(encoding=3, text=artists)
                    if album:
                        audio.tags["TALB"] = TALB(encoding=3, text=album)
                    if year:
                        audio.tags["TDRC"] = TDRC(encoding=3, text=year)
                    if cover_bytes:
                        audio.tags["APIC"] = APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover", data=cover_bytes)
                    audio.save()
            elif ext == ".m4a":
                audio = MP4(str(path))
                audio["\xa9nam"] = title
                audio["\xa9ART"] = artists
                if album:
                    audio["\xa9alb"] = album
                if year:
                    audio["\xa9day"] = year
                if cover_bytes:
                    audio["covr"] = [MP4Cover(cover_bytes, imageformat=MP4Cover.FORMAT_JPEG)]
                audio.save()
            elif ext == ".flac":
                audio = MutagenFile(str(path))
                if audio is not None:
                    audio["title"] = title
                    audio["artist"] = artists
                    if album:
                        audio["album"] = album
                    if year:
                        audio["date"] = year
                    if cover_bytes:
                        pic = Picture()
                        pic.data = cover_bytes
                        pic.type = 3
                        pic.mime = "image/jpeg"
                        audio.add_picture(pic)
                    audio.save()
        except Exception:
            pass


class YandexAuthManager:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cancel = False
        self._state = {
            "status": "idle",
            "verification_url": "",
            "user_code": "",
            "error": "",
        }

    def get_state(self) -> dict:
        with self._lock:
            return dict(self._state)

    def start(self) -> dict:
        with self._lock:
            if self._state["status"] in {"starting", "waiting"}:
                return dict(self._state)
            self._cancel = False
            self._state = {
                "status": "starting",
                "verification_url": "",
                "user_code": "",
                "error": "",
            }
        threading.Thread(target=self._worker, daemon=True).start()
        for _ in range(30):
            st = self.get_state()
            if st["status"] != "starting":
                return st
            time.sleep(0.2)
        return self.get_state()

    def _worker(self) -> None:
        from yandex_music import Client

        def on_code(code) -> None:
            with self._lock:
                self._state["status"] = "waiting"
                self._state["verification_url"] = code.verification_url
                self._state["user_code"] = code.user_code

        try:
            tok = Client().device_auth(
                on_code=on_code,
                timeout=180,
                should_cancel=lambda: self._cancel,
                device_name="HiFi-Receiver",
            )
            save_config(yandex_token=tok.access_token)
            with self._lock:
                self._state = {
                    "status": "done",
                    "verification_url": "",
                    "user_code": "",
                    "error": "",
                }
        except Exception as exc:
            with self._lock:
                self._state = {
                    "status": "error",
                    "verification_url": "",
                    "user_code": "",
                    "error": str(exc),
                }
