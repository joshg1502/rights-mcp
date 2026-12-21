"""Table-driven tests for offline identifier validation.

Known-good codes are real published identifiers or the worked examples from the
standards bodies:
- ISWC T-034.524.680-1: the example in the ISWC standard / Wikipedia.
- ISRC USRC17607839: IFPI's example; GBAYE0601498: a real EMI/Parlophone ISRC.
- UPC 036000291452 and EAN-13 4006381333931: GS1 worked examples.
"""

from __future__ import annotations

import pytest

from rights_mcp.identifiers import (
    gs1_check_digit,
    iswc_check_digit,
    validate_code,
    validate_ean13,
    validate_ipi,
    validate_isrc,
    validate_iswc,
    validate_mbid,
    validate_upc,
)

CASES: list[tuple[str, str, bool, str | None]] = [
    # (input, type, valid, normalised)
    # ISWC: all accepted formats
    ("T-034.524.680-1", "ISWC", True, "T-034.524.680-1"),
    ("T0345246801", "ISWC", True, "T-034.524.680-1"),
    ("T-034524680-1", "ISWC", True, "T-034.524.680-1"),
    ("t-034.524.680-1", "ISWC", True, "T-034.524.680-1"),
    ("T 034 524 680 1", "ISWC", True, "T-034.524.680-1"),
    ("T-010.304.256-3", "ISWC", True, "T-010.304.256-3"),
    ("T-000.000.001-0", "ISWC", True, "T-000.000.001-0"),
    # ISWC: wrong check digit (still normalised so the user can see it)
    ("T-034.524.680-2", "ISWC", False, "T-034.524.680-2"),
    ("T0345246800", "ISWC", False, "T-034.524.680-0"),
    # ISWC: wrong length
    ("T-034.524.68-1", "ISWC", False, None),
    # ISRC
    ("USRC17607839", "ISRC", True, "USRC17607839"),
    ("US-RC1-76-07839", "ISRC", True, "USRC17607839"),
    ("gbaye0601498", "ISRC", True, "GBAYE0601498"),
    ("GB AYE 06 01498", "ISRC", True, "GBAYE0601498"),
    ("QZES71842201", "ISRC", True, "QZES71842201"),
    ("GBAYEAB01498", "ISRC", False, None),  # year must be digits
    ("GBAYE06014X8", "ISRC", False, None),  # designation must be digits
    ("GBAYE060149", "ISRC", False, None),  # 11 chars
    ("G1AYE0601498", "unknown", False, None),  # country must be letters
    # UPC-A and EAN-13
    ("036000291452", "UPC", True, "036000291452"),
    ("0 36000 29145 2", "UPC", True, "036000291452"),
    ("036000291453", "UPC", False, "036000291453"),
    ("4006381333931", "EAN13", True, "4006381333931"),
    ("5099902987125", "EAN13", True, "5099902987125"),
    ("4006381333932", "EAN13", False, "4006381333932"),
    # IPI
    ("00014107338", "IPI", True, "00014107338"),
    ("14107338", "unknown", False, None),  # too short
    ("123456789", "IPI", True, "00123456789"),
    # MBID
    ("5b11f4ce-a62d-471e-81fc-a69a8278c7da", "MBID", True, "5b11f4ce-a62d-471e-81fc-a69a8278c7da"),
    ("5B11F4CE-A62D-471E-81FC-A69A8278C7DA", "MBID", True, "5b11f4ce-a62d-471e-81fc-a69a8278c7da"),
    ("5b11f4ce-a62d-471e-81fc-a69a8278c7dz", "MBID", False, None),
    # Junk
    ("", "unknown", False, None),
    ("hello world", "unknown", False, None),
]


@pytest.mark.parametrize(("code", "kind", "valid", "normalised"), CASES)
def test_validate_code_table(code: str, kind: str, valid: bool, normalised: str | None) -> None:
    result = validate_code(code)
    assert result.type == kind
    assert result.valid is valid, result.problems
    assert result.normalised == normalised
    assert result.input == code
    if not valid:
        assert result.problems


@pytest.mark.parametrize(
    ("body", "check"),
    [("034524680", 1), ("010304256", 3), ("000000001", 0), ("123456789", 4)],
)
def test_iswc_check_digit(body: str, check: int) -> None:
    assert iswc_check_digit(body) == check


def test_iswc_check_digit_rejects_bad_body() -> None:
    with pytest.raises(ValueError):
        iswc_check_digit("12345")


@pytest.mark.parametrize(
    ("body", "check"), [("03600029145", 2), ("400638133393", 1), ("509990298712", 5)]
)
def test_gs1_check_digit(body: str, check: int) -> None:
    assert gs1_check_digit(body) == check


def test_gs1_check_digit_rejects_non_digits() -> None:
    with pytest.raises(ValueError):
        gs1_check_digit("12a")


def test_isrc_unknown_country_prefix_is_flagged_but_valid() -> None:
    result = validate_isrc("XX1234567890")
    assert result.valid
    assert any(p.startswith("warning:") and "'XX'" in p for p in result.problems)


def test_isrc_special_prefix_gets_note() -> None:
    result = validate_isrc("UKAAA0100001")
    assert result.valid
    assert any(p.startswith("note:") for p in result.problems)


def test_isrc_iso_prefix_has_no_notes() -> None:
    assert validate_isrc("GBAYE0601498").problems == []


def test_isrc_wrong_length_message() -> None:
    result = validate_isrc("GBAYE06")
    assert not result.valid
    assert "12 characters" in result.problems[0]


def test_isrc_registrant_must_be_alnum() -> None:
    result = validate_isrc("GBA!E0601498")
    assert not result.valid


def test_iswc_wrong_check_digit_message() -> None:
    result = validate_iswc("T-034.524.680-2")
    assert result.problems == ["Check digit is 2 but should be 1."]


def test_explicit_validators_reject_wrong_shapes() -> None:
    assert not validate_upc("12345").valid
    assert not validate_ean13("12345").valid
    assert not validate_ipi("abc").valid
    assert not validate_mbid("not-a-uuid").valid
    assert validate_ipi("00014107338").problems[0].startswith("note:")
