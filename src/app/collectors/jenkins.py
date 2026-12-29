"""Jenkins jobs collector (retained legacy behaviour)."""

from __future__ import annotations

import time
from typing import Any

import httpx

from ..core.config import env_value
from ..domain.schemas import CheckResult


class JenkinsChecksMixin:
    async def check_jenkins(self, item: dict[str, Any], started: float) -> CheckResult:
        url = env_value(item, "url")
        username = env_value(item, "username")
        password = env_value(item, "password")
        if not url or not username or not password:
            return self._result(
                item,
                "UNKNOWN",
                "缺少 Jenkins URL、用户名或 API Token 环境变量",
                started,
            )
        query = (
            "api/json?tree=jobs[name,color,lastBuild[number,result,timestamp,"
            "duration,building],lastSuccessfulBuild[timestamp]]"
        )
        async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
            response = await client.get(
                f"{str(url).rstrip('/')}/{query}",
                auth=(str(username), str(password)),
            )
            response.raise_for_status()
            jobs = response.json().get("jobs", [])
        failed = [
            job.get("name")
            for job in jobs
            if str(job.get("color", "")).startswith(("red", "yellow", "aborted"))
        ]
        now_ms = int(time.time() * 1000)
        long_running = [
            job.get("name")
            for job in jobs
            if job.get("lastBuild", {}).get("building")
            and now_ms - int(job.get("lastBuild", {}).get("timestamp", now_ms))
            > 2 * 60 * 60 * 1000
        ]
        status = "WARNING" if failed or long_running else "OK"
        return self._result(
            item,
            status,
            f"Jenkins 共 {len(jobs)} 个任务；失败 {len(failed)} 个；"
            f"长时间运行 {len(long_running)} 个",
            started,
            {
                "jobs": jobs,
                "failed_jobs": failed,
                "long_running_jobs": long_running,
            },
        )
