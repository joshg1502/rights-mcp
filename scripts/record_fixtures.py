"""Record MusicBrainz (and optionally Discogs) responses into tests/fixtures/.

Run once, politely, from the repo root:

    uv run python scripts/record_fixtures.py            # MusicBrainz only
    DISCOGS_TOKEN=... uv run python scripts/record_fixtures.py --discogs

Requests go through the normal rights-mcp client, so they are rate limited to
1 per second and carry the proper User-Agent. Responses are also kept in a
gitignored cache (.fixture-cache/), so an interrupted run resumes where it stopped;
pass --fresh to clear it first. Each response is saved as
``tests/fixtures/<service>/<slug>.json`` containing ``{"url", "status", "body"}``.
The Discogs token is never written to disk.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures"
sys.path.insert(0, str(ROOT / "src"))

CACHE_DIR = ROOT / ".fixture-cache"
os.environ["RIGHTS_MCP_CACHE_DIR"] = str(CACHE_DIR)
os.environ.pop("RIGHTS_MCP_NO_CACHE", None)

from rights_mcp.clients.http import NotFoundError, UpstreamError  # noqa: E402
from rights_mcp.clients.musicbrainz import MusicBrainzClient  # noqa: E402
from rights_mcp.config import load_settings  # noqa: E402

# Single lookups used by the client and server tests.
ISRCS = ["GBUM71029604", "USIR20400274", "GBAYE6900522", "ZZZZZ9999999"]
ISWCS = ["T-010.154.505-4", "T-900.000.000-0"]
WORKS = ["41c94a08-a551-3c86-bb17-d9a52e3a618b"]
SEARCHES = [("Bohemian Rhapsody", "Queen", 5)]


def slug_for(url: str) -> str:
    path = url.split("/ws/2/", 1)[-1] if "/ws/2/" in url else url.split("://", 1)[-1]
    readable = re.sub(r"[^A-Za-z0-9.]+", "_", path)[:80].strip("_")
    digest = hashlib.sha1(url.encode()).hexdigest()[:10]
    return f"{readable}_{digest}"


def install_recorder(service_hosts: dict[str, str]) -> None:
    original = httpx.AsyncClient.get

    async def recording_get(self: httpx.AsyncClient, url: Any, **kwargs: Any) -> httpx.Response:
        response = await original(self, url, **kwargs)
        url_text = str(url)
        for host, service in service_hosts.items():
            if host in url_text and response.status_code not in (429, 503):
                directory = FIXTURES / service
                directory.mkdir(parents=True, exist_ok=True)
                try:
                    body: Any = response.json()
                except ValueError:
                    body = response.text
                record = {"url": url_text, "status": response.status_code, "body": body}
                path = directory / f"{slug_for(url_text)}.json"
                path.write_text(json.dumps(record, indent=1, ensure_ascii=False) + "\n")
                print(f"  {response.status_code} {url_text}")
        return response

    httpx.AsyncClient.get = recording_get  # type: ignore[method-assign]


async def record_musicbrainz(example_only: bool = False) -> None:
    mb = MusicBrainzClient.from_settings(load_settings())
    calls: list[Any] = []
    if example_only:
        await record_example(mb)
        return
    calls += [mb.lookup_isrc(i) for i in ISRCS]
    calls += [mb.lookup_iswc(i) for i in ISWCS]
    calls += [mb.get_work(w) for w in WORKS]
    calls += [mb.search_recordings(t, a, n) for t, a, n in SEARCHES]
    for call in calls:
        try:
            await call
        except NotFoundError:
            pass
        except UpstreamError as exc:
            print(f"  ! {exc}")
    await record_example(mb)


async def record_example(mb: MusicBrainzClient) -> None:
    from rights_mcp.reconcile import record_example_fixtures

    example = ROOT / "examples" / "messy_catalogue.csv"
    await record_example_fixtures(mb, example.read_text(encoding="utf-8-sig"))


async def record_discogs() -> None:
    from rights_mcp.clients.discogs import DiscogsClient

    client = DiscogsClient.from_settings(load_settings())
    if client is None:
        print("DISCOGS_TOKEN is not set; skipping Discogs.")
        return
    await client.search("Queen A Night At The Opera", "release", 3)
    await client.search("Nirvana Nevermind", "master", 2)


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--discogs", action="store_true", help="also record Discogs fixtures")
    parser.add_argument("--no-musicbrainz", action="store_true")
    parser.add_argument(
        "--example-only", action="store_true", help="only re-record examples/messy_catalogue.csv"
    )
    parser.add_argument("--fresh", action="store_true", help="clear the resume cache first")
    args = parser.parse_args()
    if args.fresh and CACHE_DIR.exists():
        shutil.rmtree(CACHE_DIR)
    install_recorder({"musicbrainz.org": "musicbrainz", "api.discogs.com": "discogs"})
    if not args.no_musicbrainz:
        print("Recording MusicBrainz fixtures (1 request per second)...")
        await record_musicbrainz(args.example_only)
    if args.discogs:
        print("Recording Discogs fixtures...")
        await record_discogs()


if __name__ == "__main__":
    asyncio.run(main())
