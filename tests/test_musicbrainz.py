"""MusicBrainz client tests against responses recorded from the live API."""

from __future__ import annotations

import pytest
import respx

from rights_mcp.clients.http import NotFoundError
from rights_mcp.clients.musicbrainz import (
    MusicBrainzClient,
    artist_credit_string,
    build_search_query,
    escape_lucene,
    parse_recording,
    parse_work,
)
from rights_mcp.config import load_settings
from tests.conftest import FakeClock
from tests.fixtures_util import FixtureServer, body_for

BOHEMIAN_WORK = "41c94a08-a551-3c86-bb17-d9a52e3a618b"
BOHEMIAN_RECORDING = "b1a9c0e9-d987-4042-ae91-78d6a3267d69"


@pytest.fixture
def mb_server(respx_mock: respx.MockRouter, no_sleep: FakeClock) -> FixtureServer:
    server = FixtureServer("musicbrainz")
    server.install(respx_mock, "https://musicbrainz.org/")
    return server


@pytest.fixture
def mb() -> MusicBrainzClient:
    return MusicBrainzClient.from_settings(load_settings())


@pytest.mark.parametrize(
    ("raw", "escaped"),
    [
        ("Hey Jude", "Hey Jude"),
        ('Say "Hello"', 'Say \\"Hello\\"'),
        ("AC/DC", "AC\\/DC"),
        ("What? (Live)", "What\\? \\(Live\\)"),
        ("a && b || c!", "a \\&& b \\|| c\\!"),
        ("x:y~z^*[1]{2}\\-+", "x\\:y\\~z\\^\\*\\[1\\]\\{2\\}\\\\\\-\\+"),
        ("  extra   spaces ", "extra spaces"),
    ],
)
def test_escape_lucene(raw: str, escaped: str) -> None:
    assert escape_lucene(raw) == escaped


def test_build_search_query() -> None:
    assert build_search_query("Help!", "The Beatles") == (
        'recording:"Help\\!" AND artist:"The Beatles"'
    )
    assert build_search_query("Help!", "  ") == 'recording:"Help\\!"'


def test_artist_credit_string_joins_phrases() -> None:
    credits = [
        {"name": "Queen", "joinphrase": " & "},
        {"artist": {"name": "David Bowie"}, "joinphrase": ""},
    ]
    assert artist_credit_string(credits) == "Queen & David Bowie"
    assert artist_credit_string(None) == ""


def test_parse_isrc_with_two_recordings() -> None:
    data = body_for("musicbrainz", "isrc/GBUM71029604")
    recordings = [parse_recording(r) for r in data["recordings"]]
    assert len(recordings) == 2
    first = next(r for r in recordings if r.mbid == BOHEMIAN_RECORDING)
    assert first.title == "Bohemian Rhapsody"
    assert first.artist_credit == "Queen"
    assert first.length_ms == 355106
    assert first.first_release_date == "1975-11-21"
    assert first.linked_works[0].mbid == BOHEMIAN_WORK
    assert "T-010.154.505-4" in first.linked_works[0].iswcs
    assert first.musicbrainz_url == f"https://musicbrainz.org/recording/{BOHEMIAN_RECORDING}"


def test_parse_work_writers_and_publishers() -> None:
    work = parse_work(body_for("musicbrainz", f"work/{BOHEMIAN_WORK}"))
    assert work.title == "Bohemian Rhapsody"
    assert work.iswcs[0] == "T-010.154.505-4"
    assert {(w.name, w.role) for w in work.writers} == {
        ("Freddie Mercury", "composer"),
        ("Freddie Mercury", "lyricist"),
    }
    names = {p.name: p.current for p in work.publishers}
    assert names["Queen Music Ltd."] is True
    assert False in names.values()  # MusicBrainz marks one Japanese deal as ended
    assert work.recording_count > 400


