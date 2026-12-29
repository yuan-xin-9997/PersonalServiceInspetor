"""Metric flattening, metric metadata and KPI indicator evaluation."""

from __future__ import annotations

import math
import re
from datetime import datetime
from typing import Any

from .layers import CATEGORY_LABELS, layer_for_item

MAX_METRICS = 120
MAX_DEPTH = 4
MAX_LIST_ITEMS = 3
MAX_INDICATORS = 8

# Label/unit metadata for metrics produced by built-in collectors. Unknown keys
# keep their raw key as label and receive a unit from ``_infer_unit`` when the
# suffix is unambiguous.
_METRIC_META: dict[str, tuple[str, str]] = {
    # Host / server resources
    "cpu_percent": ("CPU 使用率", "%"),
    "cpu_iowait_percent": ("CPU IO 等待占比", "%"),
    "cpu_system_percent": ("CPU 内核态占比", "%"),
    "cpu_user_percent": ("CPU 用户态占比", "%"),
    "cpu_cores": ("CPU 核心数", "个"),
    "cpu_count": ("CPU 核心数", "个"),
    "memory_percent": ("内存使用率", "%"),
    "memory_total_bytes": ("内存总量", "bytes"),
    "memory_used_bytes": ("内存已用", "bytes"),
    "memory_available_bytes": ("可用内存", "bytes"),
    "available_bytes": ("可用内存", "bytes"),
    "memory_free_bytes": ("空闲内存", "bytes"),
    "memory_cached_bytes": ("缓存内存", "bytes"),
    "memory_buffers_bytes": ("缓冲内存", "bytes"),
    "swap_percent": ("Swap 使用率", "%"),
    "swap_bytes": ("Swap 大小", "bytes"),
    "swap_total_bytes": ("Swap 总量", "bytes"),
    "swap_used_bytes": ("Swap 已用", "bytes"),
    "swap_free_bytes": ("Swap 空闲", "bytes"),
    "disk_max_percent": ("磁盘最高使用率", "%"),
    "disk_used_bytes": ("磁盘已用", "bytes"),
    "disk_total_bytes": ("磁盘总量", "bytes"),
    "disk_available_bytes": ("磁盘可用", "bytes"),
    "disk_free_bytes": ("磁盘可用", "bytes"),
    "inode_max_percent": ("Inode 最高使用率", "%"),
    "load_1m": ("1 分钟负载", ""),
    "load_5m": ("5 分钟负载", ""),
    "load_15m": ("15 分钟负载", ""),
    "load_average": ("平均负载", ""),
    "uptime_seconds": ("运行时长", "秒"),
    "rebooted_within_24h": ("24 小时内已重启", "0/1"),
    "system_error_count": ("系统错误数", "个"),
    "failed_units": ("失败 systemd 单元数", "个"),
    "running_units": ("运行中 systemd 单元数", "个"),
    "total_units": ("systemd 单元总数", "个"),
    "processes": ("进程数", "个"),
    "process_count": ("进程数", "个"),
    "zombie_processes": ("僵尸进程数", "个"),
    "open_files": ("已用文件描述符", "个"),
    "file_descriptors_used": ("已用文件描述符", "个"),
    "file_descriptors_max": ("文件描述符上限", "个"),
    "network_rx_bytes": ("网络接收流量", "bytes"),
    "network_tx_bytes": ("网络发送流量", "bytes"),
    "net_rx_bytes": ("网络接收流量", "bytes"),
    "net_tx_bytes": ("网络发送流量", "bytes"),
    "network_rx_bps": ("网络接收速率", "bytes/s"),
    "network_tx_bps": ("网络发送速率", "bytes/s"),
    "disk_read_bytes": ("磁盘读取量", "bytes"),
    "disk_write_bytes": ("磁盘写入量", "bytes"),
    "top_process_cpu_percent": ("占用最高进程 CPU", "%"),
    # Containers
    "containers": ("容器数", "个"),
    "containers_total": ("容器总数", "个"),
    "containers_running": ("运行中容器数", "个"),
    "containers_stopped": ("已停止容器数", "个"),
    "containers_unhealthy": ("异常容器数", "个"),
    "unhealthy": ("异常容器数", "个"),
    "restart_count_total": ("容器重启次数", "次"),
    "restarts": ("重启次数", "次"),
    # Services / HTTP / TLS
    "response_ms": ("响应时间", "ms"),
    "latency_ms": ("响应延迟", "ms"),
    "latency": ("延迟", "ms"),
    "http_status": ("HTTP 状态码", ""),
    "service_active": ("服务运行状态", "0/1"),
    "service_running": ("服务运行中", "0/1"),
    "service_main_pid": ("服务主进程 PID", ""),
    "service_memory_bytes": ("服务内存占用", "bytes"),
    "service_tasks": ("服务任务数", "个"),
    "service_restarts": ("服务重启次数", "次"),
    "service_uptime_seconds": ("服务运行时长", "秒"),
    "tls_days_remaining": ("TLS 证书剩余天数", "天"),
    "cert_days_remaining": ("证书剩余天数", "天"),
    "tls_expires_days": ("证书剩余天数", "天"),
    # Databases
    "connections": ("连接数", "个"),
    "active_connections": ("活跃连接数", "个"),
    "max_connections": ("最大连接数", "个"),
    "long_transactions": ("长事务数", "个"),
    "lock_waits": ("锁等待数", "个"),
    "size_bytes": ("数据大小", "bytes"),
    "size_growth_24h_bytes": ("24 小时增长量", "bytes"),
    # Logs
    "lines": ("日志行数", "行"),
    "timestamped_lines": ("带时间戳日志行数", "行"),
    "bytes": ("日志字节数", "bytes"),
    "error": ("错误数", "个"),
    "warning": ("警告数", "个"),
    "critical": ("严重错误数", "个"),
    "traceback": ("异常堆栈数", "个"),
    "timeout": ("超时数", "个"),
    "connection_refused": ("连接拒绝数", "个"),
    "database_error": ("数据库错误数", "个"),
    "http_4xx_5xx": ("HTTP 异常数", "个"),
    "baseline_7d_error_average": ("7 天日均错误数", "个"),
    "baseline_delta_percent": ("较 7 天基线变化", "%"),
    # Jenkins / scheduled tasks
    "jobs": ("任务数", "个"),
    "failed_jobs": ("失败任务数", "个"),
    "long_running_jobs": ("长耗时任务数", "个"),
    "building_jobs": ("构建中任务数", "个"),
    # Business KPIs
    "market_lag_days": ("行情数据滞后天数", "天"),
    "fear_greed_lag_days": ("恐惧贪婪指数滞后天数", "天"),
    "recent_task_failures": ("近期任务失败数", "个"),
    "recent_task_running": ("近期任务运行数", "个"),
    "recent_task_total": ("近期任务总数", "个"),
    "recent_task_success": ("近期任务成功数", "个"),
    "sync_failed": ("同步失败任务数", "个"),
    "sync_running": ("同步运行中任务数", "个"),
    "sync_disabled": ("已停用同步任务数", "个"),
    "sync_stale_running": ("同步超时运行任务数", "个"),
    "sync_pending": ("待同步任务数", "个"),
    "sync_total": ("同步任务总数", "个"),
    "sync_success": ("同步成功任务数", "个"),
    "sync_last_success_lag_days": ("最近同步成功滞后天数", "天"),
    "sync_scheduler_enabled": ("同步调度已启用", "0/1"),
    "sync_scheduler_running": ("同步调度运行中", "0/1"),
    "health_error_count": ("数据健康错误数", "个"),
    "health_warn_count": ("数据健康警告数", "个"),
    "health_degraded": ("数据健康降级", "0/1"),
    "sqlite_size_bytes": ("SQLite 文件大小", "bytes"),
    "market_total_bars": ("行情总 K 线数", "条"),
    "market_stale_symbols": ("行情陈旧标的数", "个"),
    "indices_count": ("指数数量", "个"),
    "indices_lag_days": ("指数数据滞后天数", "天"),
    "valuation_stale_count": ("估值陈旧项数", "个"),
    "market_turnover_days": ("成交额数据天数", "天"),
    "market_turnover_rows": ("成交额数据行数", "条"),
    "market_turnover_lag_days": ("成交额数据滞后天数", "天"),
    "legacy_bar_count": ("旧版行情 K 线数", "条"),
    "macro_last_sync_age_hours": ("宏观数据最近同步耗时", "小时"),
    "tasks_total": ("任务总数", "个"),
    "tasks_failed": ("失败任务数", "个"),
    "tasks_running": ("运行中任务数", "个"),
    "tasks_missing_run": ("缺少运行记录任务数", "个"),
    "tasks_disabled": ("已停用任务数", "个"),
    "tasks_cancelled": ("已取消任务数", "个"),
    "validation": ("数据校验异常项", "项"),
    "validation_errors": ("数据校验异常项", "项"),
    "validation_failed": ("数据校验失败项", "项"),
    "validation_issues": ("数据校验问题项", "项"),
    "validation_pending": ("数据校验待处理项", "项"),
    "validation_passed": ("数据校验通过项", "项"),
    "validation_ok": ("数据校验通过项", "项"),
    "validation_total": ("数据校验总项数", "项"),
    "validation_score": ("数据校验得分", "分"),
    "validation_error_count": ("数据校验异常项", "项"),
    "validation_failure_count": ("数据校验失败项", "项"),
    "validation_passed_count": ("数据校验通过项", "项"),
    "validation_total_count": ("数据校验总项数", "项"),
    "validation_lag_days": ("数据校验滞后天数", "天"),
    "data_lag_days": ("数据滞后天数", "天"),
    "task_lag_days": ("任务滞后天数", "天"),
    "record_count": ("记录数", "条"),
    "records": ("记录数", "条"),
    "success_rate": ("成功率", "%"),
    "error_rate": ("错误率", "%"),
    "duration_ms": ("耗时", "ms"),
    "duration_seconds": ("耗时", "秒"),
    "queue_size": ("队列长度", "个"),
    "pending_tasks": ("待处理任务数", "个"),
    "active_users": ("活跃用户数", "个"),
    "online_users": ("在线用户数", "个"),
}

