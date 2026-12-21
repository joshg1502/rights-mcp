"""Tests for catalogue reconciliation.

Deliberate errors seeded in examples/messy_catalogue.csv (row numbers count data rows,
so row 1 is line 2 of the file). Every one must be flagged:

  Row  Track                      Seeded error -> expected flag
  ---  -------------------------  --------------------------------------------------------
   1   Billie Jean                none (control; ISRC written as US-SM2-03-01088) -> matched
   2   Seven Nation Army          none (control; duration in plain seconds) -> matched
   3   Rolling in the Deep        ISWC left blank -> missing_iswc + suggested fill
   4   Hotel California           duration 5:15, MusicBrainz says 6:44 -> duration_mismatch
   5   "Somebody Told Me"         Mr. Brightside's ISRC on the wrong title -> title_mismatch
   6   Astronomy Domine           artist "Syd Barrett", MB says Pink Floyd -> artist_mismatch
   7   Bohemian Rhapsody          ISRC MB attaches to 2 recordings -> isrc_multiple_recordings
   8   Under Pressure             none (MB title "Under Pressure (live)", artist "Queen"
                                  vs "Queen & David Bowie" -> normalisation) -> matched
   9   Wonderwall                 ISWC of a different work -> iswc_conflict
  10   Crazy in Love              ISWC check digit wrong (4, should be 3) ->
                                  invalid_identifier + suggested fill of the correct ISWC
  11   Take On Me                 ISRC one character short -> invalid_identifier, then
                                  matched by title/artist search
  12   (blank)                    malformed ISRC and no title -> invalid_input
  13   Blue Monday                EAN-13 check digit wrong -> invalid_identifier
  14   Glass Harbour Lullaby      fictional track, no ISRC -> not_found
  15   Paper Lanterns             well-formed ISRC not in MusicBrainz, fictional title ->
                                  isrc_not_in_musicbrainz + not_found
  16   Dancing Queen              no ISRC or ISWC -> matched by search (duration decides) +
                                  suggested ISWC and ISRC fills
  17   Yesterday                  title only, no artist -> ambiguous
  18   Mr. Brightside             none (control; MB work has no ISWC) -> matched
  19   Smells Like Teen Spirit    no ISRC; no candidate within 3 s of 5:01 -> ambiguous
  20   Running Up That Hill       ISWC check digit wrong -> invalid_identifier + fill
"""

from __future__ import annotations

import csv
import hashlib
import itertools
import shutil
from pathlib import Path
from typing import Any

import pytest
import respx
from fastmcp import Client

from rights_mcp.clients.http import UpstreamError
from rights_mcp.clients.musicbrainz import MusicBrainzClient
from rights_mcp.config import load_settings
from rights_mcp.models import LinkedWork, Recording, SearchCandidate
from rights_mcp.reconcile import (
    REPORT_SUFFIX,
    RESULT_COLUMNS,
    CatalogueRow,
    MatchFacts,
    ReconcileInputError,
    artist_similarity,
    check_row_identifiers,
    choose_isrc_recording,
    choose_search_candidate,
    compare,
    detect_columns,
    format_seconds,
    normalise_artist,
    normalise_header,
    normalise_title,
    parse_catalogue,
    parse_duration,
    reconcile_rows,
    report_path_for,
    title_similarity,
)
from rights_mcp.server import mcp
from tests.conftest import FakeClock
from tests.fixtures_util import FixtureServer

EXAMPLE = Path(__file__).parent.parent / "examples" / "messy_catalogue.csv"


def row(**values: str) -> CatalogueRow:
    return CatalogueRow(row_number=1, raw=dict(values), **values)


