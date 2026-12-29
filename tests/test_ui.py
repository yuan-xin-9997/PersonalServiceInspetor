from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import load_settings
from app.domain.kpi import evaluate_indicator, indicator_rows
from app.domain.layers import layer_for_item
from app.main import create_app

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src" / "app" / "static"
TEMPLATES = ROOT / "src" / "app" / "templates"

PAGE_IDS = [
    "dashboard", "inspection", "hosts", "services", "docker", "databases", "logs",
    "jenkins", "history", "tasks", "config", "users", "ai",
]
IDSS_APP_IDS = ["app-idss-health-internal", "app-idss-health-public", "app-idss-info", "app-idss-systemd"]
IDSS_BUSINESS_IDS = ["biz-idss-data-health", "biz-idss-sync", "biz-idss-tasks"]
SELF_HOSTED_ASSETS = [
    "app.css", "js/charts.js", "js/monitoring.js", "js/app.js", "ai-access.js",
    "favicon.svg", "vue.global.prod.js",
]
REQUIRED_CSS_CLASSES = [
    "layout", "sidebar", "brand", "nav", "nav-group", "nav-children", "chevron", "nav-icon",
    "nav-label", "account", "account-user", "account-meta", "account-actions", "main", "topbar",
    "topbar-title", "menu-btn", "sidebar-backdrop", "actions", "icon-btn", "panel", "panel-head",
    "section-title", "cards", "card", "accent-ok", "accent-warning", "accent-critical",
    "accent-unknown", "muted", "muted-value", "value", "status", "tag", "message", "empty",
    "toast", "error", "hint", "form-grid", "switch-field", "form-actions", "filters", "search",
    "bulk-actions", "check-list", "check-row", "check-main", "check-title", "check-meta",
    "check-message", "toggle", "toggle-track", "jobs", "segmented", "permission-grid",
    "table-wrap", "subtle", "loading-block", "error-block", "boot-screen", "boot-mark",
    "monitoring", "monitor-head", "monitor-title", "monitor-sub", "monitor-tabs", "monitor-tab",
    "tab-icon", "tab-count", "monitor-body", "monitor-toolbar", "refresh-note", "layer-grid",
    "layer-card", "layer-icon", "layer-info", "layer-name", "layer-desc", "layer-status",
    "layer-counts", "kpi-grid", "kpi-card", "kpi-head", "kpi-label", "kpi-value", "kpi-unit",
    "kpi-meta", "kpi-check", "kpi-time", "kpi-observed", "chart-grid", "chart-card", "chart-box", "chart-title", "chart-sub",
    "chart-legend", "stat-row", "stat", "stat-label", "stat-value", "service-grid",
    "service-card", "service-name", "service-counts", "service-dot", "metric-panel",
    "metric-controls", "select", "hours-group", "hours-btn", "series-summary", "sparkline",
    "layer-hero", "hero-stat", "monitor-section-title", "tiles", "tile-group-head", "check-tile",
    "tile-top", "tile-latency", "tile-name", "tile-meta", "tile-message", "donut-wrap", "donut",
    "donut-total", "donut-label", "legend", "legend-item", "vertical", "trend", "trend-svg",
    "grid-line", "axis-label", "line-chart", "line-svg", "line-area", "line-path", "line-dot",
    "bar-track", "bar-seg", "category-bars", "category-row", "category-label", "category-count",
    "chart-empty", "ai-access", "ai-error", "ai-overlay", "ai-scope", "ai-secret", "ai-table",
    "login-shell", "login-layout", "login-intro", "login-brand", "login-mark", "login-layers",
    "login-card", "login-card-head", "login-sub", "login-form", "btn-block", "login-foot",
]


def _login(client: TestClient, username: str = "admin", password: str = "test-password") -> None:
    response = client.post(
        "/login",
        data={"username": username, "password": password},
        follow_redirects=False,
    )
    assert response.status_code == 303


def _bootstrap(html: str) -> dict:
    match = re.search(r"window\.INSPECTOR_BOOTSTRAP=(\{.*?\});\s*</script>", html, re.S)
    assert match, "dashboard must embed INSPECTOR_BOOTSTRAP"
    return json.loads(match.group(1))