_SKIP_KEY_PARTS = ("sample", "top_errors", "message")
_SKIP_KEY_EXACT = {
    "raw",
    "output",
    "stdout",
    "stderr",
    "detail",
    "details",
    "reason",
    "suggestion",
    "evidence",
    "text",
}

_FALLBACK_INDICATORS: dict[str, list[dict[str, Any]]] = {
    "server": [
        {"key": "cpu_percent", "warning": 85, "critical": 95},
        {"key": "memory_percent", "warning": 85, "critical": 95},
        {"key": "disk_max_percent", "warning": 80, "critical": 90},
        {"key": "inode_max_percent", "warning": 80, "critical": 90},
        {"key": "load_1m", "warning": 4, "critical": 8},
    ],
    "application": [
        {"key": "response_ms", "warning": 3000, "critical": 10000},
        {"key": "http_status", "warning": 400, "critical": 500},
        {"key": "service_active", "mode": "min", "warning": 1, "critical": 1},
    ],
    "business": [],
}


def _as_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, (int, float)):
        number = float(value)
        if math.isfinite(number):
            return number
    return None


def _should_skip_key(key: str) -> bool:
    segment = key.strip().lower()
    if not segment or segment.startswith("_"):
        return True
    if segment in _SKIP_KEY_EXACT:
        return True
    if segment.startswith("raw_") or segment.endswith("_raw"):
        return True
    return any(token in segment for token in _SKIP_KEY_PARTS)


