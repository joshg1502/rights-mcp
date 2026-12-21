from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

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
    yield
