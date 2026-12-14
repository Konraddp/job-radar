"""Client für die (inoffizielle) Jobsuche-API der Bundesagentur für Arbeit.

Doku: https://github.com/bundesAPI/jobsuche-api

Die Live-API weicht von der Doku ab (bundesAPI-Issue #69, Aug. 2026): /pc/v6/jobs liefert
`ergebnisliste` statt `stellenangebote`, `referenznummer` statt `refnr` usw. Deshalb übersetzt
`normalize_listing` beide Schemata in ein eigenes, stabiles Format. Die Rohdaten werden zusätzlich
unverändert gespeichert: Ändert die BA ihr Schema wieder, geht nichts verloren.
"""

import base64
import logging
import time
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import httpx2 as httpx

from app import config

logger = logging.getLogger("job_radar")

SEARCH_PATH = "/pc/v6/jobs"
DETAILS_PATH = "/pc/v4/jobdetails/{code}"
RETRY_STATUS = {429, 500, 502, 503, 504}


class BAApiError(RuntimeError):
    """Die API antwortet anders als erwartet (Status, Header, Schema)."""


@dataclass
class Listing:
    """Eine Anzeige aus der Trefferliste, unabhängig vom API-Schema."""

    refnr: str
    title: str
    employer: str | None
    location: str | None
    postal_code: str | None
    published_on: date | None
    external_url: str | None
    raw: dict[str, Any] = field(repr=False)


@dataclass
class SearchPage:
    listings: list[Listing]
    total: int | None  # Gesamtzahl laut API, falls angegeben


def _first(d: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        value = d.get(key)
        if value not in (None, ""):
            return value
    return None


def _parse_date(value: Any) -> date | None:
    if not isinstance(value, str) or len(value) < 10:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _location(item: dict[str, Any]) -> tuple[str | None, str | None]:
    loc = _first(item, "stellenlokationen", "arbeitsorte", "arbeitsort")
    if isinstance(loc, list):
        loc = loc[0] if loc else None
    if not isinstance(loc, dict):
        return None, None
    addr = loc.get("adresse") if isinstance(loc.get("adresse"), dict) else loc
    ort = _first(addr, "ort", "region")
    plz = addr.get("plz")
    return ort, (str(plz) if plz not in (None, "") else None)


def normalize_listing(item: dict[str, Any]) -> Listing:
    refnr = _first(item, "referenznummer", "refnr")
    if not refnr:
        raise BAApiError(f"Anzeige ohne Referenznummer, Felder: {sorted(item)}")
    ort, plz = _location(item)
    return Listing(
        refnr=str(refnr),
        title=str(_first(item, "stellenangebotsTitel", "titel", "beruf") or "(ohne Titel)"),
        employer=_first(item, "firma", "arbeitgeber"),
        location=ort,
        postal_code=plz,
        published_on=_parse_date(
            _first(item, "datumErsteVeroeffentlichung", "aktuelleVeroeffentlichungsdatum")
        ),
        external_url=_first(item, "externeUrl"),
        raw=item,
    )


def parse_search_response(data: dict[str, Any]) -> SearchPage:
    items = _first(data, "ergebnisliste", "stellenangebote")
    total_raw = data.get("maxErgebnisse")
    total = int(total_raw) if str(total_raw).isdigit() else None
    if items is None:
        # Bei 0 Treffern fehlt die Liste manchmal ganz. Alles andere ist ein neues Schema.
        if total == 0 or "ergebnisliste" in data or "stellenangebote" in data:
            return SearchPage(listings=[], total=0)
        raise BAApiError(f"Unbekanntes Antwortschema, Felder: {sorted(data)}")
    return SearchPage(listings=[normalize_listing(i) for i in items], total=total)


def description_from_details(details: dict[str, Any]) -> str | None:
    return _first(details, "stellenangebotsBeschreibung", "stellenbeschreibung")


def encode_refnr(refnr: str) -> str:
    return base64.b64encode(refnr.encode()).decode()


class BAClient:
    def __init__(
        self,
        http: httpx.Client | None = None,
        pause_s: float = 1.0,
        max_attempts: int = 3,
        sleep=time.sleep,
    ) -> None:
        self._http = http or httpx.Client(
            base_url=config.BA_BASE_URL,
            headers={"X-API-Key": config.BA_API_KEY, "User-Agent": config.BA_USER_AGENT},
            timeout=30,
        )
        self.pause_s = pause_s
        self.max_attempts = max_attempts
        self._sleep = sleep
        self._last_request: float | None = None
        self.requests_sent = 0

    def close(self) -> None:
        self._http.close()

    def _throttle(self) -> None:
        if self._last_request is not None and self.pause_s > 0:
            wait = self.pause_s - (time.monotonic() - self._last_request)
            if wait > 0:
                self._sleep(wait)

    def _get(self, path: str, params: dict[str, Any] | None = None) -> httpx.Response:
        for attempt in range(1, self.max_attempts + 1):
            self._throttle()
            self._last_request = time.monotonic()
            self.requests_sent += 1
            try:
                response = self._http.get(path, params=params)
            except httpx.TransportError as exc:
                if attempt == self.max_attempts:
                    raise BAApiError(f"Netzwerkfehler bei {path}: {exc}") from exc
                self._backoff(attempt, None, path, type(exc).__name__)
                continue
            if response.status_code in RETRY_STATUS and attempt < self.max_attempts:
                self._backoff(
                    attempt, response.headers.get("retry-after"), path, response.status_code
                )
                continue
            return response
        raise AssertionError("unreachable")

    def _backoff(self, attempt: int, retry_after: str | None, path: str, reason: Any) -> None:
        delay = float(retry_after) if retry_after and retry_after.isdigit() else 2.0**attempt
        logger.warning(
            "retrying request",
            extra={
                "fields": {
                    "path": path,
                    "attempt": attempt,
                    "reason": str(reason),
                    "delay_s": delay,
                }
            },
        )
        self._sleep(delay)

    def search(
        self,
        was: str,
        wo: str = "",
        umkreis: int = 50,
        page: int = 1,
        size: int = 50,
        veroeffentlichtseit: int | None = None,
    ) -> SearchPage:
        params: dict[str, Any] = {"was": was, "page": page, "size": size, "angebotsart": 1}
        if wo:
            params |= {"wo": wo, "umkreis": umkreis}
        if veroeffentlichtseit is not None:
            params["veroeffentlichtseit"] = veroeffentlichtseit
        response = self._get(SEARCH_PATH, params)
        if response.status_code != 200:
            raise BAApiError(
                f"Suche: HTTP {response.status_code} ({response.text[:200]!r}). "
                "Endpunkt oder X-API-Key geändert? Doku prüfen."
            )
        return parse_search_response(response.json())

    def details(self, refnr: str) -> dict[str, Any] | None:
        """Detaildaten einer Anzeige. None, wenn es keine gibt (z. B. externe Anzeigen)."""
        response = self._get(DETAILS_PATH.format(code=encode_refnr(refnr)))
        if response.status_code == 404:
            return None
        if response.status_code != 200:
            raise BAApiError(f"Details {refnr}: HTTP {response.status_code}")
        return response.json()
