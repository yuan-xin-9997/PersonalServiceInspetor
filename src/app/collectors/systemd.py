"""Read-only systemd unit collector over SSH."""

from __future__ import annotations

import re
import shlex
import time
from datetime import UTC, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from ..core.config import env_value
from ..domain.schemas import CheckResult
from .common import MissingCredential, read_section

UNIT_PATTERN = re.compile(r"^(?!-)[A-Za-z0-9_.@-]+$")
UINT64_MAX = 18_446_744_073_709_551_615
_SYSTEMD_PROPERTIES = (
    "ActiveState,SubState,MainPID,MemoryCurrent,TasksCurrent,NRestarts,"
    "ActiveEnterTimestamp,ExecMainStatus"
)
_TZ_OFFSET = re.compile(r"^([+-])(\d{2}):?(\d{2})$")
_TIMESTAMP = re.compile(
    r"(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})(?:\.\d+)?"
    r"(?:\s+([+-]\d{2}:?\d{2}|[A-Za-z]{2,5}))?"
)


def build_systemd_command(unit: str) -> str:
    """Build the read-only systemctl command for a validated unit name."""
    if not UNIT_PATTERN.fullmatch(unit):
        raise ValueError("invalid systemd unit name")
    quoted = shlex.quote(unit)
    return (
        "export LC_ALL=C; "
        "printf '__SYSTEMD_SHOW__\\n'; "
        f"systemctl show {quoted} --property={_SYSTEMD_PROPERTIES} "
        "2>&1 || true; "
        "printf '__SYSTEMD_IS_ACTIVE__\\n'; "
        f"systemctl is-active {quoted} 2>&1 || true; "
        "printf '__SYSTEMD_NOW__\\n'; "
        "date '+%s %z' 2>/dev/null || true"
    )


def _parse_tz_offset(token: str | None) -> int | None:
    if not token:
        return None
    text = token.strip()
    if text.upper() in {"UTC", "GMT", "Z"}:
        return 0
    match = _TZ_OFFSET.match(text)
    if not match:
        return None
    sign = 1 if match.group(1) == "+" else -1
    return sign * (int(match.group(2)) * 60 + int(match.group(3)))


def _parse_epoch_offset(section: str | None) -> tuple[int | None, int | None]:
    """Parse ``date '+%s %z'`` output into (epoch seconds, offset minutes)."""
    if not section:
        return None, None
    tokens = section.split()
    if not tokens:
        return None, None
    try:
        epoch = int(float(tokens[0]))
    except ValueError:
        epoch = None
    offset = _parse_tz_offset(tokens[1]) if len(tokens) > 1 else None
    return epoch, offset


def _parse_timestamp(
    value: str | None,
    *,
    remote_offset: int | None,
    fallback_timezone: str,
) -> int | None:
    if not value:
        return None
    text = value.strip()
    if not text or text.lower() in {"n/a", "-", "none"}:
        return None
    if text.isdigit() and int(text) > 1_000_000_000:
        return int(text)
    match = _TIMESTAMP.search(text)
    if not match:
        return None
    naive = datetime.strptime(f"{match.group(1)} {match.group(2)}", "%Y-%m-%d %H:%M:%S")
    token = match.group(3)
    offset = _parse_tz_offset(token) if token else None
    if offset is None:
        offset = remote_offset
    if offset is not None:
        return int(naive.replace(tzinfo=timezone(timedelta(minutes=offset))).timestamp())
    try:
        zone = ZoneInfo(fallback_timezone)
    except Exception:
        zone = UTC
    return int(naive.replace(tzinfo=zone).timestamp())


def _parse_uint(value: str | None, *, ignore_u64_max: bool = False) -> int | None:
    if value is None:
        return None
    text = value.strip()
    if not text or text in {"[not set]", "-"}:
        return None
    try:
        number = int(text)
    except ValueError:
        return None
    if number < 0:
        return None
    if ignore_u64_max and number == UINT64_MAX:
        return None
    if ignore_u64_max and number > UINT64_MAX:
        return None
    return number


def _format_bytes(value: int | None) -> str:
    if value is None:
        return "-"
    gib = 1024**3
    mib = 1024**2
    kib = 1024
    if value >= gib:
        return f"{value / gib:.2f}GiB"
    if value >= mib:
        return f"{value / mib:.1f}MiB"
    if value >= kib:
        return f"{value / kib:.1f}KiB"
    return f"{value}B"


