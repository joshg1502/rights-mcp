"""Offline validation of music identifiers. Pure functions, no I/O."""

from __future__ import annotations

import json
import re
from functools import cache
from importlib import resources

from rights_mcp.models import IdentifierResult

_SEPARATORS = re.compile(r"[\s\-._]")
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_ISRC = re.compile(r"^([A-Z]{2})([A-Z0-9]{3})(\d{2})(\d{5})$")
_ISWC_DIGITS = re.compile(r"^T(\d{9})(\d)$")


@cache
def _isrc_prefixes() -> tuple[frozenset[str], dict[str, str]]:
    raw = resources.files("rights_mcp.data").joinpath("isrc_prefixes.json").read_text("utf-8")
    data = json.loads(raw)
    return frozenset(data["iso3166"]), dict(data["special"])


def _compact(code: str) -> str:
    return _SEPARATORS.sub("", code.strip()).upper()


# ---------------------------------------------------------------------------
# Check digits
# ---------------------------------------------------------------------------


def iswc_check_digit(nine_digits: str) -> int:
    """ISWC check digit: ``(10 - (1 + sum(i * d_i)) mod 10) mod 10`` for i = 1..9."""
    if len(nine_digits) != 9 or not nine_digits.isdigit():
        raise ValueError("ISWC body must be exactly 9 digits")
    total = 1 + sum(i * int(d) for i, d in enumerate(nine_digits, start=1))
    return (10 - total % 10) % 10


def gs1_check_digit(body: str) -> int:
    """GS1 mod-10 check digit for the digits before the check digit (UPC-A, EAN-13)."""
    if not body.isdigit():
        raise ValueError("GS1 body must be digits")
    # Weights alternate 3,1,3,... starting from the rightmost body digit.
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
    return (10 - total % 10) % 10


# ---------------------------------------------------------------------------
# Per-type validators
# ---------------------------------------------------------------------------


def format_iswc(nine_digits: str, check: int | str) -> str:
    d = nine_digits
    return f"T-{d[0:3]}.{d[3:6]}.{d[6:9]}-{check}"


def validate_iswc(code: str) -> IdentifierResult:
    compact = _compact(code)
    m = _ISWC_DIGITS.match(compact)
    if not m:
        return IdentifierResult(
            input=code,
            normalised=None,
            type="ISWC",
            valid=False,
            problems=[
                "ISWC must be 'T' followed by 9 digits and a check digit (e.g. T-034.524.680-1)."
            ],
        )
    body, given = m.group(1), int(m.group(2))
    expected = iswc_check_digit(body)
    if given != expected:
        return IdentifierResult(
            input=code,
            normalised=format_iswc(body, given),
            type="ISWC",
            valid=False,
            problems=[f"Check digit is {given} but should be {expected}."],
        )
    return IdentifierResult(
        input=code, normalised=format_iswc(body, given), type="ISWC", valid=True
    )


def validate_isrc(code: str) -> IdentifierResult:
    compact = _compact(code)
    m = _ISRC.match(compact)
    if not m:
        problems: list[str] = []
        if len(compact) != 12:
            problems.append(f"ISRC must be 12 characters without hyphens; got {len(compact)}.")
        else:
            if not compact[:2].isalpha():
                problems.append("Characters 1-2 (country code) must be letters.")
            if not compact[2:5].isalnum():
                problems.append("Characters 3-5 (registrant code) must be letters or digits.")
            if not compact[5:7].isdigit():
                problems.append("Characters 6-7 (year of reference) must be digits.")
            if not compact[7:].isdigit():
                problems.append("Characters 8-12 (designation code) must be digits.")
        return IdentifierResult(
            input=code,
            normalised=None,
            type="ISRC",
            valid=False,
            problems=problems or ["Not a valid ISRC."],
        )
    iso, special = _isrc_prefixes()
    country = m.group(1)
    notes: list[str] = []
    if country not in iso and country not in special:
        notes.append(
            f"warning: country prefix '{country}' is not an ISO 3166 code or a known special "
            "ISRC prefix. Check it with the issuing agency."
        )
    elif country in special:
        notes.append(f"note: prefix '{country}': {special[country]}.")
    return IdentifierResult(input=code, normalised=compact, type="ISRC", valid=True, problems=notes)


