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


def test_registry_server_json_matches_package() -> None:
    """server.json (the MCP Registry entry) names this version and is verifiable on PyPI."""
    root = EXTENSION.parent
    server = json.loads((root / "server.json").read_text(encoding="utf-8"))
    assert server["version"] == __version__
    assert [p["version"] for p in server["packages"]] == [__version__]
    assert len(server["description"]) <= 100
    assert f"mcp-name: {server['name']}" in (root / "README.md").read_text(encoding="utf-8")


def test_claude_plugin_pins_one_released_version() -> None:
    """plugin/ (the Claude directory plugin) agrees with itself.

    It can only lock a version already on PyPI, so it is updated after each release and may
    trail __version__.
    """
    plugin = EXTENSION.parent / "plugin"
    manifest = json.loads((plugin / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    project = tomllib.loads((plugin / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    lock = tomllib.loads((plugin / "uv.lock").read_text(encoding="utf-8"))
    locked = {p["name"]: p["version"] for p in lock["package"]}
    version = manifest["version"]
    assert project["version"] == version
    assert project["dependencies"] == [f"rights-mcp=={version}"]
    assert locked["rights-mcp"] == version


def test_license_files_are_not_empty() -> None:
    """Directories such as Glama refuse a project whose LICENSE is empty."""
    root = EXTENSION.parent
    for path in (root / "LICENSE", root / "plugin" / "LICENSE"):
        assert "MIT License" in path.read_text(encoding="utf-8"), path
