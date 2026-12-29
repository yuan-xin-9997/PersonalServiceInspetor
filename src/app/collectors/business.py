"""Business-layer collectors: IDSS health/sync/tasks presets and JSON KPIs."""

from __future__ import annotations

import asyncio
import math
import re
import time
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import httpx

from ..core.config import env_value
from ..domain.kpi import evaluate_indicator
from ..domain.schemas import CheckResult
from .common import (
    MISSING,
    STATUS_RANK,
    as_float,
    coerce_number,
    evaluate_json_assertions,
    parse_iso_datetime,
    try_json_path,
)

IDSS_TIMEZONE = ZoneInfo("Asia/Shanghai")
DEFAULT_USERNAME_ENV = "IDSS_API_USERNAME"
DEFAULT_PASSWORD_ENV = "IDSS_API_PASSWORD"
DEFAULT_LOGIN_PATH = "/api/auth/login"
DEFAULT_ENDPOINTS = {
    "idss_health_data": "/api/health/data",
    "idss_sync_status": "/api/sync/status",
    "idss_tasks": "/api/tasks",
}
DEFAULT_TOKEN_PATH = "token"
DEFAULT_EXPIRES_AT_PATH = "expires_at"
DEFAULT_TOKEN_PREFIX = "Bearer "
FALLBACK_TOKEN_TTL_SECONDS = 600.0
DEFAULT_CRITICAL_FAILED = 3
DEFAULT_STALE_RUNNING_MINUTES = 120

_DATE_PREFIX = re.compile(r"^(\d{4}-\d{2}-\d{2})")


class BusinessConfigError(RuntimeError):
    """Business check configuration or credential is incomplete."""


class BusinessAuthError(RuntimeError):
    """Login or bearer token authentication failed."""


class BusinessDataError(RuntimeError):
    """Business endpoint returned an unexpected or invalid response."""


def _clean_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _clip(value: Any, limit: int = 200) -> str:
    text = " ".join(str(value or "").split())
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def _as_int(value: Any) -> int | None:
    number = coerce_number(value)
    return int(number) if number is not None else None


def _as_bool(value: Any) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in {"true", "1", "yes", "on", "enabled"}:
        return True
    if text in {"false", "0", "no", "off", "disabled"}:
        return False
    return bool(text)


def _is_disabled(item: dict[str, Any]) -> bool:
    value = item.get("enabled", True)
    if value is None:
        return False
    if isinstance(value, bool):
        return not value
    if isinstance(value, (int, float)):
        return not bool(value)
    return str(value).strip().lower() in {"false", "0", "no", "off", "disabled"}


def _now() -> datetime:
    """Current time in the business timezone (patched in tests when needed)."""
    return datetime.now(IDSS_TIMEZONE)


def _runner_timezone(runner: Any) -> ZoneInfo:
    try:
        return ZoneInfo(str(runner.timezone))
    except Exception:
        return IDSS_TIMEZONE


def _is_absolute_url(value: str) -> bool:
    parts = urlsplit(value)
    return parts.scheme in {"http", "https"} and bool(parts.netloc)


def _origin(url: str) -> str:
    parts = urlsplit(url)
    if not parts.scheme or not parts.netloc:
        return ""
    return f"{parts.scheme}://{parts.netloc}"


def _join_url(base: str | None, path: str) -> str:
    if _is_absolute_url(path):
        return path
    if not base:
        return path
    return f"{base.rstrip('/')}/{path.lstrip('/')}"


def _resolve_urls(
    item: dict[str, Any], default_path: str | None
) -> tuple[str, str]:
    """Resolve the API URL and login base URL from check configuration."""
    base = _clean_text(env_value(item, "base_url"))
    url = _clean_text(env_value(item, "url"))
    endpoint = _clean_text(env_value(item, "endpoint"))
    if base:
        base = base.rstrip("/")
    if url and not base and (url.startswith("/")):
        # A relative url still needs an origin; treat it like an endpoint
        # only when base_url is configured. Otherwise report configuration.
        raise BusinessConfigError("缺少业务接口 base_url")
    if url:
        api_url = _join_url(base, url)
    elif endpoint:
        api_url = _join_url(base, endpoint)
    elif base and default_path:
        api_url = _join_url(base, default_path)
    else:
        raise BusinessConfigError("缺少业务接口 URL（base_url/url/endpoint）")
    if not _is_absolute_url(api_url):
        raise BusinessConfigError("缺少业务接口 base_url")
    login_base = base or _origin(api_url)
    return api_url, login_base


def _resolve_credential(
    item: dict[str, Any], key: str, default_env: str
) -> tuple[str | None, str]:
    """Resolve username/password and the env-var label used in errors."""
    configured_env = _clean_text(item.get(f"{key}_env"))
    if configured_env:
        return _clean_text(env_value(item, key)), configured_env
    literal = item.get(key)
    if literal not in (None, ""):
        return _clean_text(literal), default_env
    value = _clean_text(env_value({f"{key}_env": default_env}, key))
    return value, default_env


def _login_requested(item: dict[str, Any]) -> bool:
    """Return whether a generic JSON KPI check opted into login."""
    require_login = _as_bool(item.get("require_login"))
    if require_login is True:
        return True
    if require_login is False:
        return False
    keys = (
        "login_url",
        "login_url_env",
        "login_path",
        "login_path_env",
        "username",
        "username_env",
        "password",
        "password_env",
    )
    return any(item.get(key) not in (None, "") for key in keys)