def flatten_metrics(metrics: dict[str, Any]) -> dict[str, float]:
    """Flatten nested numeric metrics to dotted keys.

    Numeric lists yield at most the first three entries using ``_1``..``_3``
    suffixes. Large/text fields (``sample``, ``top_errors``, ``message`` and
    similar) are skipped. Traversal is capped at four key depths and 120 items.
    """
    if not isinstance(metrics, dict) or not metrics:
        return {}
    result: dict[str, float] = {}

    def walk(node: dict[str, Any], prefix: str, depth: int) -> None:
        for raw_key, value in node.items():
            if len(result) >= MAX_METRICS:
                return
            key = str(raw_key)
            if _should_skip_key(key):
                continue
            path = f"{prefix}.{key}" if prefix else key
            path_depth = depth + 1
            if path_depth > MAX_DEPTH:
                continue
            number = _as_number(value)
            if number is not None:
                result[path] = number
                continue
            if isinstance(value, dict):
                walk(value, path, path_depth)
            elif isinstance(value, (list, tuple)):
                for index, entry in enumerate(value[:MAX_LIST_ITEMS], start=1):
                    if len(result) >= MAX_METRICS:
                        return
                    entry_number = _as_number(entry)
                    if entry_number is not None:
                        result[f"{path}_{index}"] = entry_number

    walk(metrics, "", 0)
    return result


def _candidate_keys(key: Any) -> list[str]:
    text = str(key or "").strip()
    if not text:
        return []
    candidates = [text, text.lower()]
    tail = text.rsplit(".", 1)[-1]
    if tail.lower() not in {item.lower() for item in candidates}:
        candidates.extend([tail, tail.lower()])
    base = re.sub(r"_\d+$", "", tail)
    if base and base.lower() not in {item.lower() for item in candidates}:
        candidates.extend([base, base.lower()])
    deduped: list[str] = []
    seen: set[str] = set()
    for item in candidates:
        lowered = item.lower()
        if lowered not in seen:
            seen.add(lowered)
            deduped.append(item)
    return deduped


def _metric_meta(key: Any) -> tuple[str, str] | None:
    for candidate in _candidate_keys(key):
        meta = _METRIC_META.get(candidate.lower())
        if meta is not None:
            return meta
    return None