def test_parse_work_role_mapping_and_dedupe() -> None:
    artist = {"id": "a1", "name": "Ann"}
    data = {
        "id": "w1",
        "title": "T",
        "relations": [
            {"target-type": "artist", "type": "librettist", "artist": artist},
            {"target-type": "artist", "type": "librettist", "artist": artist},
            {"target-type": "artist", "type": "orchestrator", "artist": artist},
            {"target-type": "artist", "type": "translator", "artist": artist},
            {"target-type": "artist", "type": "dedication", "artist": artist},
            {"target-type": "artist", "type": "publishing", "artist": {"id": "p", "name": "P"}},
            {"target-type": "artist", "type": "publishing", "artist": {"id": "p", "name": "P"}},
            {"target-type": "label", "type": "publishing", "label": {"id": "p", "name": "P"}},
        ],
    }
    work = parse_work(data)
    assert [(w.role, w.musicbrainz_role) for w in work.writers] == [
        ("lyricist", "librettist"),
        ("arranger", "orchestrator"),
        ("other", "translator"),
    ]
    assert len(work.publishers) == 1


async def test_lookup_isrc_fetches_release_details(
    mb: MusicBrainzClient, mb_server: FixtureServer
) -> None:
    recordings, sources = await mb.lookup_isrc("GBUM71029604")
    assert len(recordings) == 2
    assert all(r.releases for r in recordings)
    first = next(r for r in recordings if r.mbid == BOHEMIAN_RECORDING)
    assert "GBUM71029604" in first.isrcs
    assert any(rel.title == "A Night at the Opera" for rel in first.releases)
    assert sources[0].url == "https://musicbrainz.org/isrc/GBUM71029604"
    assert len(sources) == 3
    assert all(s.name == "MusicBrainz" for s in sources)


async def test_lookup_isrc_without_details(mb: MusicBrainzClient, mb_server: FixtureServer) -> None:
    recordings, sources = await mb.lookup_isrc("USIR20400274", with_release_details=False)
    assert recordings[0].title == "Mr. Brightside"
    assert len(sources) == 1
    assert len(mb_server.hits) == 1


async def test_lookup_isrc_not_found(mb: MusicBrainzClient, mb_server: FixtureServer) -> None:
    with pytest.raises(NotFoundError):
        await mb.lookup_isrc("ZZZZZ9999999")


async def test_lookup_iswc(mb: MusicBrainzClient, mb_server: FixtureServer) -> None:
    works, sources = await mb.lookup_iswc("T-010.154.505-4")
    assert {w.title for w in works} == {"Bohemian Rhapsody", "ボヘミアン・ラプソディ"}
    assert sources[0].url == "https://musicbrainz.org/iswc/T-010.154.505-4"


async def test_get_work_includes_recordings(
    mb: MusicBrainzClient, mb_server: FixtureServer
) -> None:
    work, recordings, sources = await mb.get_work(BOHEMIAN_WORK)
    assert work.title == "Bohemian Rhapsody"
    assert 0 < len(recordings) <= 25
    assert all(r.artist_credit for r in recordings)
    assert work.recording_count >= len(recordings)
    assert len(sources) == 2


async def test_search_recordings(mb: MusicBrainzClient, mb_server: FixtureServer) -> None:
    query, candidates, sources = await mb.search_recordings("Bohemian Rhapsody", "Queen", 5)
    assert query == 'recording:"Bohemian Rhapsody" AND artist:"Queen"'
    assert len(candidates) == 5
    assert all(c.score == 100 for c in candidates)
    assert sources[0].url.startswith("https://musicbrainz.org/search?")


async def test_cache_check_helpers(mb: MusicBrainzClient, mb_server: FixtureServer) -> None:
    assert not mb.is_isrc_cached("USIR20400274")
    await mb.lookup_isrc("USIR20400274", with_release_details=False)
    assert mb.is_isrc_cached("USIR20400274")
    assert not mb.is_search_cached("Bohemian Rhapsody", "Queen", 5)
    await mb.search_recordings("Bohemian Rhapsody", "Queen", 5)
    assert mb.is_search_cached("Bohemian Rhapsody", "Queen", 5)
