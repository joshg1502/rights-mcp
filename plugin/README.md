# rights-mcp plugin

This plugin lets Claude check music catalogue data instead of guessing. It validates ISRC, ISWC,
UPC/EAN, IPI and MusicBrainz IDs offline, looks recordings and works up in MusicBrainz, checks
that publishing and master split sheets add up to 100%, and reconciles a whole catalogue CSV,
writing a report next to it without changing your file. Every database answer links to its
source record.

## What it runs and sends

- It runs the [rights-mcp](https://pypi.org/project/rights-mcp/) MCP server locally with `uv`,
  at the exact version locked in `uv.lock`.
- It sends identifiers, titles and artist names you ask about to the MusicBrainz API
  (musicbrainz.org), and to the Discogs API (api.discogs.com) only if you set a Discogs token.
  It sends at most one request a second to each, only reads data, and never writes to either.
- Responses are cached on your computer for 7 days to avoid repeat requests.
- It collects no analytics and sends nothing anywhere else.

## Settings

- **Discogs token (optional):** turns on Discogs search. Get a free personal token at
  https://www.discogs.com/settings/developers. Leave it blank to use MusicBrainz only.

Source, documentation and issues: https://github.com/joshg1502/rights-mcp
