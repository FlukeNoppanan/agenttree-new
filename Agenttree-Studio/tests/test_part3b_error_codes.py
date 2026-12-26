"""Part 3B regression tests for Studio RunService RC-5 error code mapping."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from agenttree.models import ExecutionMode, ExecutionTrace, ReviewDecision, ReviewResult
from agenttree.orchestration.models import FinalResult, FinalStatus
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.db.base import Base
from backend.models.run import Run
from backend.schemas.run import RunErrorCode, TestRunRequest
from backend.services.run_service import RunService
from backend.services.runtime_builder import RuntimeBuilder
from backend.services.tree_service import TreeService
from tests.test_runs import runtime_tree


@pytest.fixture
def studio_db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'studio_part3b.db'}", future=True)
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    yield factory
    engine.dispose()


def _run_with_synthetic_final_result(factory, final_result: FinalResult) -> Run:
    with factory() as db:
        tree, _, _ = runtime_tree(db)
        assert TreeService(db).validate(tree.id, mark_ready=True).valid

        class _FakeRuntime:
            last_state = None

        class _FakeBundle:
            runtime = _FakeRuntime()
            agents_by_id: dict = {}
            sensitive_values: tuple = ()

            def close(self) -> None:
                pass

        class _FakeBuilder(RuntimeBuilder):
            def build(self, _tree_id: str, _version_id: str | None = None):
                return _FakeBundle()

        service = RunService(
            db,
            runtime_builder=_FakeBuilder(db),
            execution_backend=SimpleNamespace(execute=lambda _bundle, _task: final_result),
        )
        run_detail = service.test_run(
            tree.id,
            TestRunRequest(input={"prompt": "test"}, execution_mode=ExecutionMode.DEEP),
        )
        return db.get(Run, run_detail.id)


def _make_failed_result(
    *,
    stop_reason: str,
    error: dict,
    extra_metadata: dict | None = None,
    status: FinalStatus = FinalStatus.FAILED,
    partial_output: str | None = None,
) -> FinalResult:
    meta = {
        "candidate_selection": {"selected_round": None, "stop_reason": stop_reason},
        **(extra_metadata or {}),
    }
    return FinalResult(
        task_id="t-rc5",
        root_agent_id="root-1",
        success=False,
        content={"managers": []},
        status=status,
        manager_results=(),
        final_review=ReviewResult(ReviewDecision.FAIL, "root-1", "failed"),
        final_reviews=(),
        revision_count=0,
        revisions=(),
        trace=ExecutionTrace(task_id="t-rc5"),
        metadata=meta,
        final_output=None,
        error=error,
        partial_output=partial_output,
    )


def test_rc5_token_budget_error_maps_to_context_budget_exceeded(studio_db):
    res = _make_failed_result(
        stop_reason="token_budget",
        error={
            "type": "TokenBudgetError",
            "message": "Required input and completion exceed the applicable token budget",
            "diagnostic": {"stop_reason": "token_budget", "limiting_factor": "context_window"},
        },
        extra_metadata={"token_budget_diagnostic": {"stop_reason": "token_budget", "limiting_factor": "context_window"}},
    )
    run = _run_with_synthetic_final_result(studio_db, res)
    assert run.status == "failed"
    assert run.error_code == RunErrorCode.CONTEXT_BUDGET_EXCEEDED.value
    assert run.state_json["failure_reason"] == "token_budget"


def test_rc5_token_budget_quota_maps_to_provider_token_quota(studio_db):
    res = _make_failed_result(
        stop_reason="token_budget",
        error={
            "type": "TokenBudgetError",
            "message": "Quota exceeded",
            "diagnostic": {"stop_reason": "token_budget", "limiting_factor": "quota"},
        },
        extra_metadata={"token_budget_diagnostic": {"stop_reason": "token_budget", "limiting_factor": "quota"}},
    )
    run = _run_with_synthetic_final_result(studio_db, res)
    assert run.status == "failed"
    assert run.error_code == RunErrorCode.PROVIDER_TOKEN_QUOTA.value


@pytest.mark.parametrize("stop_reason", ["revision_limit_reached", "revision_budget"])
def test_rc5_revision_limits_map_to_final_review_limit(studio_db, stop_reason):
    res = _make_failed_result(
        stop_reason=stop_reason,
        error={"type": "NoUsableResult", "message": "No reviewed deliverable was available"},
        extra_metadata={"subtask_revision_exhausted": True, "exhausted_subtask_ids": ("st-1",)}
        if stop_reason == "revision_limit_reached" else None,
    )
    run = _run_with_synthetic_final_result(studio_db, res)
    assert run.status == "failed"
    assert run.error_code == RunErrorCode.FINAL_REVIEW_LIMIT.value
    assert run.state_json["failure_reason"] == stop_reason
    if stop_reason == "revision_limit_reached":
        assert run.state_json["subtask_revision_exhausted"] is True
        assert run.state_json["exhausted_subtask_ids"] == ["st-1"]


def test_rc5_execution_budget_exhausted_maps_to_run_timeout(studio_db):
    res = _make_failed_result(
        stop_reason="execution_budget_exhausted",
        error={"type": "NoUsableResult", "message": "No reviewed deliverable was available"},
        extra_metadata={"execution_budget_exhausted": True},
    )
    run = _run_with_synthetic_final_result(studio_db, res)
    assert run.status == "failed"
    assert run.error_code == RunErrorCode.RUN_TIMEOUT.value
    assert "time budget" in (run.error_message or "").lower()
    assert run.state_json["failure_reason"] == "execution_budget_exhausted"


def test_rc5_required_manager_work_missing_maps_to_root_review_failed_with_reason(studio_db):
    res = _make_failed_result(
        stop_reason="required_manager_work_missing",
        error={"type": "NoUsableResult", "message": "No reviewed deliverable was available"},
    )
    run = _run_with_synthetic_final_result(studio_db, res)
    assert run.status == "failed"
    assert run.error_code == RunErrorCode.ROOT_REVIEW_FAILED.value
    assert "Required manager work" in (run.error_message or "")
    assert run.state_json["failure_reason"] == "required_manager_work_missing"


def test_soak_v1_no_usable_result_returns_actionable_scope_guidance(studio_db):
    res = _make_failed_result(
        stop_reason="review_ended",
        error={"type": "NoUsableResult", "message": "No reviewed deliverable was available"},
    )
    run = _run_with_synthetic_final_result(studio_db, res)
    assert run.status == "failed"
    assert run.error_code == RunErrorCode.EXECUTION_ERROR.value
    assert "No coherent result was available for delivery" not in (run.error_message or "")
    assert "general team" in (run.error_message or "").lower()
    assert run.state_json["failure_reason"] == "review_ended"
    assert run.state_json.get("review_feedback") == "failed"
