from __future__ import annotations

import pytest

from rights_mcp import __version__
from rights_mcp.config import DEFAULT_CACHE_TTL_DAYS, PROJECT_URL, load_settings


def test_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("RIGHTS_MCP_CACHE_DIR")
    s = load_settings()
    assert s.contact == PROJECT_URL
    assert s.user_agent == f"rights-mcp/{__version__} ( {PROJECT_URL} )"
    assert s.cache_enabled
    assert s.cache_ttl_days == DEFAULT_CACHE_TTL_DAYS
    assert s.cache_ttl_seconds == DEFAULT_CACHE_TTL_DAYS * 86400
    assert s.discogs_token is None
    assert "rights-mcp" in str(s.cache_dir)


def test_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RIGHTS_MCP_CONTACT", "me@example.com")
    monkeypatch.setenv("RIGHTS_MCP_NO_CACHE", "1")
    monkeypatch.setenv("RIGHTS_MCP_CACHE_TTL_DAYS", "0.5")
    monkeypatch.setenv("DISCOGS_TOKEN", " abc ")
    s = load_settings()
    assert s.user_agent.endswith("( me@example.com )")
    assert not s.cache_enabled
    assert s.cache_ttl_days == 0.5
    assert s.discogs_token == "abc"


def test_bad_ttl_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RIGHTS_MCP_CACHE_TTL_DAYS", "lots")
    assert load_settings().cache_ttl_days == DEFAULT_CACHE_TTL_DAYS
