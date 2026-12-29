"""Redaction helpers for secrets in logs, metrics, API output and configuration."""

from __future__ import annotations

import re
from typing import Any

_SENSITIVE_KEY_PARTS = (
    "password",
    "passwd",
    "token",
    "secret",
    "api_key",
    "cookie",
    "authorization",
)

# Authorization values can contain a scheme and spaces ("Bearer <token>"), so
# mask the whole value instead of only its first whitespace-delimited token.
_AUTHORIZATION_PATTERN = re.compile(
    r"(?i)(authorization[\"']?\s*[:=]\s*)"
    r"(?:\"([^\"\r\n]*)\"|'([^'\r\n]*)'|([^\r\n,;]+))"
)
_SET_COOKIE_PATTERN = re.compile(
    r"(?i)(set-cookie[\"']?\s*[:=]\s*)"
    r"(?:\"([^\"\r\n]*)\"|'([^'\r\n]*)'|([^\r\n]+))"
)
_URI_PATTERN = re.compile(r"(?i)([a-z][a-z0-9+.-]*://)([^\s/@]*:[^\s/@]*)@")
_KEY_VALUE_PATTERN = re.compile(
    r"(?i)((?:\"?(?:password|passwd|pwd|token|secret(?:[_-]?key)?|api[_-]?key|cookie)\"?\s*[:=]\s*))"
    r"(?:\"([^\"\r\n]*)\"|'([^'\r\n]*)'|([^\s,;\"']+))"
)


def _mask_quoted(prefix: str, double: str | None, single: str | None) -> str:
    if double is not None:
        return f'{prefix}"***"'
    if single is not None:
        return f"{prefix}'***'"
    return f"{prefix}***"


def _mask_authorization(match: re.Match[str]) -> str:
    # Quotes around the value are kept so JSON-like log lines stay valid.
    return _mask_quoted(match.group(1), match.group(2), match.group(3))


def _mask_header(match: re.Match[str]) -> str:
    return _mask_quoted(match.group(1), match.group(2), match.group(3))


def _mask_uri(match: re.Match[str]) -> str:
    return f"{match.group(1)}***@"


def _mask_key_value(match: re.Match[str]) -> str:
    return _mask_quoted(match.group(1), match.group(2), match.group(3))


def redact(value: Any) -> Any:
    """Return a copy of ``value`` with credentials masked.

    Dictionaries are traversed recursively; keys that look sensitive have their
    entire value replaced with ``"***"``. Strings have common header, key/value
    and connection-string secrets replaced in place.
    """
    if isinstance(value, dict):
        return {
            key: "***" if _is_sensitive_key(str(key)) else redact(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact(item) for item in value]
    if not isinstance(value, str):
        return value

    text = value
    text = _AUTHORIZATION_PATTERN.sub(_mask_authorization, text)
    text = _SET_COOKIE_PATTERN.sub(_mask_header, text)
    text = _URI_PATTERN.sub(_mask_uri, text)
    text = _KEY_VALUE_PATTERN.sub(_mask_key_value, text)
    return text


def _is_sensitive_key(key: str) -> bool:
    """Return whether a dictionary key should hide its entire value."""
    lowered = key.lower().replace("-", "_")
    # ``*_env`` keys hold the *name* of an environment variable (for example
    # ``password_env: DB_PASSWORD``), never the secret itself. Keeping them
    # visible preserves the historical configuration page while the value is
    # still resolved from the environment at runtime.
    if lowered.endswith("_env"):
        return False
    return any(term in lowered for term in _SENSITIVE_KEY_PARTS)
