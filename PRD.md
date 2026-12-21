# PRD: `rights-mcp`: a music metadata and rights MCP server

**Owner:** Joshua Grant
**Status:** Ready to build
**Target:** v0.1.0 published to PyPI, installable with `uvx rights-mcp`

---

## 0. Instructions for Claude Code

Build this repo end to end from this document. Work in the build order in §11, and run the tests after each stage before moving on.

- **Check current library docs before writing code.** The MCP ecosystem changed in mid-2026. The 2026-07-28 MCP spec and **MCP Python SDK v2** changed the server APIs, and standalone **FastMCP is now 4.x**. Your training data may describe older APIs. Read https://gofastmcp.com (and its `llms.txt` if available) before writing server code, and pin the versions you actually verified.
- Use the standalone `fastmcp` package (>=4.1), not `mcp.server.fastmcp` from the SDK.
- Don't make live network calls in the default test run (see §9).
- If something in this PRD turns out to be wrong against the real APIs (for example a field name in a MusicBrainz response), follow the real API and add a note to `docs/DECISIONS.md`.
- At the end, run the full checklist in §12 and report each item as pass or fail.

---

## 1. Problem

Music catalogue data is messy. Publishers, labels, managers and royalty administrators keep spreadsheets of recordings and works with missing ISWCs, wrong ISRCs, writer splits that don't add up, and titles that don't match what the collecting societies or DSPs hold. Cleaning these by hand means jumping between MusicBrainz, Discogs and the society portals one row at a time.

Today an LLM can't do this reliably because it has no grounded access to identifier databases, so it guesses.

## 2. Solution

`rights-mcp` is an MCP server that gives any MCP client (Claude Desktop, Claude Code, Cursor and others) a set of grounded tools to:

1. Look up recordings and works by ISRC, ISWC, MBID or title/artist, using MusicBrainz and optionally Discogs.
2. Validate identifier formats and check digits offline.
3. Check publishing and master splits for arithmetic and data-quality errors.
4. Reconcile a whole catalogue CSV against MusicBrainz and produce a discrepancy report.

Every fact the tools return carries its source and a link, so the model can cite rather than guess.

## 3. Users

- **Primary:** music rights and royalty administrators, small publishers, artist managers, and independent artists cleaning their own catalogue.
- **Secondary:** developers who want a reference MCP server for a real domain (the repo should be readable as a good example).

## 4. Goals and non-goals

**Goals**
- Install and run with one command (`uvx rights-mcp`) and no API key.
- Correct, well-typed tools with clear descriptions that an LLM picks correctly.
- Never breach upstream rate limits, even when reconciling a large CSV.
- High test coverage with recorded fixtures, so CI is fast and offline.
- A README that gets a non-developer from zero to working in Claude Desktop in under 5 minutes.

**Non-goals (v0.1)**
- No writing back to MusicBrainz or Discogs (read-only).
- No scraping of PRS, ASCAP, CISAC ISWCnet or other society portals. They have no open API, and scraping them breaches their terms.
- No Spotify or Apple Music integration (auth and terms overhead; possible later).
- No hosted or remote deployment. Local stdio transport only. Keep the design compatible with adding Streamable HTTP later.
- No royalty calculations or valuations.

## 5. Tech stack

| Concern | Choice |
|---|---|
| Language | Python 3.11+ |
| MCP framework | `fastmcp` 4.x (verify the current API first) |
| HTTP | `httpx` (async) |
| Models | `pydantic` v2 for all tool inputs and outputs |
| Cache | SQLite via the stdlib `sqlite3`, in the user cache directory (`platformdirs`) |
| CSV | stdlib `csv` (no pandas; keep installs light) |
| Packaging | `uv`, `pyproject.toml`, hatchling build backend, console script `rights-mcp` |
| Lint and types | `ruff` (lint + format) and `mypy --strict` on `src/` |
| Tests | `pytest`, `pytest-asyncio`, `respx` for mocking httpx |
| CI | GitHub Actions on 3.11, 3.12 and 3.13; publish on tag with PyPI trusted publishing |
| Licence | MIT |

## 6. External data sources

### 6.1 MusicBrainz (required, no key)
- Base URL: `https://musicbrainz.org/ws/2/`. Always request JSON with `fmt=json`.
- Endpoints used:
  - `GET /isrc/{isrc}?inc=artist-credits+releases+work-rels` returns the recordings for an ISRC.
  - `GET /iswc/{iswc}?inc=artist-rels` returns the works for an ISWC.
  - `GET /recording/{mbid}?inc=artist-credits+releases+isrcs+work-rels`
  - `GET /work/{mbid}?inc=artist-rels+label-rels+recording-rels`. Writer, composer, lyricist and publisher roles come from the relationships.
  - `GET /recording?query=...` for search, using Lucene syntax: `recording:"..." AND artist:"..."`.
