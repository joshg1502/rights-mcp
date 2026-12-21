"""Tests for split-sheet checks.

Seeded problems in examples/splits.csv:
- W001: clean.
- W002: totals 105%; Chris Dunmore (composer) has no IPI.
- W003: Dana Whitfield listed twice as writer.
- W004: IPI '1234' is malformed.
- W005: publishing work with only a publisher (no writer).
- W006: clean on both publishing and master.
- W007 master: 100.005% is within the 0.01 tolerance, so clean.
- W008 master: zero share for Hana Price.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from rights_mcp.models import SplitIssue, SplitRow
from rights_mcp.splits import (
    SplitsCsvError,
    check_splits,
    is_publisher_role,
    is_writer_role,
    parse_splits_csv,
)

EXAMPLE = Path(__file__).parent.parent / "examples" / "splits.csv"


def row(work: str, name: str, role: str, share: float, ipi: str | None = "00523879412",
        right: str = "publishing") -> SplitRow:  # fmt: skip
    return SplitRow(
        work_id=work, party_name=name, role=role, share=share, ipi=ipi,
        right_type="master" if right == "master" else "publishing",
    )  # fmt: skip


def find(issues: list[SplitIssue], work: str, text: str) -> list[SplitIssue]:
    return [i for i in issues if i.work_id == work and text in i.message]


def test_clean_work_has_no_issues() -> None:
    issues, summary = check_splits([row("W", "A", "composer", 60), row("W", "B", "lyricist", 40)])
    assert issues == []
    assert summary.works_checked == 1
    assert summary.works_with_errors == 0


@pytest.mark.parametrize(
    ("shares", "ok"),
    [([50, 50], True), ([33.33, 33.33, 33.34], True), ([50, 50.01], True), ([50, 50.02], False),
     ([60, 50], False), ([40, 40], False)],
)  # fmt: skip
def test_total_tolerance(shares: list[float], ok: bool) -> None:
    rows = [row("W", f"P{i}", "composer", s) for i, s in enumerate(shares)]
    issues, _ = check_splits(rows)
    totals = find(issues, "W", "not 100%")
    assert (not totals) is ok
    if totals:
        assert totals[0].severity == "error"
        assert totals[0].rows_affected == list(range(1, len(shares) + 1))


def test_fraction_scale() -> None:
    rows = [row("W", "A", "composer", 0.5), row("W", "B", "composer", 0.5)]
    assert check_splits(rows, "fraction")[0] == []
    issues, _ = check_splits(rows, "percent")
    assert "try share_scale='fraction'" in issues[0].message


def test_percent_given_as_fraction_scale_hint() -> None:
    rows = [row("W", "A", "composer", 50), row("W", "B", "composer", 50)]
    issues, _ = check_splits(rows, "fraction")
    assert "try share_scale='percent'" in issues[0].message


def test_zero_and_negative_shares() -> None:
    rows = [row("W", "A", "composer", 0), row("W", "B", "composer", -10),
            row("W", "C", "composer", 110)]  # fmt: skip
    issues, _ = check_splits(rows)
    positive = [i for i in issues if "must be positive" in i.message]
    assert [i.rows_affected for i in positive] == [[1], [2]]
    assert all(i.severity == "error" for i in positive)


def test_duplicate_party_role_is_case_insensitive() -> None:
    rows = [row("W", "Ann Lee", "Composer", 50), row("W", "ann  lee", "composer", 50)]
    issues, _ = check_splits(rows)
    dupes = find(issues, "W", "appears 2 times")
    assert len(dupes) == 1
    assert dupes[0].severity == "warning"
    assert dupes[0].rows_affected == [1, 2]


def test_same_party_different_roles_is_fine() -> None:
    rows = [row("W", "Ann", "composer", 50), row("W", "Ann", "lyricist", 50)]
    assert check_splits(rows)[0] == []


def test_missing_ipi_only_for_writers_and_publishers() -> None:
    rows = [row("W", "A", "composer", 50, ipi=None), row("W", "P", "publisher", 50, ipi=" "),
            row("M", "Artist", "artist", 100, ipi=None, right="master")]  # fmt: skip
    issues, _ = check_splits(rows)
    missing = [i for i in issues if "no IPI" in i.message]
    assert [i.rows_affected for i in missing] == [[1], [2]]
    assert not [i for i in issues if i.work_id == "M"]


def test_invalid_ipi_is_error() -> None:
    issues, _ = check_splits([row("W", "A", "composer", 100, ipi="12AB")])
    bad = find(issues, "W", "IPI '12AB'")
    assert bad and bad[0].severity == "error"


def test_no_writer_warning_only_for_publishing() -> None:
    issues, _ = check_splits([row("W", "P", "publisher", 100)])
    assert find(issues, "W", "No writer-type role")
    issues, _ = check_splits([row("M", "L", "label", 100, right="master")])
    assert issues == []


def test_cwr_role_codes() -> None:
    assert is_writer_role("CA") and is_writer_role(" c ") and is_writer_role("Composer/Author")
    assert is_publisher_role("E") and is_publisher_role("Sub-Publisher")
    assert not is_writer_role("label")


def test_work_and_right_type_grouped_separately() -> None:
    rows = [row("W", "A", "composer", 100), row("W", "A", "artist", 100, ipi=None, right="master")]
    issues, summary = check_splits(rows)
    assert issues == []
    assert summary.works_checked == 2


def test_example_file() -> None:
    rows = parse_splits_csv(EXAMPLE.read_text())
    issues, summary = check_splits(rows)
    assert find(issues, "W002", "Shares total 105%")
    assert find(issues, "W002", "Chris Dunmore (composer) has no IPI")
    assert find(issues, "W003", "appears 2 times")
    assert find(issues, "W004", "IPI '1234'")
    assert find(issues, "W005", "No writer-type role")
    assert find(issues, "W008", "must be positive")
    assert not [i for i in issues if i.work_id in {"W001", "W006", "W007"}]
    assert summary.works_checked == 10
    assert summary.rows_checked == 19
    # Errors sort before warnings.
    severities = [i.severity for i in issues]
    assert severities == sorted(severities, key=lambda s: s != "error")


def test_parse_csv_aliases_and_percent_signs() -> None:
    text = "﻿Song,Writer,Capacity,Split,CAE\nS1,Ann,CA,50%,00523879412\nS1,Bo,CA,50 %,\n"
    rows = parse_splits_csv(text)
    assert [r.share for r in rows] == [50.0, 50.0]
    assert rows[0].work_id == "S1" and rows[0].ipi == "00523879412" and rows[1].ipi is None


def test_parse_csv_missing_columns() -> None:
    with pytest.raises(SplitsCsvError, match="Headers found: foo, bar"):
        parse_splits_csv("foo,bar\n1,2\n")


def test_parse_csv_bad_share() -> None:
    with pytest.raises(SplitsCsvError, match="Line 2"):
        parse_splits_csv("work_id,party_name,role,share\nW,A,composer,half\n")
