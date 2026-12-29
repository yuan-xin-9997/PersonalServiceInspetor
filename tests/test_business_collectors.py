from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest
import respx

import app.collectors.business as business
from app.collectors import CheckRunner
from app.collectors.common import MissingCredential
from app.collectors.host import parse_host_output
from app.collectors.systemd import (
    UINT64_MAX,
    build_systemd_command,
    parse_systemd_output,
)

CST = ZoneInfo("Asia/Shanghai")
IDSS = "http://idss.test"
LOGIN_URL = f"{IDSS}/api/auth/login"


def cst_now() -> datetime:
    return datetime.now(CST)


def cst_text(value: datetime | None = None) -> str:
    return (value or cst_now()).strftime("%Y-%m-%d %H:%M:%S")


def login_body(token: str = "TOKEN-ABC", expires_at: object = None) -> dict:
    body: dict = {"token": token, "user": {"id": 1, "username": "tester"}}
    if expires_at is None:
        expires_at = cst_text(cst_now() + timedelta(hours=1))
    if expires_at is not ...:
        body["expires_at"] = expires_at
    return body


def set_creds(monkeypatch, username: str = "tester", password: str = "s3cret-pass") -> None:
    monkeypatch.setenv("IDSS_API_USERNAME", username)
    monkeypatch.setenv("IDSS_API_PASSWORD", password)


def clear_creds(monkeypatch) -> None:
    for name in (
        "IDSS_API_USERNAME",
        "IDSS_API_PASSWORD",
        "CUSTOM_IDSS_USER",
        "CUSTOM_IDSS_PASS",
    ):
        monkeypatch.delenv(name, raising=False)


def base_item(**overrides) -> dict:
    item = {
        "id": "biz-check",
        "name": "业务检查",
        "category": "business",
        "type": "business",
    }
    item.update(overrides)
    return item


def health_payload(status: str = "degraded", *, long_detail: bool = False) -> dict:
    today = cst_now().date()
    checks = [
        {
            "key": "sqlite",
            "label": "本地 SQLite",
            "status": "ok",
            "detail": "102.40 MB",
            "size": 107_374_182,
        },
        {
            "key": "sqlite_tables",
            "label": "业务表记录",
            "status": "ok",
            "detail": "用户 1，投资日志 2，持仓 3，交易流水 4，数据集 5",
            "counts": {"用户": 1, "投资日志": 2},
        },
        {
            "key": "task_runs",
            "label": "任务运行",
            "status": "ok",
            "detail": "最近 20 次：失败 0，运行中 1",
            "failed": 0,
            "running": 1,
        },
        {
            "key": "market_warehouse",
            "label": "行情仓库",
            "status": "warn",
            "detail": f"12345 行，最新 {today - timedelta(days=1)}，落后 1 天",
            "total": 12345,
            "last_date": (today - timedelta(days=1)).isoformat(),
            "lag_days": 1,
            "stale": [{"ts_code": "000001.SZ"}, {"ts_code": "600000.SH"}],
        },
        {
            "key": "fear_greed",
            "label": "恐贪指数",
            "status": "ok",
            "detail": f"最新 {today - timedelta(days=2)}",
            "last_date": (today - timedelta(days=2)).isoformat(),
        },
        {
            "key": "indices",
            "label": "常见指数",
            "status": "ok",
            "detail": "8 个指数",
            "count": 8,
            "last_date": (today - timedelta(days=1)).isoformat(),
        },
        {
            "key": "macro",
            "label": "宏观数据",
            "status": "ok",
            "detail": "最近同步",
            "last_sync": cst_text(cst_now() - timedelta(hours=3)),
        },
        {
            "key": "valuation",
            "label": "指数估值",
            "status": "warn",
            "detail": "10 个序列，2 个序列落后超过 30 天",
            "count": 10,
            "last_date": today.isoformat(),
            "stale_count": 2,
        },
        {
            "key": "market_turnover",
            "label": "市场成交",
            "status": "ok",
            "detail": "20 个交易日 / 500 行",
            "rows": 500,
            "days": 20,
            "last_date": (today - timedelta(days=1)).isoformat(),
        },
        {
            "key": "legacy_market",
            "label": "vnpy 旧行情库",
            "status": "ok",
            "detail": "K 线 999 条",
            "bar_count": 999,
        },
    ]
    if long_detail:
        checks[9]["detail"] = "长" * 260
    return {
        "status": status,
        "generated_at": cst_text(),
        "error_count": 0,
        "warn_count": 2,
        "checks": checks,
    }


# ---------------------------------------------------------------------------
# IDSS health data preset
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_health_preset_parses_real_shape_and_authorizes(monkeypatch):
    set_creds(monkeypatch)
    payload = health_payload(long_detail=True)
    with respx.mock(assert_all_called=False) as mock:
        login_route = mock.post(LOGIN_URL).mock(
            return_value=httpx.Response(
                200, json=login_body("SECRET-HEALTH-TOKEN")
            )
        )
        data_route = mock.get(f"{IDSS}/api/health/data").mock(
            return_value=httpx.Response(200, json=payload)
        )
        runner = CheckRunner({}, "Asia/Shanghai")
        result = await runner.run(
            base_item(
                id="idss-health",
                name="IDSS 数据健康",
                preset="idss_health_data",
                base_url=f"{IDSS}/",
                headers={"X-API-Key": "trace-key", "X-Custom": 123},
            )
        )
    assert login_route.call_count == 1
    assert data_route.call_count == 1
    request = data_route.calls[0].request
    assert request.headers["authorization"] == "Bearer SECRET-HEALTH-TOKEN"
    assert request.headers["x-api-key"] == "trace-key"
    assert request.headers["x-custom"] == "123"
    assert result.status == "WARNING"
    assert "数据健康 degraded" in result.message
    assert "错误 0 项，警告 2 项" in result.message
    assert "行情落后 1 天" in result.message
    assert "market_warehouse（行情仓库）" in result.message
    assert "valuation（指数估值）" in result.message
    assert "落后 1 天" in result.message

    metrics = result.metrics
    assert metrics["health_error_count"] == 0
    assert metrics["health_warn_count"] == 2
    assert metrics["health_degraded"] == 1
    assert metrics["sqlite_size_bytes"] == 107_374_182
    assert metrics["recent_task_failures"] == 0
    assert metrics["recent_task_running"] == 1
    assert metrics["market_total_bars"] == 12345
    assert metrics["market_lag_days"] == 1
    assert metrics["market_stale_symbols"] == 2
    assert metrics["fear_greed_lag_days"] == 2
    assert metrics["indices_count"] == 8
    assert metrics["indices_lag_days"] == 1
    assert metrics["valuation_stale_count"] == 2
    assert metrics["market_turnover_days"] == 20
    assert metrics["market_turnover_rows"] == 500
    assert metrics["market_turnover_lag_days"] == 1
    assert metrics["legacy_bar_count"] == 999
    assert 2.9 <= metrics["macro_last_sync_age_hours"] <= 3.1
    assert metrics["check_status_sqlite"] == 1
    assert metrics["check_status_sqlite_tables"] == 1
    assert metrics["check_status_task_runs"] == 1
    assert metrics["check_status_market_warehouse"] == 0
    assert metrics["check_status_fear_greed"] == 1
    assert metrics["check_status_indices"] == 1
    assert metrics["check_status_macro"] == 1
    assert metrics["check_status_valuation"] == 0
    assert metrics["check_status_market_turnover"] == 1
    assert metrics["check_status_legacy_market"] == 1
    assert len(metrics["checks"]) == 10
    assert metrics["checks"][3] == {
        "key": "market_warehouse",
        "label": "行情仓库",
        "status": "warn",
        "detail": payload["checks"][3]["detail"],
    }
    assert len(metrics["checks"][9]["detail"]) <= 200
    assert metrics["checks"][9]["detail"].endswith("…")
    assert "SECRET-HEALTH-TOKEN" not in result.message
    assert "SECRET-HEALTH-TOKEN" not in json.dumps(metrics, ensure_ascii=False)
    assert "s3cret-pass" not in result.message
    assert "s3cret-pass" not in json.dumps(metrics, ensure_ascii=False)


@pytest.mark.asyncio
async def test_health_critical_and_treat_warn_as_ok(monkeypatch):
    set_creds(monkeypatch)
    error_payload = {
        "status": "error",
        "error_count": 1,
        "warn_count": 1,
        "checks": [
            {
                "key": "sqlite",
                "label": "本地 SQLite",
                "status": "error",
                "detail": "磁盘只读",
            },
            {
                "key": "macro",
                "label": "宏观数据",
                "status": "warn",
                "detail": "同步滞后",
            },
            {
                "key": "indices",
                "label": "常见指数",
                "status": "ok",
                "detail": "8 个指数",
                "count": 8,
            },
        ],
    }
    today = cst_now().date()
    degraded_only = {
        "status": "degraded",
        "error_count": 0,
        "warn_count": 2,
        "checks": [
            {
                "key": "market_warehouse",
                "label": "行情仓库",
                "status": "warn",
                "detail": "落后 1 天",
                "total": 10,
                "last_date": (today - timedelta(days=1)).isoformat(),
                "lag_days": 1,
                "stale": [],
            },
            {
                "key": "valuation",
                "label": "指数估值",
                "status": "warn",
                "detail": "2 个落后",
                "stale_count": 2,
            },
        ],
    }

    with respx.mock(assert_all_called=False) as mock:
        mock.post(LOGIN_URL).mock(return_value=httpx.Response(200, json=login_body()))
        mock.get(f"{IDSS}/api/health/data").mock(
            return_value=httpx.Response(200, json=error_payload)
        )
        runner = CheckRunner({}, "Asia/Shanghai")
        result = await runner.run(
            base_item(id="health-error", preset="idss_health_data", base_url=IDSS)
        )
    assert result.status == "CRITICAL"
    assert result.message.startswith("数据健康 error；错误 1 项，警告 1 项")
    assert result.metrics["health_error_count"] == 1
    assert result.metrics["health_warn_count"] == 1
    assert result.metrics["health_degraded"] == 0
    assert result.metrics["check_status_sqlite"] == 0
    assert result.metrics["check_status_macro"] == 0
    assert result.metrics["check_status_indices"] == 1
    assert result.message.index("sqlite（本地 SQLite）：磁盘只读") < result.message.index(
        "macro（宏观数据）：同步滞后"
    )

    with respx.mock(assert_all_called=False) as mock:
        mock.post(LOGIN_URL).mock(return_value=httpx.Response(200, json=login_body()))
        mock.get(f"{IDSS}/api/health/data").mock(
            return_value=httpx.Response(200, json=degraded_only)
        )
        runner = CheckRunner({}, "Asia/Shanghai")
        result = await runner.run(
            base_item(
                id="health-warn-ok",
                preset="idss_health_data",
                base_url=IDSS,
                treat_warn_as_ok=True,
            )
        )
    assert result.status == "OK"
    assert result.message.startswith("数据健康 ok；错误 0 项，警告 2 项")
    assert "行情落后 1 天" in result.message
    assert result.metrics["health_degraded"] == 1
    assert result.metrics["health_warn_count"] == 2


