"""API contract smoke tests."""

from backend.api.health import health
from backend.main import app
from tests.test_public_api import clients, make_member, make_tree


def test_health_reports_backend_and_agenttree() -> None:
    payload = health().model_dump()
    assert payload["status"] == "ok"
    assert payload["service"] == "AgentTree Studio"
    assert payload["version"] == "0.1.0"
    assert payload["agenttree"]["available"] is True
    assert payload["agenttree"]["version"] == "0.2.3rc3"
    assert payload["runtime"]["python_version"]


def test_openapi_document_is_available() -> None:
    assert app.openapi()["info"] == {
        "title": "AgentTree Studio API",
        "version": "0.1.0",
    }


def test_operational_monitor_is_admin_only_and_projects_saved_traffic(clients, monkeypatch):
    from backend.api import health as health_module
    from backend.models.run import Run, TraceEvent
    from backend.models.common import utc_now

    admin, external, factory = clients
    tree, version = make_tree(factory, "Monitoring fixture")
    assert external.get("/api/system-health/monitor").status_code == 401
    member_key = make_member(admin, external, [tree])
    assert member_key[0]["username"] == "api_member"
    assert external.post("/api/auth/login", json={
        "username": "api_member", "password": "member-new-password-2026",
    }).status_code == 200
    assert external.get("/api/system-health/monitor").status_code == 403
    assert external.get("/api/system-health").status_code == 200

    report = admin.get("/api/system-health").json()
    report["migrations"]["up_to_date"] = True
    from backend.schemas.health import SystemHealthResponse
    monkeypatch.setattr(health_module, "system_health", lambda db: SystemHealthResponse.model_validate(report))
    with factory() as db:
        run = Run(tree_id=tree, tree_version_id=version, status="running", started_at=utc_now(), input_json={"secret": "private-input"})
        db.add(run)
        db.add(Run(tree_id=tree, tree_version_id=version, status="failed", started_at=utc_now(),
                   finished_at=utc_now(), input_json={}))
        db.flush()
        for seq, (kind, metadata) in enumerate((
            ("provider.request.dispatched", {"attempt": 2, "traffic_request_id": "paired"}),
            ("provider.request.completed", {"attempt": 2, "traffic_request_id": "paired"}),
            ("provider.usage.reconciled", {"total_tokens": 23, "estimated_total_tokens": 47}),
            ("provider.rate_limited", {"stop_reason": "deadline", "raw": "private-provider-body"}),
        ), start=1):
            db.add(TraceEvent(run_id=run.id, sequence=seq, event_type=kind, payload_json={
                "metadata": {"provider": "fixture", "model": "synthetic", **metadata}}))
        db.commit()
        identity = run.id
    response = admin.get("/api/system-health/monitor")
    assert response.is_success
    monitor = response.json()["monitor"]
    assert monitor["runtime"]["runs_active"] == 1
    assert monitor["jobs"][0]["title"] == "Monitoring fixture"
    assert sum(row["failed"] for row in monitor["history"]["buckets"]) == 1
    assert admin.get("/api/system-health/monitor?hours=42").status_code == 422
    assert monitor["provider_queue"]["active"] == 0
    observed = monitor["provider_history"]["families"][0]
    assert (observed["completed"], observed["failed"], observed["rate_limits"]) == (1, 1, 1)
    assert observed["duration_sample"] == 1
    assert monitor["components"]["database"]["records"]["runs"] == 2
    assert monitor["components"]["api"]["window_seconds"] == 3600
    assert monitor["usage"] == [{"provider":"fixture","model":"synthetic","requests":1,"retries":1,
                                 "reported_tokens":23,"estimated_tokens":47}]
    assert monitor["events"][0]["run_id"] == identity
    assert "private-input" not in response.text and "private-provider-body" not in response.text
