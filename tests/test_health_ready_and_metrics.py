"""Deep readiness probe (`GET /api/v1/health/ready`) and Prometheus metrics (`GET /metrics`, zero PII)."""

from __future__ import annotations

import asyncio
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient

import app.main as main
from app.config import Settings
from app.platform.metrics import UNMATCHED_ROUTE, metrics_authorized, status_class
from app.platform.readiness import (
    DependencyDown,
    redis_check,
    redis_in_use,
    run_readiness,
    vault_check,
)

client = TestClient(main.app)


def run(coro):
    return asyncio.run(coro)


async def _ok() -> None:
    return None


async def _boom() -> None:
    raise ConnectionRefusedError("postgresql://exam:secret@db:5432/exam refused")  # must never leak


async def _hang() -> None:
    await asyncio.sleep(5)


# --- readiness ----------------------------------------------------------------------------------------------------


def test_readiness_all_up_and_skipped_dependencies():
    report = run(run_readiness({"database": _ok, "redis": None, "vault": _ok}))
    assert report.ready is True
    assert report.checks["redis"] == {"status": "skipped"}
    assert report.checks["database"]["status"] == "up" and "latency_ms" in report.checks["database"]
    assert report.as_json()["status"] == "ready"


def test_readiness_down_reports_only_the_exception_class():
    report = run(run_readiness({"database": _boom, "redis": _ok}))
    assert report.ready is False
    assert report.checks["database"]["error"] == "ConnectionRefusedError"
    assert "secret" not in str(report.as_json()), "no URL, host or password in the probe answer"
    assert report.as_json()["status"] == "not_ready"


def test_readiness_is_bounded_by_its_timeout():
    report = run(run_readiness({"vault": _hang}, timeout_seconds=0.05))
    assert report.checks["vault"]["status"] == "down" and report.checks["vault"]["error"] == "Timeout"
    assert report.checks["vault"]["latency_ms"] < 1000


@pytest.mark.parametrize(
    ("code", "up"), [(200, True), (429, True), (472, True), (473, True), (501, False), (503, False)]
)
def test_vault_ready_only_when_initialized_and_unsealed(code, up):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(code, json={"sealed": code == 503})

    check = vault_check("http://vault:8200/", client_factory=lambda: httpx.AsyncClient(
        transport=httpx.MockTransport(handler)))  # fmt: skip
    if up:
        run(check())
    else:
        with pytest.raises(DependencyDown):
            run(check())
    assert seen[0].url.path == "/v1/sys/health"
    assert "x-vault-token" not in {k.lower() for k in seen[0].headers}, "the probe never sends the Vault token"


def test_redis_check_against_a_closed_port_is_down():
    report = run(run_readiness({"redis": redis_check("redis://127.0.0.1:1/0")}, timeout_seconds=2))
    assert report.checks["redis"]["status"] == "down"


def _settings(**overrides) -> Settings:
    return Settings(_env_file=None, **overrides)


def test_redis_is_required_only_when_a_component_uses_it():
    assert redis_in_use(_settings(app_env="test")) is False
    assert redis_in_use(_settings(app_env="test", login_throttle_backend="redis")) is True
    assert redis_in_use(_settings(app_env="test", grading_lease_backend="redis")) is True
    prod = dict(app_env="production", secret_key="s" * 40, key_service_backend="env", pii_master_key="k",
                metrics_token="m" * 32)  # fmt: skip
    assert redis_in_use(_settings(**prod)) is True, "outside dev the defaults are Redis-backed"


def test_ready_endpoint_200_and_503(monkeypatch):
    monkeypatch.setattr(main, "default_checks", lambda settings, factory: {"database": _ok, "vault": None})
    ready = client.get("/api/v1/health/ready")
    assert ready.status_code == 200
    assert ready.json()["status"] == "ready" and ready.headers["cache-control"] == "no-store"

    monkeypatch.setattr(main, "default_checks", lambda settings, factory: {"database": _boom, "redis": _ok})
    down = client.get("/api/v1/health/ready")
    assert down.status_code == 503
    database = down.json()["checks"]["database"]
    assert (database["status"], database["error"]) == ("down", "ConnectionRefusedError")


def test_ready_endpoint_checks_the_real_database():
    """The test database of conftest is up; in test settings Redis and Vault are not used, so they are skipped."""
    response = client.get("/api/v1/health/ready")
    assert response.status_code == 200, response.text
    checks = response.json()["checks"]
    assert checks["database"]["status"] == "up"
    assert checks["vault"] == {"status": "skipped"}


def test_liveness_stays_dependency_free():
    assert client.get("/health").json() == {"status": "ok"}


