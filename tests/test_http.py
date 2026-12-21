from __future__ import annotations

import itertools
import time
from pathlib import Path

import httpx
import pytest
import respx

from rights_mcp.clients.http import (
    BACKOFF_SECONDS,
    HttpClient,
    NotFoundError,
    RateLimitedError,
    RateLimiter,
    ResponseCache,
    UpstreamError,
    build_url,
    get_cache,
)
from rights_mcp.config import load_settings
from tests.conftest import FakeClock

URL = "https://mb.test/ws/2/isrc/GBAYE0601498?fmt=json"


def make_client(
    clock: FakeClock, cache: ResponseCache | None = None, remaining_header: str | None = None
) -> HttpClient:
    return HttpClient(
        name="MusicBrainz",
        base_url="https://mb.test/ws/2/",
        user_agent="rights-mcp/test ( test )",
        limiter=RateLimiter(1.0, clock=clock, sleep=clock.sleep),
        cache=cache,
        backoff_sleep=clock.sleep,
        remaining_header=remaining_header,
    )


def test_build_url_sorts_params() -> None:
    assert build_url("https://x/ws/2/", "/isrc/A", {"inc": "a+b", "fmt": "json"}) == (
        "https://x/ws/2/isrc/A?fmt=json&inc=a%2Bb"
    )
    assert build_url("https://x", "y") == "https://x/y"


@respx.mock
async def test_sends_user_agent_and_returns_json(fake_clock: FakeClock) -> None:
    route = respx.get(URL).mock(return_value=httpx.Response(200, json={"a": 1}))
    result = await make_client(fake_clock).get_json("isrc/GBAYE0601498", {"fmt": "json"})
    assert result.data == {"a": 1}
    assert result.url == URL
    assert not result.from_cache
    assert route.calls[0].request.headers["User-Agent"] == "rights-mcp/test ( test )"


@respx.mock
async def test_503_then_200_succeeds(fake_clock: FakeClock) -> None:
    route = respx.get(URL).mock(
        side_effect=[httpx.Response(503), httpx.Response(200, json={"ok": True})]
    )
    result = await make_client(fake_clock).get_json("isrc/GBAYE0601498", {"fmt": "json"})
    assert result.data == {"ok": True}
    assert route.call_count == 2
    assert 1.0 in fake_clock.sleeps  # first backoff


@respx.mock
async def test_repeated_503_gives_rate_limit_error(fake_clock: FakeClock) -> None:
    route = respx.get(URL).mock(return_value=httpx.Response(503))
    with pytest.raises(RateLimitedError) as info:
        await make_client(fake_clock).get_json("isrc/GBAYE0601498", {"fmt": "json"})
    assert info.value.code == "rate_limited"
    assert info.value.status == 503
    assert route.call_count == len(BACKOFF_SECONDS) + 1
    # Backoffs of 1, 2, 4 seconds were all taken.
    for delay in BACKOFF_SECONDS:
        assert delay in fake_clock.sleeps


@respx.mock
async def test_retries_respect_limiter(fake_clock: FakeClock) -> None:
    hits: list[float] = []

    def record(request: httpx.Request) -> httpx.Response:
        hits.append(fake_clock())
        return httpx.Response(503)

    respx.get(URL).mock(side_effect=record)
    with pytest.raises(RateLimitedError):
        await make_client(fake_clock).get_json("isrc/GBAYE0601498", {"fmt": "json"})
    gaps = [b - a for a, b in itertools.pairwise(hits)]
    assert all(gap >= 1.0 for gap in gaps)


@respx.mock
async def test_404_is_not_found(fake_clock: FakeClock) -> None:
    respx.get(URL).mock(return_value=httpx.Response(404, json={"error": "Not Found"}))
    with pytest.raises(NotFoundError):
        await make_client(fake_clock).get_json("isrc/GBAYE0601498", {"fmt": "json"})


@respx.mock
async def test_other_errors(fake_clock: FakeClock) -> None:
    respx.get(URL).mock(return_value=httpx.Response(500))
    with pytest.raises(UpstreamError, match="HTTP 500"):
        await make_client(fake_clock).get_json("isrc/GBAYE0601498", {"fmt": "json"})


@respx.mock
async def test_network_error(fake_clock: FakeClock) -> None:
    respx.get(URL).mock(side_effect=httpx.ConnectError("boom"))
    with pytest.raises(UpstreamError, match="Could not reach MusicBrainz after 4 attempts"):
        await make_client(fake_clock).get_json("isrc/GBAYE0601498", {"fmt": "json"})


