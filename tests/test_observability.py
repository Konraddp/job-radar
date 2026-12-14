from prometheus_client import REGISTRY


def sample(name, **labels):
    return REGISTRY.get_sample_value(name, labels) or 0.0


def test_metrics_are_not_served_on_the_api_port(client):
    # Öffentlich ist nur der API-Port. /metrics gibt es dort nicht (Issue #6).
    assert client.get("/metrics").status_code == 404


def test_metrics_server_runs_on_a_separate_port():
    import socket
    import urllib.request

    from app.observability import start_metrics_server

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    server = start_metrics_server(port)
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics", timeout=5) as r:
            body = r.read().decode()
        assert r.status == 200
        assert "http_requests_total" in body
        assert "job_radar_build_info" in body
    finally:
        server.shutdown()
        server.server_close()


def test_metrics_server_can_be_disabled():
    from app.observability import start_metrics_server

    assert start_metrics_server(0) is None


def test_requests_are_counted_by_route_template_not_raw_path(client):
    labels = {"method": "GET", "route": "/jobs/{refnr}", "status": "404"}
    before = sample("http_requests_total", **labels)

    client.get("/jobs/4711")
    client.get("/jobs/4712")

    # Beide IDs landen in derselben Zeitreihe: keine Cardinality Explosion.
    assert sample("http_requests_total", **labels) == before + 2
    assert sample("http_requests_total", method="GET", route="/jobs/4711", status="404") == 0


def test_latency_is_recorded(client):
    labels = {"method": "GET", "route": "/health"}
    before = sample("http_request_duration_seconds_count", **labels)
    client.get("/health")
    assert sample("http_request_duration_seconds_count", **labels) == before + 1


def test_request_id_is_generated_or_passed_through(client):
    generated = client.get("/health").headers["x-request-id"]
    assert len(generated) == 32

    passed = client.get("/health", headers={"X-Request-ID": "abc-123"}).headers["x-request-id"]
    assert passed == "abc-123"


def test_requests_are_logged_as_json(client, capsys):
    import json

    client.get("/jobs/999", headers={"X-Request-ID": "log-test"})
    out = capsys.readouterr().out
    lines = [json.loads(line) for line in out.splitlines() if line.startswith("{")]
    entry = next(e for e in lines if e.get("request_id") == "log-test")
    assert entry["route"] == "/jobs/{refnr}"
    assert entry["status"] == 404
    assert entry["level"] == "INFO"
    assert isinstance(entry["duration_ms"], float)


def test_uvicorn_logs_are_json(client, capsys):
    import json
    import logging

    logging.getLogger("uvicorn.error").info("Started server process [%d]", 42)
    line = capsys.readouterr().out.strip().splitlines()[-1]
    entry = json.loads(line)
    assert entry["logger"] == "uvicorn.error"
    assert entry["msg"] == "Started server process [42]"
