"""Configuration read from environment variables.

Values are read when :func:`load_settings` is called rather than at import time,
so tests can change the environment and get a fresh view.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from platformdirs import user_cache_dir

from rights_mcp import __version__

PROJECT_URL = "https://github.com/joshg1502/rights-mcp"
DEFAULT_CACHE_TTL_DAYS = 7.0


@dataclass(frozen=True)
class Settings:
    contact: str
    cache_enabled: bool
    cache_ttl_days: float
    cache_dir: Path
    discogs_token: str | None

    @property
    def user_agent(self) -> str:
        """User-Agent in the form MusicBrainz asks for: ``app/version ( contact )``."""
        return f"rights-mcp/{__version__} ( {self.contact} )"

    @property
    def cache_ttl_seconds(self) -> float:
        return self.cache_ttl_days * 86400.0


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def load_settings() -> Settings:
    ttl_raw = os.environ.get("RIGHTS_MCP_CACHE_TTL_DAYS", "").strip()
    try:
        ttl = float(ttl_raw) if ttl_raw else DEFAULT_CACHE_TTL_DAYS
    except ValueError:
        ttl = DEFAULT_CACHE_TTL_DAYS
    cache_dir_raw = os.environ.get("RIGHTS_MCP_CACHE_DIR", "").strip()
    cache_dir = (
        Path(cache_dir_raw)
        if cache_dir_raw
        else Path(user_cache_dir("rights-mcp", appauthor=False))
    )
    token = os.environ.get("DISCOGS_TOKEN", "").strip() or None
    return Settings(
        contact=os.environ.get("RIGHTS_MCP_CONTACT", "").strip() or PROJECT_URL,
        cache_enabled=not _truthy(os.environ.get("RIGHTS_MCP_NO_CACHE")),
        cache_ttl_days=max(ttl, 0.0),
        cache_dir=cache_dir,
        discogs_token=token,
    )
