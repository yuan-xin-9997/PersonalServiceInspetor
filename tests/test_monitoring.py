from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.database import Database, MetricSample
from app.domain.kpi import (
    evaluate_indicator,
    extract_metric_samples,
    flatten_metrics,
    indicator_rows,
    metric_label,
    metric_unit,
)
from app.engine import InspectionEngine
from app.main import create_app
from app.schemas import CheckResult
from app.services.monitoring import aggregate_status, overview, prune_metric_samples, query_series
from app.settings_store import SettingsStore

TZ = ZoneInfo("Asia/Shanghai")


def monitoring_checks() -> list[dict]:
    return [
        {
            "id": "host-ubuntu",
            "name": "Ubuntu 主机",
            "category": "host",
            "type": "fake",
            "service": "Ubuntu 应用服务器",
            "indicators": [
                {"key": "cpu_percent", "label": "CPU 使用率", "unit": "%", "warning": 80, "critical": 90}
            ],
        },
        {
            "id": "svc-idss-health",
            "name": "IDSS 健康接口",
            "category": "service",
            "type": "fake",
            "service": "投资决策支持系统",
            "indicators": [
                {
                    "key": "response_ms",
                    "label": "响应时间",
                    "unit": "ms",
                    "warning": 1000,
                    "critical": 3000,
                },
                {
                    "key": "service_active",
                    "label": "服务存活",
                    "unit": "",
                    "mode": "min",
                    "warning": 1,
                    "critical": 1,
                },
            ],
        },
        {
            "id": "biz-idss-health",
            "name": "IDSS 数据健康",
            "category": "business",
            "type": "fake",
            "service": "投资决策支持系统",
            "indicators": [
                {
                    "key": "market_lag_days",
                    "label": "行情落后天数",
                    "unit": "天",
                    "warning": 5,
                    "critical": 15,
                },
                {
                    "key": "recent_task_failures",
                    "label": "近期任务失败数",
                    "unit": "个",
                    "warning": 1,
                    "critical": 3,
                },
            ],
        },
    ]


class MetricsRunner:
    def __init__(self, results: dict[str, tuple[str, dict]]):
        self.results = results
        self.calls: list[str] = []

    async def run(self, item):
        self.calls.append(item["id"])
        status, metrics = self.results[item["id"]]
        return CheckResult(
            item["id"],
            item["name"],
            item["category"],
            item["type"],
            status,
            f"status={status}",
            datetime.now(TZ),
            12.5,
            dict(metrics),
        )


def default_results() -> dict[str, tuple[str, dict]]:
    return {
        "host-ubuntu": ("OK", {"cpu_percent": 42.5, "memory_percent": 61.2}),
        "svc-idss-health": ("WARNING", {"response_ms": 1200, "http_status": 200, "service_active": 1}),
        "biz-idss-health": (
            "CRITICAL",
            {"market_lag_days": 16, "recent_task_failures": 0, "sync_failed": 1},
        ),
    }


