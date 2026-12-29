"""Host-level SSH collector: CPU, memory, disk, network and systemd facts."""

from __future__ import annotations

import math
import re
import time
from typing import Any

from ..core.config import env_value
from ..domain.schemas import CheckResult
from .common import MissingCredential, read_section

# Read-only host facts.  Every new section tolerates missing tools so legacy
# hosts without systemd (or a missing ps flag) still exit with status 0.
HOST_COMMAND = (
    "export LC_ALL=C; "
    "printf '__TOP__\\n'; top -bn1 | head -5; "
    "printf '__UPTIME__\\n'; uptime; "
    "printf '__MEMORY__\\n'; free -b 2>/dev/null || true; "
    "printf '__MEMINFO__\\n'; cat /proc/meminfo 2>/dev/null || true; "
    "printf '__LOADAVG__\\n'; cat /proc/loadavg 2>/dev/null || true; "
    "printf '__DISK__\\n'; df -P -x tmpfs -x devtmpfs -x iso9660 -x squashfs "
    "2>/dev/null || true; "
    "printf '__DISK_BYTES__\\n'; df -P -B1 -x tmpfs -x devtmpfs -x iso9660 "
    "-x squashfs 2>/dev/null || true; "
    "printf '__INODE__\\n'; df -Pi -x tmpfs -x devtmpfs -x iso9660 -x squashfs "
    "2>/dev/null || true; "
    "printf '__NETDEV__\\n'; cat /proc/net/dev 2>/dev/null || true; "
    "printf '__PROCESSES__\\n'; ps -e --no-headers 2>/dev/null | wc -l || true; "
    "printf '__TOPCPU__\\n'; ps -eo pcpu --no-headers --sort=-pcpu 2>/dev/null "
    "| head -1 || true; "
    "printf '__FAILED_UNITS__\\n'; "
    "(systemctl --failed --no-legend --plain 2>/dev/null || echo NO_SYSTEMD) "
    "| head -20; "
    "printf '__ZOMBIES__\\n'; ps -eo stat --no-headers 2>/dev/null "
    "| grep -c '^Z' || true; "
    "printf '__UPTIME_SECONDS__\\n'; cat /proc/uptime 2>/dev/null || true; "
    "printf '__JOURNAL__\\n'; journalctl --since '24 hours ago' -p 0..3 "
    "--no-pager -n 30 2>/dev/null || true"
)

_DF_ROW = re.compile(r"^\s*(\S+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)%\s+(.+?)\s*$")
_MEMINFO_ROW = re.compile(r"^\s*([A-Za-z0-9_()]+):\s+(\d+)(?:\s*kB)?\s*$", re.IGNORECASE)
_NO_SYSTEMD = "NO_SYSTEMD"


def _parse_meminfo(section: str | None) -> dict[str, int]:
    values: dict[str, int] = {}
    if not section:
        return values
    for line in section.splitlines():
        match = _MEMINFO_ROW.match(line)
        if match:
            values[match.group(1)] = int(match.group(2))
    return values


def _parse_df_rows(section: str | None) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not section:
        return rows
    for line in section.splitlines():
        match = _DF_ROW.match(line)
        if not match:
            continue
        rows.append(
            {
                "filesystem": match.group(1),
                "total": int(match.group(2)),
                "used": int(match.group(3)),
                "available": int(match.group(4)),
                "percent": int(match.group(5)),
                "mount": match.group(6),
            }
        )
    return rows


def _parse_netdev(section: str | None) -> tuple[int | None, int | None]:
    if section is None:
        return None, None
    rx_total = 0
    tx_total = 0
    found = False
    for line in section.splitlines():
        if ":" not in line:
            continue
        name, rest = line.split(":", 1)
        name = name.strip()
        if not name or name == "lo":
            continue
        fields = rest.split()
        if len(fields) < 9:
            continue
        try:
            rx_bytes = int(fields[0])
            tx_bytes = int(fields[8])
        except ValueError:
            continue
        rx_total += rx_bytes
        tx_total += tx_bytes
        found = True
    return (rx_total, tx_total) if found else (None, None)