@pytest.mark.asyncio
async def test_health_checks_not_list_is_critical(monkeypatch):
    set_creds(monkeypatch)
    with respx.mock(assert_all_called=False) as mock:
        mock.post(LOGIN_URL).mock(return_value=httpx.Response(200, json=login_body()))
        route = mock.get(f"{IDSS}/api/health/data").mock(
            return_value=httpx.Response(200, json={"status": "ok", "checks": "oops"})
        )
        runner = CheckRunner({}, "Asia/Shanghai")
        result = await runner.run(
            base_item(id="health-bad", preset="idss_health_data", base_url=IDSS)
        )
    assert route.call_count == 1
    assert result.status == "CRITICAL"
    assert "checks" in result.message
    assert result.metrics == {}


@pytest.mark.asyncio
async def test_missing_credentials_are_unknown_and_do_not_call_login(monkeypatch):
    clear_creds(monkeypatch)
    with respx.mock(assert_all_called=False) as mock:
        login_route = mock.post(LOGIN_URL).mock(
            return_value=httpx.Response(200, json=login_body())
        )
        data_route = mock.get(f"{IDSS}/api/health/data").mock(
            return_value=httpx.Response(200, json=health_payload())
        )
        runner = CheckRunner({}, "Asia/Shanghai")
        result = await runner.run(
            base_item(id="no-creds", preset="idss_health_data", base_url=IDSS)
        )
        assert result.status == "UNKNOWN"
        assert (
            result.message
            == "缺少业务接口凭据环境变量: IDSS_API_USERNAME, IDSS_API_PASSWORD"
        )
        assert result.metrics == {}

        custom = await runner.run(
            base_item(
                id="no-creds-custom",
                preset="idss_health_data",
                base_url=IDSS,
                username_env="CUSTOM_IDSS_USER",
                password_env="CUSTOM_IDSS_PASS",
            )
        )
        assert custom.status == "UNKNOWN"
        assert custom.message == "缺少业务接口凭据环境变量: CUSTOM_IDSS_USER, CUSTOM_IDSS_PASS"

        monkeypatch.setenv("IDSS_API_USERNAME", "only-user")
        only_user = await runner.run(
            base_item(
                id="missing-pass",
                preset="idss_health_data",
                base_url=IDSS,
            )
        )
        assert only_user.status == "UNKNOWN"
        assert only_user.message == "缺少业务接口凭据环境变量: IDSS_API_PASSWORD"
    assert login_route.call_count == 0
    assert data_route.call_count == 0


@pytest.mark.asyncio
async def test_literal_credentials_and_url_configuration(monkeypatch):
    clear_creds(monkeypatch)
    with respx.mock(assert_all_called=False) as mock:
        login_route = mock.post(LOGIN_URL).mock(
            return_value=httpx.Response(200, json=login_body("LITERAL-TOKEN"))
        )
        data_route = mock.get(f"{IDSS}/api/health/data").mock(
            return_value=httpx.Response(200, json=health_payload("ok"))
        )
        runner = CheckRunner({}, "Asia/Shanghai")
        result = await runner.run(
            base_item(
                id="literal-health",
                preset="idss_health_data",
                url=f"{IDSS}/api/health/data",
                username="literal-user",
                password="literal-pass",
            )
        )
    assert login_route.call_count == 1
    assert data_route.call_count == 1
    assert result.status == "WARNING"  # check statuses still contain warns
    login_request = login_route.calls[0].request
    assert json.loads(login_request.content) == {
        "username": "literal-user",
        "password": "literal-pass",
    }
    assert data_route.calls[0].request.headers["authorization"] == "Bearer LITERAL-TOKEN"
    assert "literal-pass" not in result.message
    assert "LITERAL-TOKEN" not in json.dumps(result.metrics, ensure_ascii=False)


# ---------------------------------------------------------------------------
# IDSS sync status preset
# ---------------------------------------------------------------------------


def sync_payload(
    *,
    enabled: bool = True,
    running: bool = True,
    summary: dict | None = None,
    items: list | None = None,
    include_scheduler: bool = True,
) -> dict:
    payload: dict = {}
    if include_scheduler:
        payload["scheduler"] = {"enabled": enabled, "running": running}
    payload["summary"] = summary or {
        "total": 0,
        "success": 0,
        "failed": 0,
        "running": 0,
        "stopping": 0,
        "cancelled": 0,
        "idle": 0,
        "disabled": 0,
    }
    payload["items"] = items or []
    return payload


@pytest.mark.asyncio
async def test_sync_preset_metrics_and_status_rules(monkeypatch):
    set_creds(monkeypatch)

    async def run_case(payload: dict, **overrides):
        with respx.mock(assert_all_called=False) as mock:
            mock.post(LOGIN_URL).mock(
                return_value=httpx.Response(200, json=login_body("SYNC-TOKEN"))
            )
            mock.get(f"{IDSS}/api/sync/status").mock(
                return_value=httpx.Response(200, json=payload)
            )
            runner = CheckRunner({}, "Asia/Shanghai")
            return await runner.run(
                base_item(
                    id="idss-sync",
                    preset="idss_sync_status",
                    base_url=IDSS,
                    **overrides,
                )
            )

    recent = cst_text(cst_now() - timedelta(minutes=10))
    old = cst_text(cst_now() - timedelta(hours=3))
    healthy_items = [
        {
            "task_id": "a",
            "name": "任务A",
            "status": "success",
            "last_run": {"status": "success", "started_at": recent},
        },
        {
            "task_id": "b",
            "name": "任务B",
            "status": "running",
            "last_run": {"status": "running", "started_at": recent},
        },
        {"task_id": "c", "name": "任务C", "status": "disabled"},
        {"task_id": "d", "name": "任务D", "status": "idle"},
    ]
    healthy_summary = {
        "total": 4,
        "success": 1,
        "failed": 0,
        "running": 1,
        "stopping": 0,
        "cancelled": 0,
        "idle": 1,
        "disabled": 1,
    }
    result = await run_case(
        sync_payload(summary=healthy_summary, items=healthy_items)
    )
    assert result.status == "OK"
    assert result.metrics == {
        "sync_total": 4,
        "sync_success": 1,
        "sync_failed": 0,
        "sync_running": 1,
        "sync_disabled": 1,
        "sync_stale_running": 0,
        "sync_scheduler_enabled": 1,
        "sync_scheduler_running": 1,
    }
    assert "同步任务共 4 个" in result.message
    assert "成功 1 个" in result.message
    assert "失败 0 个" in result.message
    assert "运行中 1 个" in result.message
    assert "调度器运行中" in result.message

    failed_items = [
        {
            "task_id": f"f{index}",
            "name": f"任务{index}",
            "status": "failed",
            "last_run": {"status": "failed", "started_at": recent},
        }
        for index in range(1, 5)
    ]
    failed_summary = {
        "total": 4,
        "success": 0,
        "failed": 4,
        "running": 0,
        "disabled": 0,
    }
    critical = await run_case(
        sync_payload(summary=failed_summary, items=failed_items)
    )
    assert critical.status == "CRITICAL"
    assert critical.metrics["sync_failed"] == 4
    assert "失败任务：任务1、任务2、任务3 等 4 个" in critical.message
    assert "任务4" not in critical.message

    warning = await run_case(
        sync_payload(summary=failed_summary, items=failed_items),
        critical_failed=5,
    )
    assert warning.status == "WARNING"
    assert "失败任务：任务1、任务2、任务3" in warning.message

    disabled_escalation = await run_case(
        sync_payload(summary=failed_summary, items=failed_items),
        critical_failed=0,
    )
    assert disabled_escalation.status == "WARNING"

    two_failed = await run_case(
        sync_payload(
            summary={
                "total": 2,
                "success": 0,
                "failed": 2,
                "running": 0,
                "disabled": 0,
            },
            items=failed_items[:2],
        )
    )
    assert two_failed.status == "WARNING"
    assert "失败任务：任务1、任务2" in two_failed.message

    stale_items = [
        {
            "task_id": "slow",
            "name": "慢任务",
            "status": "running",
            "last_run": {"status": "running", "started_at": old},
        },
        {
            "task_id": "fast",
            "name": "快任务",
            "status": "running",
            "last_run": {"status": "running", "started_at": recent},
        },
        {
            "task_id": "stopping",
            "name": "停止中任务",
            "status": "stopping",
            "last_run": {"status": "running", "started_at": old},
        },
    ]
    stale_summary = {
        "total": 3,
        "success": 0,
        "failed": 0,
        "running": 3,
        "stopping": 1,
        "disabled": 0,
    }
    stale = await run_case(sync_payload(summary=stale_summary, items=stale_items))
    assert stale.status == "WARNING"
    assert stale.metrics["sync_running"] == 3
    assert stale.metrics["sync_stale_running"] == 1
    assert "超时运行 1 个" in stale.message

    stale_override = await run_case(
        sync_payload(summary=stale_summary, items=stale_items),
        stale_running_minutes=5,
    )
    assert stale_override.status == "WARNING"
    assert stale_override.metrics["sync_stale_running"] == 2
    assert "超时运行 2 个" in stale_override.message

    scheduler_disabled = await run_case(
        sync_payload(enabled=False, running=False)
    )
    assert scheduler_disabled.status == "WARNING"
    assert scheduler_disabled.metrics["sync_scheduler_enabled"] == 0
    assert scheduler_disabled.metrics["sync_scheduler_running"] == 0
    assert "调度器未启用" in scheduler_disabled.message

    scheduler_optional = await run_case(
        sync_payload(enabled=False, running=False),
        require_scheduler=False,
    )
    assert scheduler_optional.status == "OK"
    assert "调度器未启用" in scheduler_optional.message

    scheduler_stopped = await run_case(sync_payload(enabled=True, running=False))
    assert scheduler_stopped.status == "CRITICAL"
    assert scheduler_stopped.metrics["sync_scheduler_enabled"] == 1
    assert scheduler_stopped.metrics["sync_scheduler_running"] == 0
    assert "调度器未运行" in scheduler_stopped.message

    scheduler_missing = await run_case(
        sync_payload(include_scheduler=False)
    )
    assert scheduler_missing.status == "WARNING"
    assert scheduler_missing.metrics["sync_scheduler_enabled"] is None
    assert scheduler_missing.metrics["sync_scheduler_running"] is None
    assert "调度器状态缺失" in scheduler_missing.message

    scheduler_missing_optional = await run_case(
        sync_payload(include_scheduler=False),
        require_scheduler=False,
    )
    assert scheduler_missing_optional.status == "OK"
    assert scheduler_missing_optional.metrics["sync_scheduler_enabled"] is None

    fallback = await run_case(
        {
            "items": [
                {"task_id": "s", "name": "成功", "status": "success"},
                {"task_id": "f", "name": "失败", "status": "failed"},
            ],
            "scheduler": {"enabled": True, "running": True},
        }
    )
    # With no summary and a failed item, status is WARNING (failed < 3).
    assert fallback.status == "WARNING"
    assert fallback.metrics["sync_total"] == 2
    assert fallback.metrics["sync_success"] == 1
    assert fallback.metrics["sync_failed"] == 1
    assert "失败任务：失败" in fallback.message