- **Rate limit: on average 1 request per second per IP.** Going over it gets *all* requests refused with HTTP 503 until the rate drops. Enforce this with a global async rate limiter (a token bucket of 1 req/s shared across every tool call in the process). On a 503, back off exponentially (1s, 2s, 4s) for at most 3 retries.
- **User-Agent is mandatory:** `rights-mcp/<version> ( <contact> )`. Read the contact from the `RIGHTS_MCP_CONTACT` env var and default to the project's GitHub URL. Requests without a meaningful User-Agent may be blocked.

### 6.2 Discogs (optional)
- Base URL: `https://api.discogs.com/`. Enabled only if the `DISCOGS_TOKEN` env var is set. Send it as `Authorization: Discogs token=<token>`.
- Endpoints: `GET /database/search?type=release&q=...`, `GET /releases/{id}`.
- Rate limit: 60 requests per minute when authenticated. Throttle locally at 1 request per second, and respect the `X-Discogs-Ratelimit-Remaining` header.
- If no token is set, the Discogs tool still appears but returns a clear message saying how to enable it. Don't silently hide it.

### 6.3 Caching
- Cache successful GET responses in SQLite, keyed by the full URL, with a TTL (default 7 days, set via `RIGHTS_MCP_CACHE_TTL_DAYS`).
- `RIGHTS_MCP_NO_CACHE=1` disables the cache.
- The cache is what makes reconciling the same CSV twice fast and polite to upstream services.

## 7. Tools

Every tool:
- has a precise description written for an LLM: what it does, when to use it, and what it doesn't do;
- takes and returns Pydantic models (structured output);
- includes `sources: list[Source]` in its output, where `Source = {name, url, retrieved_at}`;
- returns structured errors (`{"error": {"code", "message", "hint"}}`) for expected failures such as a bad identifier, nothing found or a rate limit, and raises only for bugs.

### 7.1 `validate_identifiers`
Offline. Validates a batch of codes and says what each one is.
- **Input:** `codes: list[str]` (max 1000).
- **Per code, output:** `input`, `normalised`, `type` (`ISRC` | `ISWC` | `UPC` | `EAN13` | `IPI` | `MBID` | `unknown`), `valid: bool`, `problems: list[str]`.
- **Rules:**
  - **ISRC:** 12 characters after stripping hyphens and spaces: 2-letter country code, 3 alphanumeric characters for the registrant, 2 digits for the year, 5 digits for the designation. No check digit. Normalise to uppercase with no hyphens. Flag a country prefix that isn't an ISO 3166 alpha-2 code or one of the known special prefixes (keep that list in `data/isrc_prefixes.json`).
  - **ISWC:** `T` followed by 9 digits and a check digit. Accept the forms `T-123.456.789-C`, `T1234567890` and `T-123456789-C`. Check digit: `sum = 1 + Σ(i × dᵢ)` for i = 1..9, then `check = (10 − sum mod 10) mod 10`. Normalise to `T-123.456.789-C`.
  - **UPC-A (12 digits) and EAN-13:** standard GS1 mod-10 check digit.
  - **IPI name number:** 9–11 digits; check the format only (no checksum in v0.1, and say so in the docs).
  - **MBID:** UUID format.
- Write table-driven unit tests with known-good real identifiers and deliberately broken ones.

### 7.2 `lookup_isrc`
- **Input:** `isrc: str`.
- **Output:** the matching recordings, each with `mbid`, `title`, `artist_credit`, `length_ms`, `first_release_date`, `releases` (title, date, country, barcode), `linked_works` (`mbid`, `title`, `iswcs`), and a `musicbrainz_url`.
- Validate the ISRC first, and return a validation error without calling the API if it's malformed.
- If there are no results, return `found: false` with a hint (for example "Not in MusicBrainz. That doesn't mean the ISRC is invalid.").

### 7.3 `lookup_iswc`
- **Input:** `iswc: str` (any accepted format).
- **Output:** the matching works, each with `mbid`, `title`, `iswcs`, `writers` (name, role from {composer, lyricist, writer, arranger, other}, `artist_mbid`), `publishers` where present, `recording_count`, and a `musicbrainz_url`.

### 7.4 `get_work`
- **Input:** `mbid: str`.
- **Output:** the same shape as one `lookup_iswc` work, plus `recordings` (first 25, each with title, artist credit and ISRCs where present).

### 7.5 `search_recordings`
- **Input:** `title: str`, `artist: str | None`, `limit: int = 5` (max 25).
- **Output:** candidates with the MusicBrainz `score`, `mbid`, `title`, `artist_credit`, `length_ms`, `isrcs` and `first_release_date`.
- Escape Lucene special characters in user input.

