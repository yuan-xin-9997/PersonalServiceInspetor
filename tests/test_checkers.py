from __future__ import annotations

import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest
import respx

import app.collectors.base as collectors_base
from app.checkers import (
    LOG_PATTERNS,
    TIMESTAMP_PATTERNS,
    CheckRunner,
    MissingCredential,
    evaluate_json_assertions,
    json_path,
    now_in,
    parse_log_window,
)
from app.collectors.host import parse_host_output


@pytest.mark.asyncio
@respx.mock
async def test_http_check_success_and_latency():
    route = respx.get("https://example.test/health").mock(return_value=httpx.Response(200, json={"status": "ok"}))
    runner = CheckRunner({"warning_response_ms": 3000}, "Asia/Shanghai")
    result = await runner.run({"id": "h", "name": "health", "category": "service", "type": "http", "url": "https://example.test/health", "expected_status": [200], "json_assertions": [{"path": "status", "equals": "ok"}]})
    assert route.called
    assert result.status == "OK"
    assert result.metrics["http_status"] == 200


@pytest.mark.asyncio
@respx.mock
async def test_http_check_fails_status_and_json_assertion():
    respx.get("http://example.test/bad").mock(return_value=httpx.Response(200, json={"status": "bad"}))
    runner = CheckRunner({}, "Asia/Shanghai")
    result = await runner.run({"id": "bad", "name": "bad", "category": "service", "type": "http", "url": "http://example.test/bad", "expected_status": [200], "json_assertions": [{"path": "status", "equals": "ok"}]})
    assert result.status == "CRITICAL"
    assert "期望" in result.message


@pytest.mark.asyncio
async def test_http_check_ignores_inherited_proxy(monkeypatch):
    captured: dict = {}

    class FakeClient:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        async def request(self, *_args, **_kwargs):
            return httpx.Response(200)

        async def aclose(self):
            return None

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    runner = CheckRunner({}, "Asia/Shanghai")
    result = await runner.run(
        {
            "id": "private",
            "name": "private",
            "category": "service",
            "type": "http",
            "url": "http://192.168.0.100/health",
            "expected_status": [200],
        }
    )
    assert result.status == "OK"
    assert captured["trust_env"] is False


@pytest.mark.asyncio
async def test_empty_exception_message_falls_back_to_exception_type():
    class TimeoutClient:
        async def request(self, *_args, **_kwargs):
            raise httpx.ReadTimeout("")

    runner = CheckRunner({}, "Asia/Shanghai", client=TimeoutClient())
    result = await runner.run(
        {
            "id": "timeout",
            "name": "timeout",
            "category": "service",
            "type": "http",
            "url": "https://example.test",
        }
    )
    assert result.status == "CRITICAL"
    assert result.message == "检查异常: ReadTimeout"


def test_json_assertion_supports_nested_fields_and_freshness():
    now = datetime.now(ZoneInfo("UTC")).isoformat()
    failures = evaluate_json_assertions({"data": {"state": "ready", "updated": now}}, [{"path": "data.state", "equals": "ready"}, {"path": "data.updated", "max_age_seconds": 60}])
    assert failures == []
    assert evaluate_json_assertions({}, [{"path": "missing.value", "equals": 1}])


def test_log_window_uses_timestamps_and_counts_patterns():
    zone = ZoneInfo("Asia/Shanghai")
    now = datetime.now(zone)
    old = now - timedelta(days=2)
    text = f"{old:%Y-%m-%d %H:%M:%S} ERROR old\n{now:%Y-%m-%d %H:%M:%S} WARNING timeout\n{now:%Y-%m-%d %H:%M:%S} ERROR connection refused\n"
    result = parse_log_window(text, now - timedelta(hours=24))
    assert result["lines"] == 2
    assert result["counts"]["error"] == 1
    assert result["counts"]["warning"] == 1
    assert result["counts"]["timeout"] == 1


def test_facade_and_base_export_same_runner_and_helpers():
    assert CheckRunner is collectors_base.CheckRunner
    assert hasattr(CheckRunner, "check_host_ssh")
    assert hasattr(CheckRunner, "check_systemd_ssh")
    assert hasattr(CheckRunner, "check_business")
    assert isinstance(MissingCredential("x"), RuntimeError)
    assert "error" in LOG_PATTERNS
    assert TIMESTAMP_PATTERNS
    assert json_path({"data": {"items": [{"v": 3}]}}, "data.items.0.v") == 3
    assert now_in("Asia/Shanghai").tzinfo is not None


