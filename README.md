# rights-mcp

<!-- mcp-name: io.github.joshg1502/rights-mcp -->

[![rights-mcp MCP server](https://glama.ai/mcp/servers/joshg1502/rights-mcp/badges/score.svg)](https://glama.ai/mcp/servers/joshg1502/rights-mcp)

An MCP server that lets Claude and other AI assistants check music catalogue data (ISRCs, ISWCs, barcodes, writer splits) against MusicBrainz and Discogs instead of guessing.

![Demo: rights-mcp validating identifiers and reconciling a catalogue](https://raw.githubusercontent.com/joshg1502/rights-mcp/main/docs/demo.gif)

## What you can ask Claude

Once it is installed, you can ask things like:

- "Check `~/Documents/catalogue.csv` for missing ISWCs and any titles that don't match MusicBrainz."
- "Who wrote the work with ISWC T-010.154.505-4, and which publishers are listed?"
- "Do the splits in `~/Documents/splits.csv` add up? Flag any writers without an IPI."
- "Are these codes valid? GBUM71029604, T-034.524.680-2, 5099902987124"
- "What recording does ISRC USIR20400274 belong to, and what is the ISWC of the song?"

Every answer that comes from a database includes a link to the record, so you can check it.

## Quick start: Claude Desktop extension (easiest)

No terminal and no config files.

1. **Download [rights-mcp.mcpb](https://github.com/joshg1502/rights-mcp/releases/latest/download/rights-mcp.mcpb)** (the Claude Desktop extension).
2. **Double-click the file.** Claude Desktop opens and asks whether to install rights-mcp. Click *Install*.
3. **Optional:** to turn on Discogs search, paste a free [Discogs token](https://www.discogs.com/settings/developers) into the extension's settings. Everything else works without it.

The first time it starts, Claude Desktop downloads what rights-mcp needs, which can take a minute.

## Let Claude set it up for you

If you use Claude Code, or Claude Desktop with access to your computer, copy this and paste it into a new chat. Claude does the steps and asks you before each one. In a normal chat without computer access, Claude walks you through them instead.

```text
Please set up the rights-mcp tool for me in Claude Desktop (https://github.com/joshg1502/rights-mcp).
I'm not technical. If you can run commands on my computer, do the steps for me and explain each
one in plain English first. If you can't, walk me through them one at a time.

1. Check whether uv is installed by running: uvx --version
   If it isn't, install it with the official installer from https://docs.astral.sh/uv/
2. Find the full path to uvx (macOS/Linux: which uvx, Windows: where uvx).
3. Make a backup copy of the Claude Desktop config file, then open it:
   - macOS: ~/Library/Application Support/Claude/claude_desktop_config.json
   - Windows: %APPDATA%\Claude\claude_desktop_config.json
   If it doesn't exist, create it containing {}.
4. Inside "mcpServers" (create it if missing), add this entry without removing anything else:
   "rights-mcp": { "command": "<full path to uvx from step 2>", "args": ["rights-mcp"] }
5. Check the file is still valid JSON.
6. Tell me to quit Claude Desktop completely and reopen it, then to try asking:
   "Are these codes valid? GBUM71029604, T-034.524.680-2"
```

## Manual setup: Claude Desktop config file

1. **Install uv** (a small tool that downloads and runs Python programs). You only need to do this once.
   - macOS: open Terminal and run `curl -LsSf https://astral.sh/uv/install.sh | sh`
   - Windows: open PowerShell and run `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`
2. **Open the Claude Desktop config file.** In Claude Desktop, go to *Settings → Developer → Edit Config*. Or open the file directly:
   - macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`
   - Windows: `%APPDATA%\Claude\claude_desktop_config.json`
3. **Paste this in** (if the file already has an `mcpServers` section, add the `rights-mcp` entry inside it):

   ```json
   {
     "mcpServers": {
       "rights-mcp": {
         "command": "uvx",
         "args": ["rights-mcp"]
       }
     }
   }
   ```

4. **Quit and reopen Claude Desktop.** You should see rights-mcp in the tools menu. No API key is needed.

If Claude Desktop says it cannot find `uvx`, replace `"uvx"` with its full path. Run `which uvx` (macOS) or `where uvx` (Windows) to find it, for example `"/Users/you/.local/bin/uvx"`.

To turn on the optional Discogs search, add your token:

```json
{
  "mcpServers": {
    "rights-mcp": {
      "command": "uvx",
      "args": ["rights-mcp"],
      "env": { "DISCOGS_TOKEN": "your-token-here" }
    }
  }
}
```

## Quick start: Claude Code and other clients

Claude Code:

```sh
claude mcp add rights-mcp -- uvx rights-mcp
# with Discogs:
claude mcp add rights-mcp -e DISCOGS_TOKEN=your-token-here -- uvx rights-mcp
```

Any other MCP client: run the command `uvx` with the argument `rights-mcp` over the stdio transport. To try it in the MCP Inspector:

```sh
npx @modelcontextprotocol/inspector uvx rights-mcp
```

## Tools

| Tool | What it does | Network |
|---|---|---|
| `validate_identifiers` | Checks up to 1000 ISRC, ISWC, UPC, EAN-13, IPI and MusicBrainz IDs: format, check digits, normalised form. | Offline |
| `lookup_isrc` | Finds the recording(s) for an ISRC, with releases and the linked work's ISWC. | MusicBrainz |
| `lookup_iswc` | Finds the work(s) for an ISWC, with writers, publishers and recording count. | MusicBrainz |
| `get_work` | Gets one work by MusicBrainz ID, with up to 25 recordings and their ISRCs. | MusicBrainz |
| `search_recordings` | Searches recordings by title and artist when there is no ISRC. | MusicBrainz |
| `check_splits` | Checks split sheets: totals not 100%, zero shares, duplicate parties, missing or malformed IPIs, works with no writer. | Offline |
| `reconcile_catalogue` | Checks a whole catalogue CSV against MusicBrainz and writes a report CSV next to it. | MusicBrainz |
| `discogs_search` | Searches Discogs releases for labels, catalogue numbers and barcodes. Needs `DISCOGS_TOKEN`. | Discogs |

There is also a prompt, `clean_my_catalogue`, which runs `reconcile_catalogue` and `check_splits` and summarises the results in plain English.

### Catalogue CSV format

`reconcile_catalogue` recognises common column names without being told: `ISRC`; `Title`, `Track Title` or `Song`; `Artist` or `Main Artist`; `ISWC`; `Duration`, `Length` or `Time` (as `3:45` or seconds); `UPC` or `Barcode`. You need at least a title or an ISRC column. See [`examples/messy_catalogue.csv`](examples/messy_catalogue.csv).

Each row comes back as `matched`, `matched_with_discrepancies`, `ambiguous`, `not_found`, `invalid_input` or `lookup_failed` (the service could not be reached; run it again later). The report is saved as `<your file>_rights-mcp_report.csv` in the same folder. **Your original file is never changed.**

### Split sheet CSV format

`check_splits` takes rows directly, or a CSV with columns `work_id`, `party_name`, `role`, `share`, and optionally `work_title`, `ipi` and `right_type` (`publishing` or `master`). Shares can be percentages (`50`) or fractions (`0.5`, with `share_scale="fraction"`). See [`examples/splits.csv`](examples/splits.csv).

## Configuration

All settings are optional environment variables.

| Variable | Default | What it does |
|---|---|---|
| `DISCOGS_TOKEN` | not set | Turns on `discogs_search`. Get a free personal token at <https://www.discogs.com/settings/developers>. |
| `RIGHTS_MCP_CONTACT` | the project's GitHub URL | Contact details (an email or URL) sent in the User-Agent, as MusicBrainz asks. |
| `RIGHTS_MCP_CACHE_TTL_DAYS` | `7` | How long to keep cached responses. |
| `RIGHTS_MCP_NO_CACHE` | not set | Set to `1` to turn the cache off. |
| `RIGHTS_MCP_CACHE_DIR` | your system cache folder | Where the cache and text-input reports go. macOS: `~/Library/Caches/rights-mcp`; Windows: `%LOCALAPPDATA%\rights-mcp\Cache`; Linux: `~/.cache/rights-mcp`. |

## Data sources and limits

- **MusicBrainz** (<https://musicbrainz.org>) is a free, community-maintained music database. Its data is available under CC0 and CC BY-NC-SA licences. rights-mcp sends at most **1 request per second**, as MusicBrainz asks, and waits and retries if MusicBrainz says it is busy. A 200-row catalogue therefore takes about 3 to 4 minutes the first time; results are cached for 7 days, so a second run is almost instant.
- **Discogs** (<https://www.discogs.com>) is optional. Its API allows 60 requests a minute with a token; rights-mcp sends at most 1 a second and slows down when Discogs says the limit is close. Data provided by Discogs.
- **MusicBrainz coverage is not complete.** Many recent, independent and production-music releases are missing, and ISWCs and publishers are often not recorded. "Not found" means MusicBrainz has no record. It does not mean your data is wrong.
- **Suggested fills are suggestions.** Check any ISWC or ISRC rights-mcp suggests against your collecting society or publisher before using it.
- rights-mcp only reads data. It never writes to MusicBrainz or Discogs, and it does not contact PRS, ASCAP, CISAC or other society portals.
- IPI numbers are checked for format (9 to 11 digits) only; their check digits are not verified in this version.

## Directory listings

rights-mcp is listed in the [official MCP Registry](https://registry.modelcontextprotocol.io/v0/servers?search=io.github.joshg1502/rights-mcp) and on [Glama](https://glama.ai/mcp/servers/joshg1502/rights-mcp), where you can browse its tools and quality score before installing.

## Development

```sh
git clone https://github.com/joshg1502/rights-mcp.git
cd rights-mcp
uv sync
uv run pytest                  # offline, uses recorded responses in tests/fixtures/
uv run ruff check . && uv run ruff format --check . && uv run mypy src
uv run rights-mcp              # run the server on stdio
```

Live checks against the real APIs are excluded by default: `uv run pytest -m live --no-cov`.

To re-record the test fixtures from the live APIs (politely, 1 request per second):

```sh
uv run python scripts/record_fixtures.py                 # MusicBrainz
uv run python scripts/record_fixtures.py --example-only  # just examples/messy_catalogue.csv
DISCOGS_TOKEN=... uv run python scripts/record_fixtures.py --discogs --no-musicbrainz
```

The recorder resumes where it stopped if interrupted; pass `--fresh` to start over.

### Releasing

Bump `__version__` in `src/rights_mcp/__init__.py`, the `version` in `extension/manifest.json`, and both the `version` and the `rights-mcp==` pin in `extension/pyproject.toml`, and both `version` fields in `server.json` (a test checks they agree). Add a `CHANGELOG.md` entry, then push a matching `v*` tag. Once the release is on PyPI, update the Claude plugin (`plugin/`): set the version in `.claude-plugin/plugin.json` and the `version` and `rights-mcp==` pin in `pyproject.toml`, run `uv lock` in `plugin/`, check with `claude plugin validate plugin`, and push. The Claude directory picks up the push. The release workflow publishes to PyPI, builds the Claude Desktop extension (`extension/`, packed with `npx @anthropic-ai/mcpb pack`), publishes to the MCP Registry, and creates the GitHub release with the changelog notes and all files attached. Design choices and deviations from the original spec are in [`docs/DECISIONS.md`](docs/DECISIONS.md).

## Licence

MIT. See [LICENSE](LICENSE).
