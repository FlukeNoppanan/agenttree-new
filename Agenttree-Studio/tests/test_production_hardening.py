"""Batch 4 tests: production fail-fast guards, dynamic CORS, trusted proxy rate limiting, and runtime.sqlite3 pruning."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace

from cryptography.fernet import Fernet
import pytest

from backend.core import authz
from backend.core.config import Settings, resolve_cors_origins
from backend.core.public_api import _buckets
import backend.main as main
from scripts.prune_runtime_db import prune_runtime_db
from tests.test_public_api import clients  # noqa: F401


def _set_valid_prod_env(monkeypatch: pytest.MonkeyPatch, *, mode: str = "production") -> str:
    key = Fernet.generate_key().decode()
    db_url = "postgresql+psycopg://agenttree:s3cur3-prod-db-pw@postgres:5432/agenttree_studio"
    monkeypatch.setenv("AGENTTREE_STUDIO_DEPLOYMENT", mode)
    monkeypatch.setenv("AGENTTREE_STUDIO_DATABASE_URL", db_url)
    monkeypatch.setenv("AGENTTREE_STUDIO_ENCRYPTION_KEY", key)
    monkeypatch.setenv("AGENTTREE_STUDIO_ADMIN_USERNAME", "prodadmin")
    monkeypatch.setenv("AGENTTREE_STUDIO_ADMIN_PASSWORD", "strong-prod-bootstrap-2026")
    monkeypatch.setenv("AGENTTREE_STUDIO_ARTIFACT_ROOT", "/var/lib/agenttree-studio/artifacts")
    monkeypatch.setenv("AGENTTREE_STUDIO_PUBLIC_ORIGIN", "https://studio.example.test")
    monkeypatch.setenv("AGENTTREE_STUDIO_SECURE_COOKIES", "true")
    monkeypatch.setattr(main, "settings", Settings(database_url=db_url))
    return key


@pytest.mark.parametrize("mode", ["production", "prod", "railway"])
def test_production_guard_accepts_valid_configuration(monkeypatch, mode):
    _set_valid_prod_env(monkeypatch, mode=mode)
    main.validate_production_configuration()


@pytest.mark.parametrize("mode", ["production", "railway"])
def test_production_guard_rejects_default_or_weak_admin_password(monkeypatch, mode):
    _set_valid_prod_env(monkeypatch, mode=mode)
    monkeypatch.setenv("AGENTTREE_STUDIO_ADMIN_PASSWORD", "admin")
    with pytest.raises(RuntimeError, match="unique bootstrap password"):
        main.validate_production_configuration()

    monkeypatch.setenv("AGENTTREE_STUDIO_ADMIN_PASSWORD", "shortpass1")
    with pytest.raises(RuntimeError, match="at least 12 characters"):
        main.validate_production_configuration()


def test_production_guard_rejects_insecure_cookies_key_and_db(monkeypatch):
    _set_valid_prod_env(monkeypatch, mode="production")

    monkeypatch.setenv("AGENTTREE_STUDIO_SECURE_COOKIES", "false")
    with pytest.raises(RuntimeError, match="secure cookies"):
        main.validate_production_configuration()

    monkeypatch.setenv("AGENTTREE_STUDIO_SECURE_COOKIES", "true")
    monkeypatch.setenv("AGENTTREE_STUDIO_ENCRYPTION_KEY", "not-a-valid-fernet-key")
    with pytest.raises(RuntimeError, match="Fernet key"):
        main.validate_production_configuration()

    _set_valid_prod_env(monkeypatch, mode="production")
    monkeypatch.setattr(main, "settings", Settings(database_url="sqlite:///local.db"))
    with pytest.raises(RuntimeError, match="PostgreSQL"):
        main.validate_production_configuration()

    _set_valid_prod_env(monkeypatch, mode="production")
    monkeypatch.setattr(
        main,
        "settings",
        Settings(database_url="postgresql+psycopg://agenttree:agenttree_dev_only@postgres:5432/agenttree_studio"),
    )
    with pytest.raises(RuntimeError, match="default development database password"):
        main.validate_production_configuration()


def test_production_guard_is_noop_for_local_development(monkeypatch):
    monkeypatch.delenv("AGENTTREE_STUDIO_DEPLOYMENT", raising=False)
    monkeypatch.setenv("AGENTTREE_STUDIO_ADMIN_PASSWORD", "admin")
    monkeypatch.setenv("AGENTTREE_STUDIO_SECURE_COOKIES", "false")
    main.validate_production_configuration()


def test_dynamic_cors_origins_uses_frontend_port_and_env(monkeypatch):
    monkeypatch.delenv("AGENTTREE_STUDIO_CORS_ORIGINS", raising=False)
    monkeypatch.delenv("AGENTTREE_STUDIO_PUBLIC_ORIGIN", raising=False)
    monkeypatch.setenv("FRONTEND_PORT", "8080")
    assert resolve_cors_origins() == ("http://localhost:8080", "http://127.0.0.1:8080")

    monkeypatch.setenv("AGENTTREE_STUDIO_PUBLIC_ORIGIN", "https://studio.example.test/")
    assert resolve_cors_origins() == (
        "http://localhost:8080",
        "http://127.0.0.1:8080",
        "https://studio.example.test",
    )

    monkeypatch.setenv("AGENTTREE_STUDIO_CORS_ORIGINS", "https://app.example.test/, *, https://console.example.test")
    assert resolve_cors_origins() == (
        "https://app.example.test",
        "https://console.example.test",
        "https://studio.example.test",
    )


def test_trusted_proxy_client_ip_and_rate_limiter_isolation(clients, monkeypatch):
    _, external, _ = clients

    # 1. Default (AGENTTREE_STUDIO_TRUST_PROXY_HEADERS=false): X-Forwarded-For MUST be ignored to prevent spoofing.
    monkeypatch.delenv("AGENTTREE_STUDIO_TRUST_PROXY_HEADERS", raising=False)
    _buckets.clear()
    statuses_untrusted = []
    for i in range(31):
        res = external.get(
            "/api/v1/trees",
            headers={
                "Authorization": "Bearer ats_invalid_token_value",
                "X-Forwarded-For": f"198.51.100.{i + 1}",
            },
        )
        statuses_untrusted.append(res.status_code)
    assert statuses_untrusted[:30] == [401] * 30
    assert statuses_untrusted[30] == 429

    # 2. Trusted proxy enabled: X-Forwarded-For first valid IP isolates distinct clients behind proxy.
    monkeypatch.setenv("AGENTTREE_STUDIO_TRUST_PROXY_HEADERS", "true")
    _buckets.clear()
    for i in range(30):
        res = external.get(
            "/api/v1/trees",
            headers={
                "Authorization": "Bearer ats_invalid_token_value",
                "X-Forwarded-For": "203.0.113.10, 10.0.0.5",
            },
        )
        assert res.status_code == 401
    # 31st bad attempt from 203.0.113.10 is rate-limited
    blocked = external.get(
        "/api/v1/trees",
        headers={
            "Authorization": "Bearer ats_invalid_token_value",
            "X-Forwarded-For": "203.0.113.10, 10.0.0.5",
        },
    )
    assert blocked.status_code == 429

    # Distinct client IP behind the same proxy is NOT blocked
    other_client = external.get(
        "/api/v1/trees",
        headers={
            "Authorization": "Bearer ats_invalid_token_value",
            "X-Forwarded-For": "203.0.113.20, 10.0.0.5",
        },
    )
    assert other_client.status_code == 401

    # Malformed X-Forwarded-For safely falls back to peer host
    fake_req = SimpleNamespace(
        client=SimpleNamespace(host="127.0.0.1"),
        headers={"x-forwarded-for": "not-an-ip, garbage"},
    )
    assert authz.client_ip(fake_req) == "127.0.0.1"


def test_prune_runtime_db_dry_run_and_vacuum_preserves_active_and_recent(tmp_path: Path):
    db_file = tmp_path / "runtime_test.sqlite3"
    conn = sqlite3.connect(str(db_file))
    conn.executescript(
        """
        CREATE TABLE execution_schema (version INTEGER NOT NULL);
        INSERT INTO execution_schema VALUES (1);
        CREATE TABLE executions (execution_id TEXT PRIMARY KEY, version INTEGER NOT NULL, state TEXT NOT NULL, data TEXT NOT NULL);
        CREATE TABLE checkpoints (execution_id TEXT PRIMARY KEY, sequence INTEGER NOT NULL, data TEXT NOT NULL);
        CREATE TABLE durable_events (execution_id TEXT NOT NULL, sequence INTEGER NOT NULL, data TEXT NOT NULL, PRIMARY KEY(execution_id, sequence));
        CREATE TABLE operations (execution_id TEXT NOT NULL, operation_key TEXT NOT NULL, version INTEGER NOT NULL, state TEXT NOT NULL, data TEXT NOT NULL, PRIMARY KEY(execution_id, operation_key));
        CREATE TABLE operation_attempts (execution_id TEXT NOT NULL, operation_key TEXT NOT NULL, number INTEGER NOT NULL, data TEXT NOT NULL, PRIMARY KEY(execution_id, operation_key, number));
        """
    )

    now = datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc)
    big_blob = "X" * 120_000

    def _seed_exec(eid: str, state: str, age_days: int, *, events: int = 3) -> None:
        ts = (now - timedelta(days=age_days)).isoformat()
        payload = json.dumps({
            "$class": "agenttree.core.execution_store.ExecutionRecord",
            "fields": {
                "execution_id": eid,
                "state": {"$enum": "agenttree.core.execution_store.ExecutionState", "value": state},
                "created_at": {"$datetime": ts},
                "updated_at": {"$datetime": ts},
                "finished_at": {"$datetime": ts} if state in ("completed", "failed", "cancelled") else None,
            },
        })
        conn.execute("INSERT INTO executions VALUES (?, 1, ?, ?)", (eid, state, payload))
        conn.execute("INSERT INTO checkpoints VALUES (?, 1, ?)", (eid, json.dumps({"blob": big_blob})))
        for seq in range(1, events + 1):
            conn.execute("INSERT INTO durable_events VALUES (?, ?, ?)", (eid, seq, json.dumps({"blob": big_blob[:20_000]})))
        conn.execute("INSERT INTO operations VALUES (?, 'op-1', 1, 'committed', ?)", (eid, json.dumps({"blob": big_blob[:20_000]})))
        conn.execute("INSERT INTO operation_attempts VALUES (?, 'op-1', 1, ?)", (eid, json.dumps({"ok": True})))

    _seed_exec("old-completed", "completed", age_days=30, events=5)
    _seed_exec("old-failed", "failed", age_days=20, events=4)
    _seed_exec("old-running-active", "running", age_days=30, events=2)
    _seed_exec("recent-completed", "completed", age_days=2, events=2)
    # Seed an orphan checkpoint row whose execution_id does not exist in executions
    conn.execute("INSERT INTO checkpoints VALUES ('orphan-exec', 1, ?)", (json.dumps({"blob": big_blob}),))
    conn.commit()
    conn.close()

    size_initial = db_file.stat().st_size

    # 1. Dry-run must NOT modify the DB or rows
    dry = prune_runtime_db(db_file, retention_days=14, dry_run=True, vacuum=True, now=now)
    assert dry.dry_run is True
    assert dry.vacuum_executed is False
    assert dry.executions_total == 4
    assert dry.executions_active_preserved == 1
    assert dry.executions_pruned == 2
    assert dry.rows_pruned_by_table["executions"] == 2
    assert dry.rows_pruned_by_table["checkpoints"] == 2
    assert dry.rows_pruned_by_table["durable_events"] == 9
    assert dry.orphan_rows_pruned_by_table["checkpoints"] == 1
    assert dry.file_bytes_reclaimed == 0
    assert db_file.stat().st_size == size_initial

    # 2. Real prune + VACUUM deletes old terminal + orphans, keeps active & recent, and shrinks DB file
    pruned = prune_runtime_db(db_file, retention_days=14, dry_run=False, vacuum=True, now=now)
    assert pruned.dry_run is False
    assert pruned.vacuum_executed is True
    assert pruned.executions_pruned == 2
    assert pruned.file_bytes_after < pruned.file_bytes_before
    assert pruned.file_bytes_reclaimed > 0

    verify = sqlite3.connect(str(db_file))
    try:
        remaining_ids = {r[0] for r in verify.execute("SELECT execution_id FROM executions")}
        assert remaining_ids == {"old-running-active", "recent-completed"}
        remaining_cp_ids = {r[0] for r in verify.execute("SELECT execution_id FROM checkpoints")}
        assert remaining_cp_ids == {"old-running-active", "recent-completed"}
    finally:
        verify.close()


def test_compose_prod_yaml_hardening_contract():
    compose_path = Path(__file__).resolve().parents[1] / "compose.prod.yaml"
    text = compose_path.read_text(encoding="utf-8")
    assert "dockerfile: frontend/Dockerfile.railway" in text
    assert 'AGENTTREE_STUDIO_SECURE_COOKIES: "true"' in text
    assert "AGENTTREE_STUDIO_DEPLOYMENT: production" in text
    assert "${POSTGRES_PASSWORD:?" in text
    assert "${AGENTTREE_STUDIO_ADMIN_PASSWORD:?" in text
    assert "${AGENTTREE_STUDIO_ENCRYPTION_KEY:?" in text
    assert "agenttree_dev_only" not in text