@pytest.mark.asyncio
@respx.mock
async def test_http_json_metrics_extracts_numbers_booleans_and_skips_missing():
    respx.get("https://example.test/metrics").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": {
                    "cpu": 12.5,
                    "healthy": True,
                    "count": "7",
                    "ratio": 0.5,
                    "flag": False,
                    "label": "text",
                    "bad": "not-a-number",
                },
                "items": [{"value": 3}],
            },
        )
    )
    runner = CheckRunner({}, "Asia/Shanghai")
    result = await runner.run(
        {
            "id": "metrics",
            "name": "metrics",
            "category": "service",
            "type": "http",
            "url": "https://example.test/metrics",
            "expected_status": [200],
            "json_metrics": {
                "cpu": "data.cpu",
                "healthy": "data.healthy",
                "count": "data.count",
                "ratio": "data.ratio",
                "flag": "data.flag",
                "first": "items.0.value",
                "missing": "data.nope",
                "label": "data.label",
                "bad": "data.bad",
            },
        }
    )
    assert result.status == "OK"
    assert result.metrics["http_status"] == 200
    assert result.metrics["cpu"] == 12.5
    assert result.metrics["healthy"] == 1
    assert result.metrics["count"] == 7
    assert result.metrics["ratio"] == 0.5
    assert result.metrics["flag"] == 0
    assert result.metrics["first"] == 3
    assert "missing" not in result.metrics
    assert "label" not in result.metrics
    assert "bad" not in result.metrics


@pytest.mark.asyncio
@respx.mock
async def test_http_json_metrics_invalid_json_is_critical():
    respx.get("http://example.test/not-json").mock(
        return_value=httpx.Response(200, text="plain text")
    )
    runner = CheckRunner({}, "Asia/Shanghai")
    result = await runner.run(
        {
            "id": "not-json",
            "name": "not-json",
            "category": "service",
            "type": "http",
            "url": "http://example.test/not-json",
            "expected_status": [200],
            "json_metrics": {"value": "data.value"},
        }
    )
    assert result.status == "CRITICAL"
    assert "JSON" in result.message


HOST_SAMPLE = """__TOP__
top - 12:00:00 up 2 days,  1:00,  1 user,  load average: 0.50, 0.40, 0.30
Tasks: 120 total,   1 running, 119 sleeping,   0 stopped,   0 zombie
%Cpu(s):  5.0 us,  2.0 sy,  0.0 ni, 92.5 id,  0.5 wa,  0.0 hi,  0.0 si,  0.0 st
MiB Mem :   8000.0 total,   1000.0 free,   3000.0 used,   4000.0 buff/cache
__UPTIME__
 12:00:00 up 2 days,  1:00,  1 user,  load average: 0.50, 0.40, 0.30
__MEMORY__
              total        used        free      shared  buff/cache   available
Mem:     8000000000  3200000000  1000000000   100000000  3800000000  4800000000
Swap:    2000000000   500000000  1500000000
__MEMINFO__
MemTotal:        8000000 kB
MemFree:         1000000 kB
MemAvailable:    4800000 kB
SwapTotal:       2000000 kB
SwapFree:        1500000 kB
__LOADAVG__
0.55 0.45 0.35 1/120 12345
__DISK__
Filesystem     1024-blocks     Used Available Capacity Mounted on
/dev/sda1          100000000 50000000  50000000      50% /
/dev/sdb1           50000000 45000000   5000000      90% /data
__DISK_BYTES__
Filesystem         1B-blocks         Used    Available Capacity Mounted on
/dev/sda1           107374182400 53687091200 53687091200      50% /
/dev/sdb1            53687091200 48318382080  5368709120      90% /data
__INODE__
Filesystem      Inodes  IUsed   IFree IUse% Mounted on
/dev/sda1      6553600 655360 5898240   10% /
/dev/sdb1       327680  81920 245760   25% /data
__NETDEV__
Inter-|   Receive                                                |  Transmit
 face |bytes    packets errs drop fifo frame compressed multicast|bytes    packets errs drop fifo colls carrier compressed
    lo:    1000       10    0    0    0     0          0         0     1000       10    0    0    0     0       0          0
  eth0: 5000000    1000    0    0    0     0          0         0  2000000     800    0    0    0     0       0          0
  eth1:  100000     100    0    0    0     0          0         0    50000      50    0    0    0     0       0          0
__PROCESSES__
123
__TOPCPU__
12.5
__FAILED_UNITS__
● nginx.service loaded failed failed Nginx
mysql.service loaded failed failed MySQL
redis.service loaded failed failed Redis
worker.service loaded failed failed Worker
__ZOMBIES__
2
__UPTIME_SECONDS__
176000.50 120000.00
__JOURNAL__
Dec 29 10:00:00 host kernel: Out of memory: oom-killer Killed process 1234
Dec 29 10:01:00 host kernel: I/O error on sda
Dec 29 10:02:00 host systemd: normal message
"""


