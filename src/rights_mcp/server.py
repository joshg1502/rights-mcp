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
from rights_mcp.models import (
    CheckSplitsOutput,
    ErrorInfo,
    SplitRow,
    ValidateIdentifiersOutput,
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


def main() -> None:
    """Console-script entry point: run the server on stdio."""
    mcp.run(show_banner=False)


if __name__ == "__main__":  # pragma: no cover
    main()