# ---------------------------------------------------------------------------
# IDSS tasks preset
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_tasks_preset_counts_status_and_thresholds(monkeypatch):
    set_creds(monkeypatch)

    async def run_case(payload: object, **overrides):
        with respx.mock(assert_all_called=False) as mock:
            mock.post(LOGIN_URL).mock(
                return_value=httpx.Response(200, json=login_body("TASKS-TOKEN"))
            )
            mock.get(f"{IDSS}/api/tasks").mock(
                return_value=httpx.Response(200, json=payload)
            )
            runner = CheckRunner({}, "Asia/Shanghai")
            return await runner.run(
                base_item(
                    id="idss-tasks",
                    preset="idss_tasks",
                    base_url=IDSS,
                    **overrides,
                )
            )

    empty = await run_case({"items": []})
    assert empty.status == "OK"
    assert empty.metrics == {
        "tasks_total": 0,
        "tasks_failed": 0,
        "tasks_running": 0,
        "tasks_missing_run": 0,
        "tasks_disabled": 0,
        "tasks_cancelled": 0,
    }
    assert "任务共 0 个" in empty.message

    items = [
        {"task_id": "a", "name": "任务A", "enabled": True, "last_run": {"status": "failed"}},
        {"task_id": "b", "name": "任务B", "enabled": True, "last_run": {"status": "failed"}},
        {"task_id": "c", "name": "任务C", "enabled": True, "last_run": {"status": "success"}},
        {"task_id": "d", "name": "任务D", "enabled": True, "last_run": {"status": "running"}},
        {"task_id": "e", "name": "任务E", "enabled": True, "last_run": None},
        {"task_id": "f", "name": "任务F", "enabled": True, "last_run": "invalid"},
        {"task_id": "g", "name": "任务G", "enabled": True, "last_run": {"status": "cancelled"}},
        {"task_id": "h", "name": "任务H", "enabled": False, "last_run": {"status": "success"}},
    ]
    result = await run_case({"items": items})
    assert result.status == "WARNING"
    assert result.metrics == {
        "tasks_total": 8,
        "tasks_failed": 2,
        "tasks_running": 1,
        "tasks_missing_run": 2,
        "tasks_disabled": 1,
        "tasks_cancelled": 1,
    }
    assert "任务共 8 个" in result.message
    assert "失败 2 个" in result.message
    assert "无运行记录 2 个" in result.message
    assert "失败任务：任务A、任务B" in result.message

    critical_items = [
        {
            "task_id": f"f{index}",
            "name": f"失败任务{index}",
            "enabled": True,
            "last_run": {"status": "failed"},
        }
        for index in range(1, 5)
    ]
    critical = await run_case({"items": critical_items})
    assert critical.status == "CRITICAL"
    assert critical.metrics["tasks_failed"] == 4
    assert "失败任务：失败任务1、失败任务2、失败任务3 等 4 个" in critical.message
    assert "失败任务4" not in critical.message

    override = await run_case(
        {"items": critical_items}, critical_failed=5
    )
    assert override.status == "WARNING"
    assert "失败任务：失败任务1、失败任务2、失败任务3" in override.message

    missing_warning = await run_case(
        {"items": [{"task_id": "x", "name": "未运行任务", "enabled": True, "last_run": None}]}
    )
    assert missing_warning.status == "WARNING"
    assert missing_warning.metrics["tasks_missing_run"] == 1

    malformed = await run_case({"items": "not-a-list"})
    assert malformed.status == "CRITICAL"
    assert "items" in malformed.message
    missing_items = await run_case({})
    assert missing_items.status == "CRITICAL"


# ---------------------------------------------------------------------------
# Token cache, auth and error handling
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_token_cache_reuses_token_keyed_by_user_and_never_leaks(monkeypatch):
    set_creds(monkeypatch, username="alice", password="alice-super-secret")
    token = "SECRET-TOKEN-XYZ-987"
    with respx.mock(assert_all_called=False) as mock:
        login_route = mock.post(LOGIN_URL).mock(
            return_value=httpx.Response(200, json=login_body(token))
        )
        tasks_route = mock.get(f"{IDSS}/api/tasks").mock(
            return_value=httpx.Response(200, json={"items": []})
        )
        runner = CheckRunner({}, "Asia/Shanghai")
        first = await runner.run(
            base_item(id="cache", preset="idss_tasks", base_url=IDSS)
        )
        # Trailing slash base_url resolves to the same cache key.
        second = await runner.run(
            base_item(id="cache", preset="idss_tasks", base_url=f"{IDSS}/")
        )
        assert first.status == second.status == "OK"
        assert login_route.call_count == 1
        assert tasks_route.call_count == 2
        first_login = json.loads(login_route.calls[0].request.content)
        assert first_login == {
            "username": "alice",
            "password": "alice-super-secret",
        }
        assert (
            tasks_route.calls[-1].request.headers["authorization"]
            == f"Bearer {token}"
        )
        for result in (first, second):
            assert token not in result.message
            assert token not in json.dumps(result.metrics, ensure_ascii=False)
            assert "alice-super-secret" not in result.message

        # A different username must not reuse the cached token.
        monkeypatch.setenv("IDSS_API_USERNAME", "bob")
        third = await runner.run(
            base_item(id="cache", preset="idss_tasks", base_url=IDSS)
        )
        assert third.status == "OK"
        assert login_route.call_count == 2
        assert tasks_route.call_count == 3


@pytest.mark.asyncio
async def test_token_cache_expiry_and_fallback_windows(monkeypatch):
    set_creds(monkeypatch)

    async def scenario(
        expires_at: object = ...,
        *,
        expires_in: object = ...,
        runs: int = 2,
    ):
        body = login_body("CACHE-TOKEN", expires_at=expires_at)
        if expires_in is not ...:
            body["expires_in"] = expires_in
        with respx.mock(assert_all_called=False) as mock:
            login_route = mock.post(LOGIN_URL).mock(
                return_value=httpx.Response(200, json=body)
            )
            mock.get(f"{IDSS}/api/tasks").mock(
                return_value=httpx.Response(200, json={"items": []})
            )
            runner = CheckRunner({}, "Asia/Shanghai")
            results = [
                await runner.run(
                    base_item(id="cache-exp", preset="idss_tasks", base_url=IDSS)
                )
                for _ in range(runs)
            ]
        return login_route.call_count, results, runner

    expired = await scenario(cst_text(cst_now() - timedelta(minutes=1)))
    assert expired[0] == 2
    assert all(result.status == "OK" for result in expired[1])
    assert not expired[2]._token_cache

    no_expiry = await scenario(...)
    assert no_expiry[0] == 1
    assert all(result.status == "OK" for result in no_expiry[1])

    invalid_expiry = await scenario("not-a-timestamp")
    assert invalid_expiry[0] == 1
    entry = invalid_expiry[2]._token_cache[(IDSS, LOGIN_URL, "tester")]
    remaining = entry[1] - time.time()
    assert 0 < remaining <= 600

    capped_expires_in = await scenario("not-a-timestamp", expires_in=3600)
    assert capped_expires_in[0] == 1
    capped_entry = capped_expires_in[2]._token_cache[(IDSS, LOGIN_URL, "tester")]
    remaining = capped_entry[1] - time.time()
    assert 0 < remaining <= 600

    valid = await scenario(cst_text(cst_now() + timedelta(hours=1)))
    assert valid[0] == 1
    valid_entry = valid[2]._token_cache[(IDSS, LOGIN_URL, "tester")]
    remaining = valid_entry[1] - time.time()
    assert 3000 < remaining <= 3600

    near_expiry = await scenario(cst_text(cst_now() + timedelta(seconds=30)))
    assert near_expiry[0] == 1
    near_entry = near_expiry[2]._token_cache[(IDSS, LOGIN_URL, "tester")]
    assert 0 < near_entry[1] - time.time() <= 30


