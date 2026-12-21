"""Shared HTTP plumbing: a process-wide rate limiter, retry with backoff, and a SQLite cache.

Every request to an upstream service goes through :class:`HttpClient.get_json`, which:

1. returns a fresh cached response if there is one (no rate-limit token used);
2. otherwise waits for a token from the upstream's shared :class:`RateLimiter`;
3. retries HTTP 503 and 429, timeouts and dropped connections with exponential backoff
   (1 s, 2 s, 4 s), each retry also waiting for a token, so retries can never push the
   rate above the limit;
4. caches successful responses.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx

from rights_mcp.config import Settings

Clock = Callable[[], float]
Sleep = Callable[[float], Awaitable[None]]

# Process-wide time sources. Tests replace these with a fake clock.
monotonic: Clock = time.monotonic
sleep: Sleep = asyncio.sleep

RETRY_STATUSES = frozenset({429, 503})
BACKOFF_SECONDS = (1.0, 2.0, 4.0)
DEFAULT_TIMEOUT = 30.0


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class UpstreamError(Exception):
    """An expected failure talking to an upstream service."""

    code = "upstream_error"

    def __init__(self, message: str, status: int | None = None, url: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.url = url


class RateLimitedError(UpstreamError):
    code = "rate_limited"


class NotFoundError(UpstreamError):
    code = "not_found"


# ---------------------------------------------------------------------------
# Rate limiter
# ---------------------------------------------------------------------------


class RateLimiter:
    """Token bucket with capacity 1: successive acquisitions are at least ``interval`` apart.

    Safe to share across every coroutine in the process. Waiters are served in order.
    """

    def __init__(
        self,
        interval: float = 1.0,
        *,
        clock: Clock | None = None,
        sleep: Sleep | None = None,
    ) -> None:
        self.interval = interval
        self._clock = clock
        self._sleep = sleep
        self._next_allowed = float("-inf")
        self._lock: asyncio.Lock | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    def _get_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._lock is None or self._loop is not loop:
            self._lock = asyncio.Lock()
            self._loop = loop
        return self._lock

    def clock(self) -> float:
        return (self._clock or monotonic)()

    async def sleep(self, seconds: float) -> None:
        await (self._sleep or sleep)(seconds)

    async def acquire(self) -> None:
        async with self._get_lock():
            now = self.clock()
            wait = self._next_allowed - now
            if wait > 0:
                await self.sleep(wait)
                now = self.clock()
            self._next_allowed = max(now, self._next_allowed) + self.interval

    def pause(self, seconds: float) -> None:
        """Push the next allowed request at least ``seconds`` into the future."""
        self._next_allowed = max(self._next_allowed, self.clock() + seconds)


_limiters: dict[str, RateLimiter] = {}


def get_limiter(name: str, interval: float = 1.0) -> RateLimiter:
    """The process-wide limiter for an upstream service. Created on first use."""
    limiter = _limiters.get(name)
    if limiter is None:
        limiter = _limiters[name] = RateLimiter(interval)
    return limiter


def reset_limiters() -> None:
    """Forget all limiters (for tests)."""
    _limiters.clear()


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------


class ResponseCache:
    """SQLite store of response bodies keyed by full URL, with a TTL."""

    def __init__(self, path: Path, ttl_seconds: float, *, clock: Clock = time.time) -> None:
        self.path = path
        self.ttl_seconds = ttl_seconds
        self.clock = clock
        self._lock = threading.Lock()
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        with self._lock, self._conn:
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS responses ("
                " url TEXT PRIMARY KEY, body TEXT NOT NULL, fetched_at REAL NOT NULL)"
            )

    def get(self, url: str) -> tuple[str, float] | None:
        """Return ``(body, fetched_at)`` if a fresh entry exists."""
        with self._lock:
            row = self._conn.execute(
                "SELECT body, fetched_at FROM responses WHERE url = ?", (url,)
            ).fetchone()
        if row is None:
            return None
        body, fetched_at = str(row[0]), float(row[1])
        if self.clock() - fetched_at > self.ttl_seconds:
            return None
        return body, fetched_at

    def has_fresh(self, url: str) -> bool:
        return self.get(url) is not None

    def set(self, url: str, body: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO responses (url, body, fetched_at) VALUES (?, ?, ?)",
                (url, body, self.clock()),
            )

    def close(self) -> None:
        with self._lock:
            self._conn.close()


_caches: dict[Path, ResponseCache] = {}


def get_cache(settings: Settings) -> ResponseCache | None:
    """The process-wide cache for these settings, or ``None`` if caching is disabled."""
    if not settings.cache_enabled:
        return None
    path = settings.cache_dir / "http_cache.sqlite3"
    cache = _caches.get(path)
    if cache is None or cache.ttl_seconds != settings.cache_ttl_seconds:
        if cache is not None:
            cache.close()
        cache = _caches[path] = ResponseCache(path, settings.cache_ttl_seconds)
    return cache


def reset_caches() -> None:
    for cache in _caches.values():
        cache.close()
    _caches.clear()


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------


def build_url(base: str, path: str, params: Mapping[str, str] | None = None) -> str:
    """Join base and path and append params in sorted order, so equal requests share a key."""
    url = base.rstrip("/") + "/" + path.lstrip("/")
    if params:
        url += "?" + urlencode(sorted(params.items()))
    return url


@dataclass(frozen=True)
class FetchResult:
    data: Any
    url: str
    retrieved_at: datetime
    from_cache: bool


class HttpClient:
    """JSON GET client for one upstream service."""

    def __init__(
        self,
        *,
        name: str,
        base_url: str,
        user_agent: str,
        limiter: RateLimiter,
        cache: ResponseCache | None,
        headers: Mapping[str, str] | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        backoff_sleep: Sleep | None = None,
        remaining_header: str | None = None,
    ) -> None:
        self.name = name
        self.base_url = base_url
        self.limiter = limiter
        self.cache = cache
        self.timeout = timeout
        self.backoff_sleep = backoff_sleep
        self.remaining_header = remaining_header
        self.network_requests = 0
        self.headers = {"User-Agent": user_agent, "Accept": "application/json", **(headers or {})}

    def url_for(self, path: str, params: Mapping[str, str] | None = None) -> str:
        return build_url(self.base_url, path, params)

    def is_cached(self, path: str, params: Mapping[str, str] | None = None) -> bool:
        return self.cache is not None and self.cache.has_fresh(self.url_for(path, params))

    async def get_json(self, path: str, params: Mapping[str, str] | None = None) -> FetchResult:
        url = self.url_for(path, params)
        if self.cache is not None:
            hit = self.cache.get(url)
            if hit is not None:
                body, fetched_at = hit
                return FetchResult(
                    data=json.loads(body),
                    url=url,
                    retrieved_at=datetime.fromtimestamp(fetched_at, UTC),
                    from_cache=True,
                )

        response = await self._get_with_retry(url)
        try:
            data = response.json()
        except ValueError as exc:
            raise UpstreamError(f"{self.name} returned invalid JSON.", 200, url) from exc
        if self.cache is not None:
            self.cache.set(url, response.text)
        return FetchResult(data=data, url=url, retrieved_at=datetime.now(UTC), from_cache=False)

    async def _get_with_retry(self, url: str) -> httpx.Response:
        attempts = len(BACKOFF_SECONDS) + 1
        async with httpx.AsyncClient(headers=self.headers, timeout=self.timeout) as client:
            for attempt in range(attempts):
                await self.limiter.acquire()
                self.network_requests += 1
                try:
                    response = await client.get(url)
                except httpx.TransportError as exc:
                    # Timeouts and dropped connections are usually transient.
                    if attempt < attempts - 1:
                        await (self.backoff_sleep or sleep)(BACKOFF_SECONDS[attempt])
                        continue
                    detail = str(exc) or type(exc).__name__
                    raise UpstreamError(
                        f"Could not reach {self.name} after {attempts} attempts: {detail}",
                        None,
                        url,
                    ) from exc
                self._note_remaining(response)
                if response.status_code in RETRY_STATUSES:
                    if attempt < attempts - 1:
                        await (self.backoff_sleep or sleep)(BACKOFF_SECONDS[attempt])
                        continue
                    raise RateLimitedError(
                        f"{self.name} is refusing requests (HTTP {response.status_code}) after "
                        f"{attempts} attempts.",
                        response.status_code,
                        url,
                    )
                if response.status_code == 404:
                    raise NotFoundError(f"{self.name} has no record at this URL.", 404, url)
                if response.status_code >= 400:
                    raise UpstreamError(
                        f"{self.name} returned HTTP {response.status_code}.",
                        response.status_code,
                        url,
                    )
                return response
        raise AssertionError("unreachable")  # pragma: no cover

    def _note_remaining(self, response: httpx.Response) -> None:
        if not self.remaining_header:
            return
        raw = response.headers.get(self.remaining_header)
        if raw is None:
            return
        try:
            remaining = int(raw)
        except ValueError:
            return
        if remaining <= 1:
            # The window is 60 s; wait for it to roll over rather than collect 429s.
            self.limiter.pause(60.0)
        elif remaining <= 5:
            self.limiter.pause(5.0)
