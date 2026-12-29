"""TCP, HTTP(S) and TLS certificate collectors."""

from __future__ import annotations

import asyncio
import socket
import ssl
import time
from datetime import datetime
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import httpx

from ..core.redaction import redact
from ..domain.schemas import CheckResult
from .common import (
    MISSING,
    coerce_number,
    evaluate_json_assertions,
    try_json_path,
)


def extract_json_metrics(data: Any, mapping: Any) -> dict[str, int | float]:
    """Extract numeric values from a JSON document using ``{metric: path}``.

    Booleans become 1/0; missing or non-numeric paths are skipped.
    """
    extracted: dict[str, int | float] = {}
    if not isinstance(mapping, dict):
        return extracted
    for metric_key, path in mapping.items():
        if not isinstance(path, str) or not path:
            continue
        value = try_json_path(data, path)
        if value is MISSING:
            continue
        number = coerce_number(value)
        if number is not None:
            extracted[str(metric_key)] = number
    return extracted


class HttpChecksMixin:
    async def check_tcp(self, item: dict[str, Any], started: float) -> CheckResult:
        timeout = float(
            item.get("timeout_seconds", self.defaults.get("timeout_seconds", 8))
        )
        connection = asyncio.open_connection(str(item["host"]), int(item["port"]))
        reader, writer = await asyncio.wait_for(connection, timeout=timeout)
        del reader
        writer.close()
        await writer.wait_closed()
        return self._result(
            item, "OK", f"TCP {item['host']}:{item['port']} 可连接", started
        )

    async def check_http(self, item: dict[str, Any], started: float) -> CheckResult:
        timeout = float(
            item.get("timeout_seconds", self.defaults.get("timeout_seconds", 8))
        )
        verify = bool(item.get("verify_tls", True))
        headers = {str(k): str(v) for k, v in (item.get("headers") or {}).items()}
        # Inspection targets include private RFC1918 addresses.  A proxy inherited
        # by the container must never turn those checks into proxy-generated 502s.
        client = self._client or httpx.AsyncClient(
            timeout=timeout,
            verify=verify,
            follow_redirects=True,
            trust_env=False,
        )
        close_client = self._client is None
        try:
            response = await client.request(
                str(item.get("method", "GET")), str(item["url"]), headers=headers
            )
        finally:
            if close_client:
                await client.aclose()
        elapsed_ms = (time.perf_counter() - started) * 1000
        expected = item.get("expected_status", [200])
        if response.status_code not in expected:
            return self._result(
                item,
                "CRITICAL",
                f"HTTP {response.status_code}，期望 {expected}",
                started,
                {"http_status": response.status_code},
            )
        assertions = item.get("json_assertions", [])
        metrics_mapping = item.get("json_metrics", {})
        parse_failed = False
        payload: Any = None
        if assertions or metrics_mapping:
            try:
                payload = response.json()
            except ValueError:
                parse_failed = True
        failures: list[str] = []
        keyword = item.get("body_contains")
        if keyword and str(keyword) not in response.text:
            failures.append("响应正文缺少预期关键字")
        if assertions:
            if parse_failed:
                failures.append("响应不是有效 JSON")
            else:
                failures.extend(evaluate_json_assertions(payload, assertions))
        elif metrics_mapping and parse_failed:
            failures.append("响应不是有效 JSON")
        if failures:
            return self._result(
                item,
                "CRITICAL",
                "；".join(failures),
                started,
                {"http_status": response.status_code},
            )
        status = "OK"
        threshold = float(
            item.get(
                "warning_response_ms", self.defaults.get("warning_response_ms", 3000)
            )
        )
        message = f"HTTP {response.status_code}，响应 {elapsed_ms:.0f}ms"
        if elapsed_ms >= threshold:
            status = "WARNING"
            message += f"，超过 {threshold:.0f}ms 阈值"
        metrics: dict[str, Any] = {
            "http_status": response.status_code,
            "response_ms": round(elapsed_ms, 2),
        }
        if metrics_mapping and not parse_failed:
            metrics.update(extract_json_metrics(payload, metrics_mapping))
        parsed = urlparse(str(item["url"]))
        if parsed.scheme == "https" and verify:
            try:
                tls_days = await asyncio.to_thread(
                    self._tls_days,
                    parsed.hostname or "",
                    parsed.port or 443,
                    timeout,
                )
                metrics["tls_days_remaining"] = tls_days
                warning_days = int(
                    item.get(
                        "tls_warning_days", self.defaults.get("tls_warning_days", 30)
                    )
                )
                critical_days = int(
                    item.get(
                        "tls_critical_days", self.defaults.get("tls_critical_days", 7)
                    )
                )
                if tls_days < critical_days:
                    status = "CRITICAL"
                    message += f"，TLS 仅剩 {tls_days} 天"
                elif tls_days < warning_days and status == "OK":
                    status = "WARNING"
                    message += f"，TLS 仅剩 {tls_days} 天"
            except Exception as exc:
                metrics["tls_error"] = str(redact(str(exc)))
        return self._result(item, status, message, started, metrics)

    async def check_tls(self, item: dict[str, Any], started: float) -> CheckResult:
        days = await asyncio.to_thread(
            self._tls_days,
            str(item["host"]),
            int(item.get("port", 443)),
            float(
                item.get("timeout_seconds", self.defaults.get("timeout_seconds", 8))
            ),
        )
        critical = int(
            item.get("critical_days", self.defaults.get("tls_critical_days", 7))
        )
        warning = int(
            item.get("warning_days", self.defaults.get("tls_warning_days", 30))
        )
        status = "CRITICAL" if days < critical else "WARNING" if days < warning else "OK"
        return self._result(
            item,
            status,
            f"TLS 证书剩余 {days} 天",
            started,
            {"tls_days_remaining": days},
        )

    @staticmethod
    def _tls_days(host: str, port: int, timeout: float) -> int:
        context = ssl.create_default_context()
        with (
            socket.create_connection((host, port), timeout=timeout) as raw,
            context.wrap_socket(raw, server_hostname=host) as secured,
        ):
            cert = secured.getpeercert()
        expires = datetime.strptime(cert["notAfter"], "%b %d %H:%M:%S %Y %Z").replace(
            tzinfo=ZoneInfo("UTC")
        )
        return max(0, (expires - datetime.now(ZoneInfo("UTC"))).days)
