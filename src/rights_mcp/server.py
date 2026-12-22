"""FastMCP server: tool registration and the ``rights-mcp`` entry point.

Tool functions here are thin wrappers. Domain logic lives in ``identifiers``,
``splits`` and ``reconcile``; network access lives in ``clients``.
"""

from __future__ import annotations

import asyncio
import csv
from pathlib import Path
from typing import Annotated, Literal

from fastmcp import FastMCP
from fastmcp.dependencies import CurrentContext
from fastmcp.server.context import Context
from pydantic import Field

from rights_mcp import __version__, identifiers, reconcile, splits
from rights_mcp.clients.discogs import TOKEN_SETTINGS_URL, DiscogsClient
from rights_mcp.clients.http import NotFoundError, UpstreamError
from rights_mcp.clients.musicbrainz import MusicBrainzClient, web_url
from rights_mcp.config import load_settings
from rights_mcp.models import (
    CheckSplitsOutput,
    DiscogsSearchOutput,
    ErrorInfo,
    GetWorkOutput,
    IdentifierResult,
    LookupIsrcOutput,
    LookupIswcOutput,
    ReconciledRow,
    ReconcileOutput,
    SearchRecordingsOutput,
    Source,
    SplitRow,
    ValidateIdentifiersOutput,
    WorkDetail,
)

mcp = FastMCP(
    name="rights-mcp",
    version=__version__,
    instructions=(
        "Grounded tools for music metadata and rights work: validate ISRC/ISWC/UPC/EAN/IPI/MBID "
        "codes, look up recordings and works in MusicBrainz, check writer and master splits, and "
        "reconcile a catalogue CSV. Every network result includes `sources` with URLs; cite them. "
        "'Not found in MusicBrainz' never means an identifier is wrong."
    ),
)

OFFLINE = {"readOnlyHint": True, "idempotentHint": True, "openWorldHint": False}
ONLINE = {"readOnlyHint": True, "idempotentHint": True, "openWorldHint": True}


@mcp.tool(annotations=OFFLINE)
def validate_identifiers(
    codes: Annotated[
        list[str],
        Field(
            min_length=1,
            max_length=1000,
            description="Up to 1000 codes of any supported type, in any common formatting.",
        ),
    ],
) -> ValidateIdentifiersOutput:
    """Validate a batch of music identifiers offline and say what type each one is.

    Recognises ISRC (recordings), ISWC (musical works), UPC-A and EAN-13 (product
    barcodes), IPI name numbers (writers and publishers) and MusicBrainz IDs (UUIDs).
    Checks format and check digits (ISWC, UPC, EAN-13) and returns a normalised form.
    Use this before looking codes up, or to audit a column of codes.
    It does not check whether a code is registered anywhere: use lookup_isrc or
    lookup_iswc for that. IPI check digits are not verified in this version.
    """
    results = identifiers.validate_codes(codes)
    valid = sum(r.valid for r in results)
    return ValidateIdentifiersOutput(
        results=results, valid_count=valid, invalid_count=len(results) - valid
    )


def _read_text_file(path_text: str) -> str | ErrorInfo:
    path = Path(path_text).expanduser()
    if not path.is_file():
        return ErrorInfo(
            code="file_error",
            message=f"File not found: {path}",
            hint="Give the full path to a local CSV file, or pass the CSV contents as csv_text.",
        )
    try:
        return path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        return ErrorInfo(
            code="file_error",
            message=f"Could not read {path}: {exc}",
            hint="Save the file as UTF-8 CSV.",
        )