class BusinessClient:
    """Small stateful HTTP client for one business check invocation."""

    def __init__(
        self,
        runner: Any,
        item: dict[str, Any],
        *,
        api_url: str,
        login_base: str,
        login_required: bool,
    ) -> None:
        self.runner = runner
        self.item = item
        self.api_url = api_url
        self.login_required = login_required
        self.base_url = (login_base or _origin(api_url) or api_url).rstrip("/")
        timeout = as_float(
            item.get("timeout_seconds", runner.defaults.get("timeout_seconds", 8))
        )
        if timeout is None or timeout <= 0:
            raise BusinessConfigError("timeout_seconds 配置无效")
        self.timeout = float(timeout)
        verify_tls = _as_bool(item.get("verify_tls", True))
        self.verify_tls = True if verify_tls is None else verify_tls
        raw_headers = item.get("headers")
        if raw_headers is None:
            raw_headers = {}
        if not isinstance(raw_headers, dict):
            raise BusinessConfigError("业务接口 headers 必须为对象")
        self.base_headers = {
            str(key): str(value) for key, value in raw_headers.items()
        }
        raw_login_url = _clean_text(env_value(item, "login_url"))
        login_path = _clean_text(env_value(item, "login_path")) or DEFAULT_LOGIN_PATH
        if raw_login_url:
            self.login_url = _join_url(self.base_url, raw_login_url)
        else:
            self.login_url = _join_url(self.base_url, login_path)
        self.username, username_label = _resolve_credential(
            item, "username", DEFAULT_USERNAME_ENV
        )
        self.password, password_label = _resolve_credential(
            item, "password", DEFAULT_PASSWORD_ENV
        )
        self.username_label = username_label
        self.password_label = password_label
        self.token_path = _clean_text(item.get("token_path")) or DEFAULT_TOKEN_PATH
        self.expires_at_path = (
            _clean_text(item.get("expires_at_path")) or DEFAULT_EXPIRES_AT_PATH
        )
        prefix = item.get("token_prefix", DEFAULT_TOKEN_PREFIX)
        if prefix is None:
            self.token_prefix = DEFAULT_TOKEN_PREFIX
        else:
            self.token_prefix = str(prefix)
            if self.token_prefix and not self.token_prefix.endswith(" "):
                self.token_prefix += " "
        self.cache_key = (
            self.base_url,
            self.login_url,
            self.username or "",
        )
        self._client: Any = None
        self._owns_client = False

    # -- validation -----------------------------------------------------
    def missing_credentials_message(self) -> str | None:
        if not self.login_required:
            return None
        missing: list[str] = []
        if self.username is None:
            missing.append(self.username_label)
        if self.password is None:
            missing.append(self.password_label)
        if not missing:
            return None
        labels = list(dict.fromkeys(missing))
        return "缺少业务接口凭据环境变量: " + ", ".join(labels)

    def validate_credentials(self) -> None:
        message = self.missing_credentials_message()
        if message:
            raise BusinessConfigError(message)

    # -- HTTP client ----------------------------------------------------
    def _ensure_client(self) -> Any:
        if self._client is not None:
            return self._client
        injected = getattr(self.runner, "_client", None)
        if injected is not None:
            self._client = injected
            self._owns_client = False
        else:
            self._client = httpx.AsyncClient(
                timeout=self.timeout,
                verify=self.verify_tls,
                follow_redirects=True,
                trust_env=False,
            )
            self._owns_client = True
        return self._client

    async def aclose(self) -> None:
        client = self._client
        owned = self._owns_client
        self._client = None
        self._owns_client = False
        if client is not None and owned:
            await client.aclose()

    # -- token cache ----------------------------------------------------
    def _token_lock(self) -> asyncio.Lock:
        with self.runner._cache_lock:
            lock = self.runner._token_locks.get(self.cache_key)
            if lock is None:
                lock = asyncio.Lock()
                self.runner._token_locks[self.cache_key] = lock
            return lock

    def _cached_token(self) -> str | None:
        now = time.time()
        with self.runner._cache_lock:
            entry = self.runner._token_cache.get(self.cache_key)
            if not entry:
                return None
            token, expires_at = entry
            if expires_at > now:
                return token
            self.runner._token_cache.pop(self.cache_key, None)
            return None

    def _store_token(self, token: str, cache_until: float) -> None:
        if cache_until <= time.time():
            return
        with self.runner._cache_lock:
            self.runner._token_cache[self.cache_key] = (token, cache_until)

    def _invalidate_token(self) -> None:
        with self.runner._cache_lock:
            self.runner._token_cache.pop(self.cache_key, None)

    # -- authentication -------------------------------------------------
    def _extract_token(self, payload: dict[str, Any]) -> str | None:
        value = try_json_path(payload, self.token_path)
        if value is MISSING or value is None or isinstance(value, (dict, list, bool)):
            return None
        token = str(value).strip()
        return token or None

    def _expiry_epoch(self, payload: dict[str, Any], now: float) -> float | None:
        raw = try_json_path(payload, self.expires_at_path)
        if raw is MISSING and self.expires_at_path == DEFAULT_EXPIRES_AT_PATH:
            raw = try_json_path(payload, "data.expires_at")
        if raw is not MISSING and raw is not None:
            parsed = parse_iso_datetime(raw, _runner_timezone(self.runner))
            if parsed is not None:
                return parsed.timestamp()
        raw_ttl = try_json_path(payload, "expires_in")
        if raw_ttl is not MISSING and raw_ttl is not None:
            seconds = coerce_number(raw_ttl)
            if seconds is not None and math.isfinite(float(seconds)):
                seconds = max(0.0, float(seconds))
                return now + min(seconds, FALLBACK_TOKEN_TTL_SECONDS)
        return None

    async def _login(self) -> tuple[str, float]:
        client = self._ensure_client()
        response = await client.request(
            "POST",
            self.login_url,
            headers=dict(self.base_headers),
            json={"username": self.username, "password": self.password},
        )
        status = int(response.status_code)
        if status in {401, 403}:
            raise BusinessAuthError(f"业务接口认证失败（HTTP {status}）")
        if not 200 <= status < 300:
            raise BusinessAuthError(f"业务接口登录失败（HTTP {status}）")
        try:
            payload = response.json()
        except ValueError as exc:
            raise BusinessAuthError("业务接口登录响应不是有效 JSON") from exc
        if not isinstance(payload, dict):
            raise BusinessAuthError("业务接口登录响应不是 JSON 对象")
        token = self._extract_token(payload)
        if not token:
            raise BusinessAuthError("业务接口登录响应缺少令牌")
        now = time.time()
        expires_epoch = self._expiry_epoch(payload, now)
        if expires_epoch is None:
            cache_until = now + FALLBACK_TOKEN_TTL_SECONDS
        else:
            ttl = expires_epoch - now
            if ttl <= 0:
                cache_until = now
            else:
                margin = min(60.0, ttl * 0.1)
                cache_until = expires_epoch - margin
        return token, cache_until

    async def get_token(self) -> str:
        self.validate_credentials()
        cached = self._cached_token()
        if cached:
            return cached
        lock = self._token_lock()
        async with lock:
            cached = self._cached_token()
            if cached:
                return cached
            token, cache_until = await self._login()
            self._store_token(token, cache_until)
            return token

    # -- data request ---------------------------------------------------
    async def get_json(self) -> dict[str, Any]:
        token = await self.get_token() if self.login_required else None
        headers = dict(self.base_headers)
        if token is not None:
            headers["Authorization"] = f"{self.token_prefix}{token}"
        client = self._ensure_client()
        response = await client.request("GET", self.api_url, headers=headers)
        status = int(response.status_code)
        if status in {401, 403}:
            if self.login_required:
                self._invalidate_token()
                raise BusinessAuthError(f"业务接口认证失败（HTTP {status}）")
            raise BusinessDataError(f"业务接口请求失败（HTTP {status}）")
        if not 200 <= status < 300:
            raise BusinessDataError(f"业务接口请求失败（HTTP {status}）")
        try:
            payload = response.json()
        except ValueError as exc:
            raise BusinessDataError("业务接口返回不是有效 JSON") from exc
        if not isinstance(payload, dict):
            raise BusinessDataError("业务接口返回的 JSON 不是对象")
        return payload


