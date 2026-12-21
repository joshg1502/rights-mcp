"""Catalogue reconciliation against MusicBrainz.

The top half of this module is pure: CSV parsing, column detection, normalisation,
candidate selection and comparison. The bottom half (:func:`reconcile_rows`) drives
the MusicBrainz client one row at a time through the shared rate limiter.
"""

from __future__ import annotations

import csv
import io
import re
import time
import unicodedata
from collections import Counter
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import get_args

from rapidfuzz import fuzz

from rights_mcp import identifiers
from rights_mcp.clients.http import NotFoundError, UpstreamError
from rights_mcp.clients.musicbrainz import MusicBrainzClient
from rights_mcp.models import (
    Discrepancy,
    LinkedWork,
    ReconciledRow,
    ReconcileSummary,
    Recording,
    RowStatus,
    SearchCandidate,
    Source,
    SuggestedFill,
)

FIELDS = ("isrc", "title", "artist", "iswc", "duration", "upc")
HEADER_ALIASES: dict[str, tuple[str, ...]] = {
    "isrc": ("isrc", "isrc code", "isrc number"),
    "title": (
        "title", "track title", "song", "song title", "track", "track name", "recording title",
        "recording", "name",
    ),
    "artist": (
        "artist", "main artist", "artist name", "primary artist", "performer", "artists",
        "display artist",
    ),
    "iswc": ("iswc", "iswc code", "iswc number"),
    "duration": ("duration", "length", "time", "track length", "track duration", "running time"),
    "upc": ("upc", "barcode", "ean", "upc ean", "ean upc", "upc code", "product code"),
}  # fmt: skip

TITLE_MATCH_THRESHOLD = 0.9
ARTIST_MATCH_THRESHOLD = 0.9
DURATION_TOLERANCE_SECONDS = 3.0
SEARCH_SCORE_THRESHOLD = 90
RECONCILE_SEARCH_LIMIT = 10
SECONDS_PER_REQUEST = 1.0
REPORT_SUFFIX = "_rights-mcp_report.csv"
RESULT_COLUMNS = (
    "rights_mcp_status",
    "rights_mcp_confidence",
    "rights_mcp_matched_by",
    "rights_mcp_mb_title",
    "rights_mcp_mb_artist",
    "rights_mcp_discrepancies",
    "rights_mcp_suggested_iswc",
    "rights_mcp_suggested_isrc",
    "rights_mcp_musicbrainz_url",
)


class ReconcileInputError(ValueError):
    """The catalogue cannot be reconciled as given (bad CSV, no usable columns...)."""


# ---------------------------------------------------------------------------
# CSV parsing and column detection
# ---------------------------------------------------------------------------


def normalise_header(header: str) -> str:
    text = re.sub(r"\(.*?\)|\[.*?\]", " ", header.lstrip("﻿"))
    text = re.sub(r"[_\-./:#]+", " ", text.casefold())
    return " ".join(text.split())


def detect_columns(
    headers: Sequence[str], column_map: dict[str, str] | None = None
) -> dict[str, str]:
    """Map our fields (isrc, title, artist, iswc, duration, upc) to CSV headers.

    ``column_map`` entries override detection. Raises :class:`ReconcileInputError` if
    the map is invalid or neither a title nor an ISRC column can be found.
    """
    found = ", ".join(repr(h) for h in headers) or "(none)"
    mapping: dict[str, str] = {}
    by_norm: dict[str, str] = {}
    for header in headers:
        by_norm.setdefault(normalise_header(header), header)
    for name, aliases in HEADER_ALIASES.items():
        for alias in aliases:
            if alias in by_norm:
                mapping[name] = by_norm[alias]
                break
    for name, header in (column_map or {}).items():
        key = name.strip().lower()
        if key not in FIELDS:
            raise ReconcileInputError(
                f"Unknown column_map key {name!r}. Use any of: {', '.join(FIELDS)}."
            )
        if header not in headers:
            raise ReconcileInputError(
                f"column_map says {key} is in column {header!r}, but the headers are: {found}."
            )
        mapping[key] = header
    if "title" not in mapping and "isrc" not in mapping:
        raise ReconcileInputError(
            f"Could not find a title column or an ISRC column. Headers found: {found}. "
            'Pass column_map, e.g. {"title": "Track", "isrc": "ISRC Code"}.'
        )
    return mapping