@mcp.tool(annotations=OFFLINE)
def check_splits(
    rows: Annotated[
        list[SplitRow] | None,
        Field(description="Split rows. Give this, csv_path or csv_text.", max_length=10000),
    ] = None,
    share_scale: Annotated[
        Literal["percent", "fraction"],
        Field(description="'percent' if shares are like 50, 'fraction' if like 0.5."),
    ] = "percent",
    csv_path: Annotated[
        str | None,
        Field(
            description=(
                "Path to a local split-sheet CSV with columns such as work_id, work_title, "
                "party_name, role, share, ipi, right_type."
            )
        ),
    ] = None,
    csv_text: Annotated[
        str | None, Field(description="The split-sheet CSV contents as text.")
    ] = None,
) -> CheckSplitsOutput:
    """Check publishing or master split sheets for arithmetic and data-quality errors, offline.

    For each work and right type (publishing or master) it reports, as errors: shares
    that do not total 100% (within 0.01), zero or negative shares, and malformed IPI
    numbers; and as warnings: the same party listed twice in the same role, writers or
    publishers with no IPI, and publishing works with no writer. All rows of one work and
    right type must total 100% between them.
    It does not check splits against any society or database, and does not calculate
    royalties.
    """
    supplied = sum(x is not None for x in (rows, csv_path, csv_text))
    if supplied != 1:
        return CheckSplitsOutput(
            error=ErrorInfo(
                code="invalid_input",
                message="Give exactly one of rows, csv_path or csv_text.",
            )
        )
    if rows is None:
        text = csv_text if csv_text is not None else _read_text_file(csv_path or "")
        if isinstance(text, ErrorInfo):
            return CheckSplitsOutput(error=text)
        try:
            rows = splits.parse_splits_csv(text)
        except (splits.SplitsCsvError, ValueError) as exc:
            return CheckSplitsOutput(
                error=ErrorInfo(
                    code="invalid_input",
                    message=str(exc),
                    hint="Expected columns: work_id, party_name, role, share (plus optional "
                    "work_title, ipi, right_type).",
                )
            )
    if not rows:
        return CheckSplitsOutput(
            error=ErrorInfo(code="invalid_input", message="No split rows to check.")
        )
    issues, summary = splits.check_splits(rows, share_scale)
    return CheckSplitsOutput(issues=issues, summary=summary)


# ---------------------------------------------------------------------------
# MusicBrainz lookups
# ---------------------------------------------------------------------------

NOT_IN_MB_HINT = (
    "Not in MusicBrainz. That doesn't mean the {kind} is invalid: MusicBrainz coverage is "
    "incomplete, especially for recent and independent releases."
)


def musicbrainz() -> MusicBrainzClient:
    """A client using the process-wide rate limiter and cache."""
    return MusicBrainzClient.from_settings(load_settings())


def upstream_error_info(exc: UpstreamError) -> ErrorInfo:
    if exc.code == "rate_limited":
        return ErrorInfo(
            code="rate_limited",
            message=exc.message,
            hint="MusicBrainz is overloaded or limiting requests. Wait a minute and try again.",
        )
    return ErrorInfo(
        code="upstream_error",
        message=exc.message,
        hint="The upstream service may be down. Try again later.",
    )


def invalid_identifier(result: IdentifierResult, kind: str) -> ErrorInfo:
    return ErrorInfo(
        code="invalid_identifier",
        message=f"'{result.input}' is not a valid {kind}: {' '.join(result.problems)}",
        hint="Check the code for typos. validate_identifiers explains what each part should be.",
    )


@mcp.tool(annotations=ONLINE)
async def lookup_isrc(
    isrc: Annotated[str, Field(description="ISRC, with or without hyphens, e.g. GBUM71029604.")],
) -> LookupIsrcOutput:
    """Look up a recording in MusicBrainz by its ISRC (International Standard Recording Code).

    Returns each recording MusicBrainz attaches to the ISRC with its title, artist credit,
    length, first release date, releases (title, date, country, barcode) and the musical
    works it is linked to, with their ISWCs. Use this to check what an ISRC really points
    at, or to find the ISWC of the song behind a recording.
    The ISRC is validated first; malformed codes return an error without a network call.
    'found: false' means MusicBrainz has no record, not that the ISRC is invalid.
    """
    checked = identifiers.validate_isrc(isrc)
    if not checked.valid or checked.normalised is None:
        return LookupIsrcOutput(error=invalid_identifier(checked, "ISRC"))
    code = checked.normalised
    try:
        recordings, sources = await musicbrainz().lookup_isrc(code)
    except NotFoundError:
        recordings, sources = [], [Source.now("MusicBrainz", web_url("isrc", code))]
    except UpstreamError as exc:
        return LookupIsrcOutput(isrc=code, error=upstream_error_info(exc))
    if not recordings:
        return LookupIsrcOutput(
            isrc=code, found=False, hint=NOT_IN_MB_HINT.format(kind="ISRC"), sources=sources
        )
    hint = None
    if len(recordings) > 1:
        hint = (
            f"MusicBrainz attaches this ISRC to {len(recordings)} different recordings. An ISRC "
            "should identify one recording, so this may be a data error upstream or a reissue "
            "that reused the code."
        )
    return LookupIsrcOutput(
        isrc=code, found=True, hint=hint, recordings=recordings, sources=sources
    )


