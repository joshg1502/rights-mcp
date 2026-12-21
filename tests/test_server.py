from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from fastmcp import Client

from rights_mcp.server import main, mcp
from tests.conftest import FakeClock
from tests.fixtures_util import FixtureServer


async def test_server_connects() -> None:
    async with Client(mcp) as client:
        tools = await client.list_tools()
        assert isinstance(tools, list)


async def test_validate_identifiers_tool() -> None:
    async with Client(mcp) as client:
        result = await client.call_tool(
            "validate_identifiers", {"codes": ["T-034.524.680-1", "T-034.524.680-2", "junk"]}
        )
        data = result.structured_content
        assert data is not None
        assert data["valid_count"] == 1
        assert data["invalid_count"] == 2
        assert data["results"][0]["normalised"] == "T-034.524.680-1"


async def test_validate_identifiers_rejects_too_many() -> None:
    async with Client(mcp) as client:
        result = await client.call_tool(
            "validate_identifiers", {"codes": ["x"] * 1001}, raise_on_error=False
        )
        assert result.is_error


def test_main_runs_stdio(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, object]] = []
    monkeypatch.setattr(mcp, "run", lambda **kw: calls.append(kw))
    main()
    assert calls == [{"show_banner": False}]


async def test_check_splits_tool_with_rows() -> None:
    rows = [
        {"work_id": "W1", "party_name": "A", "role": "composer", "share": 60, "ipi": "00523879412"},
        {"work_id": "W1", "party_name": "B", "role": "composer", "share": 60, "ipi": "00523879413"},
    ]
    async with Client(mcp) as client:
        result = await client.call_tool("check_splits", {"rows": rows})
        data = result.structured_content
        assert data is not None
        assert data["error"] is None
        assert data["summary"]["works_with_errors"] == 1
        assert "120%" in data["issues"][0]["message"]


async def test_check_splits_tool_with_csv_path() -> None:
    path = Path(__file__).parent.parent / "examples" / "splits.csv"
    async with Client(mcp) as client:
        result = await client.call_tool("check_splits", {"csv_path": str(path)})
        assert result.structured_content is not None
        assert result.structured_content["summary"]["works_checked"] == 10


@pytest.mark.parametrize(
    ("args", "code"),
    [
        ({}, "invalid_input"),
        ({"csv_text": "a,b\n1,2\n", "csv_path": "x.csv"}, "invalid_input"),
        ({"csv_path": "/nonexistent/splits.csv"}, "file_error"),
        ({"csv_text": "a,b\n1,2\n"}, "invalid_input"),
        ({"csv_text": "work_id,party_name,role,share\n"}, "invalid_input"),
    ],
)
async def test_check_splits_tool_errors(args: dict[str, object], code: str) -> None:
    async with Client(mcp) as client:
        result = await client.call_tool("check_splits", args)
        assert result.structured_content is not None
        assert result.structured_content["error"]["code"] == code


async def test_check_splits_unreadable_file(tmp_path: Path) -> None:
    bad = tmp_path / "bad.csv"
    bad.write_bytes(b"\xff\xfe\x00bad")
    async with Client(mcp) as client:
        result = await client.call_tool("check_splits", {"csv_path": str(bad)})
        assert result.structured_content is not None
        assert result.structured_content["error"]["code"] == "file_error"


# ---------------------------------------------------------------------------
# MusicBrainz tools (served from recorded fixtures)
# ---------------------------------------------------------------------------


@pytest.fixture
def mb_server(respx_mock: respx.MockRouter, no_sleep: FakeClock) -> FixtureServer:
    server = FixtureServer("musicbrainz")
    server.install(respx_mock, "https://musicbrainz.org/")
    return server


async def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    async with Client(mcp) as client:
        result = await client.call_tool(name, args)
        assert result.structured_content is not None
        return result.structured_content


async def test_lookup_isrc_tool(mb_server: FixtureServer) -> None:
    data = await call("lookup_isrc", {"isrc": "GB-UM7-10-29604"})
    assert data["found"] is True
    assert data["isrc"] == "GBUM71029604"
    assert len(data["recordings"]) == 2
    assert "2 different recordings" in data["hint"]
    assert data["sources"][0]["url"] == "https://musicbrainz.org/isrc/GBUM71029604"


async def test_lookup_isrc_single(mb_server: FixtureServer) -> None:
    data = await call("lookup_isrc", {"isrc": "USIR20400274"})
    assert data["found"] is True
    assert data["hint"] is None
    assert data["recordings"][0]["releases"]


async def test_lookup_isrc_tool_invalid_makes_no_request(mb_server: FixtureServer) -> None:
    data = await call("lookup_isrc", {"isrc": "GB-UM7"})
    assert data["error"]["code"] == "invalid_identifier"
    assert mb_server.hits == []


async def test_lookup_isrc_tool_not_found(mb_server: FixtureServer) -> None:
    data = await call("lookup_isrc", {"isrc": "ZZZZZ9999999"})
    assert data["found"] is False
    assert "doesn't mean the ISRC is invalid" in data["hint"]
    assert data["error"] is None
    assert data["sources"][0]["url"] == "https://musicbrainz.org/isrc/ZZZZZ9999999"


async def test_lookup_isrc_tool_rate_limited(
    respx_mock: respx.MockRouter, no_sleep: FakeClock
) -> None:
    respx_mock.get(url__startswith="https://musicbrainz.org/").mock(
        return_value=httpx.Response(503)
    )
    data = await call("lookup_isrc", {"isrc": "USIR20400274"})
    assert data["error"]["code"] == "rate_limited"


