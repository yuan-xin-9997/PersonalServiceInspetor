"""Shared parsing, assertion and numeric helpers for collectors."""

from __future__ import annotations

import math
import re
from collections import Counter
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from ..core.redaction import redact

LOG_PATTERNS = {
    "error": re.compile(r"\bERROR\b", re.IGNORECASE),
    "warning": re.compile(r"\bWARN(?:ING)?\b", re.IGNORECASE),
    "critical": re.compile(r"\b(?:CRITICAL|FATAL)\b", re.IGNORECASE),
    "traceback": re.compile(r"Traceback \(most recent call last\):"),
    "timeout": re.compile(r"\btime(?:d?\s*out|out)\b", re.IGNORECASE),
    "connection_refused": re.compile(r"connection refused", re.IGNORECASE),
    "database_error": re.compile(
        r"(?:database|postgres|mysql|sqlite).{0,30}(?:error|failed|exception)",
        re.IGNORECASE,
    ),
    "http_4xx_5xx": re.compile(r"\b(?:HTTP[/ ]\S+\s+)?[45]\d\d\b"),
}

TIMESTAMP_PATTERNS = [
    re.compile(
        r"(?P<stamp>\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}"
        r"(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?)"
    ),
    re.compile(r"(?P<stamp>\d{4}/\d{2}/\d{2}[ T]\d{2}:\d{2}:\d{2})"),
]

# Sentinel used by optional path lookup so a stored JSON ``null`` is
# distinguishable from a missing path.
MISSING = object()

# 0/1 health flags and thresholds: keep all status values as plain numbers so
# they flow into MetricSample without special handling.
STATUS_RANK = {"OK": 0, "UNKNOWN": 1, "WARNING": 2, "CRITICAL": 3}


class MissingCredential(RuntimeError):
    """Raised when a check cannot run because a required credential is absent."""


def now_in(timezone: str) -> datetime:
    return datetime.now(ZoneInfo(timezone))


def json_path(data: Any, path: str) -> Any:
    """Resolve a dotted path (with optional list indexes) inside JSON data."""
    current = data
    for part in str(path).split("."):
        if isinstance(current, list):
            current = current[int(part)]
        elif isinstance(current, dict) and part in current:
            current = current[part]
        else:
            raise KeyError(path)
    return current


def try_json_path(data: Any, path: str) -> Any:
    """Resolve a dotted path, returning ``MISSING`` when it cannot be resolved."""
    try:
        return json_path(data, path)
    except (KeyError, IndexError, ValueError, TypeError):
        return MISSING


def coerce_number(value: Any) -> int | float | None:
    """Convert JSON-like values to finite numbers; booleans become 1/0.

    Returns ``None`` for missing, non-numeric, ``NaN`` or infinite values.
    """
    if value is None or isinstance(value, (dict, list, tuple, set)):
        return None
    if isinstance(value, bool):
        return 1 if value else 0
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return int(text)
        except ValueError:
            try:
                number = float(text)
            except ValueError:
                return None
            return number if math.isfinite(number) else None
    return None


def as_float(value: Any) -> float | None:
    number = coerce_number(value)
    return float(number) if number is not None else None


def round_number(value: float, digits: int = 2) -> int | float:
    """Round without turning integral values into noisy floats."""
    rounded = round(float(value), digits)
    if rounded == int(rounded):
        return int(rounded)
    return rounded


def evaluate_json_assertions(data: Any, assertions: list[dict[str, Any]]) -> list[str]:
    failures: list[str] = []
    for assertion in assertions:
        path = str(assertion["path"])
        try:
            value = json_path(data, path)
        except (KeyError, IndexError, ValueError, TypeError):
            failures.append(f"JSON 路径不存在: {path}")
            continue
        if "equals" in assertion and value != assertion["equals"]:
            failures.append(f"{path} 期望 {assertion['equals']!r}，实际 {value!r}")
        if "contains" in assertion and str(assertion["contains"]) not in str(value):
            failures.append(f"{path} 不包含 {assertion['contains']!r}")
        if "max_age_seconds" in assertion:
            try:
                parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
                age = datetime.now(parsed.tzinfo) - parsed
                if age.total_seconds() > float(assertion["max_age_seconds"]):
                    failures.append(f"{path} 数据已超过时效阈值")
            except (TypeError, ValueError):
                failures.append(f"{path} 不是有效时间")
    return failures


def parse_log_window(text: str, since: datetime) -> dict[str, Any]:
    """Count matching log lines in a time window when a timestamp is recognizable."""
    counts: Counter[str] = Counter()
    included = 0
    timestamped = 0
    samples: Counter[str] = Counter()
    for raw_line in text.splitlines():
        line = str(redact(raw_line))
        stamp: datetime | None = None
        for pattern in TIMESTAMP_PATTERNS:
            match = pattern.search(line)
            if match:
                try:
                    stamp = datetime.fromisoformat(
                        match.group("stamp")
                        .replace("/", "-")
                        .replace(",", ".")
                        .replace("Z", "+00:00")
                    )
                    if stamp.tzinfo is None:
                        stamp = stamp.replace(tzinfo=since.tzinfo)
                    timestamped += 1
                except ValueError:
                    pass
                break
        if stamp is not None and stamp < since:
            continue
        included += 1
        matched = False
        for name, pattern in LOG_PATTERNS.items():
            if pattern.search(line):
                counts[name] += 1
                matched = True
        if matched:
            signature = re.sub(r"\b\d+\b", "#", line.strip())[:180]
            samples[signature] += 1
    return {
        "lines": included,
        "bytes": len(text.encode("utf-8", errors="ignore")),
        "timestamped_lines": timestamped,
        "counts": dict(counts),
        "top_errors": [
            {"message": item, "count": count} for item, count in samples.most_common(5)
        ],
    }


_SECTION_MARKER = re.compile(r"__[A-Z][A-Z0-9_]+__")


def read_section(text: str, start: str) -> str | None:
    """Extract the text after ``__START__`` until the next section marker.

    Returns ``None`` when the start marker is absent, which lets parsers tell
    apart legacy output (no new sections) from an available empty section.
    """
    marker = f"__{start}__"
    start_index = text.find(marker)
    if start_index < 0:
        return None
    begin = start_index + len(marker)
    match = _SECTION_MARKER.search(text, begin)
    end_index = match.start() if match else len(text)
    return text[begin:end_index].strip()


def parse_iso_datetime(value: Any, default_tz: ZoneInfo) -> datetime | None:
    """Parse ISO-like or epoch timestamps into aware datetimes."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        if not math.isfinite(number):
            return None
        if number > 1_000_000_000_000:
            number /= 1000.0
        return datetime.fromtimestamp(number, tz=default_tz)
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    try:
        number = float(text)
    except ValueError:
        number = None
    if number is not None:
        if number > 1_000_000_000_000:
            number /= 1000.0
        return datetime.fromtimestamp(number, tz=default_tz)
    normalized = text.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        parsed = None
    if parsed is None:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%Y-%m-%d"):
            try:
                parsed = datetime.strptime(text, fmt)
                break
            except ValueError:
                continue
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=default_tz)
    return parsed
