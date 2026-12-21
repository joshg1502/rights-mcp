from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from rights_mcp.clients import http

ENV_VARS = (
    "RIGHTS_MCP_CONTACT",
    "RIGHTS_MCP_CACHE_TTL_DAYS",
    "RIGHTS_MCP_NO_CACHE",
    "RIGHTS_MCP_CACHE_DIR",
    "DISCOGS_TOKEN",
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    """Every test starts with no rights-mcp env vars and a private cache directory."""
    for name in ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("RIGHTS_MCP_CACHE_DIR", str(tmp_path / "cache"))
    http.reset_limiters()
    http.reset_caches()
    yield
    http.reset_limiters()
    http.reset_caches()


class FakeClock:
    """A monotonic clock that only moves when something sleeps on it."""

    def __init__(self, start: float = 1000.0) -> None:
        self.now = start
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


@pytest.fixture
def fake_clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    """Swap the process-wide clock and sleep used by limiters and backoff for a fake clock.

    Network-backed tests use this so they run instantly while still going through the
    real limiter and retry logic.
    """
    clock = FakeClock()
    monkeypatch.setattr(http, "monotonic", clock)
    monkeypatch.setattr(http, "sleep", clock.sleep)
    return clock
