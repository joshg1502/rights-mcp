"""Checks on publishing and master split sheets. Pure functions, no I/O."""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from typing import Literal

from rights_mcp.identifiers import validate_ipi
from rights_mcp.models import SplitIssue, SplitRow, SplitSummary

ShareScale = Literal["percent", "fraction"]
TOLERANCE_PERCENT = 0.01

# Roles (lower-case) that count as writers of a musical work. Includes CWR codes.
WRITER_ROLES = frozenset(
    {
        "composer", "lyricist", "writer", "songwriter", "author", "composer/lyricist",
        "composer/author", "composer and lyricist", "arranger", "adapter", "translator",
        "c", "a", "ca", "ar", "ad", "tr", "sa", "sr",
    }
)  # fmt: skip
PUBLISHER_ROLES = frozenset(
    {
        "publisher", "original publisher", "sub-publisher", "subpublisher", "co-publisher",
        "administrator", "admin", "e", "se", "am", "pa", "es",
    }
)  # fmt: skip


def _norm(text: str) -> str:
    return " ".join(text.casefold().split())


def is_writer_role(role: str) -> bool:
    return _norm(role) in WRITER_ROLES


def is_publisher_role(role: str) -> bool:
    return _norm(role) in PUBLISHER_ROLES


def _fmt(value: float) -> str:
    return f"{value:.4f}".rstrip("0").rstrip(".")


RightType = Literal["publishing", "master"]


class _GroupChecker:
    """Collects issues for one (work, right type) group."""

    def __init__(self, work_id: str, right_type: RightType) -> None:
        self.work_id = work_id
        self.right_type = right_type
        self.issues: list[SplitIssue] = []

    def add(self, severity: Literal["error", "warning"], message: str, rows: list[int]) -> None:
        self.issues.append(
            SplitIssue(
                severity=severity,
                work_id=self.work_id,
                right_type=self.right_type,
                message=message,
                rows_affected=rows,
            )
        )

    def check_total(self, members: list[tuple[int, SplitRow]], share_scale: ShareScale) -> None:
        factor = 100.0 if share_scale == "fraction" else 1.0
        raw_total = sum(r.share for _, r in members)
        total = raw_total * factor
        if abs(total - 100.0) <= TOLERANCE_PERCENT:
            return
        message = f"Shares total {_fmt(total)}%, not 100% (difference {_fmt(total - 100)}%)."
        if share_scale == "percent" and abs(raw_total - 1.0) <= 0.0001:
            message += " The shares look like fractions: try share_scale='fraction'."
        elif share_scale == "fraction" and abs(raw_total - 100.0) <= TOLERANCE_PERCENT:
            message += " The shares look like percentages: try share_scale='percent'."
        self.add("error", message, [p for p, _ in members])

    def check_rows(self, members: list[tuple[int, SplitRow]]) -> None:
        for position, row in members:
            if row.share <= 0:
                self.add(
                    "error",
                    f"{row.party_name} has a share of {_fmt(row.share)}; shares must be positive.",
                    [position],
                )
            ipi = (row.ipi or "").strip()
            if ipi:
                result = validate_ipi(ipi)
                if not result.valid:
                    problems = "; ".join(result.problems)
                    self.add(
                        "error",
                        f"IPI '{ipi}' for {row.party_name} is invalid: {problems}",
                        [position],
                    )
            elif is_writer_role(row.role) or is_publisher_role(row.role):
                self.add("warning", f"{row.party_name} ({row.role}) has no IPI number.", [position])

    def check_duplicates(self, members: list[tuple[int, SplitRow]]) -> None:
        seen: dict[tuple[str, str], list[tuple[int, SplitRow]]] = defaultdict(list)
        for position, row in members:
            seen[(_norm(row.party_name), _norm(row.role))].append((position, row))
        for dupes in seen.values():
            if len(dupes) > 1:
                first = dupes[0][1]
                self.add(
                    "warning",
                    f"{first.party_name} appears {len(dupes)} times as {first.role}. "
                    "Merge the rows or check for a duplicate entry.",
                    [p for p, _ in dupes],
                )

    def check_has_writer(self, members: list[tuple[int, SplitRow]]) -> None:
        if self.right_type == "publishing" and not any(is_writer_role(r.role) for _, r in members):
            self.add(
                "warning",
                "No writer-type role (composer, lyricist, writer, ...) on this publishing work.",
                [p for p, _ in members],
            )