# --- metrics ------------------------------------------------------------------------------------------------------


def test_metrics_authorization_is_a_constant_time_bearer_match():
    token = "t" * 40
    assert metrics_authorized(None, "") is True, "dev/test without a token"
    assert metrics_authorized(None, token) is False
    assert metrics_authorized("Basic " + token, token) is False
    assert metrics_authorized("Bearer wrong", token) is False
    assert metrics_authorized("Bearer " + token, token) is True
    assert metrics_authorized("bearer " + token, token) is True


def test_status_class():
    assert [status_class(c) for c in (200, 204, 409, 503, 42)] == ["2xx", "2xx", "4xx", "5xx", "other"]


def test_metrics_label_route_templates_never_concrete_paths_or_pii():
    attempt, qv = uuid.uuid4(), uuid.uuid4()
    client.post(f"/api/v1/attempts/{attempt}/submit")  # 401 without a token, but the route matched
    client.put(f"/api/v1/attempts/{attempt}/responses/{qv}", json={})
    client.get("/khong-ton-tai/hoc.sinh@example.com/0912345678")
    body = client.get("/metrics").text

    assert 'route="/api/v1/attempts/{attempt_id}/submit"' in body
    assert 'ulp_exam_submit_total{status_class="4xx"}' in body
    assert (
        'ulp_autosave_requests_total{status_class="4xx"}' in body
        or 'ulp_autosave_requests_total{status_class="4' in body
    )
    assert "ulp_autosave_in_flight" in body and "ulp_http_request_duration_seconds_bucket" in body
    assert f'route="{UNMATCHED_ROUTE}"' in body
    for leaked in (str(attempt), str(qv), "example.com", "0912345678", "hoc.sinh"):
        assert leaked not in body, leaked
    assert 'route="/metrics"' not in body, "the scrape itself is not measured"


def test_metrics_require_the_token_when_configured(monkeypatch):
    token = "x" * 48
    monkeypatch.setattr(main.settings, "metrics_token", token)
    assert client.get("/metrics").status_code == 401
    assert client.get("/metrics", headers={"Authorization": "Bearer nope"}).status_code == 401
    ok = client.get("/metrics", headers={"Authorization": f"Bearer {token}"})
    assert ok.status_code == 200 and ok.headers["content-type"].startswith("text/plain")
    assert "ulp_http_requests_total" in ok.text


def test_probes_are_not_rate_limited_by_the_edge():
    from app.platform.edge import EXEMPT_EXACT_PATHS

    assert {"/api/v1/health/ready", "/metrics"} <= EXEMPT_EXACT_PATHS


# --- several uvicorn workers (PROMETHEUS_MULTIPROC_DIR, docker-compose.pilot.yml) ----------------------------------

_WORKER = """
import sys
from app.platform import metrics
metrics.SUBMIT_TOTAL.labels(status_class="2xx").inc(int(sys.argv[1]))
metrics.AUTOSAVE_IN_FLIGHT.inc(1)
"""


def test_multiprocess_scrape_sums_every_worker(tmp_path):
    """Two worker processes write into the shared directory; one scrape sees the sum of both."""
    import os
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    env = {**os.environ, "PROMETHEUS_MULTIPROC_DIR": str(tmp_path), "PYTHONPATH": str(root)}
    for count in ("2", "3"):
        subprocess.run([sys.executable, "-c", _WORKER, count], env=env, cwd=root, check=True, timeout=60)
    assert len(list(tmp_path.glob("*.db"))) >= 2, "each worker writes its own files"

    scrape = (
        "from app.platform.metrics import render_metrics\n"
        "import sys; sys.stdout.write(render_metrics()[0].decode())"
    )
    body = subprocess.run(
        [sys.executable, "-c", scrape], env=env, cwd=root, check=True, timeout=60, capture_output=True, text=True
    ).stdout
    assert 'ulp_exam_submit_total{status_class="2xx"} 5.0' in body
    import re

    kept = [float(v) for v in re.findall(r"^ulp_autosave_in_flight (\S+)$", body, flags=re.M)]
    assert sum(kept) == 0, "livesum: the in-flight count of an exited worker is not kept"


def test_pilot_compose_aggregates_metrics_over_its_workers():
    from tests.test_settings_production_guard import _compose

    app = _compose("docker-compose.pilot.yml")["services"]["app"]
    assert "--workers" in app["command"]
    assert app["environment"]["PROMETHEUS_MULTIPROC_DIR"] == "/tmp/prometheus"
    assert any(mount.startswith("/tmp/prometheus") for mount in app["tmpfs"]), "fresh on every start"
    assert app["environment"]["METRICS_TOKEN"].startswith("${METRICS_TOKEN:?")
