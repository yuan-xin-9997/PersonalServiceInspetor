"""Compatibility facade for the historical :mod:`app.ai_api` module.

The implementation lives in :mod:`app.services.ai_api`; this module keeps the
old import surface (including ``install_ai`` and the public view models) working
for existing code and tests.
"""

from __future__ import annotations

from .services.ai_api import (
    SCOPES,
    AIService,
    CheckView,
    CredentialCreate,
    CredentialIssued,
    CredentialView,
    IdempotencyKey,
    InspectorOAuth,
    JobAccepted,
    JobResult,
    Limit,
    Offset,
    Page,
    Principal,
    RunRequest,
    StrictModel,
    SummaryView,
    Toggle,
    TokenView,
    install_ai,
)
from .services.ai_service import digest, iso, now

__all__ = [
    "SCOPES",
    "AIService",
    "CheckView",
    "CredentialCreate",
    "CredentialIssued",
    "CredentialView",
    "IdempotencyKey",
    "InspectorOAuth",
    "JobAccepted",
    "JobResult",
    "Limit",
    "Offset",
    "Page",
    "Principal",
    "RunRequest",
    "StrictModel",
    "SummaryView",
    "Toggle",
    "TokenView",
    "digest",
    "install_ai",
    "iso",
    "now",
]
