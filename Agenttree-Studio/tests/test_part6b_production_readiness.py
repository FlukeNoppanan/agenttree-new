"""Offline regression tests for Part 6B production readiness fixes (RC-P6-1 through RC-P6-7)."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import backend.models  # noqa: F401
from backend.core.sanitization import sanitize_value
from backend.db.base import Base
from backend.db.session import create_database_engine
from backend.models.auth import User
from backend.models.common import utc_now
from backend.models.run import Run
from backend.models.runtime_policy import ArchitectJob
from backend.models.tree import Tree, TreeVersion
from backend.services import architect_jobs
from backend.services.auth_service import AuthService, HASHER, _attempts

STUDIO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def db(tmp_path):
    db_file = tmp_path / "part6b.sqlite3"
    eng = create_engine(f"sqlite:///{db_file}", future=True)
    Base.metadata.create_all(eng)
    Session = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)
    with Session() as session:
        yield session
    eng.dispose()


def _make_user(db, uid: str, username: str, *, is_admin: bool = False, password: str = "StrongPass_2026!") -> User:
    user = User(
        id=uid,
        username=username,
        username_key=username.lower(),
        display_name=username,
        password_hash=HASHER.hash(password),
        is_admin=is_admin,
        is_active=True,
        must_change_password=False,
        tree_access_mode="all" if is_admin else "selected",
    )
    db.add(user)
    db.flush()
    return user


# ---------------------------------------------------------------------------
# RC-P6-1: ArchitectJob fast-restart recovery (startup=True interrupts fresh jobs)
# ---------------------------------------------------------------------------

def test_rc_p6_1_architect_jobs_recover_startup_interrupts_fresh_heartbeat(db):
    user = _make_user(db, "u-1", "alice", is_admin=True)
    now = utc_now()
    fresh_job = ArchitectJob(
        id="job-fresh-1",
        owner=user.id,
        submission="sub-1",
        digest="dig-1",
        model="qwen3-fast-32k",
        provider="ollama",
        policy={"stale_seconds": 60},
        state="team_blueprint",
        attempt=1,
        history=[],
        created_at=now - timedelta(seconds=5),
        deadline=now + timedelta(minutes=10),
        heartbeat=now - timedelta(seconds=2),  # Fresh (< 30s old)
    )
    done_job = ArchitectJob(
        id="job-done-1",
        owner=user.id,
        submission="sub-2",
        digest="dig-2",
        model="qwen3-fast-32k",
        provider="ollama",
        policy={"stale_seconds": 60},
        state="completed",
        attempt=1,
        history=[],
        created_at=now - timedelta(minutes=2),
        deadline=now + timedelta(minutes=10),
        heartbeat=now - timedelta(seconds=2),
    )
    db.add_all([fresh_job, done_job])
    db.commit()

    # Normal periodic recover() must NOT interrupt a fresh live job
    architect_jobs.recover(db)
    db.refresh(fresh_job)
    assert fresh_job.state == "team_blueprint"

    # Startup recover(startup=True) MUST immediately interrupt the orphaned job, leaving completed untouched
    architect_jobs.recover(db, startup=True)
    db.refresh(fresh_job)
    db.refresh(done_job)
    assert fresh_job.state == "interrupted"
    assert "Worker stopped" in (fresh_job.error or "")
    assert done_job.state == "completed"


# ---------------------------------------------------------------------------
# RC-P6-2: /api/auth/login rate limiter respects trusted proxy X-Forwarded-For
# ---------------------------------------------------------------------------

def test_rc_p6_2_login_rate_limiter_uses_trusted_proxy_client_ip(db, monkeypatch):
    from backend.api import auth as auth_api
    from fastapi import HTTPException

    _attempts.clear()
    _make_user(db, "u-admin", "admin", is_admin=True, password="StrongAdmin_2026!")
    db.commit()

    monkeypatch.setenv("AGENTTREE_STUDIO_TRUST_PROXY_HEADERS", "true")

    def fake_request(xff: str):
        return SimpleNamespace(
            client=SimpleNamespace(host="172.18.0.10"),  # Shared Nginx proxy IP
            headers={"x-forwarded-for": xff},
            url=SimpleNamespace(scheme="http"),
        )

    class DummyResp:
        def set_cookie(self, *args, **kwargs):
            pass

    # Exhaust 5 failed attempts from client IP 203.0.113.10 behind Nginx
    for _ in range(5):
        with pytest.raises(HTTPException) as exc:
            auth_api.login(
                auth_api.LoginRequest(username="admin", password="wrong-password"),
                fake_request("203.0.113.10, 172.18.0.10"),
                DummyResp(),
                db,
            )
        assert exc.value.status_code == 401

    # 6th attempt from 203.0.113.10 is rate-limited (429)
    with pytest.raises(HTTPException) as exc_429:
        auth_api.login(
            auth_api.LoginRequest(username="admin", password="StrongAdmin_2026!"),
            fake_request("203.0.113.10, 172.18.0.10"),
            DummyResp(),
            db,
        )
    assert exc_429.value.status_code == 429

    # A different legitimate client IP (198.51.100.77) behind the SAME Nginx proxy can still sign in!
    user_read = auth_api.login(
        auth_api.LoginRequest(username="admin", password="StrongAdmin_2026!"),
        fake_request("198.51.100.77, 172.18.0.10"),
        DummyResp(),
        db,
    )
    assert user_read.username == "admin"
    _attempts.clear()


# ---------------------------------------------------------------------------
# RC-P6-3 & RC-P6-4: Dockerfile scripts bundle & entrypoint production guard
# ---------------------------------------------------------------------------

def test_rc_p6_3_and_4_dockerfile_and_entrypoint_hardening():
    dockerfile = (STUDIO_ROOT / "backend" / "Dockerfile").read_text(encoding="utf-8")
    assert "COPY scripts ./scripts" in dockerfile

    entrypoint = (STUDIO_ROOT / "backend" / "docker-entrypoint.sh").read_text(encoding="utf-8")
    assert "production|prod|railway" in entrypoint
    assert entrypoint.index("production|prod|railway") < entrypoint.index("alembic upgrade head")


# ---------------------------------------------------------------------------
# RC-P6-5: PostgreSQL engine configures pool_recycle=1800
# ---------------------------------------------------------------------------

def test_rc_p6_5_postgres_engine_sets_pool_recycle():
    captured = {}

    def fake_create_engine(url, **kwargs):
        captured["url"] = url
        captured["kwargs"] = kwargs
        return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

    with patch("backend.db.session.create_engine", side_effect=fake_create_engine):
        create_database_engine("postgresql+psycopg://user:pass@localhost:5432/db")

    assert captured["kwargs"]["pool_pre_ping"] is True
    assert captured["kwargs"]["pool_recycle"] == 1800
    assert captured["kwargs"]["hide_parameters"] is True


# ---------------------------------------------------------------------------
# RC-P6-6: Token-prefix redaction in free-form strings
# ---------------------------------------------------------------------------

def test_rc_p6_6_sanitization_redacts_token_prefixes():
    leaked = (
        "Failed calling upstream with ats_SecretTokenValue123456, "
        "openai sk-proj1234567890abcdef123456, and github ghp_1234567890abcdefghij1234567890."
    )
    cleaned = sanitize_value({"detail": leaked, "nested": [leaked]})
    text = cleaned["detail"]
    assert "ats_SecretTokenValue123456" not in text
    assert "sk-proj1234567890abcdef123456" not in text
    assert "ghp_1234567890abcdefghij1234567890" not in text
    assert text.count("[REDACTED]") == 3
    assert cleaned["nested"][0] == text


# ---------------------------------------------------------------------------
# RC-P6-7: GET /api/v1/trees pagination & GET /api/v2/runs owner-scoped listing
# ---------------------------------------------------------------------------

def test_rc_p6_7_public_v1_trees_pagination_and_v2_runs_listing(db):
    from backend.api import public_v1, public_v2

    alice = _make_user(db, "u-alice", "alice", is_admin=True)
    bob = _make_user(db, "u-bob", "bob", is_admin=True)

    # Seed 3 ready trees (ordered alphabetically: Alpha, Beta, Gamma)
    trees = []
    versions = []
    for name in ("Alpha Tree", "Beta Tree", "Gamma Tree"):
        t = Tree(name=name, description=f"Desc {name}", status="ready")
        db.add(t)
        db.flush()
        v = TreeVersion(tree_id=t.id, version_number=1, status="ready")
        db.add(v)
        db.flush()
        t.current_version_id = v.id
        trees.append(t)
        versions.append(v)

    now = utc_now()
    # Seed 3 runs for Alice (2 completed, 1 pending) and 1 run for Bob
    r1 = Run(
        id="run-a-1", tree_id=trees[0].id, tree_version_id=versions[0].id,
        status="completed", final_status="completed", input_json={"input": "1"},
        submitted_by_user_id=alice.id, started_at=now - timedelta(minutes=3),
        created_at=now - timedelta(minutes=3),
    )
    r2 = Run(
        id="run-a-2", tree_id=trees[1].id, tree_version_id=versions[1].id,
        status="pending", input_json={"input": "2"},
        submitted_by_user_id=alice.id, started_at=now - timedelta(minutes=2),
        created_at=now - timedelta(minutes=2),
    )
    r3 = Run(
        id="run-a-3", tree_id=trees[0].id, tree_version_id=versions[0].id,
        status="completed", final_status="completed", input_json={"input": "3"},
        submitted_by_user_id=alice.id, started_at=now - timedelta(minutes=1),
        created_at=now - timedelta(minutes=1),
    )
    r_bob = Run(
        id="run-b-1", tree_id=trees[0].id, tree_version_id=versions[0].id,
        status="completed", final_status="completed", input_json={"input": "bob"},
        submitted_by_user_id=bob.id, started_at=now, created_at=now,
    )
    db.add_all([r1, r2, r3, r_bob])
    db.commit()

    req_alice = SimpleNamespace(state=SimpleNamespace(user_id=alice.id))
    req_bob = SimpleNamespace(state=SimpleNamespace(user_id=bob.id))

    # 1) GET /api/v1/trees pagination
    all_t = public_v1.trees(req_alice, limit=None, offset=0, database=db)
    assert [t.name for t in all_t.data] == ["Alpha Tree", "Beta Tree", "Gamma Tree"]
    page_t = public_v1.trees(req_alice, limit=1, offset=1, database=db)
    assert [t.name for t in page_t.data] == ["Beta Tree"]

    # 2) GET /api/v2/runs owner-scoped, newest first, paginated
    alice_page = public_v2.list_runs(req_alice, limit=2, offset=0, tree_id=None, status=None, database=db)
    assert alice_page.total == 3
    assert alice_page.has_more is True
    assert [r.run_id for r in alice_page.runs] == ["run-a-3", "run-a-2"]

    # 3) Status filter ("queued" maps to DB "pending") & tree_id filter
    queued = public_v2.list_runs(req_alice, limit=10, offset=0, tree_id=None, status="queued", database=db)
    assert [r.run_id for r in queued.runs] == ["run-a-2"]
    assert queued.runs[0].status == "queued"

    by_tree = public_v2.list_runs(req_alice, limit=10, offset=0, tree_id=trees[0].id, status="completed", database=db)
    assert [r.run_id for r in by_tree.runs] == ["run-a-3", "run-a-1"]

    # 4) Bob sees ONLY his own run (never Alice's)
    bob_runs = public_v2.list_runs(req_bob, limit=10, offset=0, tree_id=None, status=None, database=db)
    assert bob_runs.total == 1
    assert [r.run_id for r in bob_runs.runs] == ["run-b-1"]
