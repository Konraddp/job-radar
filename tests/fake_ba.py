"""Nachbau der BA-API für Tests: kein Netz, deterministisch, zählt Requests."""

import base64
import json

import httpx2 as httpx

from app.ba_client import BAClient


def v6_item(refnr, title="Data Engineer (m/w/d)", firma="Beispiel GmbH", ort="Magdeburg"):
    """Feldnamen wie die Live-API laut bundesAPI-Issue #69 (Aug. 2026)."""
    return {
        "referenznummer": refnr,
        "stellenangebotsTitel": title,
        "firma": firma,
        "datumErsteVeroeffentlichung": "2026-12-01",
        "stellenlokationen": [{"adresse": {"ort": ort, "plz": "39104"}}],
        "aenderungsdatum": "2026-12-02T08:00:00",
    }


def legacy_item(refnr, titel="Softwareentwickler (m/w/d)"):
    """Feldnamen wie in der dokumentierten OpenAPI (v4)."""
    return {
        "refnr": refnr,
        "titel": titel,
        "beruf": "Softwareentwickler/in",
        "arbeitgeber": "Alt AG",
        "aktuelleVeroeffentlichungsdatum": "2026-11-20",
        "arbeitsort": {"ort": "Berlin", "plz": 10115},
        "externeUrl": "https://example.com/job/1",
    }


class FakeBA:
    def __init__(
        self, pages=None, details=None, fail_first=0, search_status=200, detail_failures=0
    ):
        # pages: {suchbegriff: [liste_seite1, liste_seite2, ...]}
        self.pages = pages or {}
        self.details = details or {}
        self.fail_first = fail_first
        self.search_status = search_status
        self.detail_failures = detail_failures
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.fail_first > 0:
            self.fail_first -= 1
            return httpx.Response(503)
        prefix = "/jobboerse/jobsuche-service"
        assert request.url.path.startswith(prefix), request.url.path
        path = request.url.path.removeprefix(prefix)
        if path == "/pc/v6/jobs":
            if self.search_status != 200:
                return httpx.Response(self.search_status, text="Forbidden")
            term = request.url.params["was"]
            page = int(request.url.params.get("page", 1))
            pages = self.pages.get(term, [])
            items = pages[page - 1] if page <= len(pages) else []
            total = sum(len(p) for p in pages)
            return httpx.Response(200, json={"ergebnisliste": items, "maxErgebnisse": str(total)})
        if path.startswith("/pc/v4/jobdetails/"):
            if self.detail_failures > 0:
                self.detail_failures -= 1
                return httpx.Response(500)
            refnr = base64.b64decode(path.rsplit("/", 1)[1]).decode()
            if refnr not in self.details:
                return httpx.Response(404)
            return httpx.Response(200, content=json.dumps(self.details[refnr]))
        return httpx.Response(404)

    def client(self, **kwargs) -> BAClient:
        http = httpx.Client(
            base_url="https://ba.test/jobboerse/jobsuche-service",
            transport=httpx.MockTransport(self.handler),
            headers={"X-API-Key": "jobboerse-jobsuche"},
        )
        kwargs.setdefault("pause_s", 0)
        kwargs.setdefault("sleep", lambda _s: None)
        return BAClient(http=http, **kwargs)