def check_splits(
    rows: list[SplitRow], share_scale: ShareScale = "percent"
) -> tuple[list[SplitIssue], SplitSummary]:
    """Return issues found in ``rows`` and a summary, grouped by work and right type.

    All rows for one work and right type must total 100% between them.
    """
    groups: dict[tuple[str, RightType], list[tuple[int, SplitRow]]] = defaultdict(list)
    for position, row in enumerate(rows, start=1):
        groups[(row.work_id.strip(), row.right_type)].append((position, row))

    issues: list[SplitIssue] = []
    for (work_id, right_type), members in groups.items():
        checker = _GroupChecker(work_id, right_type)
        checker.check_total(members, share_scale)
        checker.check_rows(members)
        checker.check_duplicates(members)
        checker.check_has_writer(members)
        issues.extend(checker.issues)

    errored = {(i.work_id, i.right_type) for i in issues if i.severity == "error"}
    warned = {(i.work_id, i.right_type) for i in issues if i.severity == "warning"}
    summary = SplitSummary(
        works_checked=len(groups),
        works_with_errors=len(errored),
        works_with_warnings=len(warned),
        rows_checked=len(rows),
    )
    severity_order = {"error": 0, "warning": 1}
    issues.sort(key=lambda i: (severity_order[i.severity], i.rows_affected[0]))
    return issues, summary


_HEADER_ALIASES = {
    "work_id": ("work_id", "work id", "work", "song_id", "song id", "id", "work code"),
    "work_title": ("work_title", "work title", "title", "song", "song title"),
    "party_name": ("party_name", "party name", "party", "name", "writer", "payee"),
    "role": ("role", "capacity", "type"),
    "share": ("share", "split", "percentage", "percent", "%", "share %", "ownership"),
    "ipi": ("ipi", "ipi number", "ipi name number", "cae", "cae/ipi"),
    "right_type": ("right_type", "right type", "rights type", "right"),
}


class SplitsCsvError(ValueError):
    """The split CSV could not be turned into rows."""


def _cell(record: dict[str, str | None], column: str | None) -> str:
    return (record.get(column) or "").strip() if column else ""


def parse_splits_csv(text: str) -> list[SplitRow]:
    """Parse a split sheet CSV. Headers are matched case-insensitively against common names."""
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    headers = reader.fieldnames or []
    lookup = {_norm(h): h for h in headers}
    mapping: dict[str, str] = {}
    for field, aliases in _HEADER_ALIASES.items():
        for alias in aliases:
            if alias in lookup:
                mapping[field] = lookup[alias]
                break
    if "work_id" not in mapping and "work_title" in mapping:
        # No ID column: group rows by title instead.
        mapping["work_id"] = mapping["work_title"]
    missing = [f for f in ("work_id", "party_name", "role", "share") if f not in mapping]
    if missing:
        raise SplitsCsvError(
            f"Could not find column(s) {', '.join(missing)}. Headers found: {', '.join(headers)}."
        )
    rows: list[SplitRow] = []
    for line_no, record in enumerate(reader, start=2):
        cells = {field: _cell(record, column) for field, column in mapping.items()}

        share_text = cells.get("share", "").rstrip("%").strip()
        try:
            share = float(share_text)
        except ValueError as exc:
            message = f"Line {line_no}: share '{cells.get('share', '')}' is not a number."
            raise SplitsCsvError(message) from exc
        right = cells.get("right_type", "").lower()
        rows.append(
            SplitRow(
                work_id=cells.get("work_id", ""),
                work_title=cells.get("work_title", "") or None,
                party_name=cells.get("party_name", ""),
                role=cells.get("role", ""),
                share=share,
                ipi=cells.get("ipi", "") or None,
                right_type="master" if right.startswith("master") else "publishing",
            )
        )
    return rows
