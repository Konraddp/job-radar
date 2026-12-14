"""job-radar API. Schritt 1: Gesundheit, Statistik und Lesezugriff auf gesammelte Anzeigen."""

import os
from contextlib import asynccontextmanager
from datetime import date, datetime
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.db import Base, CollectorRun, Job, engine, get_session
from app.observability import setup_observability, start_metrics_server

APP_VERSION = os.getenv("APP_VERSION", "dev")
# Eigener Port für /metrics, wird nicht veröffentlicht. 0 = aus.
METRICS_PORT = int(os.getenv("METRICS_PORT", "9100"))


@asynccontextmanager
async def lifespan(_: FastAPI):
    Base.metadata.create_all(engine)
    metrics_server = start_metrics_server(METRICS_PORT)
    yield
    if metrics_server is not None:
        metrics_server.shutdown()
        metrics_server.server_close()


app = FastAPI(title="job-radar", version=APP_VERSION, lifespan=lifespan)
setup_observability(app, APP_VERSION)
SessionDep = Annotated[Session, Depends(get_session)]


class JobOut(BaseModel):
    refnr: str
    title: str
    employer: str | None
    location: str | None
    published_on: date | None
    search_terms: list[str]
    details_status: str


class JobDetailOut(JobOut):
    external_url: str | None
    description: str | None


class RunOut(BaseModel):
    id: int
    started_at: datetime
    finished_at: datetime | None
    status: str
    found: int
    new: int
    details_ok: int
    details_missing: int
    details_failed: int
    requests: int
    error: str | None


class Stats(BaseModel):
    jobs: int
    with_description: int
    by_search_term: dict[str, int]
    last_run: RunOut | None


@app.get("/health")
def health(session: SessionDep):
    """Für Healthchecks und Deployment: läuft die App, erreicht sie die DB?"""
    try:
        session.execute(text("SELECT 1"))
    except SQLAlchemyError:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"status": "error", "database": "unreachable", "version": APP_VERSION},
        )
    return {"status": "ok", "database": "ok", "version": APP_VERSION}


@app.get("/stats", response_model=Stats)
def stats(session: SessionDep):
    total = session.scalar(select(func.count()).select_from(Job)) or 0
    with_desc = session.scalar(select(func.count()).where(Job.description.is_not(None))) or 0
    by_term: dict[str, int] = {}
    for terms in session.scalars(select(Job.search_terms)):
        for term in terms or []:
            by_term[term] = by_term.get(term, 0) + 1
    last_run = session.scalars(select(CollectorRun).order_by(CollectorRun.id.desc())).first()
    return Stats(
        jobs=total,
        with_description=with_desc,
        by_search_term=dict(sorted(by_term.items())),
        last_run=RunOut.model_validate(last_run, from_attributes=True) if last_run else None,
    )


@app.get("/jobs", response_model=list[JobOut])
def list_jobs(
    session: SessionDep,
    q: Annotated[str | None, Query(max_length=100, description="Suche im Titel")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
):
    stmt = select(Job).order_by(Job.published_on.desc().nulls_last(), Job.refnr).limit(limit)
    if q:
        stmt = stmt.where(Job.title.ilike(f"%{q}%"))
    return [JobOut.model_validate(j, from_attributes=True) for j in session.scalars(stmt)]


@app.get("/jobs/{refnr}", response_model=JobDetailOut)
def get_job(refnr: str, session: SessionDep):
    job = session.get(Job, refnr)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return JobDetailOut.model_validate(job, from_attributes=True)