@dataclass
class CatalogueRow:
    row_number: int
    raw: dict[str, str]
    isrc: str = ""
    title: str = ""
    artist: str = ""
    iswc: str = ""
    duration: str = ""
    upc: str = ""


@dataclass
class Catalogue:
    headers: list[str]
    columns: dict[str, str]
    rows: list[CatalogueRow]


def parse_catalogue(text: str, column_map: dict[str, str] | None = None) -> Catalogue:
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    headers = [h for h in (reader.fieldnames or []) if h is not None]
    if not headers:
        raise ReconcileInputError("The CSV is empty or has no header row.")
    columns = detect_columns(headers, column_map)
    rows: list[CatalogueRow] = []
    for index, record in enumerate(reader, start=1):
        raw = {h: (record.get(h) or "") for h in headers}
        if not any(v.strip() for v in raw.values()):
            continue
        values = {name: raw.get(header, "").strip() for name, header in columns.items()}
        rows.append(CatalogueRow(row_number=index, raw=raw, **values))
    return Catalogue(headers=headers, columns=columns, rows=rows)


# ---------------------------------------------------------------------------
# Normalisation
# ---------------------------------------------------------------------------

_BRACKETS = re.compile(r"\s*[\(\[][^\)\]]*[\)\]]")
_FEAT = re.compile(r"\s+(?:feat\.?|ft\.?|featuring|with)\s+.*$")
_VERSION_SUFFIX = re.compile(
    r"\s+-\s+.*\b(?:remaster(?:ed)?|version|mix|edit|mono|stereo|live|single|demo)\b.*$"
)
_NON_WORD = re.compile(r"[^\w\s]")


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return stripped.casefold().replace("&", " and ")


def normalise_title(text: str) -> str:
    """Lower-case, strip accents, bracketed notes, 'feat.' and ' - Remastered' style suffixes."""
    folded = _fold(text)
    cleaned = _VERSION_SUFFIX.sub("", _BRACKETS.sub("", folded))
    cleaned = _FEAT.sub("", cleaned)
    cleaned = " ".join(_NON_WORD.sub(" ", cleaned).split())
    return cleaned or " ".join(_NON_WORD.sub(" ", folded).split())


def normalise_artist(text: str) -> str:
    folded = _fold(text)
    folded = re.sub(r"\b(?:feat|ft|featuring|x|with|vs)\b\.?", " and ", folded)
    folded = re.sub(r"[,+/]", " and ", folded)
    words = _NON_WORD.sub(" ", folded).split()
    if words and words[0] == "the":
        words = words[1:]
    return " ".join(words)


def title_similarity(a: str, b: str) -> float:
    return float(fuzz.ratio(normalise_title(a), normalise_title(b))) / 100.0


def artist_similarity(a: str, b: str) -> float:
    """Token-set similarity, so 'Queen' matches 'Queen & David Bowie'."""
    return float(fuzz.token_set_ratio(normalise_artist(a), normalise_artist(b))) / 100.0


def parse_duration(text: str) -> float | None:
    """Seconds from 'm:ss', 'h:mm:ss', plain seconds, '3m45s' or milliseconds (> 36000)."""
    value = text.strip().lower()
    if not value:
        return None
    match = re.fullmatch(r"(?:(\d+)h)?\s*(?:(\d+)m)?\s*(?:(\d+(?:\.\d+)?)s)?", value)
    if match and any(match.groups()):
        h, m, s = (float(g) if g else 0.0 for g in match.groups())
        return h * 3600 + m * 60 + s
    if ":" in value:
        parts = value.split(":")
        try:
            numbers = [float(p) for p in parts]
        except ValueError:
            return None
        if len(numbers) > 3 or any(n < 0 for n in numbers):
            return None
        seconds = 0.0
        for n in numbers:
            seconds = seconds * 60 + n
        return seconds
    try:
        number = float(value)
    except ValueError:
        return None
    if number < 0:
        return None
    return number / 1000.0 if number > 36000 else number


def format_seconds(seconds: float) -> str:
    whole = round(seconds)
    return f"{whole // 60}:{whole % 60:02d}"


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------


@dataclass
class RowCheck:
    """Validation of the identifiers in one row, done before any lookup."""

    isrc: str | None = None
    iswc: str | None = None
    iswc_given: bool = False
    discrepancies: list[Discrepancy] = field(default_factory=list)

    @property
    def iswc_invalid(self) -> bool:
        return self.iswc_given and self.iswc is None


