"""Serve recorded HTTP fixtures through respx, matched on the exact URL."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import respx

FIXTURES = Path(__file__).parent / "fixtures"


def load_fixtures(service: str) -> dict[str, dict[str, Any]]:
    records: dict[str, dict[str, Any]] = {}
    for path in sorted((FIXTURES / service).glob("*.json")):
        record = json.loads(path.read_text())
        records[record["url"]] = record
    return records


def body_for(service: str, url_fragment: str) -> Any:
    """Decoded body of the single fixture whose URL contains ``url_fragment``."""
    matches = [r for u, r in load_fixtures(service).items() if url_fragment in u]
    assert len(matches) == 1, f"{len(matches)} fixtures match {url_fragment!r}"
    return matches[0]["body"]


class FixtureServer:
    """respx side effect that answers from recorded fixtures and logs every URL hit."""

    def __init__(self, *services: str) -> None:
        self.records: dict[str, dict[str, Any]] = {}
        for service in services:
            self.records.update(load_fixtures(service))
        self.hits: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.hits.append(url)
        record = self.records.get(url)
        if record is None:
            raise AssertionError(f"No recorded fixture for {url}")
        body = record["body"]
        if isinstance(body, str):
            return httpx.Response(record["status"], text=body)
        return httpx.Response(record["status"], json=body)

    def install(self, router: respx.MockRouter, host: str) -> None:
        router.get(url__startswith=host).mock(side_effect=self)
