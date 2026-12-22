"""Discogs API client (https://www.discogs.com/developers). Optional: needs DISCOGS_TOKEN."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal
from urllib.parse import urlencode

from rights_mcp.clients.http import HttpClient, get_cache, get_limiter
from rights_mcp.config import Settings
from rights_mcp.identifiers import gs1_check_digit
from rights_mcp.models import DiscogsResult, Source

API_BASE = "https://api.discogs.com/"
WEB_BASE = "https://www.discogs.com"
SOURCE_NAME = "Discogs"
REMAINING_HEADER = "X-Discogs-Ratelimit-Remaining"
TOKEN_SETTINGS_URL = "https://www.discogs.com/settings/developers"

SearchType = Literal["release", "master"]


def _strings(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(v) for v in value if v not in (None, "")]
    if value in (None, ""):
        return []
    return [str(value)]


def _unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(v.strip() for v in values if v.strip()))


def _as_barcode(value: str) -> str | None:
    """The digits of a valid UPC-A or EAN-13 written with any spacing or hyphens, else None."""
    digits = value.replace(" ", "").replace("-", "")
    if len(digits) not in (12, 13) or not digits.isdigit():
        return None
    return digits if gs1_check_digit(digits[:-1]) == int(digits[-1]) else None


def split_barcodes(values: list[str]) -> tuple[list[str], list[str]]:
    """Separate real barcodes from the other codes Discogs lists in its "barcode" field.

    Discogs search results put every identifier printed on a release in that field: the
    UPC/EAN, but also matrix/runout etchings, IFPI SID codes and rights societies. Barcodes
    come back as digits only, once each (a UPC-A and the same code as an EAN-13 count once);
    everything else is kept, deduplicated, as written.
    """
    barcodes: dict[str, str] = {}  # 13-digit form -> first spelling seen
    other: list[str] = []
    for value in _unique(values):
        barcode = _as_barcode(value)
        if barcode is None:
            other.append(value)
        else:
            # A UPC-A is an EAN-13 with a leading zero: count them as one barcode.
            barcodes.setdefault(barcode.zfill(13), barcode)
    return list(barcodes.values()), other


def parse_result(data: Mapping[str, Any], search_type: SearchType) -> DiscogsResult:
    labels = _unique(_strings(data.get("label")))
    barcodes, other_identifiers = split_barcodes(_strings(data.get("barcode")))
    uri = str(data.get("uri") or f"/{search_type}/{data['id']}")
    year = data.get("year")
    return DiscogsResult(
        id=int(data["id"]),
        type="master" if data.get("type", search_type) == "master" else "release",
        title=str(data.get("title", "")),
        year=str(year) if year not in (None, "", 0, "0") else None,
        label=labels[0] if labels else None,
        labels=labels,
        catalogue_number=data.get("catno") or None,
        barcodes=barcodes,
        other_identifiers=other_identifiers,
        format=", ".join(_strings(data.get("format"))) or None,
        country=data.get("country") or None,
        discogs_url=uri if uri.startswith("http") else WEB_BASE + uri,
    )


class DiscogsClient:
    def __init__(self, http: HttpClient) -> None:
        self.http = http

    @classmethod
    def from_settings(cls, settings: Settings) -> DiscogsClient | None:
        """A client, or ``None`` when no DISCOGS_TOKEN is configured."""
        if not settings.discogs_token:
            return None
        return cls(
            HttpClient(
                name=SOURCE_NAME,
                base_url=API_BASE,
                user_agent=settings.user_agent,
                limiter=get_limiter("discogs", 1.0),
                cache=get_cache(settings),
                headers={"Authorization": f"Discogs token={settings.discogs_token}"},
                remaining_header=REMAINING_HEADER,
            )
        )

    async def search(
        self, query: str, search_type: SearchType = "release", limit: int = 5
    ) -> tuple[list[DiscogsResult], list[Source]]:
        params = {"q": query, "type": search_type, "per_page": str(limit), "page": "1"}
        result = await self.http.get_json("database/search", params)
        items = result.data.get("results") or []
        results = [parse_result(item, search_type) for item in items[:limit]]
        web = f"{WEB_BASE}/search/?" + urlencode({"q": query, "type": search_type})
        return results, [Source(name=SOURCE_NAME, url=web, retrieved_at=result.retrieved_at)]