def _validate_gs1(code: str, compact: str, kind: str) -> IdentifierResult:
    body, given = compact[:-1], int(compact[-1])
    expected = gs1_check_digit(body)
    id_type = "UPC" if kind == "UPC" else "EAN13"
    if given != expected:
        return IdentifierResult(
            input=code,
            normalised=compact,
            type=id_type,
            valid=False,
            problems=[f"Check digit is {given} but should be {expected}."],
        )
    return IdentifierResult(input=code, normalised=compact, type=id_type, valid=True)


def validate_upc(code: str) -> IdentifierResult:
    compact = _compact(code)
    if len(compact) != 12 or not compact.isdigit():
        return IdentifierResult(
            input=code, normalised=None, type="UPC", valid=False,
            problems=["UPC-A must be exactly 12 digits."],
        )  # fmt: skip
    return _validate_gs1(code, compact, "UPC")


def validate_ean13(code: str) -> IdentifierResult:
    compact = _compact(code)
    if len(compact) != 13 or not compact.isdigit():
        return IdentifierResult(
            input=code, normalised=None, type="EAN13", valid=False,
            problems=["EAN-13 must be exactly 13 digits."],
        )  # fmt: skip
    return _validate_gs1(code, compact, "EAN13")


def validate_ipi(code: str) -> IdentifierResult:
    compact = _compact(code)
    if not compact.isdigit() or not 9 <= len(compact) <= 11:
        return IdentifierResult(
            input=code, normalised=None, type="IPI", valid=False,
            problems=["IPI name number must be 9 to 11 digits."],
        )  # fmt: skip
    # Zero-pad to the canonical 11-digit form used by CISAC.
    return IdentifierResult(
        input=code,
        normalised=compact.zfill(11),
        type="IPI",
        valid=True,
        problems=["note: format checked only; IPI check digits are not verified in v0.1."],
    )


def validate_mbid(code: str) -> IdentifierResult:
    lowered = code.strip().lower()
    if _UUID.match(lowered):
        return IdentifierResult(input=code, normalised=lowered, type="MBID", valid=True)
    return IdentifierResult(
        input=code, normalised=None, type="MBID", valid=False,
        problems=["MBID must be a UUID like 5b11f4ce-a62d-471e-81fc-a69a8278c7da."],
    )  # fmt: skip


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------


def validate_code(code: str) -> IdentifierResult:
    """Work out what kind of identifier ``code`` is and validate it."""
    raw = code.strip()
    if not raw:
        return IdentifierResult(
            input=code, normalised=None, type="unknown", valid=False, problems=["Empty value."]
        )
    if "-" in raw and len(raw.replace("-", "")) == 32 and raw.count("-") == 4:
        return validate_mbid(raw)
    compact = _compact(raw)
    if compact.startswith("T") and compact[1:].isdigit() and 8 <= len(compact) <= 12:
        return validate_iswc(code)
    if compact.isdigit():
        if len(compact) == 12:
            return validate_upc(code)
        if len(compact) == 13:
            return validate_ean13(code)
        if 9 <= len(compact) <= 11:
            return validate_ipi(code)
    looks_like_isrc = (
        10 <= len(compact) <= 14
        and compact[:2].isalpha()
        and compact.isalnum()
        and any(ch.isdigit() for ch in compact[5:])
    )
    if looks_like_isrc:
        return validate_isrc(code)
    return IdentifierResult(
        input=code,
        normalised=None,
        type="unknown",
        valid=False,
        problems=[
            "Not recognised as an ISRC (12 chars, e.g. GBAYE0601498), ISWC (T + 10 digits), "
            "UPC (12 digits), EAN-13 (13 digits), IPI (9-11 digits) or MBID (UUID)."
        ],
    )


def validate_codes(codes: list[str]) -> list[IdentifierResult]:
    return [validate_code(c) for c in codes]