def test_parse_host_output_full_sections():
    metrics = parse_host_output(HOST_SAMPLE)
    assert metrics["cpu_percent"] == 7.5
    assert metrics["memory_percent"] == 40.0
    assert metrics["load_average"] == [0.5, 0.4, 0.3]
    assert metrics["disk_max_percent"] == 90
    assert metrics["inode_max_percent"] == 25
    assert metrics["uptime_seconds"] == 176000
    assert metrics["rebooted_within_24h"] is False
    assert metrics["system_error_count"] == 2
    assert metrics["memory_total_bytes"] == 8000000 * 1024
    assert metrics["memory_available_bytes"] == 4800000 * 1024
    assert metrics["swap_percent"] == 25.0
    assert (metrics["load_1m"], metrics["load_5m"], metrics["load_15m"]) == (
        0.55,
        0.45,
        0.35,
    )
    assert metrics["disk_total_bytes"] == 53687091200
    assert metrics["disk_used_bytes"] == 48318382080
    assert metrics["network_rx_bytes"] == 5100000
    assert metrics["network_tx_bytes"] == 2050000
    assert metrics["process_count"] == 123
    assert metrics["top_process_cpu_percent"] == 12.5
    assert metrics["failed_units"] == 4
    assert metrics["failed_unit_names"] == [
        "nginx.service",
        "mysql.service",
        "redis.service",
        "worker.service",
    ]
    assert metrics["zombie_processes"] == 2
    assert metrics["network_rx_bps"] is None
    assert metrics["sample"].startswith("__TOP__")


HEALTHY_HOST_SAMPLE = (
    HOST_SAMPLE.replace("● nginx.service loaded failed failed Nginx\n", "")
    .replace("mysql.service loaded failed failed MySQL\n", "")
    .replace("redis.service loaded failed failed Redis\n", "")
    .replace("worker.service loaded failed failed Worker\n", "")
    .replace("Dec 29 10:00:00 host kernel: Out of memory: oom-killer Killed process 1234\n", "")
    .replace("Dec 29 10:01:00 host kernel: I/O error on sda\n", "")
    .replace("90% /data", "50% /data")
)


def test_parse_host_output_legacy_output_without_new_sections():
    legacy = """__TOP__
top - 12:00:00 up 1 day,  1:00,  1 user,  load average: 0.10, 0.20, 0.30
%Cpu(s):  1.0 us,  1.0 sy,  0.0 ni, 98.0 id,  0.0 wa,  0.0 hi,  0.0 si,  0.0 st
__UPTIME__
 12:00:00 up 1 day,  1:00,  1 user,  load average: 0.10, 0.20, 0.30
__MEMORY__
              total        used        free      shared  buff/cache   available
Mem:     1000000000  250000000  750000000    10000000  100000000  700000000
Swap:             0          0          0
__DISK__
Filesystem     1024-blocks     Used Available Capacity Mounted on
/dev/sda1          100000000 50000000  50000000      50% /
__INODE__
Filesystem      Inodes  IUsed   IFree IUse% Mounted on
/dev/sda1      6553600 655360 5898240   10% /
__UPTIME_SECONDS__
3600.00 0.00
__JOURNAL__
Dec 29 10:00:00 host kernel: Out of memory: oom-killer
Dec 29 10:01:00 host systemd: normal
"""
    metrics = parse_host_output(legacy)
    assert metrics["cpu_percent"] == 2.0
    assert metrics["memory_percent"] == 25.0
    assert metrics["load_average"] == [0.1, 0.2, 0.3]
    assert metrics["disk_max_percent"] == 50
    assert metrics["inode_max_percent"] == 10
    assert metrics["uptime_seconds"] == 3600
    assert metrics["rebooted_within_24h"] is True
    assert metrics["system_error_count"] == 1
    assert metrics["memory_total_bytes"] is None
    assert metrics["swap_percent"] == 0.0
    assert metrics["failed_units"] is None
    assert metrics["network_rx_bytes"] is None
    assert metrics["process_count"] is None
    assert metrics["zombie_processes"] is None