# ---------------------------------------------------------------------------
# Column detection
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        (["ISRC", "Title"], {"isrc": "ISRC", "title": "Title"}),
        (["Track Title", "Main Artist"], {"title": "Track Title", "artist": "Main Artist"}),
        (["song", "artist", "iswc"], {"title": "song", "artist": "artist", "iswc": "iswc"}),
        (["Song", "Length", "Barcode"], {"title": "Song", "duration": "Length", "upc": "Barcode"}),
        (["TITLE", "Time (mm:ss)", "UPC"], {"title": "TITLE", "duration": "Time (mm:ss)",
                                            "upc": "UPC"}),
        (["isrc_code", "duration"], {"isrc": "isrc_code", "duration": "duration"}),
    ],
)  # fmt: skip
def test_detect_columns(headers: list[str], expected: dict[str, str]) -> None:
    assert detect_columns(headers) == expected


def test_detect_columns_override() -> None:
    mapping = detect_columns(["Name", "Code"], {"isrc": "Code"})
    assert mapping == {"title": "Name", "isrc": "Code"}


def test_detect_columns_errors() -> None:
    with pytest.raises(ReconcileInputError, match="Headers found: 'Foo', 'Bar'"):
        detect_columns(["Foo", "Bar"])
    with pytest.raises(ReconcileInputError, match="Unknown column_map key"):
        detect_columns(["Title"], {"composer": "Title"})
    with pytest.raises(ReconcileInputError, match="but the headers are"):
        detect_columns(["Title"], {"isrc": "ISRC"})


def test_normalise_header() -> None:
    assert normalise_header("﻿Track_Title (main)") == "track title"


def test_parse_catalogue_skips_blank_rows_and_strips() -> None:
    text = "﻿Title,ISRC\n Hey Jude , gbaye0601498\n,\n\nHelp!,\n"
    catalogue = parse_catalogue(text)
    assert [r.title for r in catalogue.rows] == ["Hey Jude", "Help!"]
    assert catalogue.rows[0].isrc == "gbaye0601498"
    assert [r.row_number for r in catalogue.rows] == [1, 3]


def test_parse_catalogue_empty() -> None:
    with pytest.raises(ReconcileInputError, match="empty"):
        parse_catalogue("")


# ---------------------------------------------------------------------------
# Normalisation and durations
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "normalised"),
    [
        ("Hey Jude", "hey jude"),
        ("Hey Jude - Remastered 2015", "hey jude"),
        ("Under Pressure (Live)", "under pressure"),
        ("Crazy in Love (feat. Jay-Z)", "crazy in love"),
        ("Crazy in Love feat. Jay-Z", "crazy in love"),
        ("Café del Mar", "cafe del mar"),
        ("Rock & Roll", "rock and roll"),
        ("Mr. Brightside", "mr brightside"),
        ("(I Can't Get No)", "i can t get no"),
    ],
)
def test_normalise_title(raw: str, normalised: str) -> None:
    assert normalise_title(raw) == normalised


@pytest.mark.parametrize(
    ("raw", "normalised"),
    [
        ("The Killers", "killers"),
        ("Beyoncé feat. Jay-Z", "beyonce and jay z"),
        ("Beyonce ft Jay Z", "beyonce and jay z"),
        ("a\u2010ha", "a ha"),  # MusicBrainz writes a-ha with U+2010
        ("Queen & David Bowie", "queen and david bowie"),
        ("Simon, Garfunkel", "simon and garfunkel"),
    ],
)
def test_normalise_artist(raw: str, normalised: str) -> None:
    assert normalise_artist(raw) == normalised


def test_similarities() -> None:
    assert title_similarity("Hey Jude - 2015 Remaster", "Hey Jude") == 1.0
    assert title_similarity("Somebody Told Me", "Mr. Brightside") < 0.9
    assert artist_similarity("Queen", "Queen & David Bowie") == 1.0
    assert artist_similarity("Syd Barrett", "Pink Floyd") < 0.9


@pytest.mark.parametrize(
    ("text", "seconds"),
    [
        ("3:45", 225.0), ("03:45", 225.0), ("1:02:03", 3723.0), ("225", 225.0),
        ("225.5", 225.5), ("3m45s", 225.0), ("1h2m", 3720.0), ("45s", 45.0),
        ("225000", 225.0), ("", None), ("abc", None), ("3:xx", None), ("-5", None),
        ("1:2:3:4", None),
    ],
)  # fmt: skip
def test_parse_duration(text: str, seconds: float | None) -> None:
    assert parse_duration(text) == seconds


