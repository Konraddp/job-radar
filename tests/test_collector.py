from sqlalchemy import select

from app.collector import probe, run_collection
from app.config import CollectorSettings, split_terms
from app.db import CollectorRun, Job, SessionLocal
from tests.fake_ba import FakeBA, legacy_item, v6_item


def settings(**kw):
    base = dict(search_terms=("Python",), page_size=2, max_pages=3, pause_s=0)
    return CollectorSettings(**(base | kw))


def jobs():
    with SessionLocal() as s:
        return {j.refnr: j for j in s.scalars(select(Job))}


def test_collects_all_pages_and_details(clean_db):
    fake = FakeBA(
        pages={"Python": [[v6_item("A"), v6_item("B")], [v6_item("C")]]},
        details={"A": {"stellenangebotsBeschreibung": "Wir suchen..."}},
    )
    run = run_collection(fake.client(), settings())

    assert run.status == "ok"
    assert (run.found, run.new) == (3, 3)
    assert (run.details_ok, run.details_missing) == (1, 2)
    stored = jobs()
    assert stored["A"].description == "Wir suchen..."
    assert stored["A"].details_status == "ok"
    assert stored["B"].details_status == "not_found"
    assert stored["A"].raw["referenznummer"] == "A"  # Rohdaten bleiben erhalten


def test_stops_paging_on_short_page(clean_db):
    fake = FakeBA(pages={"Python": [[v6_item("A")]]})
    run_collection(fake.client(), settings(fetch_details=False))
    assert len(fake.requests) == 1


def test_respects_max_pages(clean_db):
    pages = [[v6_item(f"{p}{i}") for i in range(2)] for p in "abcde"]
    fake = FakeBA(pages={"Python": pages})
    run = run_collection(fake.client(), settings(max_pages=2, fetch_details=False))
    assert run.found == 4
    assert len(fake.requests) == 2


def test_second_run_updates_instead_of_duplicating_and_skips_known_details(clean_db):
    fake = FakeBA(
        pages={"Python": [[v6_item("A")]], "Data Engineer": [[v6_item("A"), legacy_item("L")]]},
        details={"A": {"stellenangebotsBeschreibung": "x"}},
    )
    first = run_collection(fake.client(), settings())
    before = jobs()["A"].last_seen
    n_requests = len(fake.requests)

    second = run_collection(fake.client(), settings(search_terms=("Python", "Data Engineer")))

    assert (first.new, second.new) == (1, 1)  # nur L ist neu
    stored = jobs()
    assert len(stored) == 2
    assert stored["A"].search_terms == ["Python", "Data Engineer"]
    assert stored["A"].last_seen >= before
    detail_paths = [r.url.path for r in fake.requests[n_requests:] if "jobdetails" in r.url.path]
    assert len(detail_paths) == 1  # nur L, A ist schon im Cache


def test_failed_details_are_retried_next_run(clean_db):
    fake = FakeBA(
        pages={"Python": [[v6_item("A")]]},
        details={"A": {"stellenbeschreibung": "y"}},
        detail_failures=1,
    )
    first = run_collection(fake.client(max_attempts=1), settings())
    assert first.status == "ok"  # ein fehlendes Detail bricht den Lauf nicht ab
    assert first.details_failed == 1
    assert jobs()["A"].details_status == "error"

    second = run_collection(fake.client(), settings())
    assert second.details_ok == 1
    assert jobs()["A"].description == "y"


def test_api_error_marks_run_failed_and_keeps_protocol(clean_db):
    run = run_collection(FakeBA(search_status=403).client(), settings())
    assert run.status == "failed"
    assert "403" in run.error
    with SessionLocal() as s:
        stored = s.scalars(select(CollectorRun)).one()
        assert stored.status == "failed"
        assert stored.finished_at is not None
        assert stored.params["search_terms"] == ["Python"]


def test_probe_reports_ok(capsys):
    fake = FakeBA(
        pages={"Python": [[v6_item("A")]]}, details={"A": {"stellenangebotsBeschreibung": "t"}}
    )
    assert probe(fake.client()) is True
    out = capsys.readouterr().out
    assert "referenznummer" in out and "Beschreibung: 1 Zeichen" in out


def test_probe_reports_forbidden(capsys):
    assert probe(FakeBA(search_status=403).client()) is False
    assert "403" in capsys.readouterr().out


def test_settings_from_env(monkeypatch):
    monkeypatch.setenv("SEARCH_TERMS", "Data Engineer; KI-Entwickler ;;")
    monkeypatch.setenv("SEARCH_LOCATION", "Magdeburg")
    monkeypatch.setenv("BA_FETCH_DETAILS", "false")
    s = CollectorSettings.from_env()
    assert s.search_terms == ("Data Engineer", "KI-Entwickler")
    assert s.location == "Magdeburg"
    assert s.fetch_details is False
    assert split_terms("") == []
