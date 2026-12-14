"""Datenbankanbindung. Welche Datenbank genutzt wird, entscheidet allein DATABASE_URL."""

import os
from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import JSON, Date, DateTime, Integer, String, Text, create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker
from sqlalchemy.pool import StaticPool

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./dev.db")

# In Postgres JSONB (abfragbar, indexierbar), in SQLite (Tests) einfaches JSON.
JsonType = JSON().with_variant(JSONB(), "postgresql")


def _make_engine(url: str) -> Engine:
    if url.startswith("sqlite"):
        kwargs: dict = {"connect_args": {"check_same_thread": False}}
        if url in ("sqlite://", "sqlite:///:memory:"):
            # In-Memory-DB (Tests): alle Verbindungen teilen sich dieselbe DB.
            kwargs["poolclass"] = StaticPool
        return create_engine(url, **kwargs)
    # pool_pre_ping: tote Verbindungen (z. B. nach DB-Neustart) erkennen statt Fehler werfen.
    return create_engine(url, pool_pre_ping=True)


engine = _make_engine(DATABASE_URL)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class Job(Base):
    """Eine Stellenanzeige. Schlüssel = Referenznummer der BA: mehrfach gefunden = ein Eintrag."""

    __tablename__ = "jobs"

    refnr: Mapped[str] = mapped_column(String(64), primary_key=True)
    title: Mapped[str] = mapped_column(String(500))
    employer: Mapped[str | None] = mapped_column(String(300), index=True)
    location: Mapped[str | None] = mapped_column(String(200))
    postal_code: Mapped[str | None] = mapped_column(String(10))
    published_on: Mapped[date | None] = mapped_column(Date, index=True)
    external_url: Mapped[str | None] = mapped_column(String(2000))
    search_terms: Mapped[list[str]] = mapped_column(JsonType, default=list)
    # Rohdaten unverändert: Schemaänderungen der BA kosten keine Daten, Analysen später möglich.
    raw: Mapped[dict[str, Any]] = mapped_column(JsonType)
    details: Mapped[dict[str, Any] | None] = mapped_column(JsonType)
    description: Mapped[str | None] = mapped_column(Text)
    # pending | ok | not_found | error
    details_status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    details_fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class CollectorRun(Base):
    """Protokoll jedes Sammel-Laufs: was wurde gesucht, was kam heraus, wie viele Requests."""

    __tablename__ = "collector_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(20), default="running")  # running | ok | failed
    params: Mapped[dict[str, Any]] = mapped_column(JsonType)
    found: Mapped[int] = mapped_column(Integer, default=0)
    new: Mapped[int] = mapped_column(Integer, default=0)
    details_ok: Mapped[int] = mapped_column(Integer, default=0)
    details_missing: Mapped[int] = mapped_column(Integer, default=0)
    details_failed: Mapped[int] = mapped_column(Integer, default=0)
    requests: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)


def get_session() -> Iterator[Session]:
    with SessionLocal() as session:
        yield session