def _parse_first_int(section: str | None) -> int | None:
    if section is None:
        return None
    match = re.search(r"\d+", section)
    return int(match.group(0)) if match else None


def _parse_first_float(section: str | None) -> float | None:
    if section is None:
        return None
    for line in section.splitlines():
        text = line.strip()
        if not text:
            continue
        try:
            value = float(text)
        except ValueError:
            continue
        if math.isfinite(value):
            return round(value, 2)
    return None


def _parse_failed_units(section: str | None) -> tuple[int | None, list[str]]:
    if section is None or _NO_SYSTEMD in section:
        return None, []
    lines = [line.strip() for line in section.splitlines() if line.strip()]
    names: list[str] = []
    for line in lines[:20]:
        cleaned = line.lstrip("●* ").strip()
        if not cleaned:
            continue
        if re.match(r"^\d+ loaded units listed", cleaned, re.IGNORECASE):
            continue
        if cleaned.upper().startswith("UNIT "):
            continue
        names.append(cleaned.split()[0])
    return len(names), names


def parse_host_output(output: str) -> dict[str, Any]:
    """Parse sectioned ``host_ssh`` output into the full metrics dictionary."""
    idle_match = re.search(r"([\d.]+)\s*id", output)
    cpu_percent = (
        round(100 - float(idle_match.group(1)), 2) if idle_match else None
    )

    meminfo = _parse_meminfo(read_section(output, "MEMINFO"))
    memory_total_bytes = meminfo["MemTotal"] * 1024 if "MemTotal" in meminfo else None
    memory_available_bytes = (
        meminfo["MemAvailable"] * 1024 if "MemAvailable" in meminfo else None
    )
    swap_percent: float | None = None
    if "SwapTotal" in meminfo:
        swap_total = meminfo["SwapTotal"] * 1024
        swap_free = meminfo.get("SwapFree")
        if swap_total == 0:
            swap_percent = 0.0
        elif swap_free is not None:
            swap_percent = round((swap_total - swap_free * 1024) / swap_total * 100, 2)

    memory_section = read_section(output, "MEMORY")
    memory_percent: float | None = None
    if memory_section:
        memory_match = re.search(
            r"^\s*Mem:\s+(\d+)\s+(\d+)\s+\d+\s+\d+\s+\d+(?:\s+(\d+))?",
            memory_section,
            re.MULTILINE,
        )
        if memory_match and int(memory_match.group(1)):
            memory_percent = round(
                int(memory_match.group(2)) / int(memory_match.group(1)) * 100, 2
            )
        if swap_percent is None:
            swap_match = re.search(
                r"^\s*Swap:\s+(\d+)\s+(\d+)", memory_section, re.MULTILINE
            )
            if swap_match:
                free_swap_total = int(swap_match.group(1))
                if free_swap_total == 0:
                    swap_percent = 0.0
                else:
                    swap_percent = round(
                        int(swap_match.group(2)) / free_swap_total * 100, 2
                    )
    if (
        memory_percent is None
        and memory_total_bytes
        and memory_available_bytes is not None
    ):
        memory_percent = round(
            (memory_total_bytes - memory_available_bytes) / memory_total_bytes * 100,
            2,
        )

    uptime_load_match = re.search(
        r"load average:\s*([\d.]+),\s*([\d.]+),\s*([\d.]+)", output
    )
    uptime_loads = (
        [float(uptime_load_match.group(index)) for index in range(1, 4)]
        if uptime_load_match
        else []
    )
    loadavg_values: list[float] = []
    loadavg_section = read_section(output, "LOADAVG")
    if loadavg_section:
        parts = loadavg_section.split()
        if len(parts) >= 3:
            try:
                loadavg_values = [float(parts[index]) for index in range(3)]
            except ValueError:
                loadavg_values = []
    loads = uptime_loads or loadavg_values
    load_1m = (
        loadavg_values[0] if loadavg_values else (loads[0] if len(loads) == 3 else None)
    )
    load_5m = (
        loadavg_values[1] if loadavg_values else (loads[1] if len(loads) == 3 else None)
    )
    load_15m = (
        loadavg_values[2] if loadavg_values else (loads[2] if len(loads) == 3 else None)
    )

    disk_rows = _parse_df_rows(read_section(output, "DISK"))
    disk_byte_rows = _parse_df_rows(read_section(output, "DISK_BYTES"))
    if disk_rows:
        max_disk = max(row["percent"] for row in disk_rows)
    elif disk_byte_rows:
        max_disk = max(row["percent"] for row in disk_byte_rows)
    else:
        max_disk = 0
    disk_total_bytes: int | None = None
    disk_used_bytes: int | None = None
    if disk_byte_rows:
        busiest = max(disk_byte_rows, key=lambda row: row["percent"])
        disk_total_bytes = busiest["total"]
        disk_used_bytes = busiest["used"]

    inode_rows = _parse_df_rows(read_section(output, "INODE"))
    max_inode = max((row["percent"] for row in inode_rows), default=0)

    uptime_section = read_section(output, "UPTIME_SECONDS")
    uptime_match = re.search(r"([\d.]+)", uptime_section) if uptime_section else None
    uptime_seconds = (
        int(float(uptime_match.group(1))) if uptime_match else None
    )

    journal_section = read_section(output, "JOURNAL")
    journal_text = output if journal_section is None else journal_section
    journal_count = sum(
        1
        for line in journal_text.splitlines()
        if re.search(r"(?:oom|I/O error|read-only file system|kernel panic)", line, re.I)
    )

    network_rx_bytes, network_tx_bytes = _parse_netdev(
        read_section(output, "NETDEV")
    )
    process_count = _parse_first_int(read_section(output, "PROCESSES"))
    top_process_cpu_percent = _parse_first_float(read_section(output, "TOPCPU"))
    failed_units, failed_unit_names = _parse_failed_units(
        read_section(output, "FAILED_UNITS")
    )
    zombie_processes = _parse_first_int(read_section(output, "ZOMBIES"))

    return {
        "cpu_percent": cpu_percent,
        "memory_percent": memory_percent,
        "load_average": loads,
        "disk_max_percent": max_disk,
        "inode_max_percent": max_inode,
        "uptime_seconds": uptime_seconds,
        "rebooted_within_24h": uptime_seconds is not None and uptime_seconds < 86400,
        "system_error_count": journal_count,
        "sample": output[:4000],
        "memory_total_bytes": memory_total_bytes,
        "memory_available_bytes": memory_available_bytes,
        "swap_percent": swap_percent,
        "load_1m": load_1m,
        "load_5m": load_5m,
        "load_15m": load_15m,
        "disk_total_bytes": disk_total_bytes,
        "disk_used_bytes": disk_used_bytes,
        "network_rx_bytes": network_rx_bytes,
        "network_tx_bytes": network_tx_bytes,
        "network_rx_bps": None,
        "network_tx_bps": None,
        "process_count": process_count,
        "top_process_cpu_percent": top_process_cpu_percent,
        "failed_units": failed_units,
        "failed_unit_names": failed_unit_names,
        "zombie_processes": zombie_processes,
    }


