#!/usr/bin/env python3
"""Hardware-accelerated Apple Aerials screensaver player for Orange Pi 3B v2.1.

Decodes 1080p H.264 Aerials via mainline Linux stateless V4L2 (/dev/video1 rkvdec)
and outputs zero-copy NV12 DMABUF directly to HDMI via GStreamer kmssink, caching
clips on NVMe (/mnt/nvme/aerials-cache) to eliminate network streaming stutters.
"""

import glob
import json
import logging
import os
import random
import select
import signal
import ssl
import struct
import subprocess
import sys
import termios
import threading
import time
import tty
import urllib.request

import gi

gi.require_version("Gst", "1.0")
from gi.repository import GLib, Gst  # noqa: E402
try:
    from gi.repository import GLibUnix
except ImportError:
    GLibUnix = None

CACHE_DIR = os.environ.get("AERIALS_CACHE_DIR", "/mnt/nvme/aerials-cache")
ENTRIES_JSON = os.environ.get(
    "AERIALS_ENTRIES_JSON", os.path.join(CACHE_DIR, "entries.json")
)
FALLBACK_ENTRIES_JSON = os.environ.get(
    "AERIALS_FALLBACK_ENTRIES_JSON",
    os.path.expanduser("~/.kodi/addons/screensaver.atv4/resources/entries.json"),
)
MAX_CACHE_BYTES = int(os.environ.get("AERIALS_MAX_CACHE_GB", "50")) * (1024**3)
DRM_DRIVER = os.environ.get("AERIALS_DRM_DRIVER", "rockchip")
LAST_GUI_FILE = os.environ.get("AERIALS_LAST_GUI_FILE", "/var/lib/hifi-receiver/last-gui")
DEFAULT_WAKE_TARGET = os.environ.get("AERIALS_WAKE_TARGET", "plasma")
PREFETCH_MAX_BYTES_PER_SEC = int(
    os.environ.get("AERIALS_PREFETCH_BPS", str(4 * 1024 * 1024))
)
PREFETCH_PAUSE_SEC = float(os.environ.get("AERIALS_PREFETCH_PAUSE", "5.0"))

# Linux 64-bit struct input_event: (tv_sec, tv_usec, type, code, value)
INPUT_EVENT_FMT = "llHHi"
INPUT_EVENT_SIZE = struct.calcsize(INPUT_EVENT_FMT)
EV_KEY = 0x01
MODIFIER_KEY_CODES = {29, 42, 54, 56, 97, 100, 116, 125, 126}  # Ctrl/Shift/Alt/Meta/Power

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    stream=sys.stdout,
)
log = logging.getLogger("aerials-player")


def load_urls():
    """Load shuffled 1080p H.264 URLs from Aerials entries.json."""
    path = ENTRIES_JSON if os.path.isfile(ENTRIES_JSON) else FALLBACK_ENTRIES_JSON
    if not os.path.isfile(path):
        log.error("entries.json not found at %s or %s", ENTRIES_JSON, FALLBACK_ENTRIES_JSON)
        return []
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    urls = []
    seen = set()
    for asset in data.get("assets", []):
        url = asset.get("url-1080-H264")
        if url and url not in seen:
            seen.add(url)
            urls.append(url)
    random.shuffle(urls)
    return urls


def cached_files():
    """Return list of locally cached .mov file paths."""
    if not os.path.isdir(CACHE_DIR):
        return []
    files = []
    for name in os.listdir(CACHE_DIR):
        if not name.endswith(".mov"):
            continue
        full = os.path.join(CACHE_DIR, name)
        if os.path.isfile(full) and os.path.getsize(full) > 1024 * 1024:
            files.append(full)
    return files


def cache_size_bytes():
    total = 0
    for path in cached_files():
        try:
            total += os.path.getsize(path)
        except OSError:
            pass
    return total