@pytest.mark.asyncio
async def test_token_cache_concurrent_login_and_data_401_invalidates(monkeypatch):
    set_creds(monkeypatch)
    with respx.mock(assert_all_called=False) as mock:
        login_route = mock.post(LOGIN_URL).mock(
            return_value=httpx.Response(200, json=login_body("CONCURRENT-TOKEN"))
        )
        data_route = mock.get(f"{IDSS}/api/tasks").mock(
            return_value=httpx.Response(200, json={"items": []})
        )
        runner = CheckRunner({}, "Asia/Shanghai")
        item = base_item(id="concurrent", preset="idss_tasks", base_url=IDSS)
        first, second = await asyncio.gather(runner.run(item), runner.run(item))
    assert first.status == second.status == "OK"
    assert login_route.call_count == 1
    assert data_route.call_count == 2

    tokens = iter(["FIRST-TOKEN", "SECOND-TOKEN"])
    data_calls = {"count": 0}

    def login_handler(request):
        return httpx.Response(200, json=login_body(next(tokens)))

    def data_handler(request):
        data_calls["count"] += 1
        if data_calls["count"] == 1:
            return httpx.Response(401, json={"detail": "token expired"})
        return httpx.Response(200, json={"items": []})

    with respx.mock(assert_all_called=False) as mock:
        login_route = mock.post(LOGIN_URL).mock(side_effect=login_handler)
        data_route = mock.get(f"{IDSS}/api/tasks").mock(side_effect=data_handler)
        runner = CheckRunner({}, "Asia/Shanghai")
        item = base_item(id="invalidated", preset="idss_tasks", base_url=IDSS)
        first = await runner.run(item)
        second = await runner.run(item)
    assert first.status == "CRITICAL"
    assert "业务接口认证失败（HTTP 401）" in first.message
    assert second.status == "OK"
    assert login_route.call_count == 2
    assert data_route.call_count == 2
    assert (
        data_route.calls[-1].request.headers["authorization"]
        == "Bearer SECOND-TOKEN"
    )


@pytest.mark.asyncio
async def test_login_errors_are_critical(monkeypatch):
    set_creds(monkeypatch)
    cases = [
        (httpx.Response(403, json={"detail": "forbidden"}), "认证失败（HTTP 403）"),
        (httpx.Response(500, json={"detail": "boom"}), "登录失败（HTTP 500）"),
        (httpx.Response(200, text="not json"), "不是有效 JSON"),
        (httpx.Response(200, json=["not", "dict"]), "不是 JSON 对象"),
        (httpx.Response(200, json={"expires_at": "2030-01-01 00:00:00"}), "缺少令牌"),
    ]
    for response, expected in cases:
        with respx.mock(assert_all_called=False) as mock:
            mock.post(LOGIN_URL).mock(return_value=response)
            data_route = mock.get(f"{IDSS}/api/health/data").mock(
                return_value=httpx.Response(200, json=health_payload())
            )
            runner = CheckRunner({}, "Asia/Shanghai")
            result = await runner.run(
                base_item(id="login-err", preset="idss_health_data", base_url=IDSS)
            )
        assert result.status == "CRITICAL"
        assert expected in result.message
        assert data_route.call_count == 0
        assert "s3cret-pass" not in result.message


@pytest.mark.asyncio
async def test_data_request_and_json_errors_are_critical(monkeypatch):
    clear_creds(monkeypatch)

    async def run_public(response: object):
        item = base_item(
            id="kpi-err",
            preset="json_kpi",
            endpoint="https://kpi.test/data",
            kpis=[{"key": "x", "path": "x"}],
        )
        with respx.mock(assert_all_called=False) as mock:
            mock.get("https://kpi.test/data").mock(return_value=response)
            runner = CheckRunner({}, "Asia/Shanghai")
            return await runner.run(item)

    cases = [
        (httpx.Response(500, json={"detail": "boom"}), "业务接口请求失败（HTTP 500）"),
        (httpx.Response(403, json={"detail": "no"}), "业务接口请求失败（HTTP 403）"),
        (httpx.Response(200, text="not json"), "不是有效 JSON"),
        (httpx.Response(200, json=["not", "dict"]), "不是对象"),
    ]
    for response, expected in cases:
        result = await run_public(response)
        assert result.status == "CRITICAL"
        assert expected in result.message

    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://kpi.test/data").mock(
            side_effect=httpx.ConnectError("connection failed")
        )
        runner = CheckRunner({}, "Asia/Shanghai")
        result = await runner.run(
            base_item(
                id="kpi-connect",
                preset="json_kpi",
                endpoint="https://kpi.test/data",
                kpis=[{"key": "x", "path": "x"}],
            )
        )
    assert result.status == "CRITICAL"
    assert "检查异常" in result.message
    assert "connection failed" in result.message


@pytest.mark.asyncio
async def test_business_uses_injected_client_and_created_client_options(monkeypatch):
    set_creds(monkeypatch)

    class FakeClient:
        def __init__(self) -> None:
            self.requests: list[tuple[str, str, dict, dict | None]] = []
            self.closed = False
            self.options: dict | None = None

        async def request(self, method, url, headers=None, json=None):
            self.requests.append((method, url, dict(headers or {}), json))
            if method == "POST":
                return httpx.Response(200, json=login_body("FAKE-TOKEN"))
            return httpx.Response(200, json=health_payload("ok"))

        async def aclose(self) -> None:
            self.closed = True

    injected = FakeClient()

    def unexpected_async_client(*args, **kwargs):
        raise AssertionError("AsyncClient must not be created when injected")

    monkeypatch.setattr(business.httpx, "AsyncClient", unexpected_async_client)
    runner = CheckRunner({}, "Asia/Shanghai", client=injected)
    result = await runner.run(
        base_item(id="injected", preset="idss_health_data", base_url=IDSS)
    )
    assert result.status == "WARNING"  # health check statuses contain warns
    assert injected.closed is False
    assert [entry[0] for entry in injected.requests] == ["POST", "GET"]
    assert injected.requests[0][1] == LOGIN_URL
    assert injected.requests[1][1] == f"{IDSS}/api/health/data"
    assert injected.requests[1][2]["Authorization"] == "Bearer FAKE-TOKEN"

    created: list[FakeClient] = []

    class FakeAsyncClient(FakeClient):
        def __init__(self, **kwargs):
            super().__init__()
            self.options = kwargs
            created.append(self)

    monkeypatch.setattr(business.httpx, "AsyncClient", FakeAsyncClient)
    runner = CheckRunner({"timeout_seconds": 6}, "Asia/Shanghai")
    result = await runner.run(
        base_item(
            id="created",
            preset="idss_health_data",
            base_url=IDSS,
            timeout_seconds=3,
            verify_tls=False,
        )
    )
    assert result.status == "WARNING"
    assert len(created) == 1
    client = created[0]
    assert client.options == {
        "timeout": 3.0,
        "verify": False,
        "follow_redirects": True,
        "trust_env": False,
    }
    assert client.closed is True

    # A login failure must still close the internally created client.
    class FailingClient(FakeAsyncClient):
        async def request(self, method, url, headers=None, json=None):
            return httpx.Response(500, json={"detail": "boom"})

    created.clear()
    monkeypatch.setattr(business.httpx, "AsyncClient", FailingClient)
    failed = await runner.run(
        base_item(
            id="created-fail",
            preset="idss_health_data",
            base_url=IDSS,
        )
    )
    assert failed.status == "CRITICAL"
    assert len(created) == 1
    assert created[0].options["timeout"] == 6.0
    assert created[0].closed is True


# ---------------------------------------------------------------------------
# Generic JSON KPI preset
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_json_kpi_public_modes_worst_aggregation_and_ignored_indicators(
    monkeypatch,
):
    clear_creds(monkeypatch)
    payload = {
        "data": {
            "cpu": 95,
            "free": 0.2,
            "free_critical": 0.05,
            "ok": 10,
            "flag": True,
            "bad": "not-a-number",
            "scaled": 2.5,
            "nested": {"items": [{"value": 4}]},
        },
        "status": "ok",
    }
    item = base_item(
        id="kpi-main",
        preset="json_kpi",
        endpoint="https://kpi.test/metrics",
        indicators=[{"key": "ok", "warning": 1, "critical": 2}],
        kpis=[
            {
                "key": "cpu",
                "label": "CPU 使用率",
                "path": "data.cpu",
                "unit": "%",
                "warning": 80,
                "critical": 90,
            },
            {
                "key": "free",
                "label": "空闲率",
                "path": "data.free",
                "mode": "min",
                "warning": 0.5,
                "critical": 0.1,
            },
            {
                "key": "free_critical",
                "label": "空闲率下限",
                "path": "data.free_critical",
                "mode": "min",
                "warning": 0.5,
                "critical": 0.1,
            },
            {
                "key": "ok_metric",
                "label": "正常指标",
                "path": "data.ok",
                "warning": 20,
                "critical": 30,
            },
            {
                "key": "flag",
                "label": "布尔标志",
                "path": "data.flag",
                "warning": 1,
                "critical": 2,
            },
            {
                "key": "nested",
                "label": "嵌套值",
                "path": "data.nested.items.0.value",
            },
            {
                "key": "scaled",
                "label": "缩放值",
                "path": "data.scaled",
                "scale": 4,
                "warning": 9,
                "critical": 11,
            },
            {"key": "missing", "label": "缺失值", "path": "data.none"},
            {
                "key": "bad",
                "label": "非数值",
                "path": "data.bad",
                "warning": 1,
            },
        ],
    )
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get("https://kpi.test/metrics").mock(
            return_value=httpx.Response(200, json=payload)
        )
        runner = CheckRunner({}, "Asia/Shanghai")
        result = await runner.run(item)
    assert route.call_count == 1
    assert route.calls[0].request.headers.get("authorization") is None
    assert result.status == "CRITICAL"
    assert result.metrics == {
        "cpu": 95,
        "free": 0.2,
        "free_critical": 0.05,
        "ok_metric": 10,
        "flag": 1,
        "nested": 4,
        "scaled": 10.0,
    }
    assert "cpu（CPU 使用率）=95%（CRITICAL）" in result.message
    assert "free（空闲率）=0.2（WARNING）" in result.message
    assert "free_critical（空闲率下限）=0.05（CRITICAL）" in result.message
    assert "flag（布尔标志）=1（WARNING）" in result.message
    assert "scaled（缩放值）=10（WARNING）" in result.message
    assert "missing（缺失值）无有效数值（UNKNOWN" in result.message
    assert "bad（非数值）无有效数值（UNKNOWN" in result.message
    assert "异常 7 项" in result.message