def _threshold(
    item: dict[str, Any], defaults: dict[str, Any], key: str, fallback: float
) -> float:
    return float(item.get(key, defaults.get(key, fallback)))


class HostChecksMixin:
    def _update_network_rates(
        self, check_id: str, rx_bytes: int | None, tx_bytes: int | None
    ) -> tuple[float | None, float | None]:
        if rx_bytes is None or tx_bytes is None:
            return None, None
        now = time.monotonic()
        with self._network_lock:
            previous = self._network_samples.get(check_id)
            self._network_samples[check_id] = (now, rx_bytes, tx_bytes)
        if previous is None:
            return None, None
        previous_at, previous_rx, previous_tx = previous
        elapsed = now - previous_at
        rx_delta = rx_bytes - previous_rx
        tx_delta = tx_bytes - previous_tx
        if elapsed <= 0 or rx_delta < 0 or tx_delta < 0:
            return None, None
        return round(rx_delta / elapsed, 2), round(tx_delta / elapsed, 2)

    async def check_host_ssh(self, item: dict[str, Any], started: float) -> CheckResult:
        if not env_value(item, "username"):
            return self._result(item, "UNKNOWN", "缺少 SSH 用户名环境变量", started)
        try:
            output, error, code = await self._run_ssh(item, HOST_COMMAND, 524288)
        except MissingCredential as exc:
            return self._result(item, "UNKNOWN", str(exc), started)
        if code != 0:
            return self._result(item, "CRITICAL", f"SSH 采集失败: {error or code}", started)

        metrics = parse_host_output(output)
        rx_bps, tx_bps = self._update_network_rates(
            str(item["id"]),
            metrics["network_rx_bytes"],
            metrics["network_tx_bytes"],
        )
        metrics["network_rx_bps"] = rx_bps
        metrics["network_tx_bps"] = tx_bps

        max_disk = float(metrics["disk_max_percent"])
        max_inode = float(metrics["inode_max_percent"])
        cpu_percent = metrics["cpu_percent"]
        memory_percent = metrics["memory_percent"]
        swap_percent = metrics["swap_percent"]
        failed_units = metrics["failed_units"]
        journal_count = int(metrics["system_error_count"])

        disk_critical = _threshold(item, self.defaults, "disk_critical_percent", 90)
        disk_warning = _threshold(item, self.defaults, "disk_warning_percent", 80)
        inode_warning = _threshold(item, self.defaults, "inode_warning_percent", 80)
        cpu_warning = _threshold(item, self.defaults, "cpu_warning_percent", 90)
        memory_warning = _threshold(item, self.defaults, "memory_warning_percent", 90)
        swap_warning = _threshold(item, self.defaults, "swap_warning_percent", 80)
        failed_warning = _threshold(item, self.defaults, "failed_units_warning", 1)

        warning_conditions = [
            max_disk >= disk_warning,
            max_inode >= inode_warning,
            journal_count > 0,
            cpu_percent is not None and float(cpu_percent) >= cpu_warning,
            memory_percent is not None and float(memory_percent) >= memory_warning,
            swap_percent is not None and float(swap_percent) >= swap_warning,
            failed_warning > 0
            and failed_units is not None
            and float(failed_units) >= failed_warning,
        ]
        if max_disk >= disk_critical:
            status = "CRITICAL"
        elif any(warning_conditions):
            status = "WARNING"
        else:
            status = "OK"

        cpu_text = f"{cpu_percent}%" if cpu_percent is not None else "-"
        memory_text = f"{memory_percent}%" if memory_percent is not None else "-"
        swap_text = f"{swap_percent}%" if swap_percent is not None else "-"
        failed_text = str(failed_units) if failed_units is not None else "-"
        names = metrics["failed_unit_names"]
        names_text = ""
        if failed_units and names:
            suffix = "…" if len(names) > 3 else ""
            names_text = f"（{'、'.join(names[:3])}{suffix}）"
        loads = [
            metrics[key]
            for key in ("load_1m", "load_5m", "load_15m")
            if metrics[key] is not None
        ] or metrics["load_average"]
        load_text = (
            "/".join(f"{float(value):.2f}" for value in loads[:3])
            if loads
            else "-"
        )
        message = (
            f"SSH 正常；CPU {cpu_text}；内存 {memory_text}；swap {swap_text}；"
            f"磁盘 {int(max_disk)}%；inode {int(max_inode)}%；负载 {load_text}；"
            f"失败单元 {failed_text}{names_text}；关键系统日志 {journal_count} 条"
        )
        return self._result(item, status, message, started, metrics)
