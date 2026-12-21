"""Live checks against the real MusicBrainz API. Excluded by default.

Run with: uv run pytest -m live --no-cov
These make three MusicBrainz requests, spaced by the normal rate limiter. The Discogs
check runs only when LIVE_DISCOGS_TOKEN is set (the test env clears DISCOGS_TOKEN).
"""

from __future__ import annotations

import pytest

from rights_mcp.clients.musicbrainz import MusicBrainzClient
from rights_mcp.config import load_settings

pytestmark = pytest.mark.live


@pytest.fixture
def mb(monkeypatch: pytest.MonkeyPatch) -> MusicBrainzClient:
    monkeypatch.setenv("RIGHTS_MCP_NO_CACHE", "1")
    return MusicBrainzClient.from_settings(load_settings())


async def test_live_lookup_isrc(mb: MusicBrainzClient) -> None:
    recordings, sources = await mb.lookup_isrc("USIR20400274", with_release_details=False)
    assert any("Brightside" in r.title for r in recordings)
    assert sources


async def test_live_lookup_iswc(mb: MusicBrainzClient) -> None:
    works, _ = await mb.lookup_iswc("T-010.154.505-4")
    assert any(w.title == "Bohemian Rhapsody" for w in works)


async def test_live_search(mb: MusicBrainzClient) -> None:
    _, candidates, _ = await mb.search_recordings("Bohemian Rhapsody", "Queen", 3)
    assert candidates and candidates[0].score >= 90


async def test_live_discogs() -> None:
    import os

    from rights_mcp.clients.discogs import DiscogsClient

    if not os.environ.get("LIVE_DISCOGS_TOKEN"):
        pytest.skip("set LIVE_DISCOGS_TOKEN to run the live Discogs check")
    os.environ["DISCOGS_TOKEN"] = os.environ["LIVE_DISCOGS_TOKEN"]
    client = DiscogsClient.from_settings(load_settings())
    assert client is not None
    results, _ = await client.search("Nirvana Nevermind", "master", 2)
    assert results
