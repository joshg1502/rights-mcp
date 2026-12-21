"""FastMCP server: tool registration and the ``rights-mcp`` entry point.

Tool functions here are thin wrappers. Domain logic lives in ``identifiers``,
``splits`` and ``reconcile``; network access lives in ``clients``.
"""

from __future__ import annotations

from fastmcp import FastMCP

from rights_mcp import __version__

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


def main() -> None:
    """Console-script entry point: run the server on stdio."""
    mcp.run(show_banner=False)


if __name__ == "__main__":  # pragma: no cover
    main()
