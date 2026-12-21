"""Pydantic models for every tool input and output."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------------------
# Shared
# ---------------------------------------------------------------------------


class Source(Model):
    """Where a fact came from, so the model can cite it."""

    name: str = Field(description="Data source, e.g. 'MusicBrainz' or 'Discogs'.")
    url: str = Field(description="Human-readable page for the record, or the API URL queried.")
    retrieved_at: datetime = Field(description="When the data was fetched (UTC).")

    @classmethod
    def now(cls, name: str, url: str, retrieved_at: datetime | None = None) -> Source:
        return cls(name=name, url=url, retrieved_at=retrieved_at or datetime.now(UTC))


ErrorCode = Literal[
    "invalid_identifier",
    "not_found",
    "rate_limited",
    "upstream_error",
    "not_configured",
    "invalid_input",
    "file_error",
]


class ErrorInfo(Model):
    code: ErrorCode
    message: str
    hint: str | None = None


class ToolOutput(Model):
    """Base for tool results. ``error`` is set for expected failures; otherwise null."""

    error: ErrorInfo | None = Field(
        default=None,
        description="Set when the call failed for an expected reason (bad input, rate limit, ...).",
    )


# ---------------------------------------------------------------------------
# validate_identifiers
# ---------------------------------------------------------------------------

IdentifierType = Literal["ISRC", "ISWC", "UPC", "EAN13", "IPI", "MBID", "unknown"]


class IdentifierResult(Model):
    input: str
    normalised: str | None = Field(description="Canonical form, or null if it could not be parsed.")
    type: IdentifierType
    valid: bool = Field(
        description="True if the format (and check digit, where one exists) is correct."
    )
    problems: list[str] = Field(
        default_factory=list,
        description=(
            "Why it is invalid, or advisory notes on a valid code (prefixed 'note:' or 'warning:')."
        ),
    )


class ValidateIdentifiersOutput(ToolOutput):
    results: list[IdentifierResult] = Field(default_factory=list)
    valid_count: int = 0
    invalid_count: int = 0
