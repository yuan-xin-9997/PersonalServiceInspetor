"""CheckRunner orchestrator and public collector exports."""

from __future__ import annotations

import asyncio
import threading
import time
from typing import Any

import httpx

from ..core.redaction import redact
from ..domain.schemas import CheckResult
from .business import (
    BusinessAuthError,
    BusinessChecksMixin,
    BusinessConfigError,
    BusinessDataError,
)
from .common import (
    LOG_PATTERNS,
    TIMESTAMP_PATTERNS,
    MissingCredential,
    evaluate_json_assertions,
    json_path,
    now_in,
    parse_log_window,
)
from .databases import DatabaseChecksMixin
from .docker import DockerChecksMixin
from .host import HostChecksMixin
from .http import HttpChecksMixin
from .jenkins import JenkinsChecksMixin
from .logs import LogChecksMixin
from .ssh import SshChecksMixin
from .systemd import SystemdChecksMixin


class CheckRunner(
    HttpChecksMixin,
    SshChecksMixin,
    HostChecksMixin,
    DockerChecksMixin,
    LogChecksMixin,
    DatabaseChecksMixin,
    JenkinsChecksMixin,
    SystemdChecksMixin,
    BusinessChecksMixin,
):
    """Dispatch checks declared in ``checks.yaml`` to collector methods."""

    def __init__(
        self,
        defaults: dict[str, Any],
        timezone: str,
        client: httpx.AsyncClient | None = None,
    ):
        self.defaults = defaults
        self.timezone = timezone
        self._client = client
        # Previous host network counters per check id: (monotonic, rx, tx).
        self._network_samples: dict[str, tuple[float, int, int]] = {}
        self._network_lock = threading.Lock()
        # Business token cache keyed by (base_url, login_url, username).
        self._token_cache: dict[tuple[str, str, str], tuple[str, float]] = {}
        self._token_locks: dict[tuple[str, str, str], asyncio.Lock] = {}
        self._cache_lock = threading.Lock()

    async def run(self, item: dict[str, Any]) -> CheckResult:
        started = time.perf_counter()
        check_type = item["type"]
        try:
            handler = getattr(self, f"check_{check_type}")
        except AttributeError:
            return self._result(
                item, "UNKNOWN", f"不支持的检查类型: {check_type}", started
            )
        try:
            result = await handler(item, started)
            result.message = str(redact(result.message))
            result.metrics = redact(result.metrics)
            return result
        except Exception as exc:
            detail = str(exc).strip() or exc.__class__.__name__
            return self._result(
                item, "CRITICAL", f"检查异常: {redact(detail)}", started
            )

    def _result(
        self,
        item: dict[str, Any],
        status: str,
        message: str,
        started: float,
        metrics: dict[str, Any] | None = None,
    ) -> CheckResult:
        return CheckResult(
            check_id=item["id"],
            name=item["name"],
            category=item["category"],
            check_type=item["type"],
            status=status,
            message=message,
            observed_at=now_in(self.timezone),
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            metrics=metrics or {},
        )


__all__ = [
    "CheckRunner",
    "MissingCredential",
    "BusinessAuthError",
    "BusinessConfigError",
    "BusinessDataError",
    "LOG_PATTERNS",
    "TIMESTAMP_PATTERNS",
    "evaluate_json_assertions",
    "json_path",
    "now_in",
    "parse_log_window",
]
