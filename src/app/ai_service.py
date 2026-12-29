"""Compatibility facade for the historical :mod:`app.ai_service` module.

The implementation lives in :mod:`app.services.ai_service`; this module keeps
the old import surface working for existing code and tests.
"""

from __future__ import annotations

from .services.ai_service import (
    SCOPES,
    AICredential,
    AIJob,
    AIRequest,
    AISecret,
    AIService,
    AuditEvent,
    Principal,
    digest,
    iso,
    now,
)

__all__ = [
    "SCOPES",
    "AICredential",
    "AIJob",
    "AIRequest",
    "AISecret",
    "AIService",
    "AuditEvent",
    "Principal",
    "digest",
    "iso",
    "now",
]
