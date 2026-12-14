from datetime import date

import pytest

from app.ba_client import BAApiError, encode_refnr, normalize_listing, parse_search_response
from tests.fake_ba import FakeBA, legacy_item, v6_item


def test_normalizes_v6_schema():
    job = normalize_listing(v6_item("10001-1-S"))
    assert job.refnr == "10001-1-S"
    assert job.title == "Data Engineer (m/w/d)"
    assert job.employer == "Beispiel GmbH"
    assert job.location == "Magdeburg"
    assert job.postal_code == "39104"
    assert job.published_on == date(2026, 12, 1)


def test_normalizes_documented_legacy_schema():
    job = normalize_listing(legacy_item("10000-2-S"))
    assert job.refnr == "10000-2-S"
    assert job.title == "Softwareentwickler (m/w/d)"
    assert job.employer == "Alt AG"
    assert (job.location, job.postal_code) == ("Berlin", "10115")
    assert job.published_on == date(2026, 11, 20)
    assert job.external_url == "https://example.com/job/1"


def test_unknown_schema_fails_loudly_instead_of_returning_nothing():
    with pytest.raises(BAApiError, match="Unbekanntes Antwortschema"):
        parse_search_response({"treffer": [{"id": 1}], "anzahl": 1})


def test_zero_hits_is_not_an_error():
    assert parse_search_response({"maxErgebnisse": "0"}).listings == []
    assert parse_search_response({"ergebnisliste": []}).listings == []


def test_listing_without_refnr_is_rejected():
    with pytest.raises(BAApiError, match="Referenznummer"):
        normalize_listing({"stellenangebotsTitel": "x"})


def test_refnr_is_base64_encoded_for_details():
    # Beispiel aus der bundesAPI-Doku
    assert encode_refnr("10001-1002716922-S") == "MTAwMDEtMTAwMjcxNjkyMi1T"


def test_search_sends_api_key_and_params():
    fake = FakeBA(pages={"Python": [[v6_item("A")]]})
    page = fake.client().search("Python", wo="Magdeburg", umkreis=100, veroeffentlichtseit=30)

    assert [j.refnr for j in page.listings] == ["A"]
    req = fake.requests[0]
    assert req.headers["X-API-Key"] == "jobboerse-jobsuche"
    assert req.url.params["wo"] == "Magdeburg"
    assert req.url.params["umkreis"] == "100"
    assert req.url.params["veroeffentlichtseit"] == "30"
    assert req.url.params["angebotsart"] == "1"


def test_without_location_no_radius_is_sent():
    fake = FakeBA(pages={"Python": [[v6_item("A")]]})
    fake.client().search("Python")
    assert "wo" not in fake.requests[0].url.params
    assert "umkreis" not in fake.requests[0].url.params


def test_retries_on_server_errors_then_succeeds():
    sleeps = []
    fake = FakeBA(pages={"Python": [[v6_item("A")]]}, fail_first=2)
    page = fake.client(sleep=sleeps.append).search("Python")
    assert len(page.listings) == 1
    assert len(fake.requests) == 3
    assert sleeps == [2.0, 4.0]  # exponentielles Backoff


def test_gives_up_after_max_attempts():
    fake = FakeBA(fail_first=10)
    with pytest.raises(BAApiError, match="HTTP 503"):
        fake.client(max_attempts=3).search("Python")
    assert len(fake.requests) == 3


def test_forbidden_is_reported_with_hint():
    fake = FakeBA(search_status=403)
    with pytest.raises(BAApiError, match="X-API-Key"):
        fake.client().search("Python")
    assert len(fake.requests) == 1  # 403 wird nicht wiederholt


def test_pause_between_requests():
    sleeps = []
    fake = FakeBA(pages={"Python": [[v6_item("A")]]})
    client = fake.client(pause_s=1.0, sleep=sleeps.append)
    client.search("Python")
    client.search("Python")
    assert len(sleeps) == 1 and 0 < sleeps[0] <= 1.0


def test_details_404_means_no_details():
    fake = FakeBA(details={"A": {"stellenangebotsBeschreibung": "Text"}})
    client = fake.client()
    assert client.details("A") == {"stellenangebotsBeschreibung": "Text"}
    assert client.details("B") is None
