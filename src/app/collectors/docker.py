"""Docker SSH collector (retained legacy behaviour)."""

from __future__ import annotations

import json
import re
from typing import Any

from ..domain.schemas import CheckResult
from .common import MissingCredential


class DockerChecksMixin:
    async def check_docker_ssh(
        self, item: dict[str, Any], started: float
    ) -> CheckResult:
        command = (
            "docker ps -a --format '{{json .}}'; "
            "ids=$(docker ps -aq); "
            'if [ -n "$ids" ]; then docker inspect --format '
            "'INSPECT|{{.Name}}|{{.RestartCount}}|{{.State.StartedAt}}|"
            "{{if .State.Health}}{{.State.Health.Status}}{{end}}' $ids; fi; "
            "docker stats --no-stream --format '{{json .}}' 2>/dev/null || true"
        )
        try:
            output, error, code = await self._run_ssh(item, command, 1048576)
        except MissingCredential as exc:
            return self._result(item, "UNKNOWN", str(exc), started)
        if code != 0:
            return self._result(
                item, "CRITICAL", f"Docker 采集失败: {error or code}", started
            )
        objects = []
        inspections = []
        for line in output.splitlines():
            if line.startswith("INSPECT|"):
                _, name, restarts, started_at, health = (
                    line.split("|", 4) + [""] * 5
                )[:5]
                inspections.append(
                    {
                        "name": name.lstrip("/"),
                        "restart_count_total": int(restarts or 0),
                        "started_at": started_at,
                        "health": health or None,
                    }
                )
                continue
            try:
                objects.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        unhealthy = [
            obj.get("Names") or obj.get("Name")
            for obj in objects
            if re.search(
                r"unhealthy|restarting|exited", str(obj.get("Status", "")), re.I
            )
        ]
        status = "CRITICAL" if unhealthy else "OK"
        return self._result(
            item,
            status,
            f"发现 {len(inspections) or len(objects)} 个容器；异常容器 {len(unhealthy)} 个",
            started,
            {
                "items": objects[:200],
                "containers": inspections[:200],
                "unhealthy": unhealthy,
            },
        )