def check_row_identifiers(row: CatalogueRow) -> RowCheck:
    check = RowCheck()
    for column, value, validator, label in (
        ("isrc", row.isrc, identifiers.validate_isrc, "ISRC"),
        ("iswc", row.iswc, identifiers.validate_iswc, "ISWC"),
    ):
        if not value:
            continue
        result = validator(value)
        if result.valid:
            setattr(check, column, result.normalised)
        else:
            check.discrepancies.append(
                Discrepancy(
                    kind="invalid_identifier",
                    message=f"{label} '{value}' is invalid: {' '.join(result.problems)}",
                    csv_value=value,
                )
            )
    check.iswc_given = bool(row.iswc)
    if row.upc:
        compact = re.sub(r"[\s\-]", "", row.upc)
        result = (
            identifiers.validate_ean13(row.upc)
            if len(compact) == 13
            else identifiers.validate_upc(row.upc)
        )
        if not result.valid:
            check.discrepancies.append(
                Discrepancy(
                    kind="invalid_identifier",
                    message=f"UPC/EAN '{row.upc}' is invalid: {' '.join(result.problems)}",
                    csv_value=row.upc,
                )
            )
    return check


def _match_score(row: CatalogueRow, title: str, artist: str) -> float:
    score = title_similarity(row.title, title) if row.title else 1.0
    if row.artist and artist:
        score *= artist_similarity(row.artist, artist)
    return score


def choose_isrc_recording(row: CatalogueRow, recordings: Sequence[Recording]) -> Recording:
    """When an ISRC maps to several recordings, take the one closest to the row.

    Ties on title and artist are broken by closeness of duration (when the row has one),
    then by whether the recording is linked to a work, since that is what carries ISWCs.
    """
    duration = parse_duration(row.duration)

    def key(r: Recording) -> tuple[float, float, int]:
        score = round(_match_score(row, r.title, r.artist_credit), 2)
        if duration is not None and r.length_ms is not None:
            closeness = -abs(r.length_ms / 1000 - duration)
        else:
            closeness = float("-inf") if duration is not None else 0.0
        return score, closeness, int(bool(r.linked_works))

    return max(recordings, key=key)


def is_placeholder_iswc(iswc: str) -> bool:
    """ISWCs in the T-000.000.xxx range turn up as dummies in some databases."""
    return iswc.startswith("T-000.000.")


@dataclass
class SearchChoice:
    candidate: SearchCandidate | None
    status: RowStatus | None  # None when a candidate was chosen
    confidence: float
    note: str | None = None


def choose_search_candidate(
    row: CatalogueRow, candidates: Sequence[SearchCandidate]
) -> SearchChoice:
    """Pick the top search candidate if it is clearly the right one (score >= 90)."""
    eligible = [c for c in candidates if c.score >= SEARCH_SCORE_THRESHOLD]
    if not eligible:
        best = max((c.score for c in candidates), default=0)
        return SearchChoice(
            None, "not_found", 0.0, f"No MusicBrainz candidate scored 90 or more (best {best})."
        )

    def describe(cands: Sequence[SearchCandidate]) -> str:
        shown = "; ".join(
            f"{c.artist_credit} - {c.title}"
            + (f" ({c.disambiguation})" if c.disambiguation else "")
            + (f" [{format_seconds(c.length_ms / 1000)}]" if c.length_ms else "")
            for c in cands[:3]
        )
        return f"{len(cands)} candidates scored 90+, e.g. {shown}."

    artists = {normalise_artist(c.artist_credit) for c in eligible}
    if not row.artist and len(artists) > 1:
        return SearchChoice(
            None, "ambiguous", 0.3, describe(eligible) + " Add an artist or ISRC to the row."
        )

    duration = parse_duration(row.duration)
    if duration is not None:
        timed = [c for c in eligible if c.length_ms is not None]
        timed.sort(key=lambda c: abs((c.length_ms or 0) / 1000 - duration))
        if timed and abs((timed[0].length_ms or 0) / 1000 - duration) <= (
            DURATION_TOLERANCE_SECONDS
        ):
            return SearchChoice(timed[0], None, 0.85)
        if len(eligible) == 1:
            return SearchChoice(eligible[0], None, 0.6)
        return SearchChoice(
            None,
            "ambiguous",
            0.3,
            describe(eligible) + f" None is within 3 s of {format_seconds(duration)}.",
        )

    plain = [c for c in eligible if not c.disambiguation]
    pool = plain or (eligible if len(eligible) == 1 else [])
    if not pool:
        return SearchChoice(
            None, "ambiguous", 0.3, describe(eligible) + " Add a duration or ISRC to the row."
        )
    pool.sort(
        key=lambda c: (
            -title_similarity(row.title, c.title),
            c.first_release_date or "9999",
        )
    )
    return SearchChoice(pool[0], None, 0.7)


