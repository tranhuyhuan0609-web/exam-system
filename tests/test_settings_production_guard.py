"""Start-up guard of `app.config.Settings` in staging / production: every dangerous setting fails closed.

Covered: CLAMAV_MODE=disabled, default / weak secrets (SECRET_KEY, S3 secret), in-memory PII keys and durable PII
backends without their secret, wildcard or plain-HTTP CORS origins, a missing METRICS_TOKEN, malformed TRUSTED_PROXIES,
and the same values staying allowed in dev/test.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.config import Settings

SAFE_PROD = {
    "secret_key": "s" * 48,
    "clamav_mode": "clamd",
    "key_service_backend": "env",
    "pii_master_key": "bWFzdGVyLWtleS1vZi0zMi1yYW5kb20tYnl0ZXMhIQ==",
    "metrics_token": "m" * 32,
}
NON_DEV = ("production", "staging", "prod", "pilot")


def _settings(**values) -> Settings:
    return Settings(_env_file=None, **values)


@pytest.mark.parametrize("env", NON_DEV)
def test_safe_configuration_starts(env):
    settings = _settings(app_env=env, **SAFE_PROD)
    assert settings.session_https_only is True, "forced on outside dev"
    assert settings.cors_origin_list == ()


@pytest.mark.parametrize("env", NON_DEV)
@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"clamav_mode": "disabled"}, "CLAMAV_MODE"),
        ({"secret_key": "change-me"}, "secret_key"),
        ({"secret_key": ""}, "secret_key"),
        ({"key_service_backend": "memory"}, "KEY_SERVICE_BACKEND=memory"),
        ({"key_service_backend": "vault", "vault_token": ""}, "VAULT_TOKEN"),
        ({"key_service_backend": "env", "pii_master_key": ""}, "PII_MASTER_KEY"),
        ({"storage_backend": "s3", "s3_secret_key": "rustfsadmin"}, "s3_secret_key"),
        ({"storage_backend": "s3", "s3_secret_key": "minioadmin"}, "s3_secret_key"),
        ({"cors_allowed_origins": "*"}, "CORS_ALLOWED_ORIGINS"),
        ({"cors_allowed_origins": "https://app.example.vn,*"}, "CORS_ALLOWED_ORIGINS"),
        ({"cors_allowed_origins": "http://app.example.vn"}, "CORS_ALLOWED_ORIGINS"),
        ({"metrics_token": ""}, "METRICS_TOKEN"),
        ({"metrics_token": "short"}, "METRICS_TOKEN"),
    ],
)
def test_dangerous_configuration_refuses_to_start(env, override, message):
    with pytest.raises(ValidationError, match=message):
        _settings(app_env=env, **{**SAFE_PROD, **override})


@pytest.mark.parametrize(
    "value",
    ["https://app.example.vn/path", "app.example.vn", "ftp://app.example.vn", " , "],
)
def test_malformed_cors_origin_refuses_to_start_everywhere(value):
    if not value.strip(" ,"):
        assert _settings(app_env="test", cors_allowed_origins=value).cors_origin_list == ()
        return
    with pytest.raises(ValidationError, match="CORS_ALLOWED_ORIGINS"):
        _settings(app_env="test", cors_allowed_origins=value)


def test_explicit_https_origins_are_normalised():
    settings = _settings(
        app_env="production", **SAFE_PROD, cors_allowed_origins="https://App.Example.vn/, https://admin.example.vn"
    )
    assert settings.cors_origin_list == ("https://app.example.vn", "https://admin.example.vn")


@pytest.mark.parametrize("value", ["10.0.0.0/33", "not-an-ip", "*"])
def test_malformed_trusted_proxies_refuse_to_start(value):
    with pytest.raises(ValidationError):
        _settings(app_env="test", trusted_proxies=value)


def test_dev_keeps_its_conveniences():
    settings = _settings(
        app_env="dev",
        clamav_mode="disabled",
        key_service_backend="memory",
        cors_allowed_origins="http://localhost:3000",
    )
    assert settings.metrics_token == "" and settings.cors_origin_list == ("http://localhost:3000",)


def test_unknown_backend_names_are_refused():
    with pytest.raises(ValidationError, match="grading_lease_backend"):
        _settings(app_env="test", grading_lease_backend="etcd")


def test_cors_middleware_is_absent_by_default():
    from fastapi.testclient import TestClient

    from app.main import app

    response = TestClient(app).options(
        "/api/v1/health/ready",
        headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"},
    )
    assert "access-control-allow-origin" not in {k.lower() for k in response.headers}


# --- the staging / pilot compose contract (read-only: no frontend file is touched) ----------------------------------


def _compose(name: str) -> dict:
    from pathlib import Path

    import yaml

    class _Loader(yaml.SafeLoader):
        pass

    # Compose-only tags (`!override`, `!reset`) keep their plain value
    _Loader.add_multi_constructor("!", lambda loader, suffix, node: loader.construct_scalar(node))
    return yaml.load((Path(__file__).resolve().parents[1] / name).read_text(encoding="utf-8"), Loader=_Loader)


def test_staging_compose_fails_closed_and_builds_the_frontend_without_demo_data():
    staging = _compose("docker-compose.staging.yml")
    env = staging["x-staging-env"]
    assert (env["APP_ENV"], env["CLAMAV_MODE"]) == ("staging", "clamd")
    assert env["TRUSTED_PROXIES"], "the proxy CIDR is always set"
    assert staging["services"]["frontend"]["environment"]["NEXT_PUBLIC_ALLOW_DEMO_FALLBACK"] == "false"


def test_pilot_compose_requires_every_production_secret():
    env = _compose("docker-compose.pilot.yml")["x-app-env"]
    assert env["APP_ENV"] == "production"
    for name in ("SECRET_KEY", "PII_MASTER_KEY", "METRICS_TOKEN"):
        assert env[name].startswith(f"${{{name}:?"), f"{name} must be required by Compose, not defaulted"
