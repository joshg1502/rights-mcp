import pytest
from fastmcp import Client

from rights_mcp.server import main, mcp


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