@dataclass
class MatchFacts:
    """What MusicBrainz says about the matched recording."""

    title: str
    artist: str
    length_ms: int | None
    works: list[LinkedWork]
    isrcs: list[str]


def compare(
    row: CatalogueRow, check: RowCheck, facts: MatchFacts
) -> tuple[list[Discrepancy], list[SuggestedFill]]:
    discrepancies: list[Discrepancy] = []
    fills: list[SuggestedFill] = []

    if row.title:
        similarity = title_similarity(row.title, facts.title)
        if similarity < TITLE_MATCH_THRESHOLD:
            discrepancies.append(
                Discrepancy(
                    kind="title_mismatch",
                    message=f"Title differs from MusicBrainz (similarity {similarity:.2f}).",
                    csv_value=row.title,
                    musicbrainz_value=facts.title,
                )
            )
    if row.artist and facts.artist:
        similarity = artist_similarity(row.artist, facts.artist)
        if similarity < ARTIST_MATCH_THRESHOLD:
            discrepancies.append(
                Discrepancy(
                    kind="artist_mismatch",
                    message=f"Artist differs from MusicBrainz (similarity {similarity:.2f}).",
                    csv_value=row.artist,
                    musicbrainz_value=facts.artist,
                )
            )
    duration = parse_duration(row.duration)
    if duration is not None and facts.length_ms is not None:
        mb_seconds = facts.length_ms / 1000
        if abs(duration - mb_seconds) > DURATION_TOLERANCE_SECONDS:
            discrepancies.append(
                Discrepancy(
                    kind="duration_mismatch",
                    message=(
                        f"Duration differs by {abs(duration - mb_seconds):.0f} s "
                        f"({format_seconds(duration)} vs {format_seconds(mb_seconds)})."
                    ),
                    csv_value=row.duration,
                    musicbrainz_value=format_seconds(mb_seconds),
                )
            )

    mb_iswcs: list[str] = []
    for work in facts.works:
        for code in work.iswcs:
            normalised = identifiers.validate_iswc(code).normalised
            if normalised and normalised not in mb_iswcs:
                mb_iswcs.append(normalised)
    if mb_iswcs:
        shown = ", ".join(mb_iswcs)
        if not check.iswc_given or check.iswc_invalid:
            reason = (
                "ISWC is missing from the CSV; MusicBrainz links this recording to a work "
                f"with ISWC {shown}."
                if not check.iswc_given
                else f"The CSV ISWC is invalid; MusicBrainz has {shown}."
            )
            if not check.iswc_given:
                discrepancies.append(
                    Discrepancy(kind="missing_iswc", message=reason, musicbrainz_value=shown)
                )
            if len(mb_iswcs) > 1:
                reason += " Check which one your society holds."
            best = next((c for c in mb_iswcs if not is_placeholder_iswc(c)), mb_iswcs[0])
            fills.append(SuggestedFill(column="iswc", value=best, reason=reason))
        elif check.iswc and check.iswc not in mb_iswcs:
            discrepancies.append(
                Discrepancy(
                    kind="iswc_conflict",
                    message=f"CSV ISWC {check.iswc} is not among MusicBrainz's ISWCs ({shown}).",
                    csv_value=row.iswc,
                    musicbrainz_value=shown,
                )
            )

    if not row.isrc and len(facts.isrcs) == 1:
        fills.append(
            SuggestedFill(
                column="isrc",
                value=facts.isrcs[0],
                reason="ISRC is missing from the CSV; the matched MusicBrainz recording has one.",
            )
        )
    return discrepancies, fills


def _status(discrepancies: Sequence[Discrepancy]) -> RowStatus:
    return "matched_with_discrepancies" if discrepancies else "matched"


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------

ProgressCallback = Callable[[float, float, str], Awaitable[None]]


def estimate_requests(rows: Sequence[CatalogueRow], mb: MusicBrainzClient) -> int:
    """Upstream requests likely needed: one per uncached ISRC row, two per uncached search."""
    total = 0
    for row in rows:
        check = identifiers.validate_isrc(row.isrc) if row.isrc else None
        if check is not None and check.valid and check.normalised:
            total += 0 if mb.is_isrc_cached(check.normalised) else 1
        elif row.title:
            cached = mb.is_search_cached(row.title, row.artist or None, RECONCILE_SEARCH_LIMIT)
            total += 0 if cached else 2
    return total


