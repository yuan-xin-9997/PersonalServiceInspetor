"""Compatibility facade for the historical :mod:`app.ai_oauth` module.

The implementation lives in :mod:`app.services.ai_oauth`; this module keeps
the old import surface working for existing code and tests.
"""

from __future__ import annotations

from .services.ai_oauth import AIClient, AISecret, InspectorOAuth, digest, now

__all__ = ["AIClient", "AISecret", "InspectorOAuth", "digest", "now"]