def test_login_page_preserves_form_and_introduces_three_layers(settings_factory):
    app = create_app(settings_factory(), start_scheduler=False)
    with TestClient(app) as client:
        response = client.get("/login")
        assert response.status_code == 200
        html = response.text
        assert 'action="/login"' in html
        assert 'name="username"' in html
        assert 'name="password"' in html and 'type="password"' in html
        assert "三层监控" in html
        assert "login-layers" in html and "服务器层" in html and "业务层" in html
        assert "{{" not in html
        assert "/static/app.css" in html and "/static/favicon.svg" in html


def test_dashboard_is_a_thin_shell_with_bootstrap_and_local_scripts(settings_factory):
    app = create_app(settings_factory(), start_scheduler=False)
    with TestClient(app) as client:
        anonymous = client.get("/", follow_redirects=False)
        assert anonymous.status_code == 303
        assert anonymous.headers["location"] == "/login"

        _login(client)
        response = client.get("/")
        assert response.status_code == 200
        html = response.text
        assert '<div id="app">' in html and "boot-screen" in html
        assert "/static/app.css" in html and "/static/favicon.svg" in html
        assert 'rel="icon"' in html
        bootstrap = _bootstrap(html)
        assert set(bootstrap) == {"user", "version", "pages", "pages_catalog", "app_name"}
        assert bootstrap["version"] == "test"
        assert bootstrap["user"]["username"] == "admin"
        assert len(bootstrap["pages_catalog"]) == len(PAGE_IDS)
        assert {page["id"] for page in bootstrap["pages_catalog"]} == set(PAGE_IDS)
        assert "dashboard" in bootstrap["pages"] or "*" in bootstrap["pages"]

        scripts = [
            "/static/vue.global.prod.js",
            "/static/js/charts.js",
            "/static/ai-access.js",
            "/static/js/monitoring.js",
            "/static/js/app.js",
        ]
        positions = [html.index(f'src="{script}"') for script in scripts]
        assert positions == sorted(positions)
        assert html.count("<script") == 6  # bootstrap + five local scripts

        template = (TEMPLATES / "dashboard.html").read_text(encoding="utf-8")
        assert "createApp" not in template and "CategoryBars" not in template
        assert "window.INSPECTOR_BOOTSTRAP" in template
        assert 'src="http' not in template and 'href="http' not in template


def test_self_hosted_assets_are_served_local_and_well_formed(settings_factory):
    app = create_app(settings_factory(), start_scheduler=False)
    with TestClient(app) as client:
        for relative in SELF_HOSTED_ASSETS:
            response = client.get(f"/static/{relative}")
            assert response.status_code == 200, relative
            assert response.content, relative
        for relative in ["app.css", "js/charts.js", "js/monitoring.js", "js/app.js"]:
            text = (STATIC / relative).read_text(encoding="utf-8")
            assert "http://" not in text and "https://" not in text, relative
            assert "@import" not in text, relative

    css = (STATIC / "app.css").read_text(encoding="utf-8")
    assert css.count("{") == css.count("}")
    assert "url(http" not in css
    missing = [name for name in REQUIRED_CSS_CLASSES if f".{name}" not in css]
    assert not missing, f"missing CSS classes: {missing}"
    for status in ["OK", "WARNING", "CRITICAL", "UNKNOWN"]:
        assert f".status.{status}" in css
        assert f".bar-seg.{status}" in css
    assert ".sidebar.open" in css and "prefers-reduced-motion" in css

    favicon = (STATIC / "favicon.svg").read_text(encoding="utf-8")
    assert favicon.startswith("<svg") and "viewBox" in favicon
    assert "http://" not in favicon.replace('xmlns="http://www.w3.org/2000/svg"', "")

    for path in [TEMPLATES / "login.html", TEMPLATES / "dashboard.html"]:
        html = path.read_text(encoding="utf-8")
        assert not re.search(r'(?:src|href)="https?://', html), path


