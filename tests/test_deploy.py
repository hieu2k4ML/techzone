"""Phần phục vụ deploy: health check sống / sẵn sàng, request id, log JSON, file cấu hình production."""
import json
import logging
from pathlib import Path

import yaml
from fastapi.testclient import TestClient

from app import logsetup
from app.config import get_settings
from app.main import app

client = TestClient(app)
ROOT = Path(__file__).resolve().parents[1]


def test_health_live_and_ready():
    assert client.get("/health/live").json() == {"ok": True}
    r = client.get("/health/ready")
    assert r.status_code == 200 and r.json()["ok"] is True


def test_ready_fails_when_redis_down(monkeypatch):
    monkeypatch.setattr(get_settings(), "redis_url", "redis://127.0.0.1:1/0")
    r = client.get("/health/ready")
    assert r.status_code == 503 and r.json()["checks"]["redis"].startswith("lỗi")


def test_request_id_header():
    r = client.get("/health/live", headers={"X-Request-ID": "abc12345-proxy"})
    assert r.headers["x-request-id"] == "abc12345-proxy"
    bad = client.get("/health/live", headers={"X-Request-ID": "x\"; drop"})
    assert bad.headers["x-request-id"] != "x\"; drop" and len(bad.headers["x-request-id"]) == 16


def test_access_log_has_no_query_string(caplog):
    with caplog.at_level(logging.INFO, logger="app.access"):
        client.get("/payments/vnpay/return", params={"vnp_SecureHash": "SECRETSIG"}, follow_redirects=False)
    lines = [r for r in caplog.records if r.name == "app.access"]
    assert lines and lines[-1].path == "/payments/vnpay/return"
    assert all("SECRETSIG" not in r.getMessage() for r in lines)


def test_json_formatter():
    rec = logging.LogRecord("app", logging.ERROR, __file__, 1, "lỗi %s", ("x",), None)
    rec.request_id, rec.status = "rid12345", 500
    out = json.loads(logsetup.JsonFormatter().format(rec))
    assert out["msg"] == "lỗi x" and out["level"] == "ERROR" and out["request_id"] == "rid12345" and out["status"] == 500


def test_prod_compose_is_consistent():
    c = yaml.safe_load((ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8"))
    s = c["services"]
    # chỉ Caddy mở cổng ra ngoài
    assert [n for n, v in s.items() if v.get("ports")] == ["caddy"]
    assert s["api"]["environment"]["DB_SCHEMA_MODE"] == "migrations"
    assert s["api"]["depends_on"]["migrate"]["condition"] == "service_completed_successfully"
    assert "health/ready" in " ".join(s["api"]["healthcheck"]["test"])
    # backup không tự xoá: không có lệnh xoá trong script
    script = (ROOT / "deploy" / "backup.sh").read_text(encoding="utf-8")
    assert "-delete" not in script and "rm " not in script
    assert ".env.prod" in (ROOT / ".gitignore").read_text(encoding="utf-8")