def test_kpi_helpers_and_indicator_thresholds():
    flat = flatten_metrics(
        {
            "cpu_percent": 12.5,
            "counts": {"error": 3, "warning": 2},
            "samples": ["secret text"],
            "message": "do not chart",
            "flags": [1, 0],
        }
    )
    assert flat == {
        "cpu_percent": 12.5,
        "counts.error": 3,
        "counts.warning": 2,
        "flags_1": 1.0,
        "flags_2": 0.0,
    }
    assert extract_metric_samples({"cpu_percent": 1}) == [("cpu_percent", 1.0, "%")]

    assert evaluate_indicator(80, {"warning": 80, "critical": 90}) == "WARNING"
    assert evaluate_indicator(90, {"warning": 80, "critical": 90}) == "CRITICAL"
    assert evaluate_indicator(79.9, {"warning": 80, "critical": 90}) == "OK"
    assert evaluate_indicator(1, {"mode": "min", "warning": 1, "critical": 1}) == "OK"
    assert evaluate_indicator(0, {"mode": "min", "warning": 1, "critical": 1}) == "CRITICAL"
    assert evaluate_indicator(2, {"mode": "min", "warning": 3, "critical": 1}) == "WARNING"
    assert evaluate_indicator(None, {"warning": 1, "critical": 2}) == "UNKNOWN"
    assert evaluate_indicator(float("nan"), {"warning": 1}) == "UNKNOWN"

    rows = indicator_rows(
        {
            "id": "biz",
            "name": "业务",
            "category": "business",
            "service": "IDSS",
            "indicators": [
                {"key": "market_lag_days", "label": "行情落后天数", "unit": "天", "warning": 5, "critical": 15},
                {"key": "missing_metric", "warning": 1},
            ],
        },
        {"market_lag_days": 7},
        "2026-01-01T10:00:00+08:00",
    )
    assert len(rows) == 1
    assert rows[0]["id"] == "biz:market_lag_days"
    assert rows[0]["status"] == "WARNING"
    assert rows[0]["layer"] == "business"
    assert rows[0]["observed_at"] == "2026-01-01T10:00:00+08:00"
    assert metric_label("cpu_percent") == "CPU 使用率"
    assert metric_unit("market_lag_days") == "天"
    assert aggregate_status({"OK": 0}, 0) == "UNKNOWN"
    assert aggregate_status({"OK": 1}, 1) == "OK"
    assert aggregate_status({"OK": 1, "WARNING": 1}, 2) == "WARNING"


async def build_engine(settings_factory, checks=None, results=None):
    settings = settings_factory(checks or monitoring_checks())
    database = Database(settings.database_url)
    database.create_all()
    store = SettingsStore(database, settings)
    runner = MetricsRunner(results or default_results())
    engine = InspectionEngine(settings, database, runner=runner, store=store)
    return settings, database, store, engine, runner


@pytest.mark.asyncio
async def test_engine_samples_and_layered_overview(settings_factory):
    _, database, _, engine, _ = await build_engine(settings_factory)
    result = await engine.run_all(trigger="test")
    assert result["status"] == "SUCCESS"
    assert result["counts"] == {"OK": 1, "WARNING": 1, "CRITICAL": 1, "UNKNOWN": 0}

    with database.session() as session:
        samples = list(session.scalars(select(MetricSample)))
    assert samples
    layers = {row.layer for row in samples}
    assert layers == {"server", "application", "business"}
    assert all(row.run_id == samples[0].run_id for row in samples)
    cpu = [row for row in samples if row.check_id == "host-ubuntu" and row.metric_key == "cpu_percent"]
    assert cpu and cpu[0].value == 42.5 and cpu[0].unit == "%"
    business_sample = next(row for row in samples if row.metric_key == "market_lag_days")
    assert business_sample.labels == {"service": "投资决策支持系统"}

    view = overview(engine)
    assert view["generated_at"]
    assert [layer["id"] for layer in view["layers"]] == ["server", "application", "business"]
    assert [layer["label"] for layer in view["layers"]] == ["服务器层", "应用层", "业务层"]
    assert view["overall_status"] == "CRITICAL"
    assert view["counts"] == {"OK": 1, "WARNING": 1, "CRITICAL": 1, "UNKNOWN": 0}

    server, application, business = view["layers"]
    assert server["status"] == "OK" and server["total"] == 1
    assert server["checks"][0]["metrics"]["cpu_percent"] == 42.5
    assert application["status"] == "WARNING"
    assert business["status"] == "CRITICAL"

    by_id = {row["id"]: row for row in view["kpis"]}
    assert by_id["host-ubuntu:cpu_percent"]["status"] == "OK"
    assert by_id["svc-idss-health:response_ms"]["status"] == "WARNING"
    assert by_id["biz-idss-health:market_lag_days"]["value"] == 16
    assert by_id["biz-idss-health:market_lag_days"]["status"] == "CRITICAL"
    assert by_id["biz-idss-health:recent_task_failures"]["status"] == "OK"
    assert all(row["layer"] == "business" for row in business["indicators"])
    assert {row["name"] for row in view["services"]} == {"Ubuntu 应用服务器", "投资决策支持系统"}
    catalog = {(row["check_id"], row["metric_key"]): row for row in view["metric_catalog"]}
    assert catalog[("biz-idss-health", "market_lag_days")]["latest"] == 16
    assert catalog[("biz-idss-health", "market_lag_days")]["layer"] == "business"
    # Configured KPI labels/units win over the generic metric dictionary.
    assert catalog[("biz-idss-health", "market_lag_days")]["label"] == "行情落后天数"
    assert catalog[("biz-idss-health", "market_lag_days")]["unit"] == "天"
    assert catalog[("svc-idss-health", "service_active")]["label"] == "服务存活"
    assert catalog[("svc-idss-health", "service_active")]["unit"] == ""
    assert view["trend"]

    series = query_series(database, engine.settings, "host-ubuntu", "cpu_percent", hours=24)
    assert series["label"] == "CPU 使用率"
    assert series["unit"] == "%"
    assert series["summary"]["latest"] == 42.5
    assert series["summary"]["count"] == 1
    assert len(series["items"]) == 1
    assert series["items"][0]["observed_at"]

    business_series = query_series(
        database, engine.settings, "biz-idss-health", "market_lag_days", hours=24
    )
    assert business_series["label"] == "行情落后天数"
    assert business_series["unit"] == "天"
    assert business_series["summary"]["latest"] == 16

    flag_series = query_series(
        database, engine.settings, "svc-idss-health", "service_active", hours=24
    )
    assert flag_series["label"] == "服务存活"
    assert flag_series["unit"] == ""


