"""Remote log sampling collector (retained legacy behaviour)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from ..domain.schemas import CheckResult
from .common import MissingCredential, now_in, parse_log_window


class LogChecksMixin:
    async def check_log_ssh(self, item: dict[str, Any], started: float) -> CheckResult:
        paths = item.get("paths", [])
        if not paths:
            return self._result(item, "UNKNOWN", "未配置日志路径", started)
        max_bytes = int(
            item.get("max_log_bytes", self.defaults.get("max_log_bytes", 5_242_880))
        )
        quoted_paths = " ".join(str(path).replace("'", "") for path in paths)
        command = (
            f"find {quoted_paths} -type f -mmin -1440 -print0 2>/dev/null "
            f"| xargs -0 -r tail -c {max_bytes} 2>/dev/null | tail -c {max_bytes}"
        )
        try:
            output, error, code = await self._run_ssh(item, command, max_bytes)
        except MissingCredential as exc:
            return self._result(item, "UNKNOWN", str(exc), started)
        if code not in {0, 123} and not output:
            return self._result(item, "UNKNOWN", f"日志采集失败: {error or code}", started)
        stats = parse_log_window(
            output, now_in(self.timezone) - timedelta(hours=24)
        )
        errors = (
            stats["counts"].get("error", 0)
            + stats["counts"].get("critical", 0)
            + stats["counts"].get("traceback", 0)
        )
        if not output and item.get("expect_growth"):
            status, message = "WARNING", "过去 24 小时没有可读取的新增日志"
        elif errors:
            status, message = (
                "WARNING",
                f"过去 24 小时识别 {errors} 条错误/严重/Traceback",
            )
        else:
            status, message = (
                "OK",
                f"过去 24 小时抽样 {stats['lines']} 行，未识别严重异常",
            )
        return self._result(item, status, message, started, stats)
