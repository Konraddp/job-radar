from app.collector import run_collection
from app.config import CollectorSettings
from tests.fake_ba import FakeBA, v6_item


def collect():
    fake = FakeBA(
        pages={
            "Python": [
                [v6_item("A", title="Python Developer"), v6_item("B", title="Data Engineer")]
            ]
        },
        details={"A": {"stellenangebotsBeschreibung": "Beschreibung A"}},
    )
    run_collection(fake.client(), CollectorSettings(search_terms=("Python",), pause_s=0))


def test_health_reports_version_and_db(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "database": "ok", "version": "dev"}


def test_stats_on_empty_db(client):
    assert client.get("/stats").json() == {
        "jobs": 0,
        "with_description": 0,
        "by_search_term": {},
        "last_run": None,
    }


def test_stats_after_collection(client):
    collect()
    body = client.get("/stats").json()
    assert body["jobs"] == 2
    assert body["with_description"] == 1
    assert body["by_search_term"] == {"Python": 2}
    assert body["last_run"]["status"] == "ok"
    assert body["last_run"]["requests"] == 3


def test_list_and_filter_jobs(client):
    collect()
    assert len(client.get("/jobs").json()) == 2
    hits = client.get("/jobs", params={"q": "python"}).json()
    assert [j["refnr"] for j in hits] == ["A"]


def test_job_detail(client):
    collect()
    assert client.get("/jobs/A").json()["description"] == "Beschreibung A"
    assert client.get("/jobs/unknown").status_code == 404