def _format_duration(seconds: int | None) -> str:
    if seconds is None:
        return "-"
    total = max(0, int(seconds))
    if total < 60:
        return f"{total}秒"
    days, remainder = divmod(total, 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes, secs = divmod(remainder, 60)
    parts: list[str] = []
    if days:
        parts.append(f"{days}天")
    if hours:
        parts.append(f"{hours}小时")
    if minutes:
        parts.append(f"{minutes}分钟")
    if secs and not days:
        parts.append(f"{secs}秒")
    return f"{''.join(parts)}（{total}秒）"


def parse_systemd_output(
    output: str, fallback_timezone: str = "Asia/Shanghai"
) -> dict[str, Any]:
    """Parse systemctl output into unit state and numeric metrics."""
    show_section = read_section(output, "SYSTEMD_SHOW") or ""
    properties: dict[str, str] = {}
    for line in show_section.splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        properties[key.strip()] = value.strip()

    is_active_section = read_section(output, "SYSTEMD_IS_ACTIVE") or ""
    is_active_lines = [line.strip() for line in is_active_section.splitlines() if line.strip()]
    is_active = is_active_lines[0] if is_active_lines else None
    now_epoch, remote_offset = _parse_epoch_offset(read_section(output, "SYSTEMD_NOW"))
    if now_epoch is None:
        now_epoch = int(time.time())

    active_state = properties.get("ActiveState")
    if not active_state and is_active in {
        "active",
        "inactive",
        "failed",
        "activating",
        "deactivating",
        "reloading",
    }:
        active_state = is_active
    sub_state = properties.get("SubState")
    pid = _parse_uint(properties.get("MainPID"))
    restarts = _parse_uint(properties.get("NRestarts"))
    memory_raw = properties.get("MemoryCurrent")
    memory_bytes = _parse_uint(memory_raw, ignore_u64_max=True) if memory_raw else None
    tasks_raw = properties.get("TasksCurrent")
    tasks = _parse_uint(tasks_raw, ignore_u64_max=True) if tasks_raw else None
    started_epoch = _parse_timestamp(
        properties.get("ActiveEnterTimestamp"),
        remote_offset=remote_offset,
        fallback_timezone=fallback_timezone,
    )
    uptime_seconds = (
        max(0, now_epoch - started_epoch) if started_epoch is not None else None
    )
    running = active_state == "active" and sub_state == "running"
    return {
        "active_state": active_state,
        "sub_state": sub_state,
        "is_active": is_active,
        "properties": properties,
        "error_hint": next(
            (line.strip() for line in show_section.splitlines() if line.strip()), ""
        ),
        "service_active": 1 if active_state == "active" else 0,
        "service_running": 1 if running else 0,
        "service_main_pid": pid,
        "service_memory_bytes": memory_bytes,
        "service_tasks": tasks,
        "service_restarts": restarts,
        "service_uptime_seconds": uptime_seconds,
    }


class SystemdChecksMixin:
    async def check_systemd_ssh(
        self, item: dict[str, Any], started: float
    ) -> CheckResult:
        unit_raw = item.get("unit")
        unit = str(unit_raw).strip() if unit_raw is not None else ""
        if not unit:
            return self._result(item, "UNKNOWN", "缺少 systemd 单元名称（unit）", started)
        if not UNIT_PATTERN.fullmatch(unit):
            return self._result(
                item,
                "UNKNOWN",
                "systemd 单元名称不合法（仅允许字母、数字、_ . @ -）",
                started,
            )
        if not env_value(item, "username"):
            return self._result(item, "UNKNOWN", "缺少 SSH 用户名环境变量", started)
        command = build_systemd_command(unit)
        try:
            output, error, code = await self._run_ssh(item, command, 262144)
        except MissingCredential as exc:
            return self._result(item, "UNKNOWN", str(exc), started)
        except Exception as exc:
            detail = str(exc).strip() or exc.__class__.__name__
            return self._result(item, "CRITICAL", f"systemd 采集失败: {detail}", started)
        if code != 0:
            return self._result(
                item, "CRITICAL", f"systemd 采集失败: {error or code}", started
            )

        parsed = parse_systemd_output(output, fallback_timezone=self.timezone)
        metrics = {
            "service_active": parsed["service_active"],
            "service_running": parsed["service_running"],
            "service_main_pid": parsed["service_main_pid"],
            "service_memory_bytes": parsed["service_memory_bytes"],
            "service_tasks": parsed["service_tasks"],
            "service_restarts": parsed["service_restarts"],
            "service_uptime_seconds": parsed["service_uptime_seconds"],
        }
        active_state = parsed["active_state"]
        sub_state = parsed["sub_state"]
        if active_state is None and sub_state is None:
            hint = parsed["error_hint"][:200] or "无法解析 systemctl 输出"
            return self._result(
                item,
                "CRITICAL",
                f"systemd 状态采集失败: {hint}",
                started,
                metrics,
            )

        display_name = item.get("display_name")
        label = f"{display_name}（{unit}）" if display_name else unit
        pid_text = (
            str(parsed["service_main_pid"])
            if parsed["service_main_pid"] is not None
            else "-"
        )
        restarts_text = (
            str(parsed["service_restarts"])
            if parsed["service_restarts"] is not None
            else "-"
        )
        tasks_text = (
            str(parsed["service_tasks"]) if parsed["service_tasks"] is not None else "-"
        )
        state_text = f"{active_state or '-'}/{sub_state or '-'}"
        detail = (
            f"单元 {label}：ActiveState/SubState={state_text}，MainPID={pid_text}，"
            f"NRestarts={restarts_text}，内存={_format_bytes(parsed['service_memory_bytes'])}，"
            f"任务={tasks_text}，运行时长={_format_duration(parsed['service_uptime_seconds'])}"
        )
        if parsed["service_running"] == 1:
            return self._result(
                item, "OK", f"systemd 服务运行正常；{detail}", started, metrics
            )
        return self._result(
            item, "CRITICAL", f"systemd 服务状态异常；{detail}", started, metrics
        )
