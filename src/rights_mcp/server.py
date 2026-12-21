"""FastMCP server: tool registration and the ``rights-mcp`` entry point.

Tool functions here are thin wrappers. Domain logic lives in ``identifiers``,
``splits`` and ``reconcile``; network access lives in ``clients``.
"""

from __future__ import annotations

from typing import Annotated

from fastmcp import FastMCP
from pydantic import Field

from rights_mcp import __version__, identifiers
from rights_mcp.models import ValidateIdentifiersOutput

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


def main() -> None:
    """Console-script entry point: run the server on stdio."""
    mcp.run(show_banner=False)


if __name__ == "__main__":  # pragma: no cover
    main()
