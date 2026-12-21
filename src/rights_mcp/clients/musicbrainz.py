"""MusicBrainz web service client (https://musicbrainz.org/doc/MusicBrainz_API).

Parsing functions are pure and take decoded JSON, so they can be tested against
recorded fixtures without any HTTP mocking.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote, urlencode

from rights_mcp.clients.http import FetchResult, HttpClient, get_cache, get_limiter
from rights_mcp.config import Settings
from rights_mcp.models import (
    LinkedWork,
    Publisher,
    Recording,
    ReleaseInfo,
    SearchCandidate,
    Source,
    Work,
    WorkRecording,
    Writer,
    WriterRole,
)

API_BASE = "https://musicbrainz.org/ws/2/"
WEB_BASE = "https://musicbrainz.org/"
SOURCE_NAME = "MusicBrainz"

ISRC_INC = "artist-credits+releases+work-rels"
RECORDING_INC = "artist-credits+releases+isrcs+work-rels"
# The PRD names only artist-rels; label-rels and recording-rels give publishers and
# recording counts in the same single request.
ISWC_INC = "artist-rels+label-rels+recording-rels"
WORK_INC = "artist-rels+label-rels+recording-rels"

MAX_RELEASE_DETAIL_LOOKUPS = 5
WORK_RECORDINGS_LIMIT = 25

_WRITER_ROLE_MAP: dict[str, WriterRole] = {
    "composer": "composer",
    "lyricist": "lyricist",
    "librettist": "lyricist",
    "writer": "writer",
    "arranger": "arranger",
    "instrument arranger": "arranger",
    "vocal arranger": "arranger",
    "orchestrator": "arranger",
}
# Artist-work relationship types that are not about authorship.
_NON_CREATOR_TYPES = frozenset({"dedication", "commissioned", "premiere", "publishing"})

_LUCENE_SPECIAL = re.compile(r'([+\-!(){}\[\]^"~*?:\\/]|&&|\|\|)')


def web_url(entity: str, key: str) -> str:
    return f"{WEB_BASE}{entity}/{quote(key, safe='')}"


def escape_lucene(text: str) -> str:
    """Escape Lucene query syntax so user input is matched literally."""
    return _LUCENE_SPECIAL.sub(r"\\\1", " ".join(text.split()))


def build_search_query(title: str, artist: str | None = None) -> str:
    query = f'recording:"{escape_lucene(title)}"'
    if artist and artist.strip():
        query += f' AND artist:"{escape_lucene(artist)}"'
    return query


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


def _str_or_none(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def artist_credit_string(credits: Any) -> str:
    if not isinstance(credits, list):
        return ""
    return "".join(
        f"{c.get('name') or (c.get('artist') or {}).get('name', '')}{c.get('joinphrase', '')}"
        for c in credits
        if isinstance(c, Mapping)
    ).strip()


def parse_release(data: Mapping[str, Any]) -> ReleaseInfo:
    return ReleaseInfo(
        mbid=str(data["id"]),
        title=str(data.get("title", "")),
        date=_str_or_none(data.get("date")),
        country=_str_or_none(data.get("country")),
        barcode=_str_or_none(data.get("barcode")),
        status=_str_or_none(data.get("status")),
    )


def _linked_works(relations: Any) -> list[LinkedWork]:
    works: list[LinkedWork] = []
    seen: set[str] = set()
    for rel in relations or []:
        work = rel.get("work") if rel.get("target-type") == "work" else None
        if not work or work["id"] in seen:
            continue
        seen.add(work["id"])
        works.append(
            LinkedWork(
                mbid=work["id"], title=work.get("title", ""), iswcs=list(work.get("iswcs") or [])
            )
        )
    return works


def parse_recording(data: Mapping[str, Any]) -> Recording:
    return Recording(
        mbid=str(data["id"]),
        title=str(data.get("title", "")),
        artist_credit=artist_credit_string(data.get("artist-credit")),
        length_ms=data.get("length"),
        first_release_date=_str_or_none(data.get("first-release-date")),
        disambiguation=_str_or_none(data.get("disambiguation")),
        isrcs=list(data.get("isrcs") or []),
        releases=[parse_release(r) for r in data.get("releases") or []],
        linked_works=_linked_works(data.get("relations")),
        musicbrainz_url=web_url("recording", str(data["id"])),
    )


def _count_recordings(relations: Any) -> int:
    return len(
        {
            r["recording"]["id"]
            for r in relations or []
            if r.get("target-type") == "recording" and r.get("recording")
        }
    )


def parse_work(data: Mapping[str, Any]) -> Work:
    writers: list[Writer] = []
    publishers: list[Publisher] = []
    seen_writers: set[tuple[str, str]] = set()
    seen_publishers: set[str] = set()
    for rel in data.get("relations") or []:
        rel_type = str(rel.get("type", ""))
        target = rel.get("target-type")
        if target == "artist" and rel.get("artist"):
            artist = rel["artist"]
            if rel_type == "publishing":
                if artist["id"] not in seen_publishers:
                    seen_publishers.add(artist["id"])
                    publishers.append(
                        Publisher(
                            name=artist.get("name", ""),
                            label_mbid=artist["id"],
                            current=not rel.get("ended", False),
                        )
                    )
                continue
            if rel_type in _NON_CREATOR_TYPES or (artist["id"], rel_type) in seen_writers:
                continue
            seen_writers.add((artist["id"], rel_type))
            writers.append(
                Writer(
                    name=rel.get("target-credit") or artist.get("name", ""),
                    role=_WRITER_ROLE_MAP.get(rel_type, "other"),
                    musicbrainz_role=rel_type,
                    artist_mbid=artist["id"],
                )
            )
        elif target == "label" and rel_type == "publishing" and rel.get("label"):
            label = rel["label"]
            if label["id"] in seen_publishers:
                continue
            seen_publishers.add(label["id"])
            publishers.append(
                Publisher(
                    name=label.get("name", ""),
                    label_mbid=label["id"],
                    current=not rel.get("ended", False),
                )
            )
    return Work(
        mbid=str(data["id"]),
        title=str(data.get("title", "")),
        iswcs=list(data.get("iswcs") or []),
        type=_str_or_none(data.get("type")),
        language=_str_or_none(data.get("language")),
        disambiguation=_str_or_none(data.get("disambiguation")),
        writers=writers,
        publishers=publishers,
        recording_count=_count_recordings(data.get("relations")),
        musicbrainz_url=web_url("work", str(data["id"])),
    )


def parse_work_recording(data: Mapping[str, Any]) -> WorkRecording:
    return WorkRecording(
        mbid=str(data["id"]),
        title=str(data.get("title", "")),
        artist_credit=artist_credit_string(data.get("artist-credit")),
        length_ms=data.get("length"),
        isrcs=list(data.get("isrcs") or []),
        musicbrainz_url=web_url("recording", str(data["id"])),
    )


def parse_search_candidate(data: Mapping[str, Any]) -> SearchCandidate:
    return SearchCandidate(
        score=int(data.get("score", 0)),
        mbid=str(data["id"]),
        title=str(data.get("title", "")),
        artist_credit=artist_credit_string(data.get("artist-credit")),
        length_ms=data.get("length"),
        isrcs=list(data.get("isrcs") or []),
        first_release_date=_str_or_none(data.get("first-release-date")),
        disambiguation=_str_or_none(data.get("disambiguation")),
        musicbrainz_url=web_url("recording", str(data["id"])),
    )


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------


def _source(result: FetchResult, url: str) -> Source:
    return Source(name=SOURCE_NAME, url=url, retrieved_at=result.retrieved_at)


class MusicBrainzClient:
    """Typed access to the MusicBrainz endpoints rights-mcp uses.

    Methods raise :class:`rights_mcp.clients.http.UpstreamError` subclasses on failure
    (``NotFoundError`` for a 404).
    """

    def __init__(self, http: HttpClient) -> None:
        self.http = http

    @classmethod
    def from_settings(cls, settings: Settings) -> MusicBrainzClient:
        return cls(
            HttpClient(
                name=SOURCE_NAME,
                base_url=API_BASE,
                user_agent=settings.user_agent,
                limiter=get_limiter("musicbrainz", 1.0),
                cache=get_cache(settings),
            )
        )

    async def _get(self, path: str, params: Mapping[str, str]) -> FetchResult:
        return await self.http.get_json(path, {"fmt": "json", **params})

    def isrc_params(self) -> dict[str, str]:
        return {"fmt": "json", "inc": ISRC_INC}

    def is_isrc_cached(self, isrc: str) -> bool:
        return self.http.is_cached(f"isrc/{isrc}", self.isrc_params())

    def search_params(self, title: str, artist: str | None, limit: int) -> dict[str, str]:
        return {"fmt": "json", "query": build_search_query(title, artist), "limit": str(limit)}

    def is_search_cached(self, title: str, artist: str | None, limit: int) -> bool:
        return self.http.is_cached("recording", self.search_params(title, artist, limit))

    async def lookup_isrc(
        self, isrc: str, *, with_release_details: bool = True
    ) -> tuple[list[Recording], list[Source]]:
        """Recordings carrying ``isrc`` (normalised, no hyphens).

        The /isrc endpoint does not return releases even when asked, so with
        ``with_release_details`` each recording (up to 5) is fetched again from
        /recording to fill in releases and ISRCs.
        """
        result = await self.http.get_json(f"isrc/{isrc}", self.isrc_params())
        recordings = [parse_recording(r) for r in result.data.get("recordings") or []]
        sources = [_source(result, web_url("isrc", isrc))]
        if with_release_details:
            for index, recording in enumerate(recordings[:MAX_RELEASE_DETAIL_LOOKUPS]):
                if recording.releases:
                    continue
                detailed, source = await self.get_recording(recording.mbid)
                recordings[index] = detailed
                sources.append(source)
        return recordings, sources

    async def get_recording(self, mbid: str) -> tuple[Recording, Source]:
        result = await self._get(f"recording/{mbid}", {"inc": RECORDING_INC})
        return parse_recording(result.data), _source(result, web_url("recording", mbid))

    async def lookup_iswc(self, iswc: str) -> tuple[list[Work], list[Source]]:
        """Works carrying ``iswc``. MusicBrainz only accepts the ``T-123.456.789-C`` form."""
        result = await self._get(f"iswc/{iswc}", {"inc": ISWC_INC})
        works = [parse_work(w) for w in result.data.get("works") or []]
        return works, [_source(result, web_url("iswc", iswc))]

    async def get_work(self, mbid: str) -> tuple[Work, list[WorkRecording], list[Source]]:
        """A work plus up to 25 of its recordings with artist credits and ISRCs."""
        result = await self._get(f"work/{mbid}", {"inc": WORK_INC})
        work = parse_work(result.data)
        sources = [_source(result, work.musicbrainz_url)]
        recordings: list[WorkRecording] = []
        if work.recording_count:
            browse = await self._get(
                "recording",
                {"work": mbid, "inc": "artist-credits+isrcs", "limit": str(WORK_RECORDINGS_LIMIT)},
            )
            recordings = [parse_work_recording(r) for r in browse.data.get("recordings") or []]
            count = browse.data.get("recording-count")
            if isinstance(count, int):
                work = work.model_copy(update={"recording_count": count})
            sources.append(_source(browse, work.musicbrainz_url + "/recordings"))
        return work, recordings, sources

    async def search_recordings(
        self, title: str, artist: str | None = None, limit: int = 5
    ) -> tuple[str, list[SearchCandidate], list[Source]]:
        params = self.search_params(title, artist, limit)
        result = await self.http.get_json("recording", params)
        candidates = [parse_search_candidate(r) for r in result.data.get("recordings") or []]
        web = f"{WEB_BASE}search?" + urlencode(
            {"query": params["query"], "type": "recording", "method": "advanced"}
        )
        return params["query"], candidates, [_source(result, web)]
