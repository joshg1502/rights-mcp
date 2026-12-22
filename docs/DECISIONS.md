# Design decisions and deviations from the PRD

This file records choices the PRD left open, and places where the real APIs or the
current libraries required something different from what the PRD says.

## Libraries and protocol

- **FastMCP version.** Built against `fastmcp` 4.2.10 (with `mcp` 2.4.0), checked against
  gofastmcp.com on 2026-12-21 and against the installed source. The pin is
  `fastmcp>=4.1,<5`. APIs used: `FastMCP(name=, version=, instructions=)`,
  `@mcp.tool(annotations=...)`, `@mcp.prompt`, `ctx: Context = CurrentContext()`,
  `ctx.report_progress(progress, total, message)`, `mcp.run(show_banner=False)`, and
  `fastmcp.Client` for in-memory tests.
- **No MCP logging.** Logging is deprecated in the 2026-07-28 spec (SEP-2577), and FastMCP
  emits a deprecation warning for `ctx.info()`. The reconcile time estimate is sent in the
  first progress notification instead of a log message.
- **`ping` is not routed** on the modern protocol in FastMCP 4, so the smoke test uses
  `list_tools()`.
- `B008` is configured to allow `CurrentContext()` as a default, because that is
  FastMCP's documented dependency-injection pattern.

## Tool outputs and errors

- **Structured errors live in an `error` field on every output model**, rather than
  replacing the whole result with `{"error": {...}}`. This keeps one valid output schema per
  tool (FastMCP generates it from the return type) while still giving
  `{"error": {"code", "message", "hint"}}` for expected failures. On success `error` is
  `null`. Input that breaks the schema (for example more than 1000 codes) is rejected by
  FastMCP's own validation as an MCP tool error (`isError: true`).
- **Lookups that find nothing** return `found: false` with a hint and `error: null`. A
  missing record is a normal answer, not a failure.
- `reconcile_catalogue` is annotated `readOnlyHint: false` because it writes a report
  file, though it never changes the input or any upstream data.

## Identifiers

- **Unknown ISRC country prefixes** are reported in `problems` with a `warning:` prefix,
  but the code stays `valid: true`. An obscure but real prefix should not block a lookup.
  The special-prefix list in `data/isrc_prefixes.json` is best effort.
- `problems` on a valid code holds advisory notes prefixed `note:` or `warning:`.
- **IPI numbers** are normalised by zero-padding to the 11-digit form.
- Detection order: UUID → ISWC (`T` + digits) → digits (12 = UPC, 13 = EAN-13,
  9–11 = IPI) → ISRC-like (2 letters + alphanumerics).

## MusicBrainz (behaviour found in the real API)

- **`/isrc/{isrc}` ignores `inc=releases`.** It returns recordings with artist credits and
  work relationships, but no releases. `lookup_isrc` therefore fetches
  `/recording/{mbid}?inc=artist-credits+releases+isrcs+work-rels` for each recording (up
  to 5) to fill in releases. Reconciliation skips this, since it does not need releases.
- **`/iswc/{iswc}` only accepts the formatted form** `T-123.456.789-C`. The compact form
  returns 404, so the normalised form is always sent.
- **`lookup_iswc` uses `inc=artist-rels+label-rels+recording-rels`**, not just
  `artist-rels`. That gives writers, publishers and the recording count in one request.
- **Work → recording relationships carry no artist credits or ISRCs**, so `get_work` makes
  a second request, a browse of `/recording?work={mbid}&inc=artist-credits+isrcs&limit=25`.
  The 25 recordings are in MusicBrainz's order, not ranked.
- **Writer roles** map MusicBrainz relationship types: composer → composer; lyricist and
  librettist → lyricist; writer → writer; arranger, instrument/vocal arranger and
  orchestrator → arranger; anything else (for example translator) → other. The original
  type is kept in `musicbrainz_role`. Non-authorship types (dedication, commissioned,
  premiere) are dropped. An artist with a `publishing` relationship is listed as a
  publisher.
- **Publishers** include ended deals, marked `current: false`.
- **Search results do not include works**, and rarely ISRCs for canonical recordings, so
  reconciliation makes a follow-up `/recording/{mbid}` request for a row matched by
  search.
- MusicBrainz returned intermittent 503s and dropped connections even at 1 request per
  second while the fixtures were being recorded. The retry logic handled them.

## HTTP, rate limiting and cache

- **Retries.** HTTP 503 and 429, timeouts and dropped connections are retried 3 times
  (4 attempts in all), with backoff of 1 s, 2 s and 4 s. Each retry also waits for a
  rate-limit token, so retries cannot push the rate over 1 per second. The PRD's
  "three 503s in a row return a structured rate-limit error" is read as "503s that persist
  through every retry". The test sends nothing but 503s.
- **One limiter per upstream service per process** (`musicbrainz`, `discogs`), shared by
  every tool call. It is a token bucket with capacity 1, so successive requests are
  always at least 1 s apart. Cache hits use no token.
- **A short-lived `httpx.AsyncClient` per request**, so no client is ever bound to a stale
  event loop. Losing connection reuse costs nothing at 1 request per second.
- **Cache keys** are the full URL with query parameters sorted. Only 2xx responses are
  cached, so 404s are fetched again, which keeps "not found" fresh.