def test_frontend_scripts_cover_pages_legacy_actions_and_monitoring_api():
    app_js = (STATIC / "js" / "app.js").read_text(encoding="utf-8")
    monitoring_js = (STATIC / "js" / "monitoring.js").read_text(encoding="utf-8")
    charts_js = (STATIC / "js" / "charts.js").read_text(encoding="utf-8")
    access_js = (STATIC / "ai-access.js").read_text(encoding="utf-8")

    for page_id in PAGE_IDS:
        assert f"'{page_id}'" in app_js, f"page {page_id} missing from app.js"
    for api_path in [
        "/api/summary", "/api/history?days=30", "/api/tasks", "/api/inspection",
        "/api/inspection/schedule", "/api/inspection/limits", "/api/inspection/checks",
        "/api/config", "/api/users", "/api/run", "/logout",
    ]:
        assert api_path in app_js, api_path
    for feature in [
        "scheduleForm", "limitsForm", "saveSchedule", "saveLimits", "toggleCheck",
        "bulkToggle", "updateUserPage", "checkSearch", "checkCategoryFilter", "trendDays",
        "MonitoringView", "AiAccess", "<<<not-used>>>".replace("<<<not-used>>>", "refresh-tick"),
    ]:
        assert feature in app_js, feature

    assert "window.InspectorCharts" in charts_js
    for component in ["StatusDonut", "TrendChart", "LineChart", "Sparkline", "fmtTime", "fmtValue", "fmtUnit", "fmtLatency"]:
        assert component in charts_js, component
    assert "suffix === '0/1'" in charts_js
    assert "fmtUnit(kpi.unit)" in monitoring_js
    assert "selectedMetric.unit" in monitoring_js
    assert "window.MonitoringView" in monitoring_js
    for feature in [
        "/api/monitoring/overview", "/api/monitoring/metrics", "metric_catalog", "optgroup",
        "onMetricChange", "refreshTick", "activeTab", "selectedService", "KPI", "hourOptions",
        "IncidentTable", "LineChart", "StatusDonut", "TrendChart",
    ]:
        assert feature in monitoring_js, feature
    for tab in ["overview", "server", "application", "business"]:
        assert f"id: '{tab}'" in monitoring_js

    for source in [app_js, monitoring_js, charts_js]:
        for expression in re.findall(r'v-html="([^"]+)"', source):
            assert expression.startswith("icon("), f"unexpected v-html usage: {expression}"
    assert "function icon(" in charts_js
    assert "v-html" not in access_js
    assert "fmtShortTime(kpi.observed_at)" in monitoring_js
    assert "观察于 {{ fmtShortTime(kpi.observed_at) }}" in monitoring_js

    # Every legacy page has an explicit template branch, and AI stays loaded from its own module.
    for action in [
        "view === 'inspection'", "view === 'history'", "view === 'tasks'", "view === 'config'",
        "view === 'users'", "view === 'ai'", "view === 'dashboard'", "categoryViews[view]",
    ]:
        assert action in app_js, action
    assert "ref=\"aiAccess\"" in app_js and "AiAccess" in access_js


