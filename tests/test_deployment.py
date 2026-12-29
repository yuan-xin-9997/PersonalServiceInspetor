from __future__ import annotations

import json
import runpy
import sqlite3
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def test_systemd_runs_release_virtualenv_without_docker():
    unit = (ROOT / "deploy" / "personal-system-inspector.service").read_text(encoding="utf-8")
    assert "current/.venv/bin/uvicorn" in unit
    assert "current/version.env" in unit
    assert "User=inspector" in unit
    assert "Restart=on-failure" in unit
    assert "docker" not in unit.lower()
    assert not (ROOT / "Dockerfile").exists()
    assert not (ROOT / "docker-compose.yml").exists()


def test_deployment_keeps_current_plus_two_historical_releases():
    script = (ROOT / "deploy" / "jenkins-deploy.sh").read_text(encoding="utf-8")
    assert "docker" not in script.lower()
    assert "HISTORY_RELEASES_TO_KEEP=2" in script
    assert '== "$current_release"' in script
    assert "historical_kept -gt $HISTORY_RELEASES_TO_KEEP" in script


def test_jenkins_uses_python_virtualenv_for_quality_gates():
    pipeline = (ROOT / "src" / "JenkinsConfig" / "Jenkinsfile").read_text(encoding="utf-8")
    assert "python3.12 -m venv .test-venv" in pipeline
    assert ".test-venv/bin/pytest -q" in pipeline
    assert "docker build" not in pipeline
    assert "docker run" not in pipeline


def test_online_backup_preserves_original_data_and_configuration(tmp_path):
    shared = tmp_path / "shared"
    (shared / "config").mkdir(parents=True)
    (shared / "data").mkdir()
    (shared / "config/app.json").write_text(json.dumps({"storage": {"database_url": "sqlite:///data/app.sqlite3"}}), encoding="utf-8")
    (shared / "data/password.txt").write_text("synthetic-test-account", encoding="utf-8")
    with sqlite3.connect(shared / "data/app.sqlite3") as db:
        db.execute("CREATE TABLE sample(value TEXT)")
        db.execute("INSERT INTO sample VALUES ('original')")
    target = runpy.run_path(str(ROOT / "deploy/backup.py"))["backup"](shared, "test-release")
    with sqlite3.connect(shared / "data/app.sqlite3") as db:
        db.execute("UPDATE sample SET value='later'")
    with sqlite3.connect(target / "database.sqlite3") as db:
        assert db.execute("SELECT value FROM sample").fetchone()[0] == "original"
    assert (target / "config/app.json").read_bytes() == (shared / "config/app.json").read_bytes()
    assert (target / "data/password.txt").read_bytes() == (shared / "data/password.txt").read_bytes()


def test_intranet_http_only_removes_ai_tls_stack_and_keeps_external_tls_checks():
    env_example = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert "AI_PUBLIC_BASE_URL" in env_example
    for forbidden in ["AI_TLS_", "AI_REQUIRE_HTTPS", "31881"]:
        assert forbidden not in env_example

    app_config = json.loads((ROOT / "config/app.json").read_text(encoding="utf-8"))
    assert app_config["app"]["public_base_url"].startswith("http://")
    assert app_config["app"]["ai_public_base_url"].startswith("http://")
    assert "31881" not in (ROOT / "config/app.json").read_text(encoding="utf-8")

    application = (ROOT / "src/app/web/application.py").read_text(encoding="utf-8")
    for forbidden in ["AI_TLS_", "AI_REQUIRE_HTTPS", "TLSListener"]:
        assert forbidden not in application
    ai_api = (ROOT / "src/app/services/ai_api.py").read_text(encoding="utf-8")
    assert "require_https" not in ai_api
    assert "intranet_http_issuer" in ai_api and "plain HTTP URL" in ai_api
    access_js = (ROOT / "src/app/static/ai-access.js").read_text(encoding="utf-8")
    assert "require_https" not in access_js
    assert "INSPECTOR_CA_FILE" not in access_js and "--cacert" not in access_js
    ai_client = (ROOT / "examples/ai_client.py").read_text(encoding="utf-8")
    assert "INSPECTOR_CA_FILE" not in ai_client and "ssl" not in ai_client and "--cacert" not in ai_client

    assert not (ROOT / "deploy/init-ai-tls.sh").exists()
    pipeline = (ROOT / "src/JenkinsConfig/Jenkinsfile").read_text(encoding="utf-8")
    assert "init-ai-tls" not in pipeline
    deploy = (ROOT / "deploy/jenkins-deploy.sh").read_text(encoding="utf-8")
    assert "AI_TLS_CERTFILE" in deploy and "AI_REQUIRE_HTTPS" in deploy
    for forbidden in ["ssl.create_default_context", "cafile=", "TLS, OAuth"]:
        assert forbidden not in deploy
    assert "HTTP, OAuth discovery and resource binding verified" in deploy
    assert "Intranet AI base URL must use HTTP" in deploy
    assert "urllib.request.ProxyHandler({})" in deploy
    unit = (ROOT / "deploy/personal-system-inspector.service").read_text(encoding="utf-8")
    assert "--port 31880" in unit and "31881" not in unit and "AI_TLS" not in unit

    checks = yaml.safe_load((ROOT / "config/checks.yaml").read_text(encoding="utf-8"))
    assert any(str(item.get("url", "")).startswith("https://") for item in checks["checks"])
    http_collector = (ROOT / "src/app/collectors/http.py").read_text(encoding="utf-8")
    assert "tls_days_remaining" in http_collector
