"""Discogs client and tool tests, against responses recorded from the live API (December 2026).

Re-record with:
    DISCOGS_TOKEN=... uv run python scripts/record_fixtures.py --discogs --no-musicbrainz
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
import respx
from fastmcp import Client

from rights_mcp.clients.discogs import DiscogsClient, parse_result, split_barcodes
from rights_mcp.config import load_settings
from rights_mcp.server import mcp
from tests.conftest import FakeClock
from tests.fixtures_util import FixtureServer, body_for


@pytest.fixture
def token(monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("DISCOGS_TOKEN", "test-token")
    return "test-token"


@pytest.fixture
def discogs_server(respx_mock: respx.MockRouter, no_sleep: FakeClock) -> FixtureServer:
    server = FixtureServer("discogs")
    server.install(respx_mock, "https://api.discogs.com/")
    return server


async def call(args: dict[str, Any]) -> dict[str, Any]:
    async with Client(mcp) as client:
        result = await client.call_tool("discogs_search", args)
    assert result.structured_content is not None
    return result.structured_content


def test_parse_result_on_recorded_releases() -> None:
    items = body_for("discogs", "type=release")["results"]
    reissue = parse_result(items[0], "release")
    assert reissue.label == "Hollywood Records"
    assert reissue.catalogue_number == "D000262001"
    # Discogs lists the barcode twice (UPC-A and EAN-13 spellings): it comes back once.
    assert reissue.barcodes == ["050087128760"]
    assert reissue.format == "Vinyl, LP, Album, Reissue, Remastered"
    assert (
        reissue.discogs_url == "https://www.discogs.com/release/2170885-Queen-A-Night-At-The-Opera"
    )
    original = parse_result(items[1], "release")
    assert original.year == "1975" and original.label == "EMI"
    # The 1975 LP has no barcode, only matrix etchings: none of them pose as barcodes.
    assert original.barcodes == []
    assert "YAX.5063" in original.other_identifiers
    assert len(original.labels) == len(set(original.labels))


def test_parse_result_handles_sparse_fields() -> None:
    sparse = parse_result({"id": 9, "title": "Untitled"}, "release")
    assert sparse.year is None and sparse.label is None and sparse.barcodes == []
    assert sparse.discogs_url == "https://www.discogs.com/release/9"
    minimal = parse_result({"id": 7, "barcode": "123", "uri": "https://x/y"}, "master")
    assert minimal.type == "master" and minimal.barcodes == []
    assert minimal.other_identifiers == ["123"]
    assert minimal.discogs_url == "https://x/y"


def test_split_barcodes() -> None:
    barcodes, other = split_barcodes(
        ["7 2064-24425-1 7", "720642442517", "0720642442517", "5099902987124", " BMI ", "BMI",
         "IFPI LG33", "4006381333931"]
    )  # fmt: skip
    # Same UPC three ways counts once; 5099902987124 fails its check digit.
    assert barcodes == ["720642442517", "4006381333931"]
    assert other == ["5099902987124", "BMI", "IFPI LG33"]


def test_client_needs_token() -> None:
    assert DiscogsClient.from_settings(load_settings()) is None


async def test_tool_without_token_explains_how_to_enable() -> None:
    data = await call({"query": "Nevermind"})
    assert data["error"]["code"] == "not_configured"
    assert "DISCOGS_TOKEN" in data["error"]["message"]
    assert "discogs.com/settings/developers" in data["error"]["hint"]


async def test_tool_lists_discogs_even_without_token() -> None:
    async with Client(mcp) as client:
        names = {t.name for t in await client.list_tools()}
    assert "discogs_search" in names


async def test_search_releases(token: str, discogs_server: FixtureServer) -> None:
    data = await call({"query": "Queen A Night At The Opera", "limit": 3})
    assert data["error"] is None
    assert len(data["results"]) == 3
    assert data["results"][0]["barcodes"] == ["050087128760"]
    assert data["results"][2]["barcodes"] == ["602537327713"]
    assert data["sources"][0]["name"] == "Discogs"
    assert data["sources"][0]["url"].startswith("https://www.discogs.com/search/")


async def test_search_masters_sends_auth_and_user_agent(
    token: str, respx_mock: respx.MockRouter, no_sleep: FakeClock
) -> None:
    server = FixtureServer("discogs")
    route = respx_mock.get(url__startswith="https://api.discogs.com/").mock(side_effect=server)
    data = await call({"query": "Nirvana Nevermind", "type": "master", "limit": 2})
    assert data["results"][0]["type"] == "master"
    request = route.calls[0].request
    assert request.headers["Authorization"] == "Discogs token=test-token"
    assert request.headers["User-Agent"].startswith("rights-mcp/")


@pytest.mark.parametrize(
    ("status", "code", "text"),
    [(401, "not_configured", "rejected the token"), (429, "rate_limited", "60 requests"),
     (500, "upstream_error", "HTTP 500")],
)  # fmt: skip
async def test_search_errors(
    token: str, respx_mock: respx.MockRouter, no_sleep: FakeClock, status: int, code: str,
    text: str,
) -> None:  # fmt: skip
    respx_mock.get(url__startswith="https://api.discogs.com/").mock(
        return_value=httpx.Response(status)
    )
    data = await call({"query": "anything"})
    assert data["error"]["code"] == code
    assert text in (data["error"]["message"] + (data["error"]["hint"] or ""))