def test_format_seconds() -> None:
    assert format_seconds(404.4) == "6:44"
    assert format_seconds(59.6) == "1:00"


# ---------------------------------------------------------------------------
# Row checks, candidate choice and comparison
# ---------------------------------------------------------------------------


def test_check_row_identifiers() -> None:
    check = check_row_identifiers(
        row(isrc="gb-aye-06-01498", iswc="T0345246801", upc="036000291452")
    )
    assert check.isrc == "GBAYE0601498"
    assert check.iswc == "T-034.524.680-1"
    assert check.discrepancies == []
    bad = check_row_identifiers(row(isrc="GB1", iswc="T0345246802", upc="4006381333932"))
    assert bad.isrc is None and bad.iswc_invalid
    assert [d.kind for d in bad.discrepancies] == ["invalid_identifier"] * 3


def cand(mbid: str, score: int = 100, artist: str = "A", length: int | None = 200000,
         disamb: str | None = None, date: str | None = "2000") -> SearchCandidate:  # fmt: skip
    return SearchCandidate(
        score=score, mbid=mbid, title="Song", artist_credit=artist, length_ms=length,
        disambiguation=disamb, first_release_date=date, musicbrainz_url=f"u/{mbid}",
    )  # fmt: skip


def test_choose_search_candidate_rules() -> None:
    r = row(title="Song", artist="A")
    assert choose_search_candidate(r, []).status == "not_found"
    assert choose_search_candidate(r, [cand("x", score=80)]).status == "not_found"
    # No artist and several artists -> ambiguous.
    nobody = row(title="Song")
    assert choose_search_candidate(nobody, [cand("x"), cand("y", artist="B")]).status == (
        "ambiguous"
    )
    # Duration picks the closest within 3 s.
    timed = row(title="Song", artist="A", duration="3:21")
    pick = choose_search_candidate(timed, [cand("far", length=250000), cand("near")])
    assert pick.candidate is not None and pick.candidate.mbid == "near"
    # Duration known but nothing close: one candidate is accepted, several are ambiguous.
    off = row(title="Song", artist="A", duration="9:00")
    assert choose_search_candidate(off, [cand("only")]).candidate is not None
    assert choose_search_candidate(off, [cand("a"), cand("b")]).status == "ambiguous"
    # No duration: prefer no disambiguation, then earliest release.
    pick = choose_search_candidate(
        r, [cand("live", disamb="live"), cand("late", date="2010"), cand("early", date="1990")]
    )
    assert pick.candidate is not None and pick.candidate.mbid == "early"
    assert choose_search_candidate(r, [cand("l1", disamb="live"), cand("l2", disamb="live")]
                                   ).status == "ambiguous"  # fmt: skip
    assert choose_search_candidate(r, [cand("l1", disamb="live")]).candidate is not None


def rec(mbid: str, length: int | None, works: bool, artist: str = "A") -> Recording:
    linked = [LinkedWork(mbid="w", title="Song", iswcs=["T-034.524.680-1"])] if works else []
    return Recording(
        mbid=mbid, title="Song", artist_credit=artist, length_ms=length, linked_works=linked,
        musicbrainz_url=f"u/{mbid}",
    )  # fmt: skip


def test_choose_isrc_recording_tie_breaks() -> None:
    recordings = [rec("long", 357000, False), rec("short", 236000, True)]
    assert choose_isrc_recording(row(title="Song", duration="3:56"), recordings).mbid == "short"
    tied = [rec("bare", 200000, False), rec("linked", 200000, True)]
    assert choose_isrc_recording(row(title="Song"), tied).mbid == "linked"
    untimed = [rec("none", None, True), rec("timed", 200000, False)]
    assert choose_isrc_recording(row(title="Song", duration="3:20"), untimed).mbid == "timed"


def facts(**overrides: Any) -> MatchFacts:
    base: dict[str, Any] = dict(title="Song", artist="A", length_ms=200000, works=[], isrcs=[])
    base.update(overrides)
    return MatchFacts(**base)