@pytest.mark.asyncio
async def test_json_kpi_unknown_warning_empty_and_indicators_ignored(monkeypatch):
    clear_creds(monkeypatch)
    responses = [
        {"data": {"cpu": 85}},
        {"data": {}},
        {"data": {}},
        {"data": {"cpu": 10}},
    ]
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get("https://kpi.test/cases").mock(
            side_effect=[httpx.Response(200, json=body) for body in responses]
        )
        runner = CheckRunner({}, "Asia/Shanghai")

        warning = await runner.run(
            base_item(
                id="kpi-warn",
                preset="json_kpi",
                endpoint="https://kpi.test/cases",
                kpis=[
                    {
                        "key": "cpu",
                        "path": "data.cpu",
                        "warning": 80,
                        "critical": 90,
                    },
                    {"key": "missing", "path": "data.missing"},
                ],
            )
        )
        unknown = await runner.run(
            base_item(
                id="kpi-unknown",
                preset="json_kpi",
                endpoint="https://kpi.test/cases",
                kpis=[{"key": "missing", "path": "data.missing"}],
            )
        )
        empty = await runner.run(
            base_item(
                id="kpi-empty",
                preset="json_kpi",
                endpoint="https://kpi.test/cases",
                kpis=[],
            )
        )
        ok_ignored = await runner.run(
            base_item(
                id="kpi-ok",
                preset="json_kpi",
                endpoint="https://kpi.test/cases",
                indicators=[{"key": "cpu", "warning": 1, "critical": 2}],
                kpis=[
                    {
                        "key": "cpu",
                        "path": "data.cpu",
                        "warning": 80,
                        "critical": 90,
                    }
                ],
            )
        )
    assert route.call_count == 4
    assert warning.status == "WARNING"
    assert warning.metrics == {"cpu": 85}
    assert "cpu（cpu）=85（WARNING）" in warning.message
    assert "missing（missing）无有效数值（UNKNOWN" in warning.message

    assert unknown.status == "UNKNOWN"
    assert unknown.metrics == {}
    assert "missing（missing）无有效数值（UNKNOWN" in unknown.message

    assert empty.status == "OK"
    assert empty.metrics == {}
    assert "未配置 KPI 指标" in empty.message

    assert ok_ignored.status == "OK"
    assert ok_ignored.metrics == {"cpu": 10}


@pytest.mark.asyncio
async def test_json_kpi_assertions_and_expected(monkeypatch):
    clear_creds(monkeypatch)
    payload = {"status": "ok", "data": {"cpu": 10}}
    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://kpi.test/assert").mock(
            return_value=httpx.Response(200, json=payload)
        )
        runner = CheckRunner({}, "Asia/Shanghai")

        ok = await runner.run(
            base_item(
                id="assert-ok",
                preset="json_kpi",
                endpoint="https://kpi.test/assert",
                kpis=[{"key": "cpu", "path": "data.cpu"}],
                assertions=[{"path": "status", "equals": "ok"}],
            )
        )
        assert ok.status == "OK"
        assert ok.metrics == {"cpu": 10}

        failed = await runner.run(
            base_item(
                id="assert-fail",
                preset="json_kpi",
                endpoint="https://kpi.test/assert",
                kpis=[{"key": "cpu", "path": "data.cpu"}],
                assertions=[{"path": "status", "equals": "bad"}],
            )
        )
        assert failed.status == "CRITICAL"
        assert failed.metrics == {"cpu": 10}
        assert "JSON 断言失败：" in failed.message

        expected_ok = await runner.run(
            base_item(
                id="expected-ok",
                preset="json_kpi",
                endpoint="https://kpi.test/assert",
                expected={"status": "ok", "data.cpu": 10},
            )
        )
        assert expected_ok.status == "OK"

        expected_fail = await runner.run(
            base_item(
                id="expected-fail",
                preset="json_kpi",
                endpoint="https://kpi.test/assert",
                expected=[{"path": "data.cpu", "equals": 11}],
            )
        )
        assert expected_fail.status == "CRITICAL"
        assert "JSON 断言失败：" in expected_fail.message

        combined = await runner.run(
            base_item(
                id="combined",
                preset="json_kpi",
                endpoint="https://kpi.test/assert",
                expected={"status": "ok"},
                assertions=[{"path": "data.cpu", "equals": 10}],
            )
        )
        assert combined.status == "OK"

        alias_ok = await runner.run(
            base_item(
                id="json-assertions-alias-ok",
                preset="json_kpi",
                endpoint="https://kpi.test/assert",
                json_assertions=[{"path": "status", "equals": "ok"}],
            )
        )
        assert alias_ok.status == "OK"

        alias_fail = await runner.run(
            base_item(
                id="json-assertions-alias-fail",
                preset="json_kpi",
                endpoint="https://kpi.test/assert",
                json_assertions=[{"path": "status", "equals": "bad"}],
            )
        )
        assert alias_fail.status == "CRITICAL"
        assert "JSON 断言失败：" in alias_fail.message

        no_kpi_assert_fail = await runner.run(
            base_item(
                id="assert-no-kpi",
                preset="json_kpi",
                endpoint="https://kpi.test/assert",
                kpis=[],
                assertions=[{"path": "status", "equals": "bad"}],
            )
        )
        assert no_kpi_assert_fail.status == "CRITICAL"
        assert "JSON 断言失败：" in no_kpi_assert_fail.message


@pytest.mark.asyncio
async def test_json_kpi_login_opt_in_variants(monkeypatch):
    clear_creds(monkeypatch)
    monkeypatch.setenv("CUSTOM_IDSS_USER", "custom-user")
    monkeypatch.setenv("CUSTOM_IDSS_PASS", "custom-pass")

    with respx.mock(assert_all_called=False) as mock:
        login_route = mock.post(LOGIN_URL).mock(
            return_value=httpx.Response(200, json=login_body())
        )
        public_route = mock.get("https://kpi.test/public").mock(
            return_value=httpx.Response(200, json={"data": {"cpu": 1}})
        )
        runner = CheckRunner({}, "Asia/Shanghai")
        public = await runner.run(
            base_item(
                id="public",
                preset="json_kpi",
                endpoint="https://kpi.test/public",
                kpis=[{"key": "cpu", "path": "data.cpu"}],
            )
        )
    assert public.status == "OK"
    assert public.metrics == {"cpu": 1}
    assert login_route.call_count == 0
    assert public_route.call_count == 1
    assert public_route.calls[0].request.headers.get("authorization") is None

    with respx.mock(assert_all_called=False) as mock:
        login_route = mock.post(f"{IDSS}/signin").mock(
            return_value=httpx.Response(
                200,
                json={
                    "data": {"access_token": "NESTED-TOKEN"},
                    "expires_at": cst_text(cst_now() + timedelta(hours=1)),
                },
            )
        )
        data_route = mock.get(f"{IDSS}/api/custom").mock(
            return_value=httpx.Response(200, json={"data": {"cpu": 2}})
        )
        runner = CheckRunner({}, "Asia/Shanghai")
        nested = await runner.run(
            base_item(
                id="nested-login",
                preset="json_kpi",
                base_url=IDSS,
                endpoint="/api/custom",
                login_path="/signin",
                username_env="CUSTOM_IDSS_USER",
                password_env="CUSTOM_IDSS_PASS",
                token_path="data.access_token",
                token_prefix="Token ",
                headers={"X-Trace": "trace-1"},
                kpis=[{"key": "cpu", "path": "data.cpu"}],
            )
        )
    assert nested.status == "OK"
    assert nested.metrics == {"cpu": 2}
    assert login_route.call_count == 1
    assert (
        data_route.calls[0].request.headers["authorization"]
        == "Token NESTED-TOKEN"
    )
    assert data_route.calls[0].request.headers["x-trace"] == "trace-1"

    with respx.mock(assert_all_called=False) as mock:
        login_route = mock.post("https://auth.test/signin").mock(
            return_value=httpx.Response(200, json=login_body("LITERAL-TOKEN"))
        )
        data_route = mock.get("https://custom.test/api/data").mock(
            return_value=httpx.Response(200, json={"data": {"cpu": 3}})
        )
        runner = CheckRunner({}, "Asia/Shanghai")
        literal = await runner.run(
            base_item(
                id="literal-login",
                preset="json_kpi",
                endpoint="https://custom.test/api/data",
                login_url="https://auth.test/signin",
                username="literal-user",
                password="literal-pass",
                kpis=[{"key": "cpu", "path": "data.cpu"}],
            )
        )
    assert literal.status == "OK"
    assert literal.metrics == {"cpu": 3}
    assert login_route.call_count == 1
    assert (
        data_route.calls[0].request.headers["authorization"]
        == "Bearer LITERAL-TOKEN"
    )

    with respx.mock(assert_all_called=False) as mock:
        login_route = mock.post(LOGIN_URL).mock(
            return_value=httpx.Response(200, json=login_body())
        )
        mock.get("https://kpi.test/no-login").mock(
            return_value=httpx.Response(200, json={"data": {"cpu": 4}})
        )
        runner = CheckRunner({}, "Asia/Shanghai")
        disabled = await runner.run(
            base_item(
                id="login-disabled",
                preset="json_kpi",
                endpoint="https://kpi.test/no-login",
                require_login=False,
                username="ignored-user",
                password="ignored-pass",
                kpis=[{"key": "cpu", "path": "data.cpu"}],
            )
        )
    assert disabled.status == "OK"
    assert disabled.metrics == {"cpu": 4}
    assert login_route.call_count == 0


