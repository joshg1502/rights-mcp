"""Discogs client and tool tests.

The Discogs fixtures are synthetic (see the note in each file): no token was available
when they were written. Re-record with scripts/record_fixtures.py --discogs.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
import respx
from fastmcp import Client

from rights_mcp.clients.discogs import DiscogsClient, parse_result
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


def test_parse_result_handles_sparse_fields() -> None:
    items = body_for("discogs", "type=release")["results"]
    full = parse_result(items[0], "release")
    assert full.label == "EMI"
    assert full.catalogue_number == "EMTC 103"
    assert full.barcodes[0] == "5 099906 400417"
    assert full.format == "Vinyl, LP, Album, Stereo"
    assert full.discogs_url == "https://www.discogs.com/release/1191545-Queen-A-Night-At-The-Opera"
    sparse = parse_result(items[2], "release")
    assert sparse.year is None and sparse.label is None and sparse.barcodes == []
    minimal = parse_result({"id": 7, "barcode": "123", "uri": "https://x/y"}, "master")
    assert minimal.type == "master" and minimal.barcodes == ["123"]
    assert minimal.discogs_url == "https://x/y"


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
    assert data["results"][1]["barcodes"] == ["602527643444"]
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