def test_compare_flags_each_kind() -> None:
    r = row(title="Other", artist="B", duration="4:00", iswc="")
    works = [LinkedWork(mbid="w", title="Song", iswcs=["T-000.000.001-0", "T-034.524.680-1"])]
    found, fills = compare(r, check_row_identifiers(r), facts(works=works, isrcs=["GBAYE0601498"]))
    kinds = [d.kind for d in found]
    assert kinds == ["title_mismatch", "artist_mismatch", "duration_mismatch", "missing_iswc"]
    # The placeholder ISWC is skipped in favour of the real one.
    assert ("iswc", "T-034.524.680-1") in [(f.column, f.value) for f in fills]
    assert ("isrc", "GBAYE0601498") in [(f.column, f.value) for f in fills]
    assert "Check which one" in fills[0].reason


def test_compare_iswc_conflict_and_match() -> None:
    works = [LinkedWork(mbid="w", title="Song", iswcs=["T-034.524.680-1"])]
    conflict = row(title="Song", iswc="T-010.154.505-4")
    found, _ = compare(conflict, check_row_identifiers(conflict), facts(works=works))
    assert [d.kind for d in found] == ["iswc_conflict"]
    same = row(title="Song", iswc="T0345246801")
    assert compare(same, check_row_identifiers(same), facts(works=works)) == ([], [])


def test_compare_no_isrc_fill_when_several() -> None:
    r = row(title="Song")
    _, fills = compare(r, check_row_identifiers(r), facts(isrcs=["A", "B"]))
    assert fills == []


def test_report_path_for(tmp_path: Path) -> None:
    assert report_path_for(tmp_path / "cat.csv", tmp_path) == tmp_path / f"cat{REPORT_SUFFIX}"
    generated = report_path_for(None, tmp_path / "reports")
    assert generated.parent == tmp_path / "reports"
    assert generated.name.startswith("catalogue_") and generated.name.endswith(REPORT_SUFFIX)


# ---------------------------------------------------------------------------
# The example catalogue, end to end through the MCP tool (recorded fixtures)
# ---------------------------------------------------------------------------

EXPECTED: dict[int, tuple[str, set[str]]] = {
    1: ("matched", set()),
    2: ("matched", set()),
    3: ("matched_with_discrepancies", {"missing_iswc"}),
    4: ("matched_with_discrepancies", {"duration_mismatch"}),
    5: ("matched_with_discrepancies", {"title_mismatch"}),
    6: ("matched_with_discrepancies", {"artist_mismatch"}),
    7: ("matched_with_discrepancies", {"isrc_multiple_recordings"}),
    8: ("matched", set()),
    9: ("matched_with_discrepancies", {"isrc_multiple_recordings", "iswc_conflict"}),
    10: ("matched_with_discrepancies", {"invalid_identifier", "isrc_multiple_recordings"}),
    11: ("matched_with_discrepancies", {"invalid_identifier", "missing_iswc"}),
    12: ("invalid_input", {"invalid_identifier"}),
    13: ("matched_with_discrepancies", {"invalid_identifier", "isrc_multiple_recordings"}),
    14: ("not_found", set()),
    15: ("not_found", {"isrc_not_in_musicbrainz"}),
    16: ("matched_with_discrepancies", {"missing_iswc"}),
    17: ("ambiguous", set()),
    18: ("matched", set()),
    19: ("ambiguous", set()),
    20: ("matched_with_discrepancies", {"invalid_identifier"}),
}
EXPECTED_FILLS = {
    3: {("iswc", "T-905.685.995-1")},
    10: {("iswc", "T-071.868.182-3")},
    11: {("iswc", "T-010.089.646-5")},
    16: {("iswc", "T-912.258.311-3"), ("isrc", "SEAYD7601020")},
    20: {("iswc", "T-010.003.164-8")},
}


@pytest.fixture
def mb_server(respx_mock: respx.MockRouter, no_sleep: FakeClock) -> FixtureServer:
    server = FixtureServer("musicbrainz")
    server.install(respx_mock, "https://musicbrainz.org/")
    return server