@pytest.mark.asyncio
async def test_business_config_and_malformed_preset_errors(monkeypatch):
    clear_creds(monkeypatch)
    runner = CheckRunner({}, "Asia/Shanghai")
    no_preset = await runner.run(base_item(id="no-preset"))
    assert no_preset.status == "UNKNOWN"
    assert "preset" in no_preset.message

    unknown_preset = await runner.run(
        base_item(id="unknown-preset", preset="nope")
    )
    assert unknown_preset.status == "UNKNOWN"
    assert "不支持的业务预设" in unknown_preset.message

    missing_url = await runner.run(
        base_item(id="missing-url", preset="idss_health_data")
    )
    assert missing_url.status == "UNKNOWN"
    assert "缺少业务接口" in missing_url.message

    missing_endpoint = await runner.run(
        base_item(id="missing-endpoint", preset="json_kpi")
    )
    assert missing_endpoint.status == "UNKNOWN"
    assert "缺少业务接口" in missing_endpoint.message

    bad_kpis = await runner.run(
        base_item(
            id="bad-kpis",
            preset="json_kpi",
            endpoint="https://kpi.test/x",
            kpis="not-a-list",
        )
    )
    assert bad_kpis.status == "UNKNOWN"
    assert "kpis" in bad_kpis.message

    bad_kpi_entry = await runner.run(
        base_item(
            id="bad-kpi-entry",
            preset="json_kpi",
            endpoint="https://kpi.test/x",
            kpis=[{"key": "cpu"}],
        )
    )
    assert bad_kpi_entry.status == "UNKNOWN"
    assert "path" in bad_kpi_entry.message

    bad_assertions = await runner.run(
        base_item(
            id="bad-assertions",
            preset="json_kpi",
            endpoint="https://kpi.test/x",
            assertions="not-a-list",
        )
    )
    assert bad_assertions.status == "UNKNOWN"
    assert "assertions" in bad_assertions.message

    bad_scale = await runner.run(
        base_item(
            id="bad-scale",
            preset="json_kpi",
            endpoint="https://kpi.test/x",
            kpis=[{"key": "cpu", "path": "data.cpu", "scale": "abc"}],
        )
    )
    assert bad_scale.status == "UNKNOWN"
    assert "scale" in bad_scale.message

    bad_headers = await runner.run(
        base_item(
            id="bad-headers",
            preset="json_kpi",
            endpoint="https://kpi.test/x",
            headers=["not", "a", "dict"],
        )
    )
    assert bad_headers.status == "UNKNOWN"
    assert "headers" in bad_headers.message

    set_creds(monkeypatch)
    with respx.mock(assert_all_called=False) as mock:
        mock.post(LOGIN_URL).mock(
            return_value=httpx.Response(200, json=login_body())
        )
        mock.get(f"{IDSS}/api/sync/status").mock(
            return_value=httpx.Response(
                200, json=sync_payload(summary=None, items="not-a-list")
            )
        )
        bad_sync = await runner.run(
            base_item(id="bad-sync", preset="idss_sync_status", base_url=IDSS)
        )
    assert bad_sync.status == "CRITICAL"
    assert "items" in bad_sync.message

    bad_config = await runner.run(
        base_item(
            id="bad-sync-config",
            preset="idss_sync_status",
            base_url=IDSS,
            stale_running_minutes="abc",
        )
    )
    assert bad_config.status == "UNKNOWN"
    assert "stale_running_minutes" in bad_config.message


# ---------------------------------------------------------------------------
# systemd_ssh
# ---------------------------------------------------------------------------

START_CST = datetime(2026, 12, 29, 10, 0, 0, tzinfo=CST)
START_EPOCH = int(START_CST.timestamp())


def systemd_output(
    *,
    active: str = "active",
    sub: str = "running",
    pid: str = "1234",
    memory: str = "104857600",
    tasks: str = "12",
    restarts: str = "0",
    started: str = "Mon 2026-12-29 10:00:00 CST",
    exec_status: str = "0",
    is_active: str = "active",
    now_epoch: int | None = None,
    now_offset: str = "+0800",
) -> str:
    now_epoch = START_EPOCH + 7200 if now_epoch is None else now_epoch
    show_lines = [
        f"ActiveState={active}",
        f"SubState={sub}",
        f"MainPID={pid}",
        f"MemoryCurrent={memory}",
        f"TasksCurrent={tasks}",
        f"NRestarts={restarts}",
        f"ActiveEnterTimestamp={started}",
        f"ExecMainStatus={exec_status}",
    ]
    return "\n".join(
        [
            "__SYSTEMD_SHOW__",
            *show_lines,
            "__SYSTEMD_IS_ACTIVE__",
            is_active,
            "__SYSTEMD_NOW__",
            f"{now_epoch} {now_offset}",
            "",
        ]
    )


def systemd_item(**overrides) -> dict:
    item = {
        "id": "svc-idss",
        "name": "IDSS 服务",
        "category": "application",
        "type": "systemd_ssh",
        "host": "192.0.2.20",
        "unit": "invest-dss.service",
        "display_name": "投资决策支持系统",
        "username": "inspector",
    }
    item.update(overrides)
    return item


@pytest.mark.asyncio
async def test_systemd_ssh_active_running_ok(monkeypatch):
    captured: dict[str, str] = {}

    async def fake_ssh(item, command, limit):
        captured["command"] = command
        return systemd_output(), "", 0

    runner = CheckRunner({}, "Asia/Shanghai")
    monkeypatch.setattr(runner, "_ssh_exec", fake_ssh)
    result = await runner.run(systemd_item())
    assert result.status == "OK"
    assert result.metrics == {
        "service_active": 1,
        "service_running": 1,
        "service_main_pid": 1234,
        "service_memory_bytes": 104_857_600,
        "service_tasks": 12,
        "service_restarts": 0,
        "service_uptime_seconds": 7200,
    }
    assert "systemd 服务运行正常" in result.message
    assert "投资决策支持系统（invest-dss.service）" in result.message
    assert "ActiveState/SubState=active/running" in result.message
    assert "MainPID=1234" in result.message
    assert "NRestarts=0" in result.message
    assert "内存=100.0MiB" in result.message
    assert "任务=12" in result.message
    assert "运行时长=2小时（7200秒）" in result.message
    assert "systemctl show invest-dss.service" in captured["command"]
    assert "systemctl is-active invest-dss.service" in captured["command"]


@pytest.mark.asyncio
async def test_systemd_ssh_abnormal_states_and_uint64_max(monkeypatch):
    runner = CheckRunner({}, "Asia/Shanghai")
    outputs: list[str] = []

    def fake_ssh(item, command, limit):
        return outputs.pop(0), "", 0

    monkeypatch.setattr(runner, "_ssh_exec", fake_ssh)

    outputs.append(
        systemd_output(
            active="failed",
            sub="failed",
            pid="0",
            memory="[not set]",
            tasks="0",
            restarts="3",
            started="",
            is_active="failed",
        )
    )
    failed = await runner.run(systemd_item(id="svc-failed"))
    assert failed.status == "CRITICAL"
    assert failed.metrics["service_active"] == 0
    assert failed.metrics["service_running"] == 0
    assert failed.metrics["service_main_pid"] == 0
    assert failed.metrics["service_memory_bytes"] is None
    assert failed.metrics["service_tasks"] == 0
    assert failed.metrics["service_restarts"] == 3
    assert failed.metrics["service_uptime_seconds"] is None
    assert "systemd 服务状态异常" in failed.message
    assert "failed/failed" in failed.message
    assert "NRestarts=3" in failed.message
    assert "内存=-" in failed.message

    outputs.append(
        systemd_output(
            active="active",
            sub="running",
            memory=str(UINT64_MAX),
            tasks=str(UINT64_MAX),
            is_active="active",
        )
    )
    masked = await runner.run(systemd_item(id="svc-mask"))
    assert masked.status == "OK"
    assert masked.metrics["service_memory_bytes"] is None
    assert masked.metrics["service_tasks"] is None
    assert "内存=-" in masked.message
    assert "任务=-" in masked.message

    outputs.append(
        systemd_output(active="activating", sub="auto-restart", is_active="activating")
    )
    activating = await runner.run(systemd_item(id="svc-activating"))
    assert activating.status == "CRITICAL"
    assert activating.metrics["service_active"] == 0
    assert activating.metrics["service_running"] == 0
    assert "activating/auto-restart" in activating.message