@mcp.tool(annotations=ONLINE)
async def lookup_iswc(
    iswc: Annotated[
        str,
        Field(description="ISWC in any common form: T-123.456.789-C, T1234567890, T-123456789-C."),
    ],
) -> LookupIswcOutput:
    """Look up a musical work (song) in MusicBrainz by its ISWC.

    Returns each work with that ISWC: title, all its ISWCs, writers (composer, lyricist,
    writer, arranger or other, with MusicBrainz artist IDs), publishers where MusicBrainz
    has them, and how many recordings are linked. Use this to answer "who wrote the work
    with ISWC ...?". Writer shares are not available from MusicBrainz.
    The ISWC check digit is validated first. 'found: false' means MusicBrainz has no record;
    it does not mean the ISWC is invalid (CISAC's ISWCnet is the authority).
    """
    checked = identifiers.validate_iswc(iswc)
    if not checked.valid or checked.normalised is None:
        return LookupIswcOutput(error=invalid_identifier(checked, "ISWC"))
    code = checked.normalised
    try:
        works, sources = await musicbrainz().lookup_iswc(code)
    except NotFoundError:
        works, sources = [], [Source.now("MusicBrainz", web_url("iswc", code))]
    except UpstreamError as exc:
        return LookupIswcOutput(iswc=code, error=upstream_error_info(exc))
    if not works:
        return LookupIswcOutput(
            iswc=code, found=False, hint=NOT_IN_MB_HINT.format(kind="ISWC"), sources=sources
        )
    return LookupIswcOutput(iswc=code, found=True, works=works, sources=sources)


@mcp.tool(annotations=ONLINE)
async def get_work(
    mbid: Annotated[str, Field(description="MusicBrainz work ID (a UUID).")],
) -> GetWorkOutput:
    """Get one musical work from MusicBrainz by its MusicBrainz ID (MBID).

    Returns the same details as lookup_iswc (title, ISWCs, writers, publishers, recording
    count) plus up to 25 recordings of the work with artist credits and ISRCs. Use it after
    lookup_isrc or lookup_iswc to see a work's recordings. The recording list is not ranked
    and is not complete for works with more than 25 recordings.
    """
    checked = identifiers.validate_mbid(mbid)
    if not checked.valid or checked.normalised is None:
        return GetWorkOutput(error=invalid_identifier(checked, "MusicBrainz ID"))
    try:
        work, recordings, sources = await musicbrainz().get_work(checked.normalised)
    except NotFoundError:
        return GetWorkOutput(
            found=False,
            hint="No MusicBrainz work has this ID. Check it is a work ID, not a recording ID.",
            sources=[Source.now("MusicBrainz", web_url("work", checked.normalised))],
        )
    except UpstreamError as exc:
        return GetWorkOutput(error=upstream_error_info(exc))
    detail = WorkDetail(**work.model_dump(), recordings=recordings)
    return GetWorkOutput(found=True, work=detail, sources=sources)


@mcp.tool(annotations=ONLINE)
async def search_recordings(
    title: Annotated[str, Field(min_length=1, description="Recording title to search for.")],
    artist: Annotated[str | None, Field(description="Artist name, to narrow the search.")] = None,
    limit: Annotated[int, Field(ge=1, le=25, description="Number of candidates (1-25).")] = 5,
) -> SearchRecordingsOutput:
    """Search MusicBrainz for recordings by title and optional artist when you have no ISRC.

    Returns ranked candidates with the MusicBrainz relevance score (0-100), title, artist
    credit, length, ISRCs where known and first release date. Several candidates often
    score 100 (live versions, remasters); use length, disambiguation and release date to
    choose, and prefer lookup_isrc when an ISRC is available. Special characters in the
    input are escaped, so the text is matched literally.
    """
    try:
        query, candidates, sources = await musicbrainz().search_recordings(title, artist, limit)
    except UpstreamError as exc:
        return SearchRecordingsOutput(error=upstream_error_info(exc))
    hint = None if candidates else "No recordings matched. Try a shorter title or no artist."
    return SearchRecordingsOutput(
        found=bool(candidates), hint=hint, query=query, candidates=candidates, sources=sources
    )


