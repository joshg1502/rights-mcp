"""FastMCP server: tool registration and the ``rights-mcp`` entry point.

Tool functions here are thin wrappers. Domain logic lives in ``identifiers``,
``splits`` and ``reconcile``; network access lives in ``clients``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal

from fastmcp import FastMCP
from pydantic import Field

from rights_mcp import __version__, identifiers, splits
from rights_mcp.clients.http import NotFoundError, UpstreamError
from rights_mcp.clients.musicbrainz import MusicBrainzClient
from rights_mcp.config import load_settings
from rights_mcp.models import (
    CheckSplitsOutput,
    ErrorInfo,
    GetWorkOutput,
    IdentifierResult,
    LookupIsrcOutput,
    LookupIswcOutput,
    SearchRecordingsOutput,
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
        recordings, sources = [], []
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
        works, sources = [], []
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


def main() -> None:
    """Console-script entry point: run the server on stdio."""
    mcp.run(show_banner=False)


if __name__ == "__main__":  # pragma: no cover
    main()
