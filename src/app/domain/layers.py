"""Three-layer monitoring taxonomy shared by metadata, engine and views."""

from __future__ import annotations

from typing import Any

# Canonical category order; unknown categories are appended after these.
CATEGORY_ORDER = ("host", "service", "docker", "database", "log", "jenkins", "business")

CATEGORY_LABELS: dict[str, str] = {
    "host": "主机",
    "service": "服务和接口",
    "docker": "Docker",
    "database": "数据库",
    "log": "日志",
    "jenkins": "Jenkins 和定时任务",
    "business": "业务指标",
}

LAYER_ORDER = ("server", "application", "business")

LAYER_LABELS: dict[str, str] = {
    "server": "服务器层",
    "application": "应用层",
    "business": "业务层",
}

LAYER_DESCRIPTIONS: dict[str, str] = {
    "server": "服务器资源、容器与基础服务运行状态",
    "application": "应用健康、接口、数据库、日志与持续集成状态",
    "business": "核心业务数据、同步任务与业务 KPI",
}

CATEGORY_LAYER: dict[str, str] = {
    "host": "server",
    "docker": "server",
    "service": "application",
    "database": "application",
    "log": "application",
    "jenkins": "application",
    "business": "business",
}

_SERVER_CHECK_TYPES = {"host_ssh", "docker_ssh"}
_BUSINESS_CHECK_TYPES = {"business", "business_metric", "business_json", "business_api"}


def layer_for_category(category: str | None) -> str | None:
    """Return the configured layer for a category, if known."""
    if not category:
        return None
    return CATEGORY_LAYER.get(str(category).strip().lower())


def layer_for_item(item: dict[str, Any]) -> str:
    """Resolve the monitoring layer for a check item.

    Explicit ``layer`` wins; otherwise the category mapping is used and finally
    a check-type heuristic keeps bare test/legacy items classified sensibly.
    """
    if not isinstance(item, dict):
        return "application"
    explicit = str(item.get("layer") or "").strip().lower()
    if explicit in LAYER_LABELS:
        return explicit
    category = str(item.get("category") or "").strip().lower()
    mapped = CATEGORY_LAYER.get(category)
    if mapped:
        return mapped
    check_type = str(item.get("type") or "").strip().lower()
    if check_type in _SERVER_CHECK_TYPES:
        return "server"
    if check_type in _BUSINESS_CHECK_TYPES or check_type.startswith("business_"):
        return "business"
    return "application"


def layer_label(layer: str | None) -> str:
    """Return the Chinese label for a layer key."""
    key = str(layer or "").strip()
    return LAYER_LABELS.get(key, key or "其他")