# ---------------------------------------------------------------------------
# Health data preset
# ---------------------------------------------------------------------------


def _normalize_health_status(value: Any) -> str:
    text = str(value or "").strip().lower()
    if text in {"error", "critical", "fatal"}:
        return "error"
    if text in {"warn", "warning", "degraded"}:
        return "warn"
    if text in {"ok", "healthy", "pass"}:
        return "ok"
    return text or "unknown"


def _parse_date_value(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = _clean_text(value)
    if not text:
        return None
    match = _DATE_PREFIX.match(text)
    if match:
        try:
            return date.fromisoformat(match.group(1))
        except ValueError:
            return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        return None


def _lag_days(value: Any, today: date) -> int | None:
    parsed = _parse_date_value(value)
    if parsed is None:
        return None
    return (today - parsed).days


def _entry_value(entry: dict[str, Any], *names: str) -> Any:
    for name in names:
        if name in entry and entry[name] is not None:
            return entry[name]
    return None


def _health_result(
    runner: Any,
    item: dict[str, Any],
    payload: dict[str, Any],
    started: float,
) -> CheckResult:
    checks_raw = payload.get("checks", [])
    if checks_raw is None:
        checks_raw = []
    if not isinstance(checks_raw, list):
        raise BusinessDataError("健康接口返回 checks 不是列表")
    checks = [entry for entry in checks_raw if isinstance(entry, dict)]
    by_key: dict[str, dict[str, Any]] = {}
    for entry in checks:
        key = _clean_text(entry.get("key"))
        if key:
            by_key[key] = entry

    normalized = [(entry, _normalize_health_status(entry.get("status"))) for entry in checks]
    check_errors = sum(1 for _, status in normalized if status == "error")
    check_warns = sum(1 for _, status in normalized if status == "warn")
    payload_errors = _as_int(payload.get("error_count")) or 0
    payload_warns = _as_int(payload.get("warn_count")) or 0
    error_count = max(payload_errors, check_errors)
    warn_count = max(payload_warns, check_warns)
    top_status = _normalize_health_status(payload.get("status"))
    has_error = top_status == "error" or check_errors > 0
    has_warn = top_status in {"degraded", "warn"} or check_warns > 0
    if has_error and error_count == 0:
        error_count = 1
    if has_warn and warn_count == 0:
        warn_count = 1
    treat_warn_as_ok = bool(_as_bool(item.get("treat_warn_as_ok", False)))
    if has_error:
        status = "CRITICAL"
    elif has_warn and not treat_warn_as_ok:
        status = "WARNING"
    else:
        status = "OK"
    health_degraded = 1 if (has_warn and not has_error) else 0

    now = _now()
    today = now.date()
    sqlite_entry = by_key.get("sqlite") or {}
    sqlite_size = _as_int(_entry_value(sqlite_entry, "size", "size_bytes"))

    task_entry = by_key.get("task_runs") or {}
    recent_failures = _as_int(_entry_value(task_entry, "failed", "failures"))
    recent_running = _as_int(_entry_value(task_entry, "running"))

    market_entry = by_key.get("market_warehouse") or {}
    market_total = _as_int(_entry_value(market_entry, "total", "total_bars"))
    market_lag = _as_int(_entry_value(market_entry, "lag_days"))
    if market_lag is None:
        market_lag = _lag_days(_entry_value(market_entry, "last_date"), today)
    stale_raw = market_entry.get("stale")
    if isinstance(stale_raw, list):
        market_stale = len(stale_raw)
    else:
        market_stale = _as_int(
            _entry_value(market_entry, "stale_count", "stale_symbols")
        )

    fear_entry = by_key.get("fear_greed") or {}
    fear_lag = _as_int(_entry_value(fear_entry, "lag_days"))
    if fear_lag is None:
        fear_lag = _lag_days(_entry_value(fear_entry, "last_date"), today)

    indices_entry = by_key.get("indices") or {}
    indices_count = _as_int(_entry_value(indices_entry, "count"))
    if indices_count is None and isinstance(indices_entry.get("items"), list):
        indices_count = len(indices_entry["items"])
    indices_lag = _as_int(_entry_value(indices_entry, "lag_days"))
    if indices_lag is None:
        indices_lag = _lag_days(_entry_value(indices_entry, "last_date"), today)

    valuation_entry = by_key.get("valuation") or {}
    valuation_stale = _as_int(_entry_value(valuation_entry, "stale_count"))
    if valuation_stale is None and isinstance(valuation_entry.get("stale"), list):
        valuation_stale = len(valuation_entry["stale"])

    turnover_entry = by_key.get("market_turnover") or {}
    turnover_days = _as_int(_entry_value(turnover_entry, "days"))
    turnover_rows = _as_int(_entry_value(turnover_entry, "rows"))
    turnover_lag = _as_int(_entry_value(turnover_entry, "lag_days"))
    if turnover_lag is None:
        turnover_lag = _lag_days(
            _entry_value(turnover_entry, "last_date", "end_date"), today
        )

    legacy_entry = by_key.get("legacy_market") or {}
    legacy_bars = _as_int(_entry_value(legacy_entry, "bar_count", "bars"))

    macro_entry = by_key.get("macro") or {}
    macro_age: float | None = None
    macro_last_sync = _entry_value(
        macro_entry, "last_sync", "last_sync_at", "fetched_at"
    )
    if macro_last_sync is not None:
        parsed_sync = parse_iso_datetime(macro_last_sync, IDSS_TIMEZONE)
        if parsed_sync is not None:
            age_seconds = (now - parsed_sync).total_seconds()
            macro_age = round(max(0.0, age_seconds / 3600.0), 2)

    metrics: dict[str, Any] = {
        "health_error_count": int(error_count),
        "health_warn_count": int(warn_count),
        "health_degraded": health_degraded,
        "sqlite_size_bytes": sqlite_size,
        "recent_task_failures": recent_failures,
        "recent_task_running": recent_running,
        "market_total_bars": market_total,
        "market_lag_days": market_lag,
        "market_stale_symbols": market_stale,
        "fear_greed_lag_days": fear_lag,
        "indices_count": indices_count,
        "indices_lag_days": indices_lag,
        "valuation_stale_count": valuation_stale,
        "market_turnover_days": turnover_days,
        "market_turnover_rows": turnover_rows,
        "market_turnover_lag_days": turnover_lag,
        "legacy_bar_count": legacy_bars,
        "macro_last_sync_age_hours": macro_age,
    }
    compact_checks: list[dict[str, Any]] = []
    abnormal: list[tuple[str, str, str, str]] = []
    for entry, check_status in normalized:
        raw_key = _clean_text(entry.get("key")) or "unknown"
        label = _clean_text(entry.get("label")) or raw_key
        detail = _clip(
            _entry_value(entry, "detail", "summary", "message") or "", 200
        )
        metrics[f"check_status_{raw_key}"] = 1 if check_status == "ok" else 0
        compact_checks.append(
            {
                "key": raw_key,
                "label": label,
                "status": check_status,
                "detail": detail,
            }
        )
        if check_status in {"error", "warn"}:
            abnormal.append((check_status, raw_key, label, detail))
    metrics["checks"] = compact_checks
    abnormal.sort(key=lambda entry: 0 if entry[0] == "error" else 1)

    status_word = {"CRITICAL": "error", "WARNING": "degraded", "OK": "ok"}[status]
    parts = [
        f"数据健康 {status_word}",
        f"错误 {error_count} 项，警告 {warn_count} 项",
    ]
    if market_lag is not None:
        parts.append(f"行情落后 {market_lag} 天")
    message = "；".join(parts)
    if abnormal:
        descriptions = []
        for _, key, label, detail in abnormal[:3]:
            text = f"{key}（{label}）"
            if detail:
                text += f"：{detail}"
            descriptions.append(text)
        message += "；异常项：" + "；".join(descriptions)
        if len(abnormal) > 3:
            message += f"（共 {len(abnormal)} 项）"
    return runner._result(item, status, message, started, metrics)


# ---------------------------------------------------------------------------
# Sync status preset
# ---------------------------------------------------------------------------


def _non_negative_setting(
    item: dict[str, Any], key: str, default: float
) -> float:
    raw = item.get(key, default)
    if raw is None:
        return float(default)
    number = as_float(raw)
    if number is None or number < 0:
        raise BusinessConfigError(f"{key} 配置无效")
    return float(number)


def _format_threshold(value: float) -> int | float:
    return int(value) if float(value).is_integer() else value


def _sync_result(
    runner: Any,
    item: dict[str, Any],
    payload: dict[str, Any],
    started: float,
) -> CheckResult:
    critical_failed = _non_negative_setting(item, "critical_failed", DEFAULT_CRITICAL_FAILED)
    stale_minutes = _non_negative_setting(
        item, "stale_running_minutes", DEFAULT_STALE_RUNNING_MINUTES
    )
    require_scheduler = _as_bool(item.get("require_scheduler", True))
    if require_scheduler is None:
        require_scheduler = True
    now = _now()

    items_raw = payload.get("items", [])
    if items_raw is None:
        items_raw = []
    if not isinstance(items_raw, list):
        raise BusinessDataError("同步状态返回 items 不是列表")
    items = [entry for entry in items_raw if isinstance(entry, dict)]
    summary_raw = payload.get("summary")
    if summary_raw is None:
        summary_raw = {}
    if not isinstance(summary_raw, dict):
        raise BusinessDataError("同步状态返回 summary 不是对象")
    scheduler_raw = payload.get("scheduler")
    scheduler_present = isinstance(scheduler_raw, dict)
    scheduler = scheduler_raw if scheduler_present else {}
    enabled = _as_bool(scheduler.get("enabled")) if scheduler_present else None
    running = _as_bool(scheduler.get("running")) if scheduler_present else None

    statuses = [str(entry.get("status") or "").strip().lower() for entry in items]
    total = _as_int(summary_raw.get("total"))
    if total is None:
        total = len(items)
    success = _as_int(summary_raw.get("success"))
    if success is None:
        success = sum(1 for value in statuses if value == "success")
    failed = _as_int(summary_raw.get("failed"))
    if failed is None:
        failed = sum(1 for value in statuses if value == "failed")
    run_count = _as_int(summary_raw.get("running"))
    if run_count is None:
        run_count = sum(1 for value in statuses if value in {"running", "stopping"})
    disabled = _as_int(summary_raw.get("disabled"))
    if disabled is None:
        disabled = sum(
            1
            for entry, value in zip(items, statuses, strict=True)
            if value == "disabled" or _is_disabled(entry)
        )

    threshold = now - timedelta(minutes=stale_minutes)
    stale_items: list[dict[str, Any]] = []
    for entry in items:
        if str(entry.get("status") or "").strip().lower() != "running":
            continue
        last_run = entry.get("last_run")
        if not isinstance(last_run, dict):
            continue
        started_at = parse_iso_datetime(
            _entry_value(last_run, "started_at", "start_time"), IDSS_TIMEZONE
        )
        if started_at is not None and started_at < threshold:
            stale_items.append(entry)
    stale_count = len(stale_items)

    critical_reasons: list[str] = []
    warning_reasons: list[str] = []
    if require_scheduler:
        if not scheduler_present or enabled is None:
            warning_reasons.append("调度器状态缺失")
        elif enabled is False:
            warning_reasons.append("调度器未启用")
    if enabled is True and running is not True:
        critical_reasons.append("调度器未运行")
    if critical_failed > 0 and failed >= critical_failed:
        critical_reasons.append(
            f"失败任务达到严重阈值（{failed}≥{_format_threshold(critical_failed)}）"
        )
    elif failed > 0:
        warning_reasons.append(f"存在 {failed} 个失败任务")
    if stale_count > 0:
        warning_reasons.append(f"{stale_count} 个任务运行超时")
    if critical_reasons:
        status = "CRITICAL"
    elif warning_reasons:
        status = "WARNING"
    else:
        status = "OK"

    if not scheduler_present:
        scheduler_text = "状态缺失"
    elif enabled is None:
        scheduler_text = "状态未知"
    elif enabled is False:
        scheduler_text = "未启用"
    elif running is True:
        scheduler_text = "运行中"
    else:
        scheduler_text = "未运行"

    metrics: dict[str, Any] = {
        "sync_total": int(total),
        "sync_success": int(success),
        "sync_failed": int(failed),
        "sync_running": int(run_count),
        "sync_disabled": int(disabled),
        "sync_stale_running": int(stale_count),
        "sync_scheduler_enabled": (
            1 if enabled is True else 0 if enabled is False else None
        ),
        "sync_scheduler_running": (
            1 if running is True else 0 if running is False else None
        ),
    }

    failed_names: list[str] = []
    for entry in items:
        if str(entry.get("status") or "").strip().lower() != "failed":
            continue
        name = _clean_text(entry.get("name")) or _clean_text(entry.get("task_id"))
        if name and name not in failed_names:
            failed_names.append(name)
    if not failed_names and failed > 0:
        for entry in items:
            last_run = entry.get("last_run")
            if not isinstance(last_run, dict):
                continue
            if str(last_run.get("status") or "").strip().lower() != "failed":
                continue
            name = _clean_text(entry.get("name")) or _clean_text(
                entry.get("task_id")
            )
            if name and name not in failed_names:
                failed_names.append(name)

    status_prefix = {
        "OK": "同步状态正常",
        "WARNING": "同步状态告警",
        "CRITICAL": "同步状态严重",
    }[status]
    parts = [
        f"同步任务共 {total} 个",
        f"成功 {success} 个",
        f"失败 {failed} 个",
        f"运行中 {run_count} 个",
        f"停用 {disabled} 个",
        f"超时运行 {stale_count} 个",
        f"调度器{scheduler_text}",
    ]
    message = f"{status_prefix}；" + "；".join(parts)
    if failed_names:
        listed = "、".join(failed_names[:3])
        suffix = f" 等 {len(failed_names)} 个" if len(failed_names) > 3 else ""
        message += f"；失败任务：{listed}{suffix}"
    return runner._result(item, status, message, started, metrics)


# ---------------------------------------------------------------------------
# Tasks preset
# ---------------------------------------------------------------------------


def _tasks_result(
    runner: Any,
    item: dict[str, Any],
    payload: dict[str, Any],
    started: float,
) -> CheckResult:
    critical_failed = _non_negative_setting(item, "critical_failed", DEFAULT_CRITICAL_FAILED)
    items_raw = payload.get("items")
    if not isinstance(items_raw, list):
        raise BusinessDataError("任务接口返回 items 不是列表")
    items = [entry for entry in items_raw if isinstance(entry, dict)]
    failed = 0
    running = 0
    missing_run = 0
    disabled = 0
    cancelled = 0
    failed_names: list[str] = []
    for entry in items:
        last_run = entry.get("last_run")
        if not isinstance(last_run, dict):
            missing_run += 1
        else:
            run_status = str(last_run.get("status") or "").strip().lower()
            if run_status == "failed":
                failed += 1
                name = _clean_text(entry.get("name")) or _clean_text(
                    entry.get("task_id")
                )
                if name and name not in failed_names:
                    failed_names.append(name)
            elif run_status in {"running", "stopping"}:
                running += 1
            elif run_status == "cancelled":
                cancelled += 1
        if _is_disabled(entry):
            disabled += 1
    total = len(items)
    if critical_failed > 0 and failed >= critical_failed:
        status = "CRITICAL"
    elif failed > 0 or missing_run > 0:
        status = "WARNING"
    else:
        status = "OK"
    metrics: dict[str, Any] = {
        "tasks_total": total,
        "tasks_failed": failed,
        "tasks_running": running,
        "tasks_missing_run": missing_run,
        "tasks_disabled": disabled,
        "tasks_cancelled": cancelled,
    }
    status_prefix = {
        "OK": "任务状态正常",
        "WARNING": "任务状态告警",
        "CRITICAL": "任务状态严重",
    }[status]
    message = (
        f"{status_prefix}；任务共 {total} 个；失败 {failed} 个；运行中 {running} 个；"
        f"无运行记录 {missing_run} 个；停用 {disabled} 个；已取消 {cancelled} 个"
    )
    if failed_names:
        listed = "、".join(failed_names[:3])
        suffix = f" 等 {len(failed_names)} 个" if len(failed_names) > 3 else ""
        message += f"；失败任务：{listed}{suffix}"
    return runner._result(item, status, message, started, metrics)


# ---------------------------------------------------------------------------
# Generic JSON KPI preset
# ---------------------------------------------------------------------------


def _kpi_specs(item: dict[str, Any]) -> list[dict[str, Any]]:
    raw = item.get("kpis")
    if raw is None:
        return []
    if not isinstance(raw, (list, tuple)):
        raise BusinessConfigError("kpis 必须为列表")
    specs: list[dict[str, Any]] = []
    for index, entry in enumerate(raw):
        if not isinstance(entry, dict):
            raise BusinessConfigError(f"kpis[{index}] 必须为对象")
        key = _clean_text(entry.get("key"))
        path = _clean_text(entry.get("path"))
        if not key:
            raise BusinessConfigError(f"kpis[{index}] 缺少 key")
        if not path:
            raise BusinessConfigError(f"kpis[{index}] 缺少 path")
        raw_scale = entry.get("scale")
        if raw_scale is not None:
            scale = None if isinstance(raw_scale, bool) else coerce_number(raw_scale)
            if scale is None or not math.isfinite(float(scale)):
                raise BusinessConfigError(f"指标 {key} 的 scale 配置无效")
        specs.append(entry)
    return specs


def _append_assertion(
    assertions: list[dict[str, Any]], entry: Any, source: str
) -> None:
    if not isinstance(entry, dict):
        raise BusinessConfigError(f"{source} 断言必须为对象")
    if "path" in entry:
        path = _clean_text(entry.get("path"))
        if not path:
            raise BusinessConfigError(f"{source} 断言缺少 path")
        assertion = dict(entry)
        assertion["path"] = path
        assertions.append(assertion)
        return
    for raw_path, expected in entry.items():
        path = _clean_text(raw_path)
        if not path:
            raise BusinessConfigError(f"{source} 断言缺少 path")
        if isinstance(expected, dict) and (
            {"equals", "contains", "max_age_seconds"} & expected.keys()
        ):
            assertions.append({"path": path, **expected})
        else:
            assertions.append({"path": path, "equals": expected})


def _normalize_assertions(item: dict[str, Any]) -> list[dict[str, Any]]:
    assertions: list[dict[str, Any]] = []
    for field_name in ("assertions", "json_assertions", "expected"):
        source = item.get(field_name)
        if source is None:
            continue
        if isinstance(source, dict):
            _append_assertion(assertions, source, field_name)
        elif isinstance(source, (list, tuple)):
            for entry in source:
                _append_assertion(assertions, entry, field_name)
        else:
            raise BusinessConfigError(f"{field_name} 必须为对象或列表")
    return assertions


def _format_kpi_number(number: int | float) -> str:
    if isinstance(number, bool):
        return "1" if number else "0"
    if isinstance(number, int):
        return str(number)
    rounded = round(float(number), 4)
    if rounded == int(rounded):
        return str(int(rounded))
    return f"{rounded:.4f}".rstrip("0").rstrip(".")


_INDICATOR_STATUS_LABELS = {"OK": "正常", "WARNING": "警告", "CRITICAL": "严重"}
_BUSINESS_STATUS_PREFIXES = {
    "idss_health_data": {
        "OK": "数据健康 ok",
        "WARNING": "数据健康 degraded",
        "CRITICAL": "数据健康 error",
    },
    "idss_sync_status": {
        "OK": "同步状态正常",
        "WARNING": "同步状态告警",
        "CRITICAL": "同步状态严重",
    },
    "idss_tasks": {
        "OK": "任务状态正常",
        "WARNING": "任务状态告警",
        "CRITICAL": "任务状态严重",
    },
}


def _apply_indicator_thresholds(
    runner: Any,
    item: dict[str, Any],
    result: CheckResult,
    preset: str,
) -> CheckResult:
    """Escalate a preset result using the configured KPI indicator thresholds.

    Preset logic reflects the upstream service's own health flags and legacy
    preset options (``critical_failed``, ``stale_running_minutes``,
    ``require_scheduler``). Configured ``indicators`` are the same thresholds
    shown on KPI cards; when they indicate a more severe state we escalate the
    check result so the event state machine, report and notifications agree
    with what operators see.
    """
    from ..domain.kpi import indicator_rows

    indicators = item.get("indicators")
    if not isinstance(indicators, list) or not indicators:
        return result
    if result.status not in {"OK", "WARNING", "CRITICAL"}:
        return result
    rows = indicator_rows(item, result.metrics, result.observed_at)
    if not rows:
        return result
    if preset == "idss_sync_status" and _as_bool(item.get("require_scheduler", True)) is False:
        rows = [
            row
            for row in rows
            if row.get("key") not in {"sync_scheduler_enabled", "sync_scheduler_running"}
        ]
    if preset == "idss_health_data" and _as_bool(item.get("treat_warn_as_ok", False)) is True:
        # The health preset's opt-out suppresses warning-level escalation.
        # Explicit critical indicator thresholds still alert.
        rows = [row for row in rows if row.get("status") == "CRITICAL"]
    abnormal = [row for row in rows if row.get("status") in {"WARNING", "CRITICAL"}]
    if not abnormal:
        return result
    worst = "CRITICAL" if any(row["status"] == "CRITICAL" for row in abnormal) else "WARNING"
    if STATUS_RANK[worst] <= STATUS_RANK[result.status]:
        return result

    prefixes = _BUSINESS_STATUS_PREFIXES[preset]
    old_prefix = prefixes[result.status]
    new_prefix = prefixes[worst]
    message = result.message
    if message.startswith(old_prefix):
        message = new_prefix + message[len(old_prefix):]
    reasons: list[str] = []
    for row in abnormal:
        if row["status"] != worst:
            continue
        unit = str(row.get("unit") or "")
        reasons.append(
            f"{row.get('label') or row.get('key')}="
            f"{_format_kpi_number(row.get('value'))}{unit}"
            f"（{_INDICATOR_STATUS_LABELS[worst]}）"
        )
    if reasons:
        message += "；KPI 阈值触发：" + "、".join(reasons)
    result.status = worst
    result.message = message
    return result


def _json_kpi_result(
    runner: Any,
    item: dict[str, Any],
    payload: dict[str, Any],
    specs: list[dict[str, Any]],
    assertions: list[dict[str, Any]],
    started: float,
) -> CheckResult:
    metrics: dict[str, Any] = {}
    worst_status = "OK"
    abnormal: list[dict[str, Any]] = []
    for spec in specs:
        key = str(_clean_text(spec.get("key")))
        path = str(_clean_text(spec.get("path")))
        label = _clean_text(spec.get("label")) or key
        unit = "" if spec.get("unit") is None else str(spec.get("unit"))
        raw_value = try_json_path(payload, path)
        number = None if raw_value is MISSING else coerce_number(raw_value)
        raw_scale = spec.get("scale")
        if raw_scale is None:
            scale = 1
        elif isinstance(raw_scale, bool):
            raise BusinessConfigError(f"指标 {key} 的 scale 配置无效")
        else:
            scale = coerce_number(raw_scale)
            if scale is None or not math.isfinite(float(scale)):
                raise BusinessConfigError(f"指标 {key} 的 scale 配置无效")
        if number is not None and scale != 1:
            scaled = float(number) * float(scale)
            number = scaled if math.isfinite(scaled) else None
        if number is None:
            kpi_status = "UNKNOWN"
            abnormal.append(
                {
                    "status": kpi_status,
                    "key": key,
                    "label": label,
                    "path": path,
                    "value": None,
                    "unit": unit,
                    "raw": raw_value,
                }
            )
        else:
            metrics[key] = number
            indicator_spec = {
                "mode": spec.get("mode") or "max",
                "warning": spec.get("warning"),
                "critical": spec.get("critical"),
            }
            try:
                kpi_status = evaluate_indicator(number, indicator_spec)
            except Exception as exc:
                raise BusinessConfigError(f"指标 {key} 阈值配置无效: {exc}") from exc
            if kpi_status not in STATUS_RANK:
                raise BusinessConfigError(f"指标 {key} 阈值配置无效")
            if kpi_status != "OK":
                abnormal.append(
                    {
                        "status": kpi_status,
                        "key": key,
                        "label": label,
                        "path": path,
                        "value": number,
                        "unit": unit,
                        "raw": raw_value,
                    }
                )
        if STATUS_RANK.get(kpi_status, 0) > STATUS_RANK.get(worst_status, 0):
            worst_status = kpi_status

    assertion_failures = (
        evaluate_json_assertions(payload, assertions) if assertions else []
    )
    if assertion_failures:
        worst_status = "CRITICAL"

    descriptions: list[str] = []
    for entry in abnormal:
        if entry["status"] == "UNKNOWN":
            if entry["raw"] is MISSING:
                raw_text = "缺失"
            elif entry["raw"] is None:
                raw_text = "null"
            else:
                raw_text = _clip(repr(entry["raw"]), 48)
            descriptions.append(
                f"{entry['key']}（{entry['label']}）无有效数值"
                f"（UNKNOWN，path={entry['path']}，原始值 {raw_text}）"
            )
        else:
            value_text = _format_kpi_number(entry["value"]) + entry["unit"]
            descriptions.append(
                f"{entry['key']}（{entry['label']}）={value_text}"
                f"（{entry['status']}）"
            )

    status_word = {
        "OK": "正常",
        "WARNING": "告警",
        "CRITICAL": "严重",
        "UNKNOWN": "数据缺失",
    }[worst_status]
    message = f"业务 KPI {status_word}"
    if specs:
        message += f"；共 {len(specs)} 项"
        if descriptions:
            message += f"，异常 {len(descriptions)} 项：" + "；".join(descriptions)
    else:
        message += "；未配置 KPI 指标"
    if assertion_failures:
        listed = "；".join(assertion_failures[:5])
        if len(assertion_failures) > 5:
            listed += f"；等共 {len(assertion_failures)} 项"
        message += f"；JSON 断言失败：{listed}"
    return runner._result(item, worst_status, message, started, metrics)


# ---------------------------------------------------------------------------
# Mixin
# ---------------------------------------------------------------------------


class BusinessChecksMixin:
    async def check_business(self, item: dict[str, Any], started: float) -> CheckResult:
        preset = _clean_text(item.get("preset"))
        if preset is None:
            preset_keys = (
                "kpis",
                "endpoint",
                "endpoint_env",
                "url",
                "url_env",
            )
            if any(item.get(key) not in (None, "") for key in preset_keys):
                preset = "json_kpi"
            else:
                return self._result(
                    item, "UNKNOWN", "缺少业务采集 preset", started
                )
        preset = preset.lower()
        client: BusinessClient | None = None
        try:
            if preset == "idss_health_data":
                api_url, login_base = _resolve_urls(
                    item, DEFAULT_ENDPOINTS[preset]
                )
                client = BusinessClient(
                    self,
                    item,
                    api_url=api_url,
                    login_base=login_base,
                    login_required=True,
                )
                client.validate_credentials()
                payload = await client.get_json()
                return _apply_indicator_thresholds(
                    self, item, _health_result(self, item, payload, started), preset
                )
            if preset == "idss_sync_status":
                api_url, login_base = _resolve_urls(
                    item, DEFAULT_ENDPOINTS[preset]
                )
                client = BusinessClient(
                    self,
                    item,
                    api_url=api_url,
                    login_base=login_base,
                    login_required=True,
                )
                client.validate_credentials()
                _non_negative_setting(item, "critical_failed", DEFAULT_CRITICAL_FAILED)
                _non_negative_setting(
                    item,
                    "stale_running_minutes",
                    DEFAULT_STALE_RUNNING_MINUTES,
                )
                payload = await client.get_json()
                return _apply_indicator_thresholds(
                    self, item, _sync_result(self, item, payload, started), preset
                )
            if preset == "idss_tasks":
                api_url, login_base = _resolve_urls(
                    item, DEFAULT_ENDPOINTS[preset]
                )
                client = BusinessClient(
                    self,
                    item,
                    api_url=api_url,
                    login_base=login_base,
                    login_required=True,
                )
                client.validate_credentials()
                _non_negative_setting(item, "critical_failed", DEFAULT_CRITICAL_FAILED)
                payload = await client.get_json()
                return _apply_indicator_thresholds(
                    self, item, _tasks_result(self, item, payload, started), preset
                )
            if preset == "json_kpi":
                specs = _kpi_specs(item)
                assertions = _normalize_assertions(item)
                api_url, login_base = _resolve_urls(item, None)
                login_required = _login_requested(item)
                client = BusinessClient(
                    self,
                    item,
                    api_url=api_url,
                    login_base=login_base,
                    login_required=login_required,
                )
                client.validate_credentials()
                payload = await client.get_json()
                return _json_kpi_result(
                    self, item, payload, specs, assertions, started
                )
            return self._result(
                item, "UNKNOWN", f"不支持的业务预设: {preset}", started
            )
        except BusinessConfigError as exc:
            return self._result(item, "UNKNOWN", str(exc), started)
        except (BusinessAuthError, BusinessDataError) as exc:
            return self._result(item, "CRITICAL", str(exc), started)
        finally:
            if client is not None:
                await client.aclose()


__all__ = [
    "BusinessAuthError",
    "BusinessChecksMixin",
    "BusinessClient",
    "BusinessConfigError",
    "BusinessDataError",
]
