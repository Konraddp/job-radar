"""Konfiguration nur über Umgebungsvariablen (12-Factor). Kein Wert ist im Code fest verdrahtet."""

import os
from dataclasses import dataclass


def split_terms(value: str) -> list[str]:
    """Semikolon-getrennt, weil Kommas in Jobtiteln vorkommen."""
    return [part.strip() for part in value.split(";") if part.strip()]


@dataclass(frozen=True)
class CollectorSettings:
    search_terms: tuple[str, ...] = ("Softwareentwickler", "Data Engineer", "Python")
    location: str = ""  # leer = bundesweit
    radius_km: int = 50
    published_within_days: int = 30  # API erlaubt 0–100
    page_size: int = 50  # API liefert höchstens 100
    max_pages: int = 2
    pause_s: float = 1.0  # inoffizielle API: schonend abfragen
    fetch_details: bool = True

    @classmethod
    def from_env(cls) -> "CollectorSettings":
        d = cls()
        terms = split_terms(os.getenv("SEARCH_TERMS", ""))
        return cls(
            search_terms=tuple(terms) or d.search_terms,
            location=os.getenv("SEARCH_LOCATION", d.location).strip(),
            radius_km=int(os.getenv("SEARCH_RADIUS_KM", d.radius_km)),
            published_within_days=int(
                os.getenv("SEARCH_PUBLISHED_WITHIN_DAYS", d.published_within_days)
            ),
            page_size=int(os.getenv("BA_PAGE_SIZE", d.page_size)),
            max_pages=int(os.getenv("BA_MAX_PAGES", d.max_pages)),
            pause_s=float(os.getenv("BA_REQUEST_PAUSE_S", d.pause_s)),
            fetch_details=os.getenv("BA_FETCH_DETAILS", "true").lower() == "true",
        )


BA_BASE_URL = os.getenv("BA_BASE_URL", "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service")
BA_API_KEY = os.getenv("BA_API_KEY", "jobboerse-jobsuche")
BA_USER_AGENT = os.getenv("BA_USER_AGENT", "job-radar/0.1 (+https://github.com/Konraddp/job-radar)")