async def test_lookup_iswc_tool(mb_server: FixtureServer) -> None:
    data = await call("lookup_iswc", {"iswc": "T0101545054"})
    assert data["iswc"] == "T-010.154.505-4"
    assert data["found"] is True
    english = next(w for w in data["works"] if w["title"] == "Bohemian Rhapsody")
    assert {w["role"] for w in english["writers"]} == {"composer", "lyricist"}
    assert english["publishers"]
    assert data["sources"]


async def test_lookup_iswc_tool_bad_check_digit(mb_server: FixtureServer) -> None:
    data = await call("lookup_iswc", {"iswc": "T-010.154.505-5"})
    assert data["error"]["code"] == "invalid_identifier"
    assert "should be 4" in data["error"]["message"]
    assert mb_server.hits == []


async def test_lookup_iswc_tool_not_found(mb_server: FixtureServer) -> None:
    data = await call("lookup_iswc", {"iswc": "T-900.000.000-0"})
    assert data["found"] is False
    assert data["sources"][0]["url"] == "https://musicbrainz.org/iswc/T-900.000.000-0"


async def test_lookup_iswc_tool_upstream_error(
    respx_mock: respx.MockRouter, no_sleep: FakeClock
) -> None:
    respx_mock.get(url__startswith="https://musicbrainz.org/").mock(
        return_value=httpx.Response(500)
    )
    data = await call("lookup_iswc", {"iswc": "T-010.154.505-4"})
    assert data["error"]["code"] == "upstream_error"


async def test_get_work_tool(mb_server: FixtureServer) -> None:
    data = await call("get_work", {"mbid": "41C94A08-A551-3C86-BB17-D9A52E3A618B"})
    assert data["found"] is True
    assert data["work"]["title"] == "Bohemian Rhapsody"
    assert data["work"]["recordings"]
    assert len(data["sources"]) == 2


async def test_get_work_tool_errors(respx_mock: respx.MockRouter, no_sleep: FakeClock) -> None:
    data = await call("get_work", {"mbid": "not-a-uuid"})
    assert data["error"]["code"] == "invalid_identifier"
    route = respx_mock.get(url__startswith="https://musicbrainz.org/")
    route.mock(return_value=httpx.Response(404))
    data = await call("get_work", {"mbid": "00000000-0000-0000-0000-000000000000"})
    assert data["found"] is False
    assert data["sources"][0]["url"].endswith("/work/00000000-0000-0000-0000-000000000000")
    route.mock(return_value=httpx.Response(502))
    data = await call("get_work", {"mbid": "00000000-0000-0000-0000-000000000000"})
    assert data["error"]["code"] == "upstream_error"


async def test_search_recordings_tool(mb_server: FixtureServer) -> None:
    data = await call("search_recordings", {"title": "Bohemian Rhapsody", "artist": "Queen"})
    assert data["found"] is True
    assert len(data["candidates"]) == 5
    assert data["query"] == 'recording:"Bohemian Rhapsody" AND artist:"Queen"'


async def test_search_recordings_tool_empty_and_errors(
    respx_mock: respx.MockRouter, no_sleep: FakeClock
) -> None:
    route = respx_mock.get(url__startswith="https://musicbrainz.org/")
    route.mock(return_value=httpx.Response(200, json={"recordings": []}))
    data = await call("search_recordings", {"title": "zzzz"})
    assert data["found"] is False and data["hint"]
    route.mock(return_value=httpx.Response(503))
    data = await call("search_recordings", {"title": "yyyy"})
    assert data["error"]["code"] == "rate_limited"
    async with Client(mcp) as client:
        result = await client.call_tool(
            "search_recordings", {"title": "x", "limit": 26}, raise_on_error=False
        )
        assert result.is_error


async def test_clean_my_catalogue_prompt() -> None:
    async with Client(mcp) as client:
        prompts = {p.name for p in await client.list_prompts()}
        assert "clean_my_catalogue" in prompts
        with_splits = await client.get_prompt(
            "clean_my_catalogue", {"catalogue_csv_path": "/x/cat.csv", "splits_csv_path": "s.csv"}
        )
        without = await client.get_prompt("clean_my_catalogue", {"catalogue_csv_path": "c.csv"})
    text = str(with_splits.messages[0].content)
    assert "reconcile_catalogue" in text and "check_splits with csv_path='s.csv'" in text
    assert "ask me for its path" in str(without.messages[0].content)


async def test_tool_listing() -> None:
    """Every tool is listed with a description and an object input schema."""
    expected = {
        "validate_identifiers", "lookup_isrc", "lookup_iswc", "get_work", "search_recordings",
        "check_splits", "reconcile_catalogue", "discogs_search",
    }  # fmt: skip
    async with Client(mcp) as client:
        tools = {t.name: t for t in await client.list_tools()}
    assert set(tools) == expected
    for tool in tools.values():
        assert tool.description and len(tool.description) > 80, tool.name
        assert tool.input_schema["type"] == "object"
        assert tool.output_schema is not None, tool.name
        assert tool.annotations is not None and tool.annotations.read_only_hint is not None
    assert tools["lookup_isrc"].input_schema["required"] == ["isrc"]
    assert tools["search_recordings"].input_schema["properties"]["limit"]["maximum"] == 25
    assert "ctx" not in tools["reconcile_catalogue"].input_schema["properties"]
