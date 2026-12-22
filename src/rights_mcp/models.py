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


# ---------------------------------------------------------------------------
# check_splits
# ---------------------------------------------------------------------------


class SplitRow(Model):
    work_id: str = Field(description="Your identifier for the work or recording (any string).")
    work_title: str | None = None
    party_name: str
    role: str = Field(
        description=(
            "e.g. composer, lyricist, writer, publisher, administrator, artist, label, producer. "
            "CWR codes such as C, A, CA, E, SE are understood."
        )
    )
    share: float = Field(description="Share in the units given by share_scale.")
    ipi: str | None = Field(default=None, description="IPI name number of the party, if known.")
    right_type: Literal["publishing", "master"] = "publishing"


Severity = Literal["error", "warning"]


class SplitIssue(Model):
    severity: Severity
    work_id: str
    right_type: Literal["publishing", "master"]
    message: str
    rows_affected: list[int] = Field(description="1-based positions of the rows in the input.")


class SplitSummary(Model):
    works_checked: int
    works_with_errors: int
    works_with_warnings: int
    rows_checked: int


class CheckSplitsOutput(ToolOutput):
    issues: list[SplitIssue] = Field(default_factory=list)
    summary: SplitSummary | None = None


# ---------------------------------------------------------------------------
# MusicBrainz lookups
# ---------------------------------------------------------------------------


class ReleaseInfo(Model):
    mbid: str
    title: str
    date: str | None = None
    country: str | None = None
    barcode: str | None = None
    status: str | None = None


class LinkedWork(Model):
    mbid: str
    title: str
    iswcs: list[str] = Field(default_factory=list)


class Recording(Model):
    mbid: str
    title: str
    artist_credit: str
    length_ms: int | None = None
    first_release_date: str | None = None
    disambiguation: str | None = None
    isrcs: list[str] = Field(default_factory=list)
    releases: list[ReleaseInfo] = Field(default_factory=list)
    linked_works: list[LinkedWork] = Field(default_factory=list)
    musicbrainz_url: str


WriterRole = Literal["composer", "lyricist", "writer", "arranger", "other"]


class Writer(Model):
    name: str
    role: WriterRole
    musicbrainz_role: str = Field(
        description="The MusicBrainz relationship type, e.g. 'librettist'."
    )
    artist_mbid: str


class Publisher(Model):
    name: str
    label_mbid: str
    current: bool = Field(description="False if MusicBrainz marks the publishing deal as ended.")


class Work(Model):
    mbid: str
    title: str
    iswcs: list[str] = Field(default_factory=list)
    type: str | None = None
    language: str | None = None
    disambiguation: str | None = None
    writers: list[Writer] = Field(default_factory=list)
    publishers: list[Publisher] = Field(default_factory=list)
    recording_count: int = 0
    musicbrainz_url: str


class WorkRecording(Model):
    mbid: str
    title: str
    artist_credit: str
    length_ms: int | None = None
    isrcs: list[str] = Field(default_factory=list)
    musicbrainz_url: str


class WorkDetail(Work):
    recordings: list[WorkRecording] = Field(
        default_factory=list, description="Up to 25 recordings of the work (not ranked)."
    )


class SearchCandidate(Model):
    score: int = Field(description="MusicBrainz relevance score, 0-100.")
    mbid: str
    title: str
    artist_credit: str
    length_ms: int | None = None
    isrcs: list[str] = Field(default_factory=list)
    first_release_date: str | None = None
    disambiguation: str | None = None
    musicbrainz_url: str


class LookupOutput(ToolOutput):
    found: bool = False
    hint: str | None = None
    sources: list[Source] = Field(default_factory=list)


class LookupIsrcOutput(LookupOutput):
    isrc: str | None = None
    recordings: list[Recording] = Field(default_factory=list)


class LookupIswcOutput(LookupOutput):
    iswc: str | None = None
    works: list[Work] = Field(default_factory=list)


class GetWorkOutput(LookupOutput):
    work: WorkDetail | None = None


class SearchRecordingsOutput(LookupOutput):
    query: str | None = Field(default=None, description="The Lucene query sent to MusicBrainz.")
    candidates: list[SearchCandidate] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# reconcile_catalogue
# ---------------------------------------------------------------------------

RowStatus = Literal[
    "matched",
    "matched_with_discrepancies",
    "ambiguous",
    "not_found",
    "invalid_input",
    "lookup_failed",
]
DiscrepancyKind = Literal[
    "invalid_identifier",
    "title_mismatch",
    "artist_mismatch",
    "duration_mismatch",
    "missing_iswc",
    "iswc_conflict",
    "isrc_multiple_recordings",
    "isrc_not_in_musicbrainz",
]


class Discrepancy(Model):
    kind: DiscrepancyKind
    message: str
    csv_value: str | None = None
    musicbrainz_value: str | None = None


class SuggestedFill(Model):
    column: Literal["iswc", "isrc"]
    value: str
    reason: str


class ReconciledRow(Model):
    row_number: int = Field(description="1 = the first data row (line 2 of the file).")
    status: RowStatus
    confidence: float = Field(ge=0, le=1)
    matched_by: Literal["isrc", "search"] | None = None
    musicbrainz_title: str | None = None
    musicbrainz_artist: str | None = None
    discrepancies: list[Discrepancy] = Field(default_factory=list)
    suggested_fills: list[SuggestedFill] = Field(default_factory=list)
    musicbrainz_url: str | None = None
    note: str | None = None


class ReconcileSummary(Model):
    rows_in_file: int
    rows_processed: int
    rows_skipped: int = Field(description="Rows beyond max_rows that were not processed.")
    counts: dict[str, int] = Field(description="Number of rows per status.")
    discrepancy_counts: dict[str, int] = Field(default_factory=dict)
    suggested_fills: int = 0
    columns_used: dict[str, str] = Field(description="Field -> CSV header actually used.")
    estimated_seconds: float
    actual_seconds: float
    upstream_requests: int = Field(description="Requests that missed the cache.")


class ReconcileOutput(ToolOutput):
    summary: ReconcileSummary | None = None
    rows: list[ReconciledRow] = Field(default_factory=list)
    report_path: str | None = None
    sources: list[Source] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# discogs_search
# ---------------------------------------------------------------------------


class DiscogsResult(Model):
    id: int
    type: Literal["release", "master"]
    title: str
    year: str | None = None
    label: str | None = Field(default=None, description="First label listed.")
    labels: list[str] = Field(
        default_factory=list,
        description="Labels and companies Discogs lists for the release, once each.",
    )
    catalogue_number: str | None = None
    barcodes: list[str] = Field(
        default_factory=list,
        description="UPC/EAN barcodes with valid check digits, digits only.",
    )
    other_identifiers: list[str] = Field(
        default_factory=list,
        description="Other codes Discogs lists with the barcode: matrix/runout etchings, "
        "IFPI codes, rights societies.",
    )
    format: str | None = Field(default=None, description="e.g. 'Vinyl, LP, Album'.")
    country: str | None = None
    discogs_url: str


class DiscogsSearchOutput(ToolOutput):
    query: str | None = None
    results: list[DiscogsResult] = Field(default_factory=list)
    sources: list[Source] = Field(default_factory=list)
