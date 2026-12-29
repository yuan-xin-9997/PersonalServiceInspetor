"""Compatibility facade for secret redaction."""

from .core.redaction import _is_sensitive_key, redact

__all__ = ["_is_sensitive_key", "redact"]