def test_local_javascript_syntax_when_node_is_available():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is not installed; pytest static checks still cover frontend assets")
    for relative in ["js/charts.js", "js/monitoring.js", "js/app.js", "ai-access.js"]:
        result = subprocess.run(
            [node, "--check", str(STATIC / relative)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr


def test_local_javascript_binary_flag_formatting_when_node_is_available():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is not installed; pytest static checks still cover frontend assets")
    script = (
        "global.window = {};"
        "require(process.argv[1]);"
        "const C = window.InspectorCharts;"
        "const cases = [[1, '0/1', '1'], [0, '0/1', '0'], [1, '', '1'],"
        "[1200, 'ms', '1,200 ms'], [43, '天', '43天'], [50, '%', '50%']];"
        "for (const [value, unit, expected] of cases) {"
        "  const actual = C.fmtValue(value, unit);"
        "  if (actual !== expected) {"
        "    console.error(JSON.stringify({ value, unit, expected, actual }));"
        "    process.exit(1);"
        "  }"
        "}"
        "if (C.fmtUnit('0/1') !== '' || C.fmtUnit('%') !== '%') process.exit(1);"
    )
    result = subprocess.run(
        [node, "-e", script, str(STATIC / "js" / "charts.js")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def _idss_checks() -> dict[str, dict]:
    settings = load_settings()
    return {check["id"]: check for check in settings.checks}


def test_idss_checks_are_layered_into_application_and_business():
    settings = load_settings()
    checks = {check["id"]: check for check in settings.checks}
    assert len(checks) == 61

    for check_id in IDSS_APP_IDS:
        check = checks[check_id]
        assert check["category"] == "service"
        assert check["service"] == "投资决策支持系统"
        assert layer_for_item(check) == "application"
    for check_id in IDSS_BUSINESS_IDS:
        check = checks[check_id]
        assert check["category"] == "business" and check["type"] == "business"
        assert check["service"] == "投资决策支持系统"
        assert layer_for_item(check) == "business"
        assert check["username_env"] == "IDSS_API_USERNAME"
        assert check["password_env"] == "IDSS_API_PASSWORD"
        assert "password" not in check and "username" not in check

    assert checks["app-idss-info"]["json_metrics"] == {
        "uptime_seconds": "uptime_seconds",
        "app_version": "version",
    }
    systemd = checks["app-idss-systemd"]
    assert systemd["type"] == "systemd_ssh"
    assert systemd["unit"] == "invest-dss.service"
    assert systemd["username_env"] == "UBUNTU_SSH_USERNAME"
    assert systemd["password_env"] == "UBUNTU_SSH_PASSWORD"

    counts: dict[str, int] = {}
    for check in settings.checks:
        layer = layer_for_item(check)
        counts[layer] = counts.get(layer, 0) + 1
    assert counts == {"server": 6, "application": 52, "business": 3}
    assert settings.monitoring.get("retention_days") == 30
    assert settings.monitoring.get("trend_days") == 30


def test_idss_kpi_thresholds_cover_normal_warning_critical_and_min_mode():
    checks = _idss_checks()
    health = checks["biz-idss-data-health"]
    rows = {
        row["key"]: row
        for row in indicator_rows(
            health,
            {
                "health_error_count": 0,
                "health_warn_count": 2,
                "recent_task_failures": 1,
                "market_lag_days": 1,
                "market_stale_symbols": 150,
                "valuation_stale_count": 10,
                "macro_last_sync_age_hours": 5,
            },
            "2026-12-29T10:00:00+08:00",
        )
    }
    assert rows["health_error_count"]["status"] == "OK"
    assert rows["health_warn_count"]["status"] == "WARNING"
    assert rows["recent_task_failures"]["status"] == "WARNING"
    assert rows["market_lag_days"]["status"] == "OK"
    assert rows["market_stale_symbols"]["status"] == "WARNING"
    assert rows["valuation_stale_count"]["status"] == "OK"
    assert rows["macro_last_sync_age_hours"]["status"] == "OK"

    assert evaluate_indicator(1, {"warning": 1, "critical": 1}) == "CRITICAL"
    assert evaluate_indicator(5, {"warning": 5, "critical": 15}) == "WARNING"
    assert evaluate_indicator(15, {"warning": 5, "critical": 15}) == "CRITICAL"
    assert evaluate_indicator(4, {"warning": 5, "critical": 15}) == "OK"
    assert evaluate_indicator(0, {"mode": "min", "warning": 1, "critical": 1}) == "CRITICAL"
    assert evaluate_indicator(1, {"mode": "min", "warning": 1, "critical": 1}) == "OK"
    assert evaluate_indicator(999, {"key": "no_threshold"}) == "OK"
    assert evaluate_indicator(None, {"warning": 1, "critical": 2}) == "UNKNOWN"

    sync = checks["biz-idss-sync"]
    sync_rows = {
        row["key"]: row
        for row in indicator_rows(
            sync,
            {
                "sync_scheduler_enabled": 1,
                "sync_scheduler_running": 0,
                "sync_failed": 2,
                "sync_stale_running": 0,
                "sync_total": 23,
                "sync_running": 0,
            },
            "2026-12-29T10:00:00+08:00",
        )
    }
    assert set(sync_rows) == {
        "sync_scheduler_enabled", "sync_scheduler_running", "sync_failed",
        "sync_stale_running", "sync_total",
    }
    assert sync_rows["sync_scheduler_enabled"]["status"] == "OK"
    assert sync_rows["sync_scheduler_running"]["status"] == "CRITICAL"
    assert sync_rows["sync_failed"]["status"] == "CRITICAL"
    assert sync_rows["sync_stale_running"]["status"] == "OK"
    assert sync_rows["sync_total"]["status"] == "OK"

    tasks = checks["biz-idss-tasks"]
    task_rows = {
        row["key"]: row
        for row in indicator_rows(
            tasks,
            {"tasks_failed": 1, "tasks_missing_run": 4, "tasks_running": 0, "tasks_total": 12},
            "2026-12-29T10:00:00+08:00",
        )
    }
    assert task_rows["tasks_failed"]["status"] == "WARNING"
    assert task_rows["tasks_missing_run"]["status"] == "CRITICAL"
    assert task_rows["tasks_running"]["status"] == "OK"
    assert task_rows["tasks_total"]["status"] == "OK"
    assert indicator_rows(tasks, {"unrelated_metric": 1}, "2026-12-29T10:00:00+08:00") == []

    disabled_scheduler = {
        row["key"]: row
        for row in indicator_rows(
            sync,
            {"sync_scheduler_enabled": 0, "sync_scheduler_running": 0},
            "2026-12-29T10:00:00+08:00",
        )
    }
    assert disabled_scheduler["sync_scheduler_enabled"]["status"] == "WARNING"


def test_idss_credentials_are_only_referenced_through_environment_and_documented():
    env_example = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert "IDSS_API_USERNAME=\n" in env_example
    assert "IDSS_API_PASSWORD=\n" in env_example
    assert not re.search(r"^IDSS_API_(?:USERNAME|PASSWORD)=\S+", env_example, re.M)

    checks_text = (ROOT / "config" / "checks.yaml").read_text(encoding="utf-8")
    for check_id in IDSS_BUSINESS_IDS:
        assert check_id in checks_text
    assert "username_env: IDSS_API_USERNAME" in checks_text
    assert "password_env: IDSS_API_PASSWORD" in checks_text
    assert re.search(r"^\s+password:\s+\S+", checks_text, re.M) is None
    assert re.search(r"^\s+token:\s+\S+", checks_text, re.M) is None

    for check in load_settings().checks:
        if check["id"] in IDSS_APP_IDS + IDSS_BUSINESS_IDS:
            assert not any(key in check for key in ("password", "token", "secret"))


def test_monitoring_api_shape_and_input_validation_for_ui(settings_factory):
    app = create_app(settings_factory(start_scheduler=False), start_scheduler=False)
    with TestClient(app) as client:
        assert client.get("/api/monitoring/overview").status_code == 401
        _login(client)
        response = client.get("/api/monitoring/overview?days=30")
        assert response.status_code == 200
        data = response.json()
        for key in [
            "overall_status", "counts", "total", "configured_total", "disabled", "generated_at",
            "last_inspection", "last_daily_report", "open_incidents", "recovered_incidents",
            "states", "layers", "services", "kpis", "metric_catalog", "trend",
        ]:
            assert key in data, key
        assert [layer["id"] for layer in data["layers"]] == ["server", "application", "business"]
        for layer in data["layers"]:
            for key in ["label", "description", "status", "total", "counts", "checks", "indicators"]:
                assert key in layer, key
        assert set(data["counts"]) == {"OK", "WARNING", "CRITICAL", "UNKNOWN"}

        assert client.get("/api/monitoring/metrics").status_code in {400, 422}
        invalid = client.get("/api/monitoring/metrics?check_id=health&metric_key=response_ms&hours=721")
        assert invalid.status_code == 422
        empty = client.get("/api/monitoring/metrics?check_id=health&metric_key=response_ms&hours=24")
        assert empty.status_code == 200
        series = empty.json()
        assert series["summary"] == {"latest": None, "min": None, "max": None, "avg": None, "count": 0}
        assert series["items"] == []


def test_documentation_and_packaging_cover_the_2_0_release():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for phrase in [
        "三层监控", "metric_samples", "/api/monitoring/overview", "IDSS_API_USERNAME",
        "Jenkins", "systemd", "tests/test_ui.py",
    ]:
        assert phrase in readme, phrase
    for name in [
        "需求规格说明书.md", "系统设计说明书.md", "部署说明.md", "运维手册.md",
        "巡检项清单.md", "安全说明.md", "AI接入说明.md", "测试报告.md",
    ]:
        path = ROOT / "docs" / name
        assert path.exists() and path.stat().st_size > 200, name
    deployment = (ROOT / "docs" / "部署说明.md").read_text(encoding="utf-8")
    assert "IDSS_API_USERNAME" in deployment and "app.json" in deployment
    assert "Node" in deployment and "pytest" in deployment
    ai_guide = (ROOT / "docs" / "AI接入说明.md").read_text(encoding="utf-8")
    security = (ROOT / "docs" / "安全说明.md").read_text(encoding="utf-8")
    assert "http://192.168.0.111:31880" in ai_guide
    assert "内网 HTTP" in security
    for name, text in [
        ("README", readme),
        ("部署说明", deployment),
        ("AI接入说明", ai_guide),
        ("安全说明", security),
    ]:
        assert "https://192.168.0.111:31881" not in text, name
    assert "31881" not in readme
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'static/js/*' in pyproject and 'static/*' in pyproject
    assert 'version = "2.0.0"' in pyproject
    assert 'version' in (ROOT / "config" / "app.json").read_text(encoding="utf-8")