@pytest.mark.asyncio
async def test_systemd_ssh_validation_unknown_and_ssh_failures(monkeypatch):
    runner = CheckRunner({}, "Asia/Shanghai")
    called = False

    def fail_if_called(item, command, limit):
        nonlocal called
        called = True
        return "", "", 0

    monkeypatch.setattr(runner, "_ssh_exec", fail_if_called)
    missing_unit = await runner.run(systemd_item(unit=None))
    assert missing_unit.status == "UNKNOWN"
    assert "unit" in missing_unit.message

    invalid_unit = await runner.run(systemd_item(unit="invest-dss; rm -rf /"))
    assert invalid_unit.status == "UNKNOWN"
    assert "不合法" in invalid_unit.message

    option_unit = await runner.run(systemd_item(unit="--version"))
    assert option_unit.status == "UNKNOWN"
    assert "不合法" in option_unit.message

    monkeypatch.delenv("UNSET_SYSTEMD_USER", raising=False)
    missing_user = await runner.run(
        systemd_item(unit="invest-dss.service", username=None, username_env="UNSET_SYSTEMD_USER")
    )
    assert missing_user.status == "UNKNOWN"
    assert "缺少 SSH 用户名" in missing_user.message
    assert called is False

    monkeypatch.setattr(
        runner, "_ssh_exec", lambda item, command, limit: ("", "permission denied", 255)
    )
    ssh_failed = await runner.run(systemd_item())
    assert ssh_failed.status == "CRITICAL"
    assert "systemd 采集失败" in ssh_failed.message
    assert "permission denied" in ssh_failed.message

    async def raise_missing(item, command, limit):
        raise MissingCredential("缺少 SSH 密钥")

    monkeypatch.setattr(runner, "_ssh_exec", raise_missing)
    credential = await runner.run(systemd_item())
    assert credential.status == "UNKNOWN"
    assert "缺少 SSH 密钥" in credential.message

    with pytest.raises(ValueError):
        build_systemd_command("unit; rm -rf /")
    with pytest.raises(ValueError):
        build_systemd_command("--version")
    assert "systemctl show invest-dss" in build_systemd_command("invest-dss")


@pytest.mark.asyncio
async def test_systemd_ssh_fallback_and_unparseable_output(monkeypatch):
    runner = CheckRunner({}, "Asia/Shanghai")
    outputs: list[str] = []
    monkeypatch.setattr(
        runner, "_ssh_exec", lambda item, command, limit: (outputs.pop(0), "", 0)
    )

    outputs.append(
        "__SYSTEMD_SHOW__\n"
        "Failed to connect to bus: No such file or directory\n"
        "__SYSTEMD_IS_ACTIVE__\n"
        "Failed to connect to bus\n"
        "__SYSTEMD_NOW__\n"
        f"{START_EPOCH} +0800\n"
    )
    unparseable = await runner.run(systemd_item(id="svc-unparseable"))
    assert unparseable.status == "CRITICAL"
    assert "systemd 状态采集失败" in unparseable.message
    assert unparseable.metrics["service_active"] == 0

    utc_output = (
        "__SYSTEMD_SHOW__\n"
        "ActiveState=active\n"
        "SubState=running\n"
        "ActiveEnterTimestamp=2026-12-29 02:00:00 UTC\n"
        "MemoryCurrent=18446744073709551615\n"
        "__SYSTEMD_IS_ACTIVE__\n"
        "active\n"
        "__SYSTEMD_NOW__\n"
        f"{START_EPOCH + 3600} +0800\n"
    )
    # The UTC suffix must override the remote +0800 offset.
    direct = parse_systemd_output(utc_output)
    assert direct["service_uptime_seconds"] == 3600
    assert direct["service_running"] == 1
    outputs.append(utc_output)
    utc_result = await runner.run(systemd_item(id="svc-utc"))
    assert utc_result.status == "OK"
    assert utc_result.metrics["service_uptime_seconds"] == 3600
    assert utc_result.metrics["service_memory_bytes"] is None


# ---------------------------------------------------------------------------
# Host SSH detailed metrics and thresholds
# ---------------------------------------------------------------------------


def host_output(
    *,
    idle: float = 95.0,
    mem_total: int = 8_000_000_000,
    mem_used: int = 3_200_000_000,
    swap_total: int = 2_000_000_000,
    swap_used: int = 500_000_000,
    disk_percent: int = 50,
    inode_percent: int = 10,
    failed_units: tuple[str, ...] | list[str] | None = (),
    journal_errors: int = 0,
    uptime_seconds: float = 200_000.0,
    rx: int = 5_000_000,
    tx: int = 2_000_000,
    processes: int = 120,
    topcpu: float = 12.5,
    zombies: int = 0,
    load: tuple[float, float, float] = (0.5, 0.4, 0.3),
) -> str:
    if failed_units is None:
        failed_section = "NO_SYSTEMD"
    else:
        failed_section = "\n".join(
            f"● {name} loaded failed failed sample" for name in failed_units
        )
    journal = "Dec 29 09:00:00 host kernel: oom-killer invoked\n" * journal_errors
    disk_total = 107_374_182_400
    disk_used = disk_total * disk_percent // 100
    mem_available = mem_total - mem_used
    load1, load5, load15 = load
    return f"""__TOP__
top - 12:00:00 up 3 days,  1:00,  1 user,  load average: {load1:.2f}, {load5:.2f}, {load15:.2f}
Tasks: 150 total,   1 running, 149 sleeping,   0 stopped,   0 zombie
%Cpu(s):  2.0 us,  2.0 sy,  0.0 ni, {idle:.1f} id,  1.0 wa,  0.0 hi,  0.0 si,  0.0 st
MiB Mem :   8000.0 total,   1000.0 free,   3000.0 used,   4000.0 buff/cache
__UPTIME__
 12:00:00 up 3 days,  1:00,  1 user,  load average: {load1:.2f}, {load5:.2f}, {load15:.2f}
__MEMORY__
              total        used        free      shared  buff/cache   available
Mem:     {mem_total} {mem_used} 0 0 0 {mem_available}
Swap:    {swap_total} {swap_used} {swap_total - swap_used}
__MEMINFO__
MemTotal:        {mem_total // 1024} kB
MemFree:         0 kB
MemAvailable:    {mem_available // 1024} kB
SwapTotal:       {swap_total // 1024} kB
SwapFree:        {(swap_total - swap_used) // 1024} kB
__LOADAVG__
{load1:.2f} {load5:.2f} {load15:.2f} 1/150 12345
__DISK__
Filesystem     1024-blocks     Used Available Capacity Mounted on
/dev/sda1          104857600 52428800  52428800      {disk_percent}% /
__DISK_BYTES__
Filesystem         1B-blocks         Used    Available Capacity Mounted on
/dev/sda1           {disk_total} {disk_used} {disk_total - disk_used}      {disk_percent}% /
__INODE__
Filesystem      Inodes  IUsed   IFree IUse% Mounted on
/dev/sda1      6553600 655360 5898240   {inode_percent}% /
__NETDEV__
Inter-|   Receive                                                |  Transmit
 face |bytes    packets errs drop fifo frame compressed multicast|bytes    packets errs drop fifo colls carrier compressed
    lo:    1000       10    0    0    0     0          0         0     1000       10    0    0    0     0       0          0
  eth0: {rx}    1000    0    0    0     0          0         0 {tx}     800    0    0    0     0       0          0
__PROCESSES__
{processes}
__TOPCPU__
{topcpu}
__FAILED_UNITS__
{failed_section}
__ZOMBIES__
{zombies}
__UPTIME_SECONDS__
{uptime_seconds:.2f} 1000.00
__JOURNAL__
{journal}"""


@pytest.mark.asyncio
async def test_host_ssh_detailed_metrics_and_threshold_overrides(monkeypatch):
    holder = {"output": host_output()}
    runner = CheckRunner({}, "Asia/Shanghai")
    monkeypatch.setattr(
        runner, "_ssh_exec", lambda item, command, limit: (holder["output"], "", 0)
    )

    async def run(**overrides):
        item = {
            "id": "host-detail",
            "name": "主机",
            "category": "host",
            "type": "host_ssh",
            "host": "192.0.2.30",
            "username": "root",
        }
        item.update(overrides)
        return await runner.run(item)

    healthy = await run()
    assert healthy.status == "OK"
    metrics = healthy.metrics
    assert metrics["cpu_percent"] == 5.0
    assert metrics["memory_percent"] == 40.0
    assert metrics["swap_percent"] == 25.0
    assert metrics["memory_total_bytes"] == 8_000_000_000
    assert metrics["memory_available_bytes"] == 4_800_000_000
    assert metrics["load_1m"] == 0.5
    assert metrics["load_5m"] == 0.4
    assert metrics["load_15m"] == 0.3
    assert metrics["disk_max_percent"] == 50
    assert metrics["disk_total_bytes"] == 107_374_182_400
    assert metrics["disk_used_bytes"] == 107_374_182_400 * 50 // 100
    assert metrics["inode_max_percent"] == 10
    assert metrics["uptime_seconds"] == 200_000
    assert metrics["rebooted_within_24h"] is False
    assert metrics["network_rx_bytes"] == 5_000_000
    assert metrics["network_tx_bytes"] == 2_000_000
    assert metrics["process_count"] == 120
    assert metrics["top_process_cpu_percent"] == 12.5
    assert metrics["failed_units"] == 0
    assert metrics["failed_unit_names"] == []
    assert metrics["zombie_processes"] == 0
    assert metrics["system_error_count"] == 0
    assert "CPU 5.0%" in healthy.message
    assert "内存 40.0%" in healthy.message
    assert "swap 25.0%" in healthy.message
    assert "磁盘 50%" in healthy.message
    assert "inode 10%" in healthy.message
    assert "负载 0.50/0.40/0.30" in healthy.message
    assert "失败单元 0" in healthy.message

    holder["output"] = host_output(disk_percent=95)
    critical = await run()
    assert critical.status == "CRITICAL"
    assert "磁盘 95%" in critical.message

    holder["output"] = host_output(disk_percent=92)
    critical_default = await run()
    assert critical_default.status == "CRITICAL"
    override_critical = await run(disk_critical_percent=95)
    assert override_critical.status == "WARNING"

    holder["output"] = host_output(idle=8.0)  # CPU 92%
    cpu_warn = await run()
    assert cpu_warn.status == "WARNING"
    assert cpu_warn.metrics["cpu_percent"] == 92.0
    assert (await run(cpu_warning_percent=95)).status == "OK"

    holder["output"] = host_output(mem_used=7_600_000_000)  # 95%
    mem_warn = await run()
    assert mem_warn.status == "WARNING"
    assert mem_warn.metrics["memory_percent"] == 95.0
    assert (await run(memory_warning_percent=99)).status == "OK"

    holder["output"] = host_output(swap_used=1_800_000_000)  # 90%
    swap_warn = await run()
    assert swap_warn.status == "WARNING"
    assert swap_warn.metrics["swap_percent"] == 90.0
    assert (await run(swap_warning_percent=95)).status == "OK"

    holder["output"] = host_output(inode_percent=85)
    inode_warn = await run()
    assert inode_warn.status == "WARNING"
    assert inode_warn.metrics["inode_max_percent"] == 85

    holder["output"] = host_output(journal_errors=1)
    journal_warn = await run()
    assert journal_warn.status == "WARNING"
    assert journal_warn.metrics["system_error_count"] == 1

    holder["output"] = host_output(
        failed_units=["nginx.service", "mysql.service", "redis.service", "worker.service"]
    )
    failed_warn = await run()
    assert failed_warn.status == "WARNING"
    assert failed_warn.metrics["failed_units"] == 4
    assert "失败单元 4（nginx.service、mysql.service、redis.service…）" in failed_warn.message
    assert "worker.service" not in failed_warn.message
    assert (
        await run(failed_units_warning=5)
    ).status == "OK"

    holder["output"] = host_output(failed_units=[])
    assert (await run(failed_units_warning=0)).status == "OK"

    holder["output"] = host_output(failed_units=None)
    optional = await run(failed_units_warning=0)
    assert optional.status == "OK"
    assert optional.metrics["failed_units"] is None
    assert optional.metrics["failed_unit_names"] == []

    holder["output"] = host_output(failed_units=None).replace(
        "NO_SYSTEMD", "0 loaded units listed."
    )
    listed = await run()
    assert listed.status == "OK"
    assert listed.metrics["failed_units"] == 0
    assert listed.metrics["failed_unit_names"] == []