### 7.6 `check_splits`
Offline. Checks a set of split rows.
- **Input:** `rows: list[SplitRow]`, where `SplitRow = {work_id: str, work_title: str | None, party_name: str, role: str, share: float, ipi: str | None, right_type: "publishing" | "master" = "publishing"}`. Also `share_scale: "percent" | "fraction" = "percent"`.
- **Checks, per work and right type:**
  - total ≠ 100% (allow ±0.01 for rounding) gives an `error` with the actual total;
  - a negative or zero share gives an `error`;
  - the same party appearing twice with the same role gives a `warning`;
  - a missing IPI on a writer or publisher row gives a `warning`;
  - an IPI that fails `validate_identifiers` gives an `error`;
  - a publishing work with no writer-type role gives a `warning`.
- **Output:** a list of `issues` (`severity`, `work_id`, `message`, `rows_affected`) plus a summary (`works_checked`, `works_with_errors`, `works_with_warnings`).

### 7.7 `reconcile_catalogue`
This is the headline tool.
- **Input:** either `csv_path: str` (a local file) or `csv_text: str`, plus an optional `column_map: dict` and `max_rows: int = 200` (hard cap 1000).
- **Column detection:** detect common headers without being told, case-insensitively, for example `isrc`; `title`, `track title` or `song`; `artist` or `main artist`; `iswc`; `duration`, `length` or `time` (as `mm:ss` or seconds); `upc` or `barcode`. `column_map` overrides the detection. If no title column and no ISRC column can be found, return a clear error listing the headers that were found.
- **Per row:**
  1. Validate any identifiers in the row.
  2. If the ISRC is valid, run `lookup_isrc`. Otherwise run `search_recordings` on title + artist and take the top candidate only if its score is ≥ 90.
  3. Compare and record discrepancies: title mismatch (normalised fuzzy ratio < 0.9 using `rapidfuzz`), artist mismatch, duration difference > 3 seconds, ISWC missing from the CSV but present in MusicBrainz (a **suggested fill**), ISWC conflict, and an ISRC that MusicBrainz attaches to more than one distinct recording.
  4. Status: `matched` | `matched_with_discrepancies` | `ambiguous` | `not_found` | `invalid_input`.
- **Output:**
  - `summary`: counts per status, plus estimated and actual run time;
  - `rows`: per-row result with `row_number`, `status`, `confidence` (0–1), `discrepancies`, `suggested_fills` and `musicbrainz_url`;
  - `report_path`: write a CSV report next to the input (or into the cache directory for `csv_text`) named `<input>_rights-mcp_report.csv`, containing the original columns plus the result columns. **Never modify the input file.**
- **Progress:** report progress through MCP progress notifications if the framework supports them. Before starting, compute an estimate from the number of rows not already cached (about 1 second each), and include it in the first progress message.
- Process rows one after another through the shared rate limiter. Don't parallelise against MusicBrainz.

### 7.8 `discogs_search`
- **Input:** `query: str`, `type: "release" | "master" = "release"`, `limit: int = 5`.
- **Output:** id, title, year, label, catalogue number, barcode(s), format and `discogs_url`.
- Without `DISCOGS_TOKEN`, return the "how to enable" error described in §6.2.

### 7.9 MCP prompt (optional, do it if quick)
Add a prompt called `clean_my_catalogue` that tells the model to call `reconcile_catalogue` and then `check_splits`, and to summarise the results for a non-technical rights administrator.

## 8. Project structure

```
rights-mcp/
├── pyproject.toml
├── README.md
├── LICENSE
├── CHANGELOG.md
├── docs/
│   ├── DECISIONS.md          # design choices and any deviations from this PRD
│   └── demo.gif              # placeholder; Joshua will record it
├── examples/
│   ├── messy_catalogue.csv   # ~20 rows: real well-known tracks with deliberate errors
│   └── splits.csv
├── src/rights_mcp/
│   ├── __init__.py           # __version__
│   ├── server.py             # FastMCP app, tool registration, entry point main()
│   ├── config.py             # env vars, User-Agent
│   ├── models.py             # all Pydantic models
│   ├── identifiers.py        # pure validation logic (no I/O)
│   ├── splits.py             # pure split-check logic (no I/O)
│   ├── reconcile.py          # CSV parsing, column detection, matching logic
│   ├── clients/
│   │   ├── http.py           # shared httpx client, rate limiter, retry, cache
│   │   ├── musicbrainz.py
│   │   └── discogs.py
│   └── data/isrc_prefixes.json
└── tests/
    ├── fixtures/             # recorded JSON responses
    ├── test_identifiers.py
    ├── test_splits.py
    ├── test_musicbrainz.py
    ├── test_reconcile.py
    ├── test_rate_limit.py
    ├── test_server.py        # in-memory MCP client calls each tool
    └── test_live.py          # marked @pytest.mark.live, skipped by default
```