def download_clip(url, stop_event):
    """Download one Aerials clip atomically into CACHE_DIR."""
    os.makedirs(CACHE_DIR, exist_ok=True)
    fname = os.path.basename(url.split("?")[0])
    dst = os.path.join(CACHE_DIR, fname)
    if os.path.isfile(dst) and os.path.getsize(dst) > 1024 * 1024:
        return dst

    part = dst + ".part"
    ctx = ssl._create_unverified_context()
    req = urllib.request.Request(url, headers={"User-Agent": "AppleTV/1.0"})
    log.info("Prefetching Aerials clip to NVMe: %s", fname)
    try:
        with urllib.request.urlopen(req, context=ctx, timeout=30) as resp:
            with open(part, "wb") as out:
                window_start = time.monotonic()
                window_bytes = 0
                read_sz = 262144 if PREFETCH_MAX_BYTES_PER_SEC <= 0 else 65536
                while not stop_event.is_set():
                    chunk = resp.read(read_sz)
                    if not chunk:
                        break
                    out.write(chunk)
                    if PREFETCH_MAX_BYTES_PER_SEC > 0:
                        window_bytes += len(chunk)
                        if window_bytes >= 512 * 1024:
                            expected = window_bytes / PREFETCH_MAX_BYTES_PER_SEC
                            elapsed = time.monotonic() - window_start
                            if expected > elapsed:
                                if stop_event.wait(expected - elapsed):
                                    break
                            window_start = time.monotonic()
                            window_bytes = 0
        if stop_event.is_set():
            try:
                os.remove(part)
            except OSError:
                pass
            return None
        os.replace(part, dst)
        log.info(
            "Cached on NVMe (%.1f MiB): %s",
            os.path.getsize(dst) / (1024 * 1024),
            fname,
        )
        return dst
    except Exception as exc:
        log.warning("Failed downloading %s: %s", fname, exc)
        try:
            os.remove(part)
        except OSError:
            pass
        return None


def cleanup_stale_parts():
    if not os.path.isdir(CACHE_DIR):
        return
    for name in os.listdir(CACHE_DIR):
        if name.endswith(".part"):
            try:
                os.remove(os.path.join(CACHE_DIR, name))
            except OSError:
                pass