# ---------------------------------------------------------------------------
# reconcile_catalogue
# ---------------------------------------------------------------------------

MAX_ROWS_HARD_CAP = 1000


def _load_catalogue_file(path_text: str) -> tuple[Path, str] | ErrorInfo:
    path = Path(path_text).expanduser().resolve()
    text = _read_text_file(str(path))
    return text if isinstance(text, ErrorInfo) else (path, text)


def _write_report_safely(
    csv_path: Path | None,
    fallback_dir: Path,
    catalogue: reconcile.Catalogue,
    run_rows: list[ReconciledRow],
) -> Path:
    """Write next to the input if possible, otherwise into the cache directory."""
    target = reconcile.report_path_for(csv_path, fallback_dir)
    try:
        reconcile.write_report(target, catalogue, run_rows)
    except OSError:
        target = reconcile.report_path_for(None, fallback_dir)
        reconcile.write_report(target, catalogue, run_rows)
    return target


@mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": False, "openWorldHint": True})
async def reconcile_catalogue(
    csv_path: Annotated[
        str | None, Field(description="Path to a local catalogue CSV. Give this or csv_text.")
    ] = None,
    csv_text: Annotated[
        str | None, Field(description="The catalogue CSV contents as text.")
    ] = None,
    column_map: Annotated[
        dict[str, str] | None,
        Field(
            description=(
                "Optional overrides from field (isrc, title, artist, iswc, duration, upc) to the "
                'CSV header, e.g. {"title": "Track", "isrc": "ISRC Code"}. Usually not needed.'
            )
        ),
    ] = None,
    max_rows: Annotated[
        int,
        Field(ge=1, le=MAX_ROWS_HARD_CAP, description="Rows to process (default 200, max 1000)."),
    ] = 200,
    ctx: Context = CurrentContext(),
) -> ReconcileOutput:
    """Check a whole catalogue CSV of recordings against MusicBrainz and report discrepancies.

    Detects common headers (ISRC; title/track title/song; artist/main artist; ISWC;
    duration/length/time; UPC/barcode). For each row it validates the identifiers, looks
    the recording up by ISRC (or, without a valid ISRC, by title and artist, accepting only
    a confident match), then flags title, artist and duration (> 3 s) mismatches, ISWCs
    missing from the CSV (with a suggested fill), conflicting ISWCs, and ISRCs MusicBrainz
    attaches to several recordings. Each row gets a status: matched,
    matched_with_discrepancies, ambiguous, not_found, invalid_input or lookup_failed.
    Writes a report CSV (original columns plus results) next to the input, or to the cache
    folder for csv_text. Never modifies the input file. Requests run one at a time at
    1 per second, so allow about a second per uncached row; results are cached for 7 days.
    'not_found' means MusicBrainz has no confident match, not that the row is wrong.
    """
    if (csv_path is None) == (csv_text is None):
        return ReconcileOutput(
            error=ErrorInfo(
                code="invalid_input", message="Give exactly one of csv_path or csv_text."
            )
        )
    settings = load_settings()
    source_path: Path | None = None
    if csv_path is not None:
        loaded = _load_catalogue_file(csv_path)
        if isinstance(loaded, ErrorInfo):
            return ReconcileOutput(error=loaded)
        source_path, text = loaded
    else:
        text = csv_text or ""
    try:
        catalogue = reconcile.parse_catalogue(text, column_map)
    except (reconcile.ReconcileInputError, csv.Error) as exc:
        return ReconcileOutput(
            error=ErrorInfo(
                code="invalid_input",
                message=str(exc),
                hint="Check the file is a CSV with a header row.",
            )
        )
    if not catalogue.rows:
        return ReconcileOutput(
            error=ErrorInfo(code="invalid_input", message="The CSV has a header but no data rows.")
        )
    rows = catalogue.rows[:max_rows]

    async def progress(done: float, total: float, message: str) -> None:
        # MCP logging is deprecated in the 2026-07-28 spec (SEP-2577), so the time
        # estimate travels in the first progress notification instead.
        await ctx.report_progress(done, total, message)

    run = await reconcile.reconcile_rows(rows, musicbrainz(), progress)
    report = await asyncio.to_thread(
        _write_report_safely, source_path, settings.cache_dir / "reports", catalogue, run.results
    )
    return ReconcileOutput(
        summary=reconcile.summarise(catalogue, len(rows), run),
        rows=run.results,
        report_path=str(report),
        sources=run.sources,
    )


