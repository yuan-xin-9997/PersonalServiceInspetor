"""Layered monitoring views built on top of inspection states and metric samples."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import delete, desc, func, select

from ..core.config import Settings
from ..db.database import Database
from ..db.models import CheckResultRecord, MetricSample
from ..domain.kpi import flatten_metrics, indicator_rows, metric_label, metric_unit
from ..domain.layers import (
    CATEGORY_LABELS,
    LAYER_DESCRIPTIONS,
    LAYER_LABELS,
    LAYER_ORDER,
    layer_for_item,
)
from .engine import STATUS_KEYS, InspectionEngine

GENERIC_INDICATORS: dict[str, list[dict[str, Any]]] = {
    "server": [
        {"key": "cpu_percent", "label": "CPU 使用率", "unit": "%", "warning": 85, "critical": 95},
        {"key": "memory_percent", "label": "内存使用率", "unit": "%", "warning": 85, "critical": 95},
        {"key": "disk_max_percent", "label": "磁盘最高使用率", "unit": "%", "warning": 80, "critical": 90},
        {"key": "inode_max_percent", "label": "Inode 最高使用率", "unit": "%", "warning": 80, "critical": 90},
        {"key": "swap_percent", "label": "Swap 使用率", "unit": "%", "warning": 50, "critical": 80},
        {"key": "failed_units", "label": "失败 systemd 单元", "unit": "个", "warning": 1, "critical": 1},
    ],
    "application": [
        {"key": "service_active", "label": "服务运行", "unit": "", "mode": "min", "warning": 1, "critical": 1},
        {"key": "response_ms", "label": "响应耗时", "unit": "ms", "warning": 3000, "critical": 10000},
        {"key": "http_status", "label": "HTTP 状态", "unit": "", "warning": 399, "critical": 499},
        {"key": "service_restarts", "label": "服务重启次数", "unit": "次", "warning": 1, "critical": 3},
    ],
    "business": [],
}


def aggregate_status(counts: dict[str, int], total: int) -> str:
    if total <= 0:
        return "UNKNOWN"
    if counts.get("CRITICAL"):
        return "CRITICAL"
    if counts.get("WARNING"):
        return "WARNING"
    if counts.get("UNKNOWN"):
        return "UNKNOWN" if counts["UNKNOWN"] == total else "WARNING"
    return "OK"


def _iso(settings: Settings, value: datetime | None) -> str | None:
    if not value:
        return None
    aware = value if value.tzinfo else value.replace(tzinfo=ZoneInfo(settings.timezone))
    return aware.isoformat()


def _latest_results(database: Database, check_ids: list[str]) -> dict[str, CheckResultRecord]:
    if not check_ids:
        return {}
    with database.session() as session:
        latest_ids = (
            select(func.max(CheckResultRecord.id).label("id"))
            .where(CheckResultRecord.check_id.in_(check_ids))
            .group_by(CheckResultRecord.check_id)
            .subquery()
        )
        rows = session.scalars(
            select(CheckResultRecord).join(latest_ids, CheckResultRecord.id == latest_ids.c.id)
        )
        return {row.check_id: row for row in rows}


def _configured_indicator_spec(
    settings: Settings, check_id: str, metric_key: str
) -> dict[str, Any] | None:
    """Return the indicator spec configured for a check/metric pair, if any.

    Configured ``indicators`` carry the operator-facing label and unit used on
    KPI cards. The metric catalog and trend series prefer that metadata so the
    selector, chart and cards all show the same wording.
    """
    for item in getattr(settings, "checks", []) or []:
        if item.get("id") != check_id:
            continue
        for spec in item.get("indicators") or []:
            if isinstance(spec, dict) and spec.get("key") == metric_key:
                return spec
        return None
    return None


def _normalize_indicator(
    row: dict[str, Any],
    item: dict[str, Any],
    state: dict[str, Any],
    *,
    layer: str,
    service: str,
) -> dict[str, Any]:
    return {
        **row,
        "check_id": row.get("check_id", item["id"]),
        "check_name": row.get("check_name", item["name"]),
        "layer": row.get("layer", layer),
        "layer_label": LAYER_LABELS.get(layer, layer),
        "service": row.get("service") or service,
        "observed_at": row.get("observed_at") or state.get("last_checked_at"),
    }


def overview(engine: InspectionEngine, days: int = 30) -> dict[str, Any]:
    """Return the complete monitoring overview for the three-layer dashboard."""
    settings = engine.settings
    base = engine.summary()
    states: list[dict[str, Any]] = base["states"]
    configured = {item["id"]: item for item in engine.configured_checks()}
    latest = _latest_results(engine.database, [state["check_id"] for state in states])

    flat_by_check: dict[str, dict[str, float]] = {}
    for state in states:
        row = latest.get(state["check_id"])
        flat = flatten_metrics(row.metrics or {}) if row else {}
        flat_by_check[state["check_id"]] = flat
        state["metrics"] = flat
        item = configured.get(state["check_id"], {})
        state["layer"] = layer_for_item(item) if item else state.get("layer", "application")
        if item:
            state["service"] = item.get("service") or CATEGORY_LABELS.get(item["category"], item["category"])
            state["description"] = item.get("description", "")

    layers: list[dict[str, Any]] = []
    all_kpis: list[dict[str, Any]] = []
    catalog: list[dict[str, Any]] = []
    service_groups: dict[tuple[str, str], list[dict[str, Any]]] = {}

    for layer in LAYER_ORDER:
        layer_states = [state for state in states if state.get("layer") == layer]
        enabled = [state for state in layer_states if state["enabled"]]
        counts = Counter(state["status"] for state in enabled)
        count_map = {key: counts.get(key, 0) for key in STATUS_KEYS}
        indicators: list[dict[str, Any]] = []
        for state in enabled:
            item = configured.get(state["check_id"], {})
            service = state.get("service") or CATEGORY_LABELS.get(state["category"], state["category"])
            specs = item.get("indicators")
            if not specs:
                specs = GENERIC_INDICATORS.get(layer, [])
            spec_by_key = {
                str(spec.get("key")): spec
                for spec in specs
                if isinstance(spec, dict) and spec.get("key") is not None
            }
            rows = indicator_rows(
                {**item, "indicators": specs},
                state.get("metrics") or {},
                state.get("last_checked_at") or state.get("last_success_at"),
            )
            for row in rows:
                normalized = _normalize_indicator(row, item, state, layer=layer, service=service)
                indicators.append(normalized)
            # Group services from the enabled checks (stable order by service name).
            key = (layer, service)
            service_groups.setdefault(key, []).append(state)

            for metric_key, value in sorted((state.get("metrics") or {}).items()):
                spec = spec_by_key.get(metric_key) or {}
                catalog.append(
                    {
                        "check_id": state["check_id"],
                        "check_name": state["name"],
                        "layer": layer,
                        "service": service,
                        "metric_key": metric_key,
                        "label": str(spec.get("label") or metric_label(metric_key)),
                        "unit": str(
                            spec["unit"]
                            if spec.get("unit") is not None
                            else metric_unit(metric_key)
                        ),
                        "latest": value,
                        "status": state["status"],
                        "observed_at": state["last_checked_at"],
                    }
                )

        # De-duplicate KPI cards by id while preserving deterministic order.
        seen: set[str] = set()
        unique_indicators: list[dict[str, Any]] = []
        for row in indicators:
            key = str(row.get("id") or f"{row.get('check_id')}:{row.get('key')}")
            if key in seen:
                continue
            seen.add(key)
            unique_indicators.append(row)
        all_kpis.extend(unique_indicators)

        layers.append(
            {
                "id": layer,
                "label": LAYER_LABELS[layer],
                "description": LAYER_DESCRIPTIONS.get(layer, ""),
                "status": aggregate_status(count_map, len(enabled)),
                "total": len(enabled),
                "counts": count_map,
                "checks": layer_states,
                "indicators": unique_indicators,
            }
        )

    services: list[dict[str, Any]] = []
    for (layer, service), items in service_groups.items():
        counts = Counter(state["status"] for state in items)
        count_map = {key: counts.get(key, 0) for key in STATUS_KEYS}
        services.append(
            {
                "name": service,
                "layer": layer,
                "layer_label": LAYER_LABELS.get(layer, layer),
                "status": aggregate_status(count_map, len(items)),
                "total": len(items),
                "counts": count_map,
            }
        )
    services.sort(key=lambda row: (LAYER_ORDER.index(row["layer"]), row["name"]))

    generated_at = _iso(settings, datetime.now(ZoneInfo(settings.timezone)))
    return {
        **base,
        "generated_at": generated_at,
        "layers": layers,
        "services": services,
        "kpis": all_kpis,
        "metric_catalog": catalog,
        "trend": engine.history(days=max(1, min(days, 30))),
    }


def query_series(
    database: Database,
    settings: Settings,
    check_id: str,
    metric_key: str,
    hours: int = 24,
) -> dict[str, Any]:
    hours = max(1, min(int(hours), 720))
    now = datetime.now(ZoneInfo(settings.timezone))
    cutoff = now - timedelta(hours=hours)
    with database.session() as session:
        rows = list(
            session.scalars(
                select(MetricSample)
                .where(
                    MetricSample.check_id == check_id,
                    MetricSample.metric_key == metric_key,
                    MetricSample.observed_at >= cutoff,
                )
                .order_by(desc(MetricSample.observed_at), desc(MetricSample.id))
                .limit(5000)
            )
        )
        rows.reverse()
        points = [
            {"observed_at": _iso(settings, row.observed_at), "value": row.value}
            for row in rows
        ]
        unit = rows[-1].unit if rows else None

        if not points:
            # Legacy databases predate the metric_samples table; reconstruct the series
            # from the latest check_results rows so charts work immediately after upgrade.
            legacy = list(
                session.scalars(
                    select(CheckResultRecord)
                    .where(
                        CheckResultRecord.check_id == check_id,
                        CheckResultRecord.observed_at >= cutoff,
                    )
                    .order_by(desc(CheckResultRecord.observed_at), desc(CheckResultRecord.id))
                    .limit(2000)
                )
            )
            legacy.reverse()
            for row in legacy:
                flat = flatten_metrics(row.metrics or {})
                if metric_key in flat:
                    points.append(
                        {"observed_at": _iso(settings, row.observed_at), "value": flat[metric_key]}
                    )

    values = [float(point["value"]) for point in points]
    summary = {
        "latest": values[-1] if values else None,
        "min": min(values) if values else None,
        "max": max(values) if values else None,
        "avg": round(sum(values) / len(values), 4) if values else None,
        "count": len(values),
    }
    spec = _configured_indicator_spec(settings, check_id, metric_key)
    return {
        "check_id": check_id,
        "metric_key": metric_key,
        "label": str(spec.get("label") or metric_label(metric_key)) if spec else metric_label(metric_key),
        "unit": (
            str(spec["unit"])
            if spec is not None and spec.get("unit") is not None
            else (unit if unit is not None else metric_unit(metric_key))
        ),
        "hours": hours,
        "summary": summary,
        "items": points,
    }


def prune_metric_samples(database: Database, settings: Settings) -> int:
    monitoring = settings.monitoring if hasattr(settings, "monitoring") else settings.app.get("monitoring", {})
    try:
        retention_days = int((monitoring or {}).get("retention_days", 30))
    except (TypeError, ValueError):
        retention_days = 30
    retention_days = max(1, min(retention_days, 3650))
    cutoff = datetime.now(ZoneInfo(settings.timezone)) - timedelta(days=retention_days)
    with database.session() as session:
        result = session.execute(delete(MetricSample).where(MetricSample.observed_at < cutoff))
        return int(result.rowcount or 0)
