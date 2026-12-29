from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from app.config import env_value, load_settings

DEFAULT_CHECKS = [
    {
        "id": "health",
        "name": "Health",
        "category": "service",
        "type": "http",
        "url": "https://example.test/health",
    }
]


def write_config(
    base: Path,
    app_data: dict[str, Any],
    checks: list[dict[str, Any]] | None = None,
):
    app_path = base / "app.json"
    checks_path = base / "checks.yaml"
    app_path.write_text(json.dumps(app_data, ensure_ascii=False), encoding="utf-8")
    checks_path.write_text(yaml.safe_dump({"checks": checks or DEFAULT_CHECKS}), encoding="utf-8")
    return load_settings(app_path, checks_path)


def test_config_parses_and_exposes_safe_view(settings_factory):
    settings = settings_factory()
    assert settings.timezone == "Asia/Shanghai"
    assert settings.checks[0]["id"] == "health"
    assert settings.public_view()["checks"][0]["url"].startswith("https://")


def test_config_rejects_duplicate_ids(tmp_path):
    app = {"app": {}, "storage": {"database_url": "sqlite://"}}
    checks = {
        "checks": [
            {"id": "x", "name": "a", "category": "service", "type": "tcp"},
            {"id": "x", "name": "b", "category": "service", "type": "tcp"},
        ]
    }
    (tmp_path / "app.json").write_text(json.dumps(app), encoding="utf-8")
    (tmp_path / "checks.yaml").write_text(yaml.safe_dump(checks), encoding="utf-8")
    with pytest.raises(ValueError, match="重复检查项"):
        load_settings(tmp_path / "app.json", tmp_path / "checks.yaml")


def test_config_reads_monitoring_with_top_level_priority(tmp_path):
    base = {"app": {"timezone": "UTC"}, "storage": {"database_url": "sqlite://"}}
    settings = write_config(
        tmp_path,
        {
            **base,
            "app": {"timezone": "UTC", "monitoring": {"retention_days": 99}},
            "monitoring": {"retention_days": 7, "trend_days": 14},
        },
    )
    assert settings.monitoring == {"retention_days": 7, "trend_days": 14}
    assert "monitoring" not in settings.public_view()

    settings = write_config(
        tmp_path, {**base, "app": {"timezone": "UTC", "monitoring": {"retention_days": 14}}}
    )
    assert settings.monitoring == {"retention_days": 14}

    settings = write_config(tmp_path, {**base, "monitoring": "invalid"})
    assert settings.monitoring == {}

    settings = write_config(tmp_path, base)
    assert settings.monitoring == {}


def test_public_view_redacts_nested_secrets_without_mutating_settings(tmp_path):
    app_data = {
        "app": {
            "name": "巡检",
            "integration": {
                "api_key": "app-api-secret",
                "base_url": "https://api.example.test",
            },
        },
        "storage": {
            "database_url": "postgresql://inspector:db-pass@db.local/inspector?sslmode=disable"
        },
        "scheduler": {
            "enabled": True,
            "webhook": "https://hooks.example.test/notify?token=hook-token",
        },
        "email": {
            "smtp": {"host": "smtp.example.test", "password": "smtp-pass"},
            "from": "inspector@example.test",
        },
        "security": {"password_file": "./data/password.txt"},
    }
    checks = [
        {
            "id": "db",
            "name": "Database",
            "category": "database",
            "type": "postgres",
            "url": "postgresql://user:pass@db.local/app",
            "password": "check-password",
            "password_env": "DB_PASSWORD",
            "api_token": "check-token",
            "headers": {
                "Authorization": "Bearer header-secret",
                "X-Trace": "trace-id",
            },
            "options": {"client_secret": "nested-secret", "timeout": 3},
        }
    ]
    settings = write_config(tmp_path, app_data, checks)

    view = settings.public_view()
    serialized = json.dumps(view, ensure_ascii=False)
    for secret in (
        "app-api-secret",
        "db-pass",
        "hook-token",
        "smtp-pass",
        "user:pass",
        "check-password",
        "check-token",
        "header-secret",
        "nested-secret",
    ):
        assert secret not in serialized

    assert view["app"]["integration"] == {
        "api_key": "***",
        "base_url": "https://api.example.test",
    }
    assert view["storage"] == {"database_url": "postgresql://***@db.local/inspector"}
    assert view["scheduler"]["webhook"] == "https://hooks.example.test/notify?token=***"
    assert view["email"]["smtp"] == {"host": "smtp.example.test", "password": "***"}
    assert view["defaults"] == {}

    check = view["checks"][0]
    assert check["id"] == "db"
    assert check["url"] == "postgresql://***@db.local/app"
    assert "password" not in check
    assert "api_token" not in check
    assert check["headers"] == {"Authorization": "***", "X-Trace": "trace-id"}
    assert check["options"] == {"client_secret": "***", "timeout": 3}

    # Redaction only affects the public projection, never the live settings.
    assert settings.app["integration"]["api_key"] == "app-api-secret"
    assert settings.storage["database_url"].endswith("sslmode=disable")
    assert settings.checks[0]["password"] == "check-password"
    assert settings.checks[0]["headers"]["Authorization"] == "Bearer header-secret"


def test_env_value_uses_env_reference_before_literal(monkeypatch):
    monkeypatch.setenv("TEST_DB_PASSWORD", "from-env")
    item = {"password_env": "TEST_DB_PASSWORD", "password": "literal"}
    assert env_value(item, "password") == "from-env"
    assert env_value({"password": "literal"}, "password") == "literal"
    assert env_value({}, "password", "fallback") == "fallback"