@dataclass
class ReconcileRun:
    results: list[ReconciledRow]
    sources: list[Source]
    estimated_seconds: float
    actual_seconds: float
    upstream_requests: int


async def _reconcile_one(row: CatalogueRow, mb: MusicBrainzClient) -> ReconciledRow:
    check = check_row_identifiers(row)
    extra: list[Discrepancy] = list(check.discrepancies)

    if check.isrc:
        try:
            recordings, _ = await mb.lookup_isrc(check.isrc, with_release_details=False)
        except NotFoundError:
            recordings = []
        if recordings:
            chosen = choose_isrc_recording(row, recordings)
            if len({r.mbid for r in recordings}) > 1:
                extra.append(
                    Discrepancy(
                        kind="isrc_multiple_recordings",
                        message=(
                            f"MusicBrainz attaches ISRC {check.isrc} to {len(recordings)} "
                            "different recordings."
                        ),
                        csv_value=row.isrc,
                        musicbrainz_value=", ".join(r.mbid for r in recordings),
                    )
                )
            facts = MatchFacts(
                title=chosen.title,
                artist=chosen.artist_credit,
                length_ms=chosen.length_ms,
                works=chosen.linked_works,
                isrcs=chosen.isrcs,
            )
            found, fills = compare(row, check, facts)
            discrepancies = extra + found
            confidence = _match_score(row, chosen.title, chosen.artist_credit)
            if len(recordings) > 1:
                confidence *= 0.9
            return ReconciledRow(
                row_number=row.row_number,
                status=_status(discrepancies),
                confidence=round(min(confidence, 1.0), 2),
                matched_by="isrc",
                musicbrainz_title=chosen.title,
                musicbrainz_artist=chosen.artist_credit,
                discrepancies=discrepancies,
                suggested_fills=fills,
                musicbrainz_url=chosen.musicbrainz_url,
            )
        extra.append(
            Discrepancy(
                kind="isrc_not_in_musicbrainz",
                message=(
                    f"ISRC {check.isrc} is not in MusicBrainz. That doesn't mean it is wrong; "
                    + ("trying title and artist instead." if row.title else "nothing else to try.")
                ),
                csv_value=row.isrc,
            )
        )

    if not row.title:
        if check.isrc:
            return ReconciledRow(
                row_number=row.row_number,
                status="not_found",
                confidence=0.0,
                discrepancies=extra,
                note="The ISRC is not in MusicBrainz and the row has no title to search for.",
            )
        return ReconciledRow(
            row_number=row.row_number,
            status="invalid_input",
            confidence=0.0,
            discrepancies=extra,
            note="The row has no valid ISRC and no title, so there is nothing to look up.",
        )

    _, candidates, _ = await mb.search_recordings(
        row.title, row.artist or None, RECONCILE_SEARCH_LIMIT
    )
    choice = choose_search_candidate(row, candidates)
    if choice.candidate is None:
        return ReconciledRow(
            row_number=row.row_number,
            status=choice.status or "not_found",
            confidence=choice.confidence,
            matched_by=None,
            discrepancies=extra,
            note=choice.note,
        )
    recording, _ = await mb.get_recording(choice.candidate.mbid)
    facts = MatchFacts(
        title=recording.title,
        artist=recording.artist_credit,
        length_ms=recording.length_ms,
        works=recording.linked_works,
        isrcs=recording.isrcs,
    )
    found, fills = compare(row, check, facts)
    discrepancies = extra + found
    confidence = choice.confidence * _match_score(row, recording.title, recording.artist_credit)
    return ReconciledRow(
        row_number=row.row_number,
        status=_status(discrepancies),
        confidence=round(confidence, 2),
        matched_by="search",
        musicbrainz_title=recording.title,
        musicbrainz_artist=recording.artist_credit,
        discrepancies=discrepancies,
        suggested_fills=fills,
        musicbrainz_url=recording.musicbrainz_url,
    )


