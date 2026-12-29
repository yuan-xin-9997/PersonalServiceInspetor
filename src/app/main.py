"""Application entrypoint.

The implementation lives in :mod:`app.web.application`; this module keeps the
historical ``app.main:app`` / ``app.main:create_app`` import surface used by
uvicorn, tests and deployment tooling.
"""

from __future__ import annotations

from .web.application import (
    PACKAGE_DIRECTORY,
    PAGES_CATALOG,
    Runtime,
    create_app,
    templates,
)

__all__ = [
    "PACKAGE_DIRECTORY",
    "PAGES_CATALOG",
    "Runtime",
    "app",
    "create_app",
    "templates",
]

app = create_app()
