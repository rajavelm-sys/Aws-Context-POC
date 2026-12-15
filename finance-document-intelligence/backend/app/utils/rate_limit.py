"""In-memory request limits for the local demo.

Three things are limited, because each one costs money or writes to AWS:

* ``assistant``: every question calls Bedrock (metered per call);
* ``upload``: every accepted file is written to S3;
* ``ingest``: every request can start a Knowledge Base ingestion job.

How it works: a sliding window of the last 60 seconds per limit, and a cap on uploads that are received at the same
time (each upload is held in memory while it is checked).

LIMITS OF THIS DESIGN: the counters live in this process only. They are correct for the single-process local demo this
application is. They are NOT shared between workers or instances, they reset when the backend restarts (including an
auto-reload), and they do not tell clients apart (there is one person, on this machine). A deployment with several
processes would need a shared store.
"""
from __future__ import annotations

import math
import threading
import time
from collections import deque
from contextlib import contextmanager
from typing import Callable, Iterator

from fastapi import Request

from app.config import Settings
from app.utils.exceptions import RateLimited, UploadBusy

WINDOW_SECONDS = 60.0
UPLOAD_BUSY_RETRY_SECONDS = 5

_WHAT = {"assistant": "questions", "upload": "uploads", "ingest": "ingestion requests"}


class SlidingWindowLimiter:
    """At most ``limit`` hits in any ``window`` seconds. Thread-safe; the clock can be replaced in tests."""

    def __init__(self, limit: int, window: float = WINDOW_SECONDS, clock: Callable[[], float] = time.monotonic) -> None:
        self._limit = limit
        self._window = window
        self._clock = clock
        self._hits: deque[float] = deque()
        self._lock = threading.Lock()

    @property
    def limit(self) -> int:
        return self._limit

    def try_acquire(self) -> float:
        """0.0 when the request is allowed (and counted); otherwise the seconds until a slot frees up."""
        with self._lock:
            now = self._clock()
            while self._hits and self._hits[0] <= now - self._window:
                self._hits.popleft()
            if len(self._hits) >= self._limit:
                return max(self._hits[0] + self._window - now, 0.001)
            self._hits.append(now)
            return 0.0


class RateLimits:
    """The limits of one application instance, built from the settings."""

    def __init__(self, settings: Settings, clock: Callable[[], float] = time.monotonic) -> None:
        self._limiters = {
            "assistant": SlidingWindowLimiter(settings.assistant_rate_limit_per_minute, clock=clock),
            "upload": SlidingWindowLimiter(settings.upload_rate_limit_per_minute, clock=clock),
            "ingest": SlidingWindowLimiter(settings.ingest_rate_limit_per_minute, clock=clock),
        }
        self._max_uploads = settings.upload_max_concurrent
        self._upload_slots = threading.Semaphore(settings.upload_max_concurrent)

    def check(self, name: str) -> None:
        """Count one request against ``name`` or raise ``RateLimited`` (HTTP 429) with the time to wait."""
        limiter = self._limiters[name]
        wait = limiter.try_acquire()
        if wait > 0:
            seconds = max(1, math.ceil(wait))
            raise RateLimited(
                f"Too many {_WHAT[name]}: the limit is {limiter.limit} per minute. Try again in {seconds} seconds.",
                details={"limit_per_minute": limiter.limit, "retry_after_seconds": seconds},
            )

    @contextmanager
    def upload_slot(self) -> Iterator[None]:
        """Hold one of the concurrent-upload slots, or raise ``UploadBusy`` at once (it never waits)."""
        if not self._upload_slots.acquire(blocking=False):
            raise UploadBusy(
                f"{self._max_uploads} upload(s) are already being received. Wait for one to finish and try again.",
                details={"max_concurrent": self._max_uploads, "retry_after_seconds": UPLOAD_BUSY_RETRY_SECONDS},
            )
        try:
            yield
        finally:
            self._upload_slots.release()


def limits_of(request: Request) -> RateLimits:
    return request.app.state.limits


# Route dependencies: ``dependencies=[Depends(limit_assistant)]``.
def limit_assistant(request: Request) -> None:
    limits_of(request).check("assistant")


def limit_upload(request: Request) -> None:
    limits_of(request).check("upload")


def limit_ingest(request: Request) -> None:
    limits_of(request).check("ingest")
