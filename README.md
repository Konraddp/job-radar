# job-radar

[![CI](https://github.com/Konraddp/job-radar/actions/workflows/ci.yml/badge.svg)](https://github.com/Konraddp/job-radar/actions/workflows/ci.yml)

Job market radar built for my own job search: it collects job ads from the German Federal
Employment Agency (Bundesagentur für Arbeit), and will analyse them with a small multi-agent system
on Microsoft Foundry (skills, fit against my profile, company briefings).

**Status:** step 1 of 7 – the collector (BA job search → Postgres) and the project skeleton are done.
The agents are next (see [issues](https://github.com/Konraddp/job-radar/issues)).

## Idea: code collects, agents judge

```mermaid
flowchart LR
    BA[BA job search API] -->|collector, plain Python| DB[(Postgres<br/>raw JSON + details)]
    DB --> A[Analyst agent<br/>skills, seniority]
    DB --> R[Researcher agent<br/>company briefing, web search]
    A --> C[Coach agent<br/>fit vs. profile]
    R --> C
    C --> UI[Dashboard]
```

Fetching, storing and merging data is ordinary, testable code. Agents are used only where judgement
is needed (reading free text, weighing sources). That keeps cost and failure modes small.

## Quick start

```bash
cp .env.example .env
docker compose up -d --build --wait
docker compose run --rm api python -m app.collector --probe
docker compose run --rm api python -m app.collector
curl -s 127.0.0.1:8001/stats
```

| Endpoint | Purpose |
|---|---|
| `GET /health` | (API on host port 8001) app + DB reachable, running version (Git commit) |
| `GET /stats` | number of ads, ads with description, per search term, last collector run |
| `GET /jobs?q=&limit=` | collected ads (newest first) |
| `GET /jobs/{refnr}` | one ad incl. description |
| `:9101/metrics` | Prometheus metrics (container port 9100, internal; host port 9101 locally only) |

## Collector

- Search terms, location, radius and age come from environment variables (`.env.example`).
- Upsert by the BA reference number: an ad found by several search terms is stored once, with all
  terms that found it.
- Raw JSON is stored unchanged (JSONB). If the BA changes its schema again, no data is lost.
- Details (full description) are fetched once per ad and cached; ads without details (external ads,
  HTTP 404) are marked `not_found`, failed requests `error` and retried on the next run.
- Every run is logged in `collector_runs` (parameters, hits, new ads, requests, error).
- Gentle on the API: 1 s pause between requests, retries with exponential backoff on 429/5xx,
  no retry on 403. `--probe` checks endpoint, header and schema with two requests.

## First run (14 Dec 2026)

| Metric | Value |
|---|---|
| Search terms | 5 (Softwareentwickler, Data Engineer, Python, Machine Learning, KI), nationwide, last 30 days |
| Ads stored | 492 (500 hits, only 8 found by more than one term) |
| Ads with full description | 492 (100 %) |
| Requests to the BA API | 502, about 8 minutes with a 1 s pause |

What the data already shows:

- The BA keyword search is fuzzy: "Python" and "Data Engineer" overlapped in almost no ads.
- A sample of 25 "KI" hits had KI in every title, but only about half were technical roles; the rest
  were management, marketing, sales or student jobs. Keyword search finds the topic, not the role
  or seniority. That is the analyst agent's job, and the keyword search is its baseline.
- Besides free text, the API returns structured fields (salary range, full/part time, contract
  length, temporary agency work). These will be read by code, not by an LLM: cheaper and testable.

## Known limits

- Unofficial API: endpoint and schema can change without notice (it already did, see below).
- The collector runs on demand (`docker compose run`), there is no scheduler yet.
- Tables are created with `create_all`; schema changes will need migrations (Alembic) later.
- Single user, local only. No public demo.

## Data source

The BA job search API is not official; it is documented by the community project
[bundesAPI/jobsuche-api](https://github.com/bundesAPI/jobsuche-api). The live API differs from that
documentation (search moved to `/pc/v6/jobs`, field names changed, see bundesAPI issue #69), so the
client accepts both schemas and fails loudly on an unknown one instead of silently storing nothing.
Fine for a personal project; a commercial product would have to clarify usage rights first.

## Development

```bash
uv sync
uv run ruff check . && uv run ruff format --check .
uv run pytest
```

Tests run against in-memory SQLite locally and against Postgres 17 in CI. The BA API is replaced by a
fake transport in tests: no network, deterministic.