async def reconcile_rows(
    rows: Sequence[CatalogueRow],
    mb: MusicBrainzClient,
    progress: ProgressCallback | None = None,
) -> ReconcileRun:
    """Reconcile rows one after another. Never runs requests in parallel."""
    started = time.monotonic()
    estimate = estimate_requests(rows, mb) * SECONDS_PER_REQUEST
    requests_before = mb.http.network_requests
    total = len(rows)
    if progress is not None:
        await progress(
            0,
            total,
            f"Reconciling {total} rows against MusicBrainz. Estimated time: about "
            f"{estimate:.0f} s ({estimate / SECONDS_PER_REQUEST:.0f} uncached requests at "
            "1 per second).",
        )
    results: list[ReconciledRow] = []
    for index, row in enumerate(rows, start=1):
        try:
            results.append(await _reconcile_one(row, mb))
        except NotFoundError:
            results.append(
                ReconciledRow(
                    row_number=row.row_number,
                    status="not_found",
                    confidence=0.0,
                    note="MusicBrainz returned 404 for a record it had just listed.",
                )
            )
        except UpstreamError as exc:
            # One bad request should not lose the rest of the run.
            results.append(
                ReconciledRow(
                    row_number=row.row_number,
                    status="lookup_failed",
                    confidence=0.0,
                    note=f"{exc.message} Run the catalogue again later; cached rows are instant.",
                )
            )
        if progress is not None:
            await progress(index, total, f"Row {index} of {total}: {results[-1].status}")
    sources = [
        Source(name="MusicBrainz", url=r.musicbrainz_url, retrieved_at=_now())
        for r in results
        if r.musicbrainz_url
    ]
    return ReconcileRun(
        results=results,
        sources=sources,
        estimated_seconds=round(estimate, 1),
        actual_seconds=round(time.monotonic() - started, 1),
        upstream_requests=mb.http.network_requests - requests_before,
    )


def _now() -> datetime:
    return datetime.now(UTC)


def summarise(catalogue: Catalogue, processed: int, run: ReconcileRun) -> ReconcileSummary:
    counts = Counter[str]({status: 0 for status in get_args(RowStatus)})
    counts.update(r.status for r in run.results)
    kinds = Counter(d.kind for r in run.results for d in r.discrepancies)
    return ReconcileSummary(
        rows_in_file=len(catalogue.rows),
        rows_processed=processed,
        rows_skipped=len(catalogue.rows) - processed,
        counts=dict(counts),
        discrepancy_counts=dict(kinds),
        suggested_fills=sum(len(r.suggested_fills) for r in run.results),
        columns_used=catalogue.columns,
        estimated_seconds=run.estimated_seconds,
        actual_seconds=run.actual_seconds,
        upstream_requests=run.upstream_requests,
    )


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------


def report_path_for(csv_path: Path | None, fallback_dir: Path) -> Path:
    if csv_path is not None:
        return csv_path.with_name(csv_path.stem + REPORT_SUFFIX)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return fallback_dir / f"catalogue_{stamp}{REPORT_SUFFIX}"


def write_report(path: Path, catalogue: Catalogue, results: Sequence[ReconciledRow]) -> None:
    """Write original columns plus result columns. Rows not processed get blank results."""
    by_row = {r.row_number: r for r in results}
    path.parent.mkdir(parents=True, exist_ok=True)
    extra = [c for c in RESULT_COLUMNS if c not in catalogue.headers]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=[*catalogue.headers, *extra])
        writer.writeheader()
        for row in catalogue.rows:
            record: dict[str, str] = dict(row.raw)
            result = by_row.get(row.row_number)
            if result is None:
                record["rights_mcp_status"] = "not_processed"
            else:
                fills = {f.column: f.value for f in result.suggested_fills}
                record.update(
                    {
                        "rights_mcp_status": result.status,
                        "rights_mcp_confidence": f"{result.confidence:.2f}",
                        "rights_mcp_matched_by": result.matched_by or "",
                        "rights_mcp_mb_title": result.musicbrainz_title or "",
                        "rights_mcp_mb_artist": result.musicbrainz_artist or "",
                        "rights_mcp_discrepancies": " | ".join(
                            d.message for d in result.discrepancies
                        )
                        or (result.note or ""),
                        "rights_mcp_suggested_iswc": fills.get("iswc", ""),
                        "rights_mcp_suggested_isrc": fills.get("isrc", ""),
                        "rights_mcp_musicbrainz_url": result.musicbrainz_url or "",
                    }
                )
            writer.writerow(record)


async def record_example_fixtures(mb: MusicBrainzClient, csv_text: str) -> None:
    """Used by scripts/record_fixtures.py: run the example file through the real client."""
    catalogue = parse_catalogue(csv_text)
    await reconcile_rows(catalogue.rows, mb)
