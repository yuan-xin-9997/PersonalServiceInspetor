"""SSH transport helpers shared by host, systemd, docker and log checks."""

from __future__ import annotations

import asyncio
import inspect
from typing import Any

import paramiko

from ..core.config import env_value
from .common import MissingCredential


class SshChecksMixin:
    """Read-only SSH helpers mixed into :class:`CheckRunner`."""

    def _ssh_client(self, item: dict[str, Any]) -> paramiko.SSHClient:
        username = env_value(item, "username")
        password = env_value(item, "password")
        key_path = env_value(item, "key_path")
        if not username:
            raise MissingCredential("缺少 SSH 用户名环境变量")
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        client.connect(
            hostname=str(item["host"]),
            port=int(item.get("port", 22)),
            username=str(username),
            password=str(password) if password else None,
            key_filename=str(key_path) if key_path else None,
            timeout=float(
                item.get("timeout_seconds", self.defaults.get("timeout_seconds", 8))
            ),
            banner_timeout=8,
            auth_timeout=8,
        )
        return client

    def _ssh_exec(
        self, item: dict[str, Any], command: str, limit: int = 5_242_880
    ) -> tuple[str, str, int]:
        client = self._ssh_client(item)
        try:
            _, stdout, stderr = client.exec_command(command, timeout=20)
            out = stdout.read(limit + 1).decode("utf-8", errors="replace")
            err = stderr.read(65537).decode("utf-8", errors="replace")
            code = stdout.channel.recv_exit_status()
            if len(out) > limit:
                out = out[:limit]
            return out, err[:65536], code
        finally:
            client.close()

    async def _run_ssh(
        self, item: dict[str, Any], command: str, limit: int = 5_242_880
    ) -> tuple[str, str, int]:
        """Run ``_ssh_exec`` in a worker thread while tolerating async patches."""
        result = await asyncio.to_thread(self._ssh_exec, item, command, limit)
        if inspect.isawaitable(result):
            result = await result
        output, error, code = result
        return str(output), str(error), int(code)


__all__ = ["MissingCredential", "SshChecksMixin"]