@pytest.fixture
def example_copy(tmp_path: Path) -> Path:
    target = tmp_path / "messy_catalogue.csv"
    shutil.copy(EXAMPLE, target)
    return target


async def test_example_catalogue_flags_every_seeded_error(
    mb_server: FixtureServer, example_copy: Path, no_sleep: FakeClock
) -> None:
    before = hashlib.sha256(example_copy.read_bytes()).hexdigest()
    progress: list[tuple[float, float | None, str | None]] = []

    async def on_progress(done: float, total: float | None, message: str | None) -> None:
        progress.append((done, total, message))

    async with Client(mcp) as client:
        result = await client.call_tool(
            "reconcile_catalogue", {"csv_path": str(example_copy)}, progress_handler=on_progress
        )
    data = result.structured_content
    assert data is not None and data["error"] is None

    # Input untouched; report written next to it with original + result columns.
    assert hashlib.sha256(example_copy.read_bytes()).hexdigest() == before
    report = Path(data["report_path"])
    assert report == example_copy.with_name("messy_catalogue" + REPORT_SUFFIX)
    with report.open(newline="") as handle:
        report_rows = list(csv.DictReader(handle))
    with example_copy.open(newline="") as handle:
        original = list(csv.DictReader(handle))
    assert len(report_rows) == len(original) == 20
    assert list(report_rows[0])[: len(original[0])] == list(original[0])
    assert all(column in report_rows[0] for column in RESULT_COLUMNS)
    assert report_rows[2]["rights_mcp_suggested_iswc"] == "T-905.685.995-1"

    rows = {r["row_number"]: r for r in data["rows"]}
    for number, (status, kinds) in EXPECTED.items():
        got = rows[number]
        assert got["status"] == status, (number, got)
        assert {d["kind"] for d in got["discrepancies"]} == kinds, (number, got)
        assert report_rows[number - 1]["rights_mcp_status"] == status
    for number, fills in EXPECTED_FILLS.items():
        assert {(f["column"], f["value"]) for f in rows[number]["suggested_fills"]} == fills

    assert rows[11]["matched_by"] == "search"
    assert rows[8]["musicbrainz_title"] == "Under Pressure (live)"
    assert rows[1]["confidence"] == 1.0
    assert rows[5]["confidence"] < 0.5

    summary = data["summary"]
    assert summary["rows_processed"] == 20 and summary["rows_skipped"] == 0
    assert sum(summary["counts"].values()) == 20
    assert summary["counts"]["matched"] == 4
    assert summary["columns_used"]["title"] == "Track Title"
    assert summary["estimated_seconds"] > 0
    assert summary["upstream_requests"] > 0
    assert all(s["url"].startswith("https://musicbrainz.org/") for s in data["sources"])

    # Progress: an estimate first, then one update per row.
    assert progress[0][0] == 0 and progress[0][2] is not None
    assert "Estimated time" in progress[0][2]
    assert progress[-1][0] == progress[-1][1] == 20

    # Rows are processed one at a time: requests are >= 1 s apart on the shared limiter.
    assert len(mb_server.hits) == summary["upstream_requests"]


async def test_second_run_is_served_from_cache(
    mb_server: FixtureServer, example_copy: Path
) -> None:
    mb = MusicBrainzClient.from_settings(load_settings())
    catalogue = parse_catalogue(example_copy.read_text())
    first = await reconcile_rows(catalogue.rows, mb)
    hits_after_first = len(mb_server.hits)
    second = await reconcile_rows(catalogue.rows, mb)
    # Only 404s (not cached) are fetched again.
    assert second.upstream_requests < first.upstream_requests
    assert second.estimated_seconds < first.estimated_seconds
    assert len(mb_server.hits) - hits_after_first == second.upstream_requests
    assert [r.status for r in first.results] == [r.status for r in second.results]


