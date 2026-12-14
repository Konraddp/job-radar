"""Sammel-Job: BA-Jobsuche → Postgres.

Normaler, testbarer Code ohne KI ("Code sammelt, Agenten urteilen").

    python -m app.collector --probe        # nur prüfen, ob die API wie erwartet antwortet
    python -m app.collector                # sammeln mit den Einstellungen aus der Umgebung
    python -m app.collector --term "Data Engineer" --location Magdeburg --radius 100
"""

import argparse
import dataclasses
import json
import logging
import sys
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ba_client import SEARCH_PATH, BAApiError, BAClient, Listing, description_from_details
from app.config import CollectorSettings
from app.db import Base, CollectorRun, Job, SessionLocal, engine, utcnow
from app.observability import configure_logging

logger = logging.getLogger("job_radar")


def _upsert(session: Session, listing: Listing, term: str) -> bool:
    """Speichert eine Anzeige oder aktualisiert sie. True = neu."""
    job = session.get(Job, listing.refnr)
    is_new = job is None
    if job is None:
        job = Job(refnr=listing.refnr, search_terms=[], first_seen=utcnow())
        session.add(job)
    job.title = listing.title
    job.employer = listing.employer
    job.location = listing.location
    job.postal_code = listing.postal_code
    job.published_on = listing.published_on
    job.external_url = listing.external_url
    job.raw = listing.raw
    job.last_seen = utcnow()
    if term not in (job.search_terms or []):
        # Neue Liste zuweisen statt append: sonst bemerkt SQLAlchemy die Änderung am JSON nicht.
        job.search_terms = [*(job.search_terms or []), term]
    return is_new


def _collect_listings(
    session: Session, client: BAClient, settings: CollectorSettings, run: CollectorRun
) -> set[str]:
    seen: set[str] = set()
    for term in settings.search_terms:
        for page in range(1, settings.max_pages + 1):
            result = client.search(
                was=term,
                wo=settings.location,
                umkreis=settings.radius_km,
                page=page,
                size=settings.page_size,
                veroeffentlichtseit=settings.published_within_days,
            )
            for listing in result.listings:
                if _upsert(session, listing, term):
                    run.new += 1
                seen.add(listing.refnr)
            run.found = len(seen)
            run.requests = client.requests_sent
            session.commit()
            logger.info(
                "search page",
                extra={
                    "fields": {
                        "term": term,
                        "page": page,
                        "hits": len(result.listings),
                        "total": result.total,
                    }
                },
            )
            last_page = len(result.listings) < settings.page_size or (
                result.total is not None and page * settings.page_size >= result.total
            )
            if last_page:
                break
    return seen


def _collect_details(
    session: Session, client: BAClient, refnrs: set[str], run: CollectorRun
) -> None:
    # Cache-Prinzip: Details nur für Anzeigen holen, die noch keine haben.
    todo = session.scalars(
        select(Job)
        .where(Job.refnr.in_(refnrs), Job.details_status.in_(("pending", "error")))
        .order_by(Job.refnr)
    ).all()
    for job in todo:
        try:
            details = client.details(job.refnr)
        except BAApiError as exc:
            job.details_status = "error"
            run.details_failed += 1
            logger.warning(
                "details failed", extra={"fields": {"refnr": job.refnr, "error": str(exc)}}
            )
        else:
            job.details_fetched_at = utcnow()
            if details is None:
                job.details_status = "not_found"
                run.details_missing += 1
            else:
                job.details = details
                job.description = description_from_details(details)
                job.details_status = "ok"
                run.details_ok += 1
        run.requests = client.requests_sent
        session.commit()


def run_collection(
    client: BAClient,
    settings: CollectorSettings,
    session_factory: Callable[[], Session] = SessionLocal,
) -> CollectorRun:
    with session_factory() as session:
        params = dataclasses.asdict(settings) | {"search_path": SEARCH_PATH}
        params["search_terms"] = list(settings.search_terms)
        run = CollectorRun(params=params)
        session.add(run)
        session.commit()
        try:
            seen = _collect_listings(session, client, settings, run)
            if settings.fetch_details:
                _collect_details(session, client, seen, run)
            run.status = "ok"
        except BAApiError as exc:
            session.rollback()
            run.status = "failed"
            run.error = str(exc)
            logger.error("collector failed", extra={"fields": {"error": str(exc)}})
        run.requests = client.requests_sent
        run.finished_at = utcnow()
        session.commit()
        logger.info(
            "collector finished",
            extra={
                "fields": {
                    c: getattr(run, c)
                    for c in (
                        "id",
                        "status",
                        "found",
                        "new",
                        "details_ok",
                        "details_missing",
                        "details_failed",
                        "requests",
                    )
                }
            },
        )
        return run


def probe(client: BAClient, term: str = "Python") -> bool:
    """Prüft Endpunkt, Header und Schema mit zwei kleinen Requests. Speichert nichts."""
    print(f"Suche: {SEARCH_PATH}?was={term}&size=3")
    try:
        page = client.search(was=term, size=3)
    except BAApiError as exc:
        print(f"FEHLER: {exc}")
        return False
    if not page.listings:
        print("FEHLER: Schema erkannt, aber 0 Treffer. Anderen Suchbegriff probieren.")
        return False
    first = page.listings[0]
    print(f"OK: {page.total} Treffer, Felder der ersten Anzeige: {sorted(first.raw)}")
    print(
        "Normalisiert:",
        json.dumps(
            {k: v for k, v in dataclasses.asdict(first).items() if k != "raw"},
            ensure_ascii=False,
            indent=2,
            default=str,
        ),
    )
    print(f"\nDetails: {first.refnr}")
    try:
        details = client.details(first.refnr)
    except BAApiError as exc:
        print(f"FEHLER: {exc}")
        return False
    if details is None:
        print("HINWEIS: 404 für diese Anzeige (bei externen Anzeigen normal).")
        return True
    desc = description_from_details(details)
    print(f"OK: Felder: {sorted(details)}")
    print(f"Beschreibung: {len(desc or '')} Zeichen")
    return desc is not None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="BA-Jobsuche → Datenbank")
    parser.add_argument("--probe", action="store_true", help="nur API prüfen, nichts speichern")
    parser.add_argument("--term", action="append", help="Suchbegriff (mehrfach möglich)")
    parser.add_argument("--location", help="Ort (leer = bundesweit)")
    parser.add_argument("--radius", type=int, help="Umkreis in km")
    parser.add_argument("--max-pages", type=int, help="Seiten pro Suchbegriff")
    parser.add_argument("--no-details", action="store_true", help="keine Detailtexte holen")
    args = parser.parse_args(argv)

    settings = CollectorSettings.from_env()
    overrides = {
        "search_terms": tuple(args.term) if args.term else None,
        "location": args.location,
        "radius_km": args.radius,
        "max_pages": args.max_pages,
        "fetch_details": False if args.no_details else None,
    }
    settings = dataclasses.replace(
        settings, **{k: v for k, v in overrides.items() if v is not None}
    )

    client = BAClient(pause_s=settings.pause_s)
    try:
        if args.probe:
            return 0 if probe(client) else 1
        configure_logging()
        # Für ein Lernprojekt reicht create_all. Bei Schemaänderungen später: Alembic.
        Base.metadata.create_all(engine)
        run = run_collection(client, settings)
        return 0 if run.status == "ok" else 1
    finally:
        client.close()


if __name__ == "__main__":
    sys.exit(main())