def _infer_unit(key: Any) -> str:
    text = str(key or "").strip().lower()
    if not text:
        return ""
    tail = re.sub(r"_\d+$", "", text.rsplit(".", 1)[-1])
    for suffix, unit in (
        ("_percent", "%"),
        ("_pct", "%"),
        ("_bytes", "bytes"),
        ("_milliseconds", "ms"),
        ("_ms", "ms"),
        ("_seconds", "秒"),
        ("_sec", "秒"),
        ("_days", "天"),
        ("_hours", "小时"),
        ("_count", "个"),
        ("_total", "个"),
        ("_failed", "个"),
        ("_failures", "个"),
        ("_errors", "个"),
        ("_units", "个"),
        ("_jobs", "个"),
        ("_connections", "个"),
        ("_pending", "个"),
    ):
        if tail.endswith(suffix):
            return unit
    return ""


def metric_label(key: Any) -> str:
    """Return the Chinese label for a metric key, or the key itself if unknown."""
    meta = _metric_meta(key)
    if meta is not None:
        return meta[0]
    tail = str(key or "").rsplit(".", 1)[-1]
    if tail.startswith("check_status_"):
        return f"检查状态（{tail[len('check_status_') :]}）"
    return str(key)


def metric_unit(key: Any) -> str:
    """Return the unit for a metric key (possibly an empty string)."""
    meta = _metric_meta(key)
    if meta is not None:
        return meta[1]
    tail = str(key or "").rsplit(".", 1)[-1]
    if tail.startswith("check_status_"):
        return "0/1"
    return _infer_unit(key)


def extract_metric_samples(metrics: dict[str, Any]) -> list[tuple[str, float, str]]:
    """Return ``(key, value, unit)`` samples for every flattened numeric metric.

    Status-like numeric metrics (``http_status``, ``service_active`` …) are
    retained; only non-numeric/text fields filtered by :func:`flatten_metrics`
    are excluded.
    """
    return [
        (key, float(value), metric_unit(key)) for key, value in flatten_metrics(metrics).items()
    ][:MAX_METRICS]


def _threshold(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def evaluate_indicator(value: float | None, spec: dict[str, Any]) -> str:
    """Evaluate one indicator value against warning/critical thresholds.

    ``max`` mode (default) degrades at ``value >= warning/critical``; ``min``
    mode degrades at ``value < warning/critical`` so a minimum acceptable value
    of 1 keeps ``service_active=1`` healthy. ``None`` or non-numeric values
    return ``UNKNOWN`` without raising.
    """
    if value is None or isinstance(value, bool):
        if isinstance(value, bool):
            number = 1.0 if value else 0.0
        else:
            return "UNKNOWN"
    else:
        try:
            number = float(value)
        except (TypeError, ValueError):
            return "UNKNOWN"
    if not math.isfinite(number):
        return "UNKNOWN"
    spec = spec if isinstance(spec, dict) else {}
    mode = str(spec.get("mode") or "max").strip().lower()
    warning = _threshold(spec.get("warning"))
    critical = _threshold(spec.get("critical"))
    if mode == "min":
        if critical is not None and number < critical:
            return "CRITICAL"
        if warning is not None and number < warning:
            return "WARNING"
        return "OK"
    if critical is not None and number >= critical:
        return "CRITICAL"
    if warning is not None and number >= warning:
        return "WARNING"
    return "OK"


def _iso_time(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def indicator_rows(
    item: dict[str, Any],
    metrics: dict[str, Any] | None,
    observed_at: Any,
) -> list[dict[str, Any]]:
    """Build display rows for KPIs that currently have a numeric value.

    Configured ``item["indicators"]`` are evaluated first; otherwise generic
    server/application indicators are used. Indicators whose key is absent from
    the flattened metrics are skipped (missing data is already reflected by the
    check's own status/message). At most eight rows are returned.
    """
    if not isinstance(item, dict):
        return []
    flat = flatten_metrics(metrics) if isinstance(metrics, dict) else {}
    layer = layer_for_item(item)
    configured = item.get("indicators")
    if isinstance(configured, list) and configured:
        specs: list[Any] = configured
    else:
        specs = _FALLBACK_INDICATORS.get(layer, [])
    check_id = str(item.get("id") or "")
    check_name = str(item.get("name") or check_id)
    category = str(item.get("category") or "")
    service = str(item.get("service") or CATEGORY_LABELS.get(category) or check_name)
    timestamp = _iso_time(observed_at)

    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for spec in specs:
        if len(rows) >= MAX_INDICATORS:
            break
        if not isinstance(spec, dict):
            continue
        key = str(spec.get("key") or "").strip()
        if not key or key in seen or key not in flat:
            continue
        value = flat[key]
        label = spec.get("label") or metric_label(key)
        unit = spec["unit"] if spec.get("unit") is not None else metric_unit(key)
        rows.append(
            {
                "id": f"{check_id}:{key}",
                "key": key,
                "label": str(label),
                "value": value,
                "unit": str(unit),
                "status": evaluate_indicator(value, spec),
                "check_id": check_id,
                "check_name": check_name,
                "layer": layer,
                "service": service,
                "observed_at": timestamp,
            }
        )
        seen.add(key)
    return rows