@pytest.mark.asyncio
async def test_overview_respects_disabled_checks(settings_factory):
    checks = monitoring_checks() + [
        {
            "id": "host-disabled",
            "name": "已停用主机检查",
            "category": "host",
            "type": "fake",
            "service": "备用服务器",
            "indicators": [{"key": "cpu_percent", "warning": 80, "critical": 90}],
        }
    ]
    results = default_results()
    results["host-disabled"] = ("OK", {"cpu_percent": 1.0})
    _, _, store, engine, runner = await build_engine(settings_factory, checks=checks, results=results)
    store.set_check_enabled("host-disabled", False)
    await engine.run_all(trigger="test")
    assert "host-disabled" not in runner.calls

    view = overview(engine)
    server = view["layers"][0]
    assert server["total"] == 1
    assert server["status"] == "OK"
    assert {check["check_id"]: check["enabled"] for check in server["checks"]} == {
        "host-ubuntu": True,
        "host-disabled": False,
    }
    assert all(row["check_id"] != "host-disabled" for row in view["kpis"])
    assert all(row["check_id"] != "host-disabled" for row in view["metric_catalog"])
    assert all(service["name"] != "备用服务器" for service in view["services"])


def test_query_series_legacy_fallback_and_retention(settings_factory):
    settings = settings_factory()
    settings.monitoring = {"retention_days": 30}
    database = Database(settings.database_url)
    database.create_all()
    now = datetime.now(TZ)
    with database.session() as session:
        session.add_all(
            [
                MetricSample(
                    run_id="old",
                    check_id="legacy",
                    layer="server",
                    category="host",
                    metric_key="cpu_percent",
                    value=99.0,
                    unit="%",
                    labels={},
                    observed_at=now - timedelta(days=45),
                ),
                MetricSample(
                    run_id="new",
                    check_id="legacy",
                    layer="server",
                    category="host",
                    metric_key="cpu_percent",
                    value=12.0,
                    unit="%",
                    labels={},
                    observed_at=now - timedelta(hours=1),
                ),
            ]
        )

    assert prune_metric_samples(database, settings) == 1
    series = query_series(database, settings, "legacy", "cpu_percent", hours=24)
    assert [point["value"] for point in series["items"]] == [12.0]
    assert series["summary"]["avg"] == 12.0

    # A database without metric_samples rows reconstructs the graph from check_results.
    with database.session() as session:
        session.query(MetricSample).delete()
        from app.database import CheckResultRecord

        for minutes_ago, value in [(120, 10.0), (60, 20.0)]:
            session.add(
                CheckResultRecord(
                    run_id="legacy-run",
                    check_id="legacy-http",
                    name="Legacy HTTP",
                    category="service",
                    check_type="http",
                    status="OK",
                    message="ok",
                    latency_ms=5,
                    metrics={"response_ms": value},
                    observed_at=now - timedelta(minutes=minutes_ago),
                )
            )
    series = query_series(database, settings, "legacy-http", "response_ms", hours=24)
    assert [point["value"] for point in series["items"]] == [10.0, 20.0]
    assert series["summary"] == {"latest": 20.0, "min": 10.0, "max": 20.0, "avg": 15.0, "count": 2}


