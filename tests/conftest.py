import os

# Ohne gesetzte DATABASE_URL laufen die Tests gegen eine In-Memory-SQLite.
# In der CI-Pipeline zeigt sie auf ein echtes Postgres.
os.environ.setdefault("DATABASE_URL", "sqlite://")
# Kein separater Metrik-Server in Tests (sonst Portkonflikte bei jedem Testlauf).
os.environ.setdefault("METRICS_PORT", "0")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.db import Base, engine  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture
def clean_db():
    # Jeder Test startet mit leeren Tabellen, damit Tests sich nicht gegenseitig beeinflussen.
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)


@pytest.fixture
def client(clean_db):
    with TestClient(app) as c:
        yield c