async def test_requests_never_overlap(
    respx_mock: respx.MockRouter, no_sleep: FakeClock, example_copy: Path
) -> None:
    server = FixtureServer("musicbrainz")
    times: list[float] = []

    def timed(request: Any) -> Any:
        times.append(no_sleep())
        return server(request)

    respx_mock.get(url__startswith="https://musicbrainz.org/").mock(side_effect=timed)
    catalogue = parse_catalogue(example_copy.read_text())
    await reconcile_rows(catalogue.rows, MusicBrainzClient.from_settings(load_settings()))
    assert len(times) > 10
    assert all(b - a >= 1.0 for a, b in itertools.pairwise(times))


async def test_lookup_failure_marks_row_and_continues(
    mb_server: FixtureServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    mb = MusicBrainzClient.from_settings(load_settings())
    original = mb.lookup_isrc

    async def flaky(isrc: str, **kwargs: Any) -> Any:
        if isrc == "USSM20301088":
            raise UpstreamError("MusicBrainz is down.")
        return await original(isrc, **kwargs)

    monkeypatch.setattr(mb, "lookup_isrc", flaky)
    catalogue = parse_catalogue(EXAMPLE.read_text())
    run = await reconcile_rows(catalogue.rows[:2], mb)
    assert [r.status for r in run.results] == ["lookup_failed", "matched"]
    assert "MusicBrainz is down." in (run.results[0].note or "")


async def test_reconcile_csv_text_and_max_rows(mb_server: FixtureServer) -> None:
    text = EXAMPLE.read_text()
    async with Client(mcp) as client:
        result = await client.call_tool("reconcile_catalogue", {"csv_text": text, "max_rows": 2})
    data = result.structured_content
    assert data is not None
    assert data["summary"]["rows_processed"] == 2
    assert data["summary"]["rows_skipped"] == 18
    report = Path(data["report_path"])
    assert report.parent == load_settings().cache_dir / "reports"
    with report.open(newline="") as handle:
        statuses = [r["rights_mcp_status"] for r in csv.DictReader(handle)]
    assert statuses[:2] == ["matched", "matched"]
    assert set(statuses[2:]) == {"not_processed"}


async def test_report_falls_back_when_input_dir_unwritable(
    mb_server: FixtureServer, example_copy: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import rights_mcp.reconcile as reconcile_module

    real_write = reconcile_module.write_report

    def write(path: Path, *args: Any) -> None:
        if path.parent == example_copy.parent:
            raise PermissionError("read-only folder")
        real_write(path, *args)

    monkeypatch.setattr(reconcile_module, "write_report", write)
    async with Client(mcp) as client:
        result = await client.call_tool(
            "reconcile_catalogue", {"csv_path": str(example_copy), "max_rows": 1}
        )
    assert result.structured_content is not None
    report = Path(result.structured_content["report_path"])
    assert report.parent == load_settings().cache_dir / "reports"


@pytest.mark.parametrize(
    ("args", "code", "text"),
    [
        ({}, "invalid_input", "exactly one"),
        ({"csv_text": "a", "csv_path": "b"}, "invalid_input", "exactly one"),
        ({"csv_path": "/nonexistent/cat.csv"}, "file_error", "not found"),
        ({"csv_text": "Foo,Bar\n1,2\n"}, "invalid_input", "Headers found"),
        ({"csv_text": "Title,ISRC\n"}, "invalid_input", "no data rows"),
        ({"csv_text": ""}, "invalid_input", "empty"),
        ({"csv_text": "Title\nx\n", "column_map": {"isrc": "Nope"}}, "invalid_input", "Nope"),
    ],
)
async def test_reconcile_tool_errors(args: dict[str, Any], code: str, text: str) -> None:
    async with Client(mcp) as client:
        result = await client.call_tool("reconcile_catalogue", args)
    data = result.structured_content
    assert data is not None
    assert data["error"]["code"] == code
    assert text in data["error"]["message"]


async def test_reconcile_tool_rejects_too_many_rows() -> None:
    async with Client(mcp) as client:
        result = await client.call_tool(
            "reconcile_catalogue", {"csv_text": "Title\nx\n", "max_rows": 1001},
            raise_on_error=False,
        )  # fmt: skip
    assert result.is_error