# ---------------------------------------------------------------------------
# discogs_search
# ---------------------------------------------------------------------------

DISCOGS_NOT_CONFIGURED = ErrorInfo(
    code="not_configured",
    message="Discogs search is not enabled because the DISCOGS_TOKEN environment variable is "
    "not set.",
    hint=(
        f"Create a free personal access token at {TOKEN_SETTINGS_URL}. If you installed the "
        "Claude Desktop extension, paste it into the rights-mcp extension's settings in Claude "
        "Desktop. Otherwise add "
        '"DISCOGS_TOKEN": "<token>" to the "env" section of the rights-mcp entry in your MCP '
        "client config and restart the client. MusicBrainz tools work without it."
    ),
)


@mcp.tool(annotations=ONLINE)
async def discogs_search(
    query: Annotated[
        str, Field(min_length=1, description="Free text, e.g. 'Queen A Night At The Opera'.")
    ],
    type: Annotated[  # shadows the builtin, but the PRD names this parameter 'type'
        Literal["release", "master"],
        Field(description="'release' for a specific pressing/edition, 'master' for the album."),
    ] = "release",
    limit: Annotated[int, Field(ge=1, le=25, description="Number of results (1-25).")] = 5,
) -> DiscogsSearchOutput:
    """Search Discogs for releases or master releases (optional; needs DISCOGS_TOKEN).

    Returns the Discogs ID, title, year, label, catalogue number, barcodes, format, country
    and a link. Use it to find catalogue numbers and barcodes (UPC/EAN) for physical and
    digital releases, which MusicBrainz may lack. It does not return ISRCs, ISWCs or
    writer information. Without DISCOGS_TOKEN it returns a 'not_configured' error that
    explains how to enable it.
    """
    client = DiscogsClient.from_settings(load_settings())
    if client is None:
        return DiscogsSearchOutput(query=query, error=DISCOGS_NOT_CONFIGURED)
    try:
        results, sources = await client.search(query, type, limit)
    except UpstreamError as exc:
        info = upstream_error_info(exc)
        if exc.status == 401:
            info = ErrorInfo(
                code="not_configured",
                message="Discogs rejected the token (HTTP 401).",
                hint=f"Check DISCOGS_TOKEN, or create a new token at {TOKEN_SETTINGS_URL}.",
            )
        elif info.code == "rate_limited":
            info = info.model_copy(
                update={"hint": "Discogs allows 60 requests a minute. Wait a minute and retry."}
            )
        return DiscogsSearchOutput(query=query, error=info)
    return DiscogsSearchOutput(query=query, results=results, sources=sources)


# ---------------------------------------------------------------------------
# Prompt
# ---------------------------------------------------------------------------


@mcp.prompt
def clean_my_catalogue(
    catalogue_csv_path: Annotated[str, Field(description="Path to the catalogue CSV.")],
    splits_csv_path: Annotated[
        str | None, Field(description="Path to a split-sheet CSV, if you have one.")
    ] = None,
) -> str:
    """Check a catalogue (and optionally its split sheet) and explain the results in plain
    English for a rights administrator."""
    splits_step = (
        f"2. Call check_splits with csv_path={splits_csv_path!r}."
        if splits_csv_path
        else "2. If I have a split sheet, ask me for its path and call check_splits on it; "
        "otherwise skip this step."
    )
    return f"""Please clean up my music catalogue.

1. Call reconcile_catalogue with csv_path={catalogue_csv_path!r}.
{splits_step}
3. Summarise the results for a rights administrator who is not technical:
   - Start with the overall picture: how many rows matched cleanly, how many need attention.
   - List the problems by type (missing ISWCs, conflicting ISWCs, title or artist
     differences, duration differences, invalid codes, split totals that are not 100%),
     naming the affected tracks and works.
   - Give the suggested fills (for example ISWCs found in MusicBrainz) as a short table.
   - Say plainly that 'not found' means MusicBrainz has no record, not that the data is
     wrong, and that suggested fills should be checked against the society or publisher
     before anyone relies on them.
   - Cite the MusicBrainz links from the results.
   - End with where the full report CSV was saved.
Use plain British English and no jargon."""


def main() -> None:
    """Console-script entry point: run the server on stdio."""
    mcp.run(show_banner=False)


if __name__ == "__main__":  # pragma: no cover
    main()