class AerialsPlayer:
    def __init__(self, urls):
        self.urls = urls
        self.stop_event = threading.Event()
        self.loop = GLib.MainLoop()
        self.playlist = []
        self.current_path = None
        self.pipeline = None
        self.bus_watch_id = None

    def _prefetch_worker(self):
        for url in self.urls:
            if self.stop_event.is_set():
                return
            if cache_size_bytes() >= MAX_CACHE_BYTES:
                log.info(
                    "NVMe cache reached %.1f GiB limit, prefetch complete",
                    cache_size_bytes() / (1024**3),
                )
                return
            download_clip(url, self.stop_event)
            # Gentle pacing so Wi-Fi stays clear for AirPlay/Spotify/DLNA
            if self.stop_event.wait(PREFETCH_PAUSE_SEC):
                return

    def _pick_next(self):
        available = cached_files()
        if not available:
            return None
        if not self.playlist:
            self.playlist = available[:]
            random.shuffle(self.playlist)
            if len(self.playlist) > 1 and self.playlist[0] == self.current_path:
                self.playlist.append(self.playlist.pop(0))
        while self.playlist:
            nxt = self.playlist.pop(0)
            if os.path.isfile(nxt):
                return nxt
        return random.choice(available)

    def _teardown_pipeline(self):
        if self.bus_watch_id is not None:
            GLib.source_remove(self.bus_watch_id)
            self.bus_watch_id = None
        if self.pipeline is not None:
            self.pipeline.set_state(Gst.State.NULL)
            self.pipeline = None

    def _build_pipeline(self, file_path):
        pipeline = Gst.Pipeline.new("aerials-pipeline")
        src = Gst.ElementFactory.make("filesrc", "src")
        demux = Gst.ElementFactory.make("qtdemux", "demux")
        parse = Gst.ElementFactory.make("h264parse", "parse")
        dec = Gst.ElementFactory.make("v4l2slh264dec", "dec")
        sink = Gst.ElementFactory.make("kmssink", "sink")
        if not all((pipeline, src, demux, parse, dec, sink)):
            raise RuntimeError("Missing GStreamer filesrc/qtdemux/h264parse/v4l2slh264dec/kmssink")

        src.set_property("location", file_path)
        sink.set_property("driver-name", DRM_DRIVER)
        sink.set_property("sync", True)

        for elem in (src, demux, parse, dec, sink):
            pipeline.add(elem)

        src.link(demux)
        parse.link(dec)
        dec.link(sink)

        def on_pad_added(_demux, pad):
            caps = pad.get_current_caps()
            if caps and caps.get_structure(0).get_name() == "video/x-h264":
                sink_pad = parse.get_static_pad("sink")
                if sink_pad and not sink_pad.is_linked():
                    pad.link(sink_pad)

        demux.connect("pad-added", on_pad_added)
        return pipeline

    def _play_next(self):
        if self.stop_event.is_set():
            return
        self._teardown_pipeline()
        nxt = self._pick_next()
        if not nxt:
            log.warning("No cached videos available yet; retrying in 2s")
            GLib.timeout_add_seconds(2, self._retry_start)
            return
        self.current_path = nxt
        log.info("Playing hardware VPU clip: %s", os.path.basename(nxt))
        self.pipeline = self._build_pipeline(nxt)
        bus = self.pipeline.get_bus()
        self.bus_watch_id = bus.add_watch(GLib.PRIORITY_DEFAULT, self._on_bus_message)
        ret = self.pipeline.set_state(Gst.State.PLAYING)
        if ret == Gst.StateChangeReturn.FAILURE:
            log.error("Failed starting playback for %s", nxt)
            self._teardown_pipeline()
            GLib.timeout_add_seconds(2, self._retry_start)

    def _retry_start(self):
        self._play_next()
        return False

    def _on_bus_message(self, _bus, msg):
        t = msg.type
        if t == Gst.MessageType.EOS:
            self._play_next()
        elif t == Gst.MessageType.ERROR:
            err, debug = msg.parse_error()
            log.error("GStreamer error: %s (%s)", err, debug)
            self._teardown_pipeline()
            GLib.timeout_add_seconds(2, self._retry_start)
        return True

    def stop(self):
        if self.stop_event.is_set():
            return
        log.info("Stopping Aerials hardware player...")
        self.stop_event.set()
        self._teardown_pipeline()
        self.loop.quit()

    def run(self):
        cleanup_stale_parts()
        if not cached_files() and self.urls:
            log.info("NVMe cache empty; downloading initial Aerials clip...")
            download_clip(self.urls[0], self.stop_event)

        if self.urls:
            t = threading.Thread(target=self._prefetch_worker, daemon=True)
            t.start()

        sig_add = GLibUnix.signal_add if GLibUnix else GLib.unix_signal_add
        sig_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, self._on_signal)
        sig_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, self._on_signal)

        tty_fd = None
        old_termios = None
        if sys.stdin.isatty():
            tty_fd = sys.stdin.fileno()
            try:
                old_termios = termios.tcgetattr(tty_fd)
                tty.setcbreak(tty_fd)
                GLib.io_add_watch(tty_fd, GLib.IO_IN, self._on_tty_key)
            except Exception as exc:
                log.warning("Could not configure tty keyboard listener: %s", exc)
                tty_fd = None

        self._evdev_thread = threading.Thread(target=self._evdev_wake_watcher, daemon=True)
        self._evdev_thread.start()

        self._play_next()
        try:
            self.loop.run()
        finally:
            if tty_fd is not None and old_termios is not None:
                try:
                    termios.tcsetattr(tty_fd, termios.TCSADRAIN, old_termios)
                except Exception:
                    pass

    def _evdev_wake_watcher(self):
        """Exit screensaver on any keyboard key, mouse button, or touchscreen tap."""
        fds = {}
        for path in sorted(glob.glob("/dev/input/event*")):
            evname = os.path.basename(path)
            name_file = f"/sys/class/input/{evname}/device/name"
            try:
                with open(name_file, "r", encoding="utf-8", errors="ignore") as nf:
                    dev_name = nf.read().strip().lower()
                if "pwrkey" in dev_name or "hdmi" in dev_name:
                    continue
            except OSError:
                pass
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
                fds[fd] = path
            except OSError:
                continue

        if not fds:
            log.warning("No readable /dev/input/event* devices for wake-on-input")
            return
        log.info("Listening for wake input (key/mouse/touch) on %d device(s)", len(fds))
        try:
            while not self.stop_event.is_set():
                try:
                    readable, _, _ = select.select(list(fds.keys()), [], [], 0.5)
                except (OSError, ValueError):
                    break
                for fd in readable:
                    try:
                        data = os.read(fd, INPUT_EVENT_SIZE * 16)
                    except OSError:
                        continue
                    for off in range(0, len(data) - INPUT_EVENT_SIZE + 1, INPUT_EVENT_SIZE):
                        _sec, _usec, ev_type, code, value = struct.unpack_from(
                            INPUT_EVENT_FMT, data, off
                        )
                        if ev_type == EV_KEY and value == 1 and code not in MODIFIER_KEY_CODES:
                            target = self._get_wake_target()
                            log.info("Input wake event (code=%d), switching to %s", code, target)
                            GLib.idle_add(self._switch_display_mode, target)
                            return
        finally:
            for fd in fds:
                try:
                    os.close(fd)
                except OSError:
                    pass

    def _get_wake_target(self):
        try:
            with open(LAST_GUI_FILE, "r", encoding="utf-8") as fh:
                val = fh.read().strip()
            if val in ("plasma", "kodi", "headless"):
                return val
        except OSError:
            pass
        return DEFAULT_WAKE_TARGET

    def _switch_display_mode(self, mode):
        if self.stop_event.is_set():
            return False
        log.info("Switching display-mode to %s", mode)
        self._teardown_pipeline()
        try:
            subprocess.Popen(
                ["sudo", "/usr/local/bin/display-mode", mode],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except Exception as exc:
            log.warning("Failed running display-mode %s: %s", mode, exc)
        self.stop()
        return False

    def _on_tty_key(self, fd, _condition):
        try:
            ch = os.read(fd, 1)
        except OSError:
            return False
        if not ch:
            return False
        # Drain remaining escape-sequence bytes if present
        if ch == b"\x1b" and select.select([fd], [], [], 0.02)[0]:
            try:
                os.read(fd, 8)
            except OSError:
                pass
        self._switch_display_mode(self._get_wake_target())
        return False

    def _on_signal(self):
        self.stop()
        return False


def main():
    urls = load_urls()
    if "--prefetch-only" in sys.argv:
        cleanup_stale_parts()
        stop_evt = threading.Event()
        signal.signal(signal.SIGINT, lambda *_: stop_evt.set())
        signal.signal(signal.SIGTERM, lambda *_: stop_evt.set())
        log.info("Prefetching all %d Aerials 1080p H.264 clips to %s", len(urls), CACHE_DIR)
        for idx, url in enumerate(urls, 1):
            if stop_evt.is_set() or cache_size_bytes() >= MAX_CACHE_BYTES:
                break
            dst = os.path.join(CACHE_DIR, os.path.basename(url.split("?")[0]))
            already = os.path.isfile(dst) and os.path.getsize(dst) > 1024 * 1024
            download_clip(url, stop_evt)
            if not already and not stop_evt.is_set():
                if stop_evt.wait(PREFETCH_PAUSE_SEC):
                    break
            if idx % 10 == 0:
                log.info(
                    "Progress: %d/%d checked, cached files=%d (%.2f GiB)",
                    idx,
                    len(urls),
                    len(cached_files()),
                    cache_size_bytes() / (1024**3),
                )
        log.info(
            "Prefetch finished: %d/%d files cached (%.2f GiB)",
            len(cached_files()),
            len(urls),
            cache_size_bytes() / (1024**3),
        )
        return

    Gst.init(None)
    player = AerialsPlayer(urls)
    player.run()


if __name__ == "__main__":
    main()
