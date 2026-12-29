from __future__ import annotations

import json

import pytest

from app.redaction import _is_sensitive_key, redact


def test_redacts_secrets_and_connection_strings():
    value = redact("Authorization: Bearer-abc password=hunter2 postgresql://user:pass@db.local/app")
    assert "hunter2" not in value
    assert "Bearer-abc" not in value
    assert "user:pass" not in value
    assert redact({"api_key": "secret", "safe": "ok"}) == {"api_key": "***", "safe": "ok"}


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Authorization: Bearer abc123", "Authorization: ***"),
        ("Authorization: Bearer-abc", "Authorization: ***"),
        ("authorization: ApiKey abc123", "authorization: ***"),
        ("Authorization: Basic dXNlcjpwYXNz", "Authorization: ***"),
        ("AUTHORIZATION=Bearer token== and-more", "AUTHORIZATION=***"),
        (
            "Authorization: Bearer abc123 password=hunter2 postgresql://user:pass@db.local/app",
            "Authorization: ***",
        ),
        ("password=hunter2", "password=***"),
        ("password = 'my secret'", "password = '***'"),
        ("client_secret=s3cr3t secret_key=topsecret", "client_secret=*** secret_key=***"),
        ("access_token: abc123", "access_token: ***"),
        ("postgresql://user:pass@db.local/app", "postgresql://***@db.local/app"),
        ("mysql://root:secret@db:3306/app", "mysql://***@db:3306/app"),
        ("Set-Cookie: session=abc; HttpOnly", "Set-Cookie: ***"),
        ("ordinary text stays", "ordinary text stays"),
    ],
)
def test_redact_masks_string_secrets(raw, expected):
    assert redact(raw) == expected


def test_redact_preserves_valid_json_shape():
    raw = json.dumps(
        {
            "authorization": "Bearer secret-token",
            "password": "my secret",
            "token": "abc",
            "Set-Cookie": "session=abc; HttpOnly",
            "safe": "ok",
        }
    )
    parsed = json.loads(redact(raw))
    assert parsed == {
        "authorization": "***",
        "password": "***",
        "token": "***",
        "Set-Cookie": "***",
        "safe": "ok",
    }


def test_redact_recurses_without_mutating_source():
    payload = {
        "api_key": "api-secret",
        "safe": "ok",
        "headers": {"Authorization": "Bearer header-token", "X-Request-Id": "req-1"},
        "targets": [
            "postgresql://user:pass@db.local/app",
            {"password": "nested-pass", "host": "db.local"},
            "Authorization: Bearer list-token",
        ],
        "retries": 3,
    }
    result = redact(payload)
    assert result == {
        "api_key": "***",
        "safe": "ok",
        "headers": {"Authorization": "***", "X-Request-Id": "req-1"},
        "targets": [
            "postgresql://***@db.local/app",
            {"password": "***", "host": "db.local"},
            "Authorization: ***",
        ],
        "retries": 3,
    }
    assert payload["api_key"] == "api-secret"
    assert payload["headers"]["Authorization"] == "Bearer header-token"
    assert payload["targets"][0] == "postgresql://user:pass@db.local/app"


@pytest.mark.parametrize(
    "key",
    [
        "password",
        "db_password",
        "passwd",
        "api-key",
        "access_token",
        "client_secret",
        "cookie",
        "Authorization",
    ],
)
def test_sensitive_key_detection(key):
    assert _is_sensitive_key(key)


@pytest.mark.parametrize(
    "key", ["username", "url", "timeout", "host", "password_env", "token_env"]
)
def test_non_sensitive_key_detection(key):
    assert not _is_sensitive_key(key)
