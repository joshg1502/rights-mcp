# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [0.1.4] - 2026-12-24

### Fixed
- `LICENSE` was an empty file, so the packages shipped without the MIT licence text that
  `pyproject.toml` declares. It now has the full text.

### Added
- A Claude plugin (`plugin/`) that runs the locked rights-mcp release with `uv`.

## [0.1.3] - 2026-12-24

### Added
- Listed in the official MCP Registry as `io.github.joshg1502/rights-mcp` (`server.json`).
  Each release now publishes to the registry automatically.

### Fixed
- The demo GIF in the README now shows on PyPI (it was linked by a relative path).

## [0.1.2] - 2026-12-22

### Fixed
- `discogs_search` reported every code Discogs lists with a release as a barcode, including
  matrix/runout etchings, IFPI codes and rights societies. `barcodes` now holds only valid
  UPC/EAN codes (digits only, once each), and the other codes are in a new
  `other_identifiers` field. Repeated labels are listed once.

### Changed
- Discogs test fixtures are now recorded from the live API instead of hand-written.

## [0.1.1] - 2026-12-22

### Added
- Claude Desktop extension (`rights-mcp.mcpb`, built from `extension/`): install by
  double-clicking, with an optional Discogs token setting. Attached to each GitHub release.
- README: a copy-and-paste prompt that lets Claude set rights-mcp up, and an animated demo.

### Changed
- The "Discogs not enabled" hint now also explains where to put the token when using the
  Claude Desktop extension.

## [0.1.0] - 2026-12-21

First release.

### Added
- `validate_identifiers`: offline validation of ISRC, ISWC (with check digit), UPC-A and
  EAN-13 (GS1 check digit), IPI name numbers (format only) and MusicBrainz IDs.
- `lookup_isrc`, `lookup_iswc`, `get_work` and `search_recordings` against MusicBrainz.
- `check_splits`: offline checks of publishing and master split sheets, from rows or a CSV.
- `reconcile_catalogue`: checks a catalogue CSV against MusicBrainz, reports discrepancies
  and suggested ISWC/ISRC fills, writes a report CSV and reports progress.
- `discogs_search` (optional, needs `DISCOGS_TOKEN`).
- `clean_my_catalogue` prompt.
- Process-wide 1 request/second rate limiter per upstream service, retry with backoff
  on 503/429 and connection failures, and a SQLite response cache (7-day TTL).
- Example catalogue and split sheet in `examples/`.
