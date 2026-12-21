"""The limiter must keep MusicBrainz requests at least 1 second apart, whatever the concurrency."""

from __future__ import annotations

import asyncio
import itertools

import httpx
import respx

from rights_mcp.clients.http import HttpClient, RateLimiter, get_limiter, reset_limiters
from tests.conftest import FakeClock


async def test_limiter_spaces_concurrent_acquisitions(fake_clock: FakeClock) -> None:
    limiter = RateLimiter(1.0, clock=fake_clock, sleep=fake_clock.sleep)
    times: list[float] = []

    async def take() -> None:
        await limiter.acquire()
        times.append(fake_clock())

    await asyncio.gather(*(take() for _ in range(5)))
    gaps = [b - a for a, b in itertools.pairwise(times)]
    assert len(times) == 5
    assert all(gap >= 1.0 for gap in gaps), gaps


async def test_limiter_does_not_wait_after_idle(fake_clock: FakeClock) -> None:
    limiter = RateLimiter(1.0, clock=fake_clock, sleep=fake_clock.sleep)
    await limiter.acquire()
    fake_clock.now += 5
    await limiter.acquire()
    assert fake_clock.sleeps == []


async def test_limiter_pause(fake_clock: FakeClock) -> None:
    limiter = RateLimiter(1.0, clock=fake_clock, sleep=fake_clock.sleep)
    limiter.pause(30)
    await limiter.acquire()
    assert fake_clock.sleeps == [30]


def test_get_limiter_is_shared() -> None:
    assert get_limiter("musicbrainz") is get_limiter("musicbrainz")
    assert get_limiter("musicbrainz") is not get_limiter("discogs")
    first = get_limiter("musicbrainz")
    reset_limiters()
    assert get_limiter("musicbrainz") is not first


@respx.mock
async def test_five_concurrent_lookups_are_spaced(fake_clock: FakeClock) -> None:
    """Five concurrent HTTP lookups through one shared limiter hit the wire >= 1 s apart."""
    hits: list[float] = []

    def record(request: httpx.Request) -> httpx.Response:
        hits.append(fake_clock())
        return httpx.Response(200, json={"ok": True})

    respx.get(url__startswith="https://mb.test/").mock(side_effect=record)
    limiter = RateLimiter(1.0, clock=fake_clock, sleep=fake_clock.sleep)
    client = HttpClient(
        name="MB", base_url="https://mb.test/", user_agent="t", limiter=limiter, cache=None
    )
    await asyncio.gather(*(client.get_json(f"isrc/X{i}") for i in range(5)))
    gaps = [b - a for a, b in itertools.pairwise(hits)]
    assert len(hits) == 5
    assert all(gap >= 1.0 for gap in gaps), gaps


async def test_default_limiter_uses_patched_clock(no_sleep: FakeClock) -> None:
    limiter = get_limiter("musicbrainz")
    for _ in range(3):
        await limiter.acquire()
    assert no_sleep.sleeps == [1.0, 1.0]
