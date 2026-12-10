#!/usr/bin/env python3
"""Bluetooth-aware download throttling helper for HiFi-Receiver.

Queries audio_arbiter's local HTTP API (127.0.0.1:3680/status) and adapts
download concurrency + bandwidth limits when Bluetooth audio is active so the
AP6256 combo Wi-Fi/BT chip stays free of audio dropouts.
"""

from contextlib import contextmanager
from dataclasses import dataclass
import json
import os
import threading
import time
from typing import Optional
import urllib.request

ARBITER_STATUS_URL = os.environ.get("ARBITER_STATUS_URL", "http://127.0.0.1:3680/status")
DEFAULT_MAX_WORKERS = 3
BT_THROTTLE_MAX_WORKERS = 1
BT_THROTTLE_RATE_LIMIT = "500K"


@dataclass(frozen=True)
class ThrottleState:
    throttled: bool
    max_workers: int
    rate_limit: Optional[str]
    reason: str = ""


def query_throttle_state(
    status_url=ARBITER_STATUS_URL,
    normal_workers=DEFAULT_MAX_WORKERS,
    bt_workers=BT_THROTTLE_MAX_WORKERS,
    bt_rate_limit=BT_THROTTLE_RATE_LIMIT,
    timeout=0.8,
):
    """Return current download throttle recommendation from audio_arbiter."""
    try:
        req = urllib.request.Request(status_url, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        bt_active = bool(data.get("throttle_downloads") or data.get("bt_active"))
        if bt_active:
            rate = str(data.get("recommended_rate_limit") or bt_rate_limit)
            workers = max(1, int(data.get("recommended_concurrency") or bt_workers))
            return ThrottleState(
                throttled=True,
                max_workers=workers,
                rate_limit=rate,
                reason="bluetooth_active",
            )
    except Exception:
        pass
    return ThrottleState(
        throttled=False,
        max_workers=max(1, int(normal_workers)),
        rate_limit=None,
        reason="normal",
    )


class AdaptiveDownloadGate:
    """Thread-safe gate limiting concurrent downloads while Bluetooth is active."""

    def __init__(
        self,
        status_url=ARBITER_STATUS_URL,
        normal_workers=DEFAULT_MAX_WORKERS,
        bt_workers=BT_THROTTLE_MAX_WORKERS,
        bt_rate_limit=BT_THROTTLE_RATE_LIMIT,
        cache_ttl=1.5,
        poll_interval=0.5,
    ):
        self.status_url = status_url
        self.normal_workers = max(1, int(normal_workers))
        self.bt_workers = max(1, int(bt_workers))
        self.bt_rate_limit = bt_rate_limit
        self.cache_ttl = cache_ttl
        self.poll_interval = poll_interval

        self._cond = threading.Condition()
        self._active_downloads = 0
        self._cached_state = None
        self._cached_at = 0.0

    def get_state(self, force=False):
        now = time.monotonic()
        if not force and self._cached_state is not None and (now - self._cached_at) < self.cache_ttl:
            return self._cached_state
        state = query_throttle_state(
            status_url=self.status_url,
            normal_workers=self.normal_workers,
            bt_workers=self.bt_workers,
            bt_rate_limit=self.bt_rate_limit,
        )
        self._cached_state = state
        self._cached_at = now
        return state

    @contextmanager
    def acquire(self, cancel_event=None):
        """Acquire a download slot respecting dynamic BT concurrency limits."""
        with self._cond:
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise RuntimeError("Download cancelled")
                state = self.get_state()
                if self._active_downloads < state.max_workers:
                    self._active_downloads += 1
                    break
                self._cond.wait(timeout=self.poll_interval)
        try:
            yield state
        finally:
            with self._cond:
                self._active_downloads = max(0, self._active_downloads - 1)
                self._cond.notify_all()