- **Extra env var `RIGHTS_MCP_CACHE_DIR`** overrides the cache location. The tests use
  it, and it is documented in the README.
- **Discogs `X-Discogs-Ratelimit-Remaining`.** At 1 or less, the limiter pauses 60 s
  (the window length); at 5 or less it pauses 5 s.

## check_splits

- **Also accepts `csv_path` or `csv_text`** as well as `rows`. Without this, a user in
  Claude Desktop could not ask "do the splits in splits.csv add up?", because the client
  cannot read local files itself. Headers are matched case-insensitively against common
  names (for example `CAE` for IPI, `Split` for share). With no ID column, the title is
  used as the work key.
- Writer and publisher roles include CWR codes (`C`, `A`, `CA`, `AR`, `E`, `SE`, `AM`, ...).
- If the shares look like fractions under `share_scale="percent"` (or the other way
  round), the total error includes a hint to switch scale.
- All rows of one work and right type must total 100% between them; the tool does not
  model separate writer-share and publisher-share pools.

## reconcile_catalogue

- **Extra status `lookup_failed`.** If MusicBrainz still fails after every retry, that row
  is marked `lookup_failed` and the run continues. Without it, one network failure would
  lose the whole run (this happened while recording the fixtures). It is the one addition
  to the PRD's status list.
- **ISRC not in MusicBrainz:** the row gets an `isrc_not_in_musicbrainz` discrepancy and,
  if it has a title, falls back to search. This catches mistyped ISRCs.
- **Choosing among search candidates** (score ≥ 90 only):
  - no artist in the row and candidates from more than one artist → `ambiguous`;
  - duration in the row → the closest candidate within 3 s; if none is close, a single
    candidate is accepted (and its duration difference flagged), several are `ambiguous`;
  - no duration → prefer candidates with no disambiguation comment (that is, not live or
    demo versions), then the closest title, then the earliest release; if every candidate
    has a disambiguation comment and there are several → `ambiguous`.
- **An ISRC on several recordings:** the recording that best matches the row's title and
  artist is used. Ties are broken by duration closeness, then by whether the recording is
  linked to a work (that is where ISWCs come from). The row is flagged
  `isrc_multiple_recordings`. This is common in real data: 4 of the 11 distinct real ISRCs in the
  example map to more than one recording.
- **Artist comparison** uses rapidfuzz `token_set_ratio` on normalised names, so "Queen"
  matches "Queen & David Bowie" and "Beyonce feat. Jay Z" matches "Beyoncé feat. Jay‐Z".
  Title comparison uses `ratio` on normalised titles, as specified (bracketed notes,
  "feat." and " - Remastered"-style suffixes removed).
- **Missing ISWC counts as a discrepancy** (`missing_iswc`) as well as a suggested fill,
  because the PRD lists it among the comparisons. An invalid ISWC in the CSV also gets a
  suggested fill with MusicBrainz's ISWC.
- **Placeholder ISWCs.** MusicBrainz lists `T-000.000.001-0` alongside the real ISWC for
  "Dancing Queen". ISWCs in the `T-000.000.xxx` range are deprioritised when choosing a
  suggested fill (never hidden), and the fill's reason lists every ISWC MusicBrainz has.
- **ISRC fills** are suggested only when the matched recording has exactly one ISRC.
- **UPC/EAN** is validated, but not compared with MusicBrainz release barcodes in v0.1.
- **Estimate:** 1 s per uncached ISRC row and 2 s per uncached search row (search plus
  recording lookup).
- **Report:** original columns plus `rights_mcp_status`, `rights_mcp_confidence`,
  `rights_mcp_matched_by`, `rights_mcp_mb_title`, `rights_mcp_mb_artist`,
  `rights_mcp_discrepancies`, `rights_mcp_suggested_iswc`, `rights_mcp_suggested_isrc` and
  `rights_mcp_musicbrainz_url`. Rows beyond `max_rows` are kept with status
  `not_processed`. A rerun overwrites the previous report. If the input's folder is not
  writable, the report goes to `<cache dir>/reports/`. `csv_text` reports are named
  `catalogue_<UTC timestamp>_rights-mcp_report.csv`.
- `row_number` 1 is the first data row (line 2 of the file). Blank lines are skipped, but
  they still count towards the numbering.

## Discogs

- **The Discogs fixtures are recorded from the live API** (December 2026). The first
  version used hand-written fixtures because no token was available, and they hid a real
  problem (next point). Re-record them with
  `DISCOGS_TOKEN=... uv run python scripts/record_fixtures.py --discogs --no-musicbrainz`.
- **Discogs's `barcode` field is not just barcodes.** In search results it holds every
  identifier printed on a release: the UPC/EAN, but also matrix/runout etchings, IFPI SID
  codes and rights societies (the 1975 *A Night At The Opera* LP lists 84 such codes and no
  barcode). `barcodes` therefore keeps only 12- or 13-digit codes with a valid GS1 check
  digit, as digits, once each (a UPC-A and its EAN-13 spelling count once). Everything else
  goes into `other_identifiers`, which rights administrators can still use.
- `discogs_search` returns `label` (the first label) and `labels` (all of them, once each).
  Discogs mixes labels with studios, publishers and pressing plants in that list and the
  search API does not say which is which, so they are not filtered further.
- A 401 from Discogs is reported as `not_configured` with a hint to check the token.