@pytest.mark.asyncio
async def test_host_ssh_first_sample_rate_is_none_and_second_computes(monkeypatch):
    holder: dict[str, str] = {"output": HEALTHY_HOST_SAMPLE}

    def fake_ssh(item, command, limit):
        return holder["output"], "", 0

    runner = CheckRunner({}, "Asia/Shanghai")
    monkeypatch.setattr(runner, "_ssh_exec", fake_ssh)
    item = {
        "id": "host-1",
        "name": "host",
        "category": "host",
        "type": "host_ssh",
        "host": "192.0.2.10",
        "username": "root",
    }
    first = await runner.run(item)
    assert first.status == "OK"
    assert first.metrics["network_rx_bytes"] == 5100000
    assert first.metrics["network_rx_bps"] is None
    assert first.metrics["network_tx_bps"] is None
    assert "SSH 正常" in first.message
    assert "负载 0.55/0.45/0.35" in first.message
    assert "失败单元 0" in first.message

    # Simulate a previous sample 10 seconds ago with smaller counters.
    runner._network_samples["host-1"] = (
        time.monotonic() - 10.0,
        5_100_000 - 50_000,
        2_050_000 - 20_000,
    )
    holder["output"] = HEALTHY_HOST_SAMPLE
    second = await runner.run(item)
    assert second.status == "OK"
    assert 4_000 < second.metrics["network_rx_bps"] < 6_000
    assert 1_500 < second.metrics["network_tx_bps"] < 2_500


@pytest.mark.asyncio
async def test_host_ssh_missing_metrics_do_not_warn(monkeypatch):
    minimal = (
        "__TOP__\n"
        "top - 12:00:00 up 1:00, 1 user, load average: 0.01, 0.01, 0.01\n"
        "%Cpu(s): 0.0 us, 0.0 sy, 100.0 id, 0.0 wa, 0.0 hi, 0.0 si, 0.0 st\n"
        "__JOURNAL__\n"
    )
    calls = {"count": 0}

    def fake_ssh(item, command, limit):
        calls["count"] += 1
        return minimal, "", 0

    runner = CheckRunner({}, "Asia/Shanghai")
    monkeypatch.setattr(runner, "_ssh_exec", fake_ssh)
    result = await runner.run(
        {
            "id": "sparse",
            "name": "sparse",
            "category": "host",
            "type": "host_ssh",
            "host": "192.0.2.10",
            "username": "root",
        }
    )
    assert calls["count"] == 1
    assert result.status == "OK"
    assert result.metrics["cpu_percent"] == 0.0
    assert result.metrics["memory_percent"] is None
    assert result.metrics["swap_percent"] is None
    assert result.metrics["failed_units"] is None
    assert result.metrics["disk_max_percent"] == 0
    assert result.metrics["system_error_count"] == 0
    assert result.metrics["rebooted_within_24h"] is False


@pytest.mark.asyncio
async def test_host_ssh_missing_username_is_unknown_without_ssh(monkeypatch):
    called = False

    def fake_ssh(item, command, limit):
        nonlocal called
        called = True
        return "", "", 0

    runner = CheckRunner({}, "Asia/Shanghai")
    monkeypatch.setattr(runner, "_ssh_exec", fake_ssh)
    monkeypatch.delenv("UNSET_HOST_USER", raising=False)
    result = await runner.run(
        {
            "id": "host-no-user",
            "name": "host",
            "category": "host",
            "type": "host_ssh",
            "host": "192.0.2.10",
            "username_env": "UNSET_HOST_USER",
        }
    )
    assert result.status == "UNKNOWN"
    assert "缺少 SSH 用户名" in result.message
    assert called is False


@pytest.mark.asyncio
async def test_host_ssh_nonzero_exit_is_critical(monkeypatch):
    runner = CheckRunner({}, "Asia/Shanghai")
    monkeypatch.setattr(
        runner, "_ssh_exec", lambda item, command, limit: ("", "permission denied", 255)
    )
    result = await runner.run(
        {
            "id": "host-fail",
            "name": "host",
            "category": "host",
            "type": "host_ssh",
            "host": "192.0.2.10",
            "username": "root",
        }
    )
    assert result.status == "CRITICAL"
    assert "SSH 采集失败" in result.message
    assert "permission denied" in result.message
