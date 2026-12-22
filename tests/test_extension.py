"""Keep the Claude Desktop extension (extension/) in step with the package."""

import json
import tomllib
from pathlib import Path
from typing import Any

from fastmcp import Client

from rights_mcp import __version__
from rights_mcp.server import mcp

EXTENSION = Path(__file__).resolve().parent.parent / "extension"


def load_manifest() -> dict[str, Any]:
    manifest: dict[str, Any] = json.loads((EXTENSION / "manifest.json").read_text(encoding="utf-8"))
    return manifest


def test_manifest_version_matches_package() -> None:
    assert load_manifest()["version"] == __version__


def test_extension_pins_the_released_package() -> None:
    project = tomllib.loads((EXTENSION / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["version"] == __version__
    assert project["dependencies"] == [f"rights-mcp=={__version__}"]


def test_manifest_points_at_files_that_exist() -> None:
    manifest = load_manifest()
    assert (EXTENSION / manifest["server"]["entry_point"]).is_file()
    assert (EXTENSION / manifest["icon"]).is_file()


async def test_manifest_lists_every_tool() -> None:
    async with Client(mcp) as client:
        tools = {tool.name for tool in await client.list_tools()}
    assert {tool["name"] for tool in load_manifest()["tools"]} == tools
