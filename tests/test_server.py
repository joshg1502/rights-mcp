from pathlib import Path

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