@pytest.mark.asyncio
async def test_host_ssh_network_rates_and_counter_reset(monkeypatch):
    holder = {"output": host_output(rx=5_000_000, tx=2_000_000)}
    runner = CheckRunner({}, "Asia/Shanghai")
    monkeypatch.setattr(
        runner, "_ssh_exec", lambda item, command, limit: (holder["output"], "", 0)
    )
    item = {
        "id": "host-rate",
        "name": "主机",
        "category": "host",
        "type": "host_ssh",
        "host": "192.0.2.31",
        "username": "root",
    }
    first = await runner.run(item)
    assert first.metrics["network_rx_bps"] is None
    assert first.metrics["network_tx_bps"] is None

    runner._network_samples["host-rate"] = (
        time.monotonic() - 10.0,
        5_000_000 - 50_000,
        2_000_000 - 20_000,
    )
    second = await runner.run(item)
    assert 4_000 < second.metrics["network_rx_bps"] < 6_000
    assert 1_500 < second.metrics["network_tx_bps"] < 2_500

    # Counter reset must not produce negative or bogus rates.
    runner._network_samples["host-rate"] = (
        time.monotonic() - 10.0,
        9_000_000,
        9_000_000,
    )
    reset = await runner.run(item)
    assert reset.metrics["network_rx_bps"] is None
    assert reset.metrics["network_tx_bps"] is None
    assert runner._network_samples["host-rate"][1:] == (5_000_000, 2_000_000)
    # And the reset sample becomes the new baseline.
    runner._network_samples["host-rate"] = (
        time.monotonic() - 10.0,
        5_000_000,
        2_000_000,
    )
    holder["output"] = host_output(rx=5_010_000, tx=2_002_000)
    after_reset = await runner.run(item)
    assert 800 < after_reset.metrics["network_rx_bps"] < 1_200
    assert 150 < after_reset.metrics["network_tx_bps"] < 250


def test_parse_host_output_swap_zero_and_missing_systemd():
    output = host_output(swap_total=0, swap_used=0, failed_units=None)
    metrics = parse_host_output(output)
    assert metrics["swap_percent"] == 0.0
    assert metrics["memory_total_bytes"] == 8_000_000_000
    assert metrics["failed_units"] is None


# ---------------------------------------------------------------------------
# KPI indicator thresholds escalate check status (events / reports / alerts)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_health_indicator_thresholds_escalate_check_status(monkeypatch):
    set_creds(monkeypatch)
    indicators = [
        {"key": "health_warn_count", "label": "数据健康警告数", "unit": "项", "warning": 1, "critical": 3},
        {"key": "market_lag_days", "label": "行情落后天数", "unit": "天", "warning": 5, "critical": 15},
    ]

    async def run_case(payload: dict, **overrides):
        with respx.mock(assert_all_called=False) as mock:
            mock.post(LOGIN_URL).mock(
                return_value=httpx.Response(200, json=login_body("HEALTH-TOKEN"))
            )
            mock.get(f"{IDSS}/api/health/data").mock(
                return_value=httpx.Response(200, json=payload)
            )
            runner = CheckRunner({}, "Asia/Shanghai")
            return await runner.run(
                base_item(
                    id="health-thresholds",
                    preset="idss_health_data",
                    base_url=IDSS,
                    indicators=indicators,
                    **overrides,
                )
            )

    lagging = health_payload("ok")
    lagging["warn_count"] = 0
    for check in lagging["checks"]:
        check["status"] = "ok"
    market = next(item for item in lagging["checks"] if item["key"] == "market_warehouse")
    market["lag_days"] = 20
    market["last_date"] = (cst_now().date() - timedelta(days=20)).isoformat()
    market["stale"] = []
    escalated = await run_case(lagging)
    assert escalated.status == "CRITICAL"
    assert escalated.message.startswith("数据健康 error；")
    assert "KPI 阈值触发：行情落后天数=20天（严重）" in escalated.message

    degraded = health_payload("degraded")
    ignored = await run_case(degraded, treat_warn_as_ok=True)
    assert ignored.status == "OK"
    assert ignored.message.startswith("数据健康 ok；")
    assert "KPI 阈值触发" not in ignored.message

    too_many_warnings = health_payload("degraded")
    too_many_warnings["warn_count"] = 3
    critical_warn_count = await run_case(too_many_warnings, treat_warn_as_ok=True)
    assert critical_warn_count.status == "CRITICAL"
    assert critical_warn_count.message.startswith("数据健康 error；")
    assert "KPI 阈值触发：数据健康警告数=3项（严重）" in critical_warn_count.message


@pytest.mark.asyncio
async def test_sync_indicator_thresholds_escalate_and_respect_scheduler_opt_out(monkeypatch):
    set_creds(monkeypatch)
    indicators = [
        {"key": "sync_scheduler_running", "label": "同步调度器运行中", "unit": "", "mode": "min", "warning": 1, "critical": 1},
        {"key": "sync_stale_running", "label": "超时运行任务数", "unit": "个", "warning": 1, "critical": 2},
    ]
    old = cst_text(cst_now() - timedelta(hours=3))
    stale_items = [
        {
            "task_id": f"slow{index}",
            "name": f"慢任务{index}",
            "status": "running",
            "last_run": {"status": "running", "started_at": old},
        }
        for index in range(1, 3)
    ]
    payload = sync_payload(
        summary={
            "total": 2,
            "success": 0,
            "failed": 0,
            "running": 2,
            "disabled": 0,
        },
        items=stale_items,
    )

    async def run_case(body: dict, **overrides):
        with respx.mock(assert_all_called=False) as mock:
            mock.post(LOGIN_URL).mock(
                return_value=httpx.Response(200, json=login_body("SYNC-TOKEN"))
            )
            mock.get(f"{IDSS}/api/sync/status").mock(
                return_value=httpx.Response(200, json=body)
            )
            runner = CheckRunner({}, "Asia/Shanghai")
            return await runner.run(
                base_item(
                    id="sync-thresholds",
                    preset="idss_sync_status",
                    base_url=IDSS,
                    indicators=indicators,
                    **overrides,
                )
            )

    escalated = await run_case(payload)
    assert escalated.status == "CRITICAL"
    assert escalated.message.startswith("同步状态严重；")
    assert "KPI 阈值触发：超时运行任务数=2个（严重）" in escalated.message

    stopped = sync_payload(enabled=False, running=False)
    optional = await run_case(stopped, require_scheduler=False)
    assert optional.status == "OK"
    assert "KPI 阈值触发" not in optional.message

    required = await run_case(stopped)
    assert required.status == "CRITICAL"
    assert required.message.startswith("同步状态严重；")


@pytest.mark.asyncio
async def test_tasks_missing_run_threshold_escalates_check_status(monkeypatch):
    set_creds(monkeypatch)
    indicators = [
        {"key": "tasks_failed", "label": "失败任务数", "unit": "个", "warning": 1, "critical": 3},
        {"key": "tasks_missing_run", "label": "无运行记录任务数", "unit": "个", "warning": 1, "critical": 3},
    ]
    items = [
        {"task_id": f"m{index}", "name": f"未运行任务{index}", "enabled": True, "last_run": None}
        for index in range(1, 5)
    ]
    with respx.mock(assert_all_called=False) as mock:
        mock.post(LOGIN_URL).mock(
            return_value=httpx.Response(200, json=login_body("TASKS-TOKEN"))
        )
        mock.get(f"{IDSS}/api/tasks").mock(
            return_value=httpx.Response(200, json={"items": items})
        )
        runner = CheckRunner({}, "Asia/Shanghai")
        result = await runner.run(
            base_item(
                id="tasks-thresholds",
                preset="idss_tasks",
                base_url=IDSS,
                indicators=indicators,
            )
        )
    assert result.status == "CRITICAL"
    assert result.message.startswith("任务状态严重；")
    assert "KPI 阈值触发：无运行记录任务数=4个（严重）" in result.message
