# syntax=docker/dockerfile:1

# ---- Stage 1: Abhängigkeiten installieren ----------------------------------
FROM python:3.13-slim AS builder

# uv als einzelne Binärdatei aus dem offiziellen Image übernehmen (gepinnt).
COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /app

# Erst nur die Abhängigkeitsdateien kopieren: Solange sich pyproject.toml und
# uv.lock nicht ändern, nimmt Docker diese Schicht aus dem Cache.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

# ---- Stage 2: schlankes Laufzeit-Image --------------------------------------
FROM python:3.13-slim

# Eigener Benutzer ohne Root-Rechte.
RUN groupadd --system app && useradd --system --gid app --no-create-home app

WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
COPY app ./app

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

# Die Pipeline übergibt hier den Git-Commit. /health zeigt ihn an.
# Bewusst weit unten: Ein neuer Wert macht nur die folgenden Schichten ungültig.
ARG APP_VERSION=dev
ENV APP_VERSION=$APP_VERSION

USER app
# 8000 = API (öffentlich), 9100 = /metrics (nur intern, für Prometheus)
EXPOSE 8000 9100

# Docker prüft regelmäßig selbst, ob die App gesund ist.
HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2)"

# Access-Log aus: Die App schreibt selbst strukturierte JSON-Logs pro Request.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