@respx.mock
async def test_invalid_json(fake_clock: FakeClock) -> None:
    respx.get(URL).mock(return_value=httpx.Response(200, text="<html>"))
    with pytest.raises(UpstreamError, match="invalid JSON"):
        await make_client(fake_clock).get_json("isrc/GBAYE0601498", {"fmt": "json"})


@respx.mock
async def test_cache_hit_skips_network_and_limiter(
    fake_clock: FakeClock, tmp_path: Path, request: pytest.FixtureRequest
) -> None:
    cache = ResponseCache(tmp_path / "c.sqlite3", ttl_seconds=60)
    request.addfinalizer(cache.close)
    route = respx.get(URL).mock(return_value=httpx.Response(200, json={"n": 1}))
    client = make_client(fake_clock, cache)
    assert not client.is_cached("isrc/GBAYE0601498", {"fmt": "json"})
    first = await client.get_json("isrc/GBAYE0601498", {"fmt": "json"})
    second = await client.get_json("isrc/GBAYE0601498", {"fmt": "json"})
    assert route.call_count == 1
    assert not first.from_cache and second.from_cache
    assert second.data == {"n": 1}
    assert client.is_cached("isrc/GBAYE0601498", {"fmt": "json"})
    assert fake_clock.sleeps == []


@respx.mock
async def test_errors_are_not_cached(
    fake_clock: FakeClock, tmp_path: Path, request: pytest.FixtureRequest
) -> None:
    cache = ResponseCache(tmp_path / "c.sqlite3", ttl_seconds=60)
    request.addfinalizer(cache.close)
    respx.get(URL).mock(return_value=httpx.Response(404))
    with pytest.raises(NotFoundError):
        await make_client(fake_clock, cache).get_json("isrc/GBAYE0601498", {"fmt": "json"})
    assert cache.get(URL) is None


def test_cache_ttl_expiry(tmp_path: Path) -> None:
    now = [time.time()]
    cache = ResponseCache(tmp_path / "c.sqlite3", ttl_seconds=10, clock=lambda: now[0])
    cache.set("u", "{}")
    assert cache.get("u") is not None
    now[0] += 11
    assert cache.get("u") is None
    assert not cache.has_fresh("u")
    cache.close()


def test_get_cache_respects_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    cache = get_cache(load_settings())
    assert cache is not None
    assert get_cache(load_settings()) is cache
    monkeypatch.setenv("RIGHTS_MCP_CACHE_TTL_DAYS", "1")
    assert get_cache(load_settings()) is not cache
    monkeypatch.setenv("RIGHTS_MCP_NO_CACHE", "1")
    assert get_cache(load_settings()) is None


@respx.mock
async def test_remaining_header_slows_down(fake_clock: FakeClock) -> None:
    header = "X-Discogs-Ratelimit-Remaining"
    respx.get(URL).mock(
        side_effect=[
            httpx.Response(200, json={}, headers={header: "1"}),
            httpx.Response(200, json={}, headers={header: "4"}),
            httpx.Response(200, json={}, headers={header: "junk"}),
            httpx.Response(200, json={}),
        ]
    )
    client = make_client(fake_clock, remaining_header=header)
    await client.get_json("isrc/GBAYE0601498", {"fmt": "json"})
    await client.get_json("isrc/GBAYE0601498", {"fmt": "json"})
    assert fake_clock.sleeps and fake_clock.sleeps[0] >= 59
    await client.get_json("isrc/GBAYE0601498", {"fmt": "json"})
    assert fake_clock.sleeps[-1] >= 4.9
    await client.get_json("isrc/GBAYE0601498", {"fmt": "json"})


@respx.mock
async def test_timeout_is_retried(fake_clock: FakeClock) -> None:
    route = respx.get(URL).mock(
        side_effect=[httpx.ReadTimeout("slow"), httpx.Response(200, json={"ok": 1})]
    )
    result = await make_client(fake_clock).get_json("isrc/GBAYE0601498", {"fmt": "json"})
    assert result.data == {"ok": 1}
    assert route.call_count == 2


@respx.mock
async def test_repeated_timeouts_give_upstream_error(fake_clock: FakeClock) -> None:
    respx.get(URL).mock(side_effect=httpx.ReadTimeout("slow"))
    with pytest.raises(UpstreamError, match="after 4 attempts: slow"):
        await make_client(fake_clock).get_json("isrc/GBAYE0601498", {"fmt": "json"})