@pytest.mark.asyncio
async def test_monitoring_api_permissions_and_responses(settings_factory):
    settings = settings_factory(monitoring_checks())
    app = create_app(settings, start_scheduler=False)
    with TestClient(app) as client:
        assert client.get("/api/monitoring/overview").status_code == 401
        assert client.get("/api/monitoring/metrics?check_id=x&metric_key=y").status_code == 401

        runtime = app.state.runtime
        runtime.engine.runner = MetricsRunner(default_results())
        client.post("/login", data={"username": "admin", "password": "test-password"})
        assert client.get("/api/monitoring/overview").status_code == 200
        assert client.post("/api/run").status_code == 200
        response = client.get("/api/monitoring/overview?days=7")
        assert response.status_code == 200
        payload = response.json()
        assert len(payload["layers"]) == 3
        assert payload["kpis"]
        assert payload["metric_catalog"]
        assert payload["generated_at"]

        metrics = client.get(
            "/api/monitoring/metrics",
            params={"check_id": "host-ubuntu", "metric_key": "cpu_percent", "hours": 24},
        )
        assert metrics.status_code == 200
        body = metrics.json()
        assert body["check_id"] == "host-ubuntu"
        assert body["metric_key"] == "cpu_percent"
        assert body["summary"]["latest"] == 42.5
        assert body["items"]
        assert client.get(
            "/api/monitoring/metrics",
            params={"check_id": "host-ubuntu", "metric_key": "cpu_percent", "hours": 721},
        ).status_code == 422
        assert client.get("/api/monitoring/metrics").status_code == 422

        # Removing dashboard from the viewer must block both monitoring endpoints.
        client.post("/login", data={"username": "admin", "password": "test-password"})
        assert client.put(
            "/api/users/viewer/permissions", json={"pages": ["history"]}
        ).status_code == 200
        client.post("/login", data={"username": "viewer", "password": "view-password"})
        denied = client.get("/api/monitoring/overview")
        assert denied.status_code == 403
        assert denied.json()["detail"] == "无页面访问权限"
        assert client.get(
            "/api/monitoring/metrics",
            params={"check_id": "host-ubuntu", "metric_key": "cpu_percent"},
        ).status_code == 403

        client.post("/login", data={"username": "admin", "password": "test-password"})
        granted = client.put("/api/users/viewer/permissions", json={"pages": ["dashboard"]})
        assert granted.status_code == 200
        client.post("/login", data={"username": "viewer", "password": "view-password"})
        assert client.get("/api/monitoring/overview").status_code == 200
        assert client.get(
            "/api/monitoring/metrics",
            params={"check_id": "host-ubuntu", "metric_key": "cpu_percent"},
        ).status_code == 200
