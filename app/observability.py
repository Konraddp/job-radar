"""Observability: Prometheus-Metriken und strukturierte JSON-Logs pro Request."""

import json
import logging
import sys
import time
import uuid
from datetime import UTC, datetime

from fastapi import FastAPI, Request
from prometheus_client import Counter, Gauge, Histogram, start_http_server

# --- Metriken ---------------------------------------------------------------
# Labels bewusst klein halten: "route" ist die Vorlage (/jobs/{refnr}),
# nicht der echte Pfad. Sonst entstünde pro ID eine eigene Zeitreihe
# ("Cardinality Explosion"), und Prometheus würde langsam und speicherhungrig.
HTTP_REQUESTS = Counter(
    "http_requests_total",
    "Anzahl HTTP-Requests",
    ["method", "route", "status"],
)
HTTP_DURATION = Histogram(
    "http_request_duration_seconds",
    "Antwortzeit der HTTP-Requests",
    ["method", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5),
)
BUILD_INFO = Gauge(
    "job_radar_build_info",
    "Laufende Version (Wert immer 1, Version steht im Label)",
    ["version"],
)

# --- Logging ----------------------------------------------------------------
logger = logging.getLogger("job_radar")


class JsonFormatter(logging.Formatter):
    """Eine JSON-Zeile pro Log-Eintrag: maschinenlesbar für Loki, CloudWatch, ELK & Co."""

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        entry.update(getattr(record, "fields", {}))
        if record.exc_info:
            entry["exc"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False)


class _StdoutHandler(logging.StreamHandler):
    """Schreibt immer ins *aktuelle* sys.stdout (wichtig, wenn es umgeleitet wird, z. B. Tests)."""

    @property
    def stream(self):
        return sys.stdout

    @stream.setter
    def stream(self, _value):
        pass


# uvicorn richtet beim Start eigene Text-Logger ein. Die App wird erst danach importiert,
# deshalb können wir sie hier auf JSON umstellen ("uvicorn.access" ist per --no-access-log aus).
UVICORN_LOGGERS = ("uvicorn", "uvicorn.error")


def configure_logging() -> None:
    # Container-Prinzip: Logs gehen nach stdout, nicht in Dateien. Docker/Plattform sammelt sie ein.
    handler = _StdoutHandler()
    handler.setFormatter(JsonFormatter())
    for name in ("job_radar", *UVICORN_LOGGERS):
        log = logging.getLogger(name)
        log.handlers[:] = [handler]
        log.setLevel(logging.INFO)
        log.propagate = False


def _route_template(request: Request) -> str:
    route = request.scope.get("route")
    return getattr(route, "path", "unmatched")


def setup_observability(app: FastAPI, version: str) -> None:
    configure_logging()
    BUILD_INFO.labels(version=version).set(1)

    @app.middleware("http")
    async def observe(request: Request, call_next):
        # Request-ID übernehmen oder erzeugen: verbindet Log-Zeilen über Dienste hinweg.
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex
        start = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            response.headers["X-Request-ID"] = request_id
            return response
        except Exception:
            logger.exception("unhandled error", extra={"fields": {"request_id": request_id}})
            raise
        finally:
            duration = time.perf_counter() - start
            route = _route_template(request)
            HTTP_REQUESTS.labels(request.method, route, str(status)).inc()
            HTTP_DURATION.labels(request.method, route).observe(duration)
            logger.info(
                "request",
                extra={
                    "fields": {
                        "request_id": request_id,
                        "method": request.method,
                        "path": request.url.path,
                        "route": route,
                        "status": status,
                        "duration_ms": round(duration * 1000, 1),
                    }
                },
            )


def start_metrics_server(port: int):
    """Startet /metrics auf einem eigenen Port, getrennt von der API.

    Prometheus erreicht den Port im internen Netz (Docker-Netz bzw. VPC). Nach außen wird nur der
    API-Port freigegeben, so sind Metriken nicht öffentlich. port=0 schaltet den Server ab (Tests).
    """
    if port == 0:
        return None
    server, _thread = start_http_server(port)
    logger.info("metrics server started", extra={"fields": {"metrics_port": port}})
    return server