Keep domain logic (`identifiers`, `splits`, the matching in `reconcile`) pure and free of I/O so it's easy to test. The tool functions in `server.py` should be thin wrappers.

## 9. Testing

- **Unit tests:** identifiers, splits, column detection, title and artist normalisation, duration parsing.
- **Client tests:** mock HTTP with `respx`, using recorded MusicBrainz and Discogs JSON in `tests/fixtures/`. Record the fixtures once from the live APIs (politely, 1 req/s) using a script at `scripts/record_fixtures.py`, and commit them.
- **Rate-limit test:** fire 5 concurrent lookups with a fake clock or patched sleep, and assert that they are spaced ≥ 1 second apart.
- **Retry test:** a mocked 503 followed by a 200 succeeds; three 503s in a row return a structured rate-limit error.
- **Server tests:** use FastMCP's in-memory client to list the tools (check names, descriptions and schemas) and call each one.
- **Live tests:** `pytest -m live` hits the real APIs for 2–3 calls. These are excluded from CI.
- **Coverage target:** ≥ 85% on `src/`.

## 10. README requirements

In this order:
1. One-sentence description and a demo GIF placeholder.
2. **"What you can ask Claude"**: 5 example prompts, such as "Check this catalogue CSV for missing ISWCs", "Who wrote the work with ISWC T-…?" and "Do the splits in splits.csv add up?".
3. **Quick start for Claude Desktop:** a copy-paste `claude_desktop_config.json` snippet using `uvx rights-mcp`, plus where that file lives on macOS and Windows.
4. Quick start for Claude Code (`claude mcp add ...`) and a generic MCP client.
5. Table of tools (name, what it does, network or offline).
6. Configuration table of env vars.
7. **Data sources and limits:** credit MusicBrainz and Discogs, state the rate limits, and say plainly that MusicBrainz coverage isn't complete. "Not found" doesn't mean wrong.
8. Development: clone, `uv sync`, `uv run pytest`, and how to record fixtures.
9. Licence.

Write the README in plain British English. No marketing language.

## 11. Build order

1. Scaffold: `pyproject.toml`, package layout, ruff and mypy config, an empty FastMCP server that runs with `uv run rights-mcp`.
2. `identifiers.py` and `validate_identifiers`, with full tests.
3. `splits.py` and `check_splits`, with full tests.
4. `clients/http.py`: rate limiter, retry and SQLite cache, with tests.
5. MusicBrainz client, `scripts/record_fixtures.py`, then `lookup_isrc`, `lookup_iswc`, `get_work` and `search_recordings`, with tests.
6. `reconcile.py` and `reconcile_catalogue`, with tests and `examples/messy_catalogue.csv`.
7. Discogs client and `discogs_search`.
8. Optional prompt (§7.9).
9. README, CHANGELOG, DECISIONS.md, LICENSE.
10. GitHub Actions: `ci.yml` (ruff, mypy, pytest on 3.11–3.13) and `release.yml` (build and publish to PyPI on a `v*` tag via trusted publishing).

## 12. Acceptance criteria

- [ ] `uv run rights-mcp` starts the server on stdio with no errors and no env vars set.
- [ ] `uv run pytest` passes offline, with coverage ≥ 85%.
- [ ] `uv run ruff check .`, `uv run ruff format --check .` and `uv run mypy src` are all clean.
- [ ] The MCP Inspector (`npx @modelcontextprotocol/inspector uv run rights-mcp`) lists all tools with clear descriptions and valid input schemas.
- [ ] `validate_identifiers` gets every case in the test table right, including ISWC check digits.
- [ ] `reconcile_catalogue` on `examples/messy_catalogue.csv` produces a report CSV, leaves the input untouched, and flags every deliberate error seeded in the example file (list them in a comment at the top of the test).
- [ ] No test or code path can exceed 1 request per second to MusicBrainz.
- [ ] Every network-backed tool result includes `sources` with URLs.
- [ ] The README quick start works when copied verbatim into Claude Desktop.
- [ ] `uv build` produces a wheel and sdist; the `rights-mcp` entry point is in the wheel.

## 13. Later (not v0.1)

- Streamable HTTP transport and a hosted demo.
- IPI checksum validation.
- MLC or SoundExchange public lookups, if usable APIs exist.
- DDEX metadata export.
- A `suggest_fixes` tool that writes a cleaned copy of the CSV.
