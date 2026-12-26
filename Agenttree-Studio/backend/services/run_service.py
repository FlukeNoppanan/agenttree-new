"""Reusable Tree invocation, synchronous execution, and Run persistence."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from time import perf_counter
from typing import Any

from agenttree.models import ExecutionTrace, Task, TaskContext
from agenttree.core.execution_runtime import ExecutionFailed
from agenttree.core.execution_store import ExecutionState, ExecutionRecoveryBlocked
from agenttree.orchestration import FinalResult
from agenttree.providers import (ProviderAuthenticationError, ProviderRateLimitError,
    ProviderTimeoutError, ProviderModelNotFoundError, ProviderUnavailableError,
    ProviderInvalidRequestError)
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session, selectinload

from backend.models.run import Run, RunArtifact, TraceEvent
from backend.core.sanitization import sanitize_value
from backend.models.tree import Tree, TreeVersion
from backend.repositories.protocols import RunRepository
from backend.repositories.sqlalchemy import SQLAlchemyRunRepository
from backend.schemas.run import InvocationRequest, LiveExecutionRead, RunArtifactRead, RunDetailRead, RunPageRead, RunRead, TestRunRequest, TraceEventRead, TreeLiveRead
from backend.services.destination_service import ResultDeliveryService
from backend.services.auth_service import AuthService
from backend.services.execution_backend import RunExecutionBackend, SynchronousExecutionBackend
from backend.services.core_runtime import StudioAgentTreeRuntime, get_studio_runtime
from backend.services.errors import ResourceNotFoundError, RunRequestError
from backend.services.runtime_builder import RuntimeBuilder, RuntimeBundle


def sanitize_for_persistence(value: Any, sensitive_values: tuple[str, ...] = ()) -> Any:
    """Return JSON-safe data with known credentials and common auth forms removed."""
    return sanitize_value(value, sensitive_values)


class RunService:
    def __init__(
        self,
        database: Session,
        runtime_builder: RuntimeBuilder | None = None,
        run_repository: RunRepository | None = None,
        delivery_service: ResultDeliveryService | None = None,
        execution_backend: RunExecutionBackend | None = None,
        core_runtime: StudioAgentTreeRuntime | None = None,
    ) -> None:
        self._database = database
        self._builder = runtime_builder or RuntimeBuilder(database)
        self._runs = run_repository or SQLAlchemyRunRepository(database)
        self._delivery = delivery_service or ResultDeliveryService(database)
        self._execution = execution_backend
        self._core_runtime = core_runtime or get_studio_runtime()

    def test_run(self, tree_id: str, request: TestRunRequest, *,
                 submitted_by_user_id: str | None = None) -> RunDetailRead:
        return self.invoke(
            tree_id,
            InvocationRequest(input=request.input, metadata={"invoked_from": "studio_test"},
                              execution_mode=request.execution_mode),
            invocation_source="studio_test", submitted_by_user_id=submitted_by_user_id,
        )

    def invoke(
        self,
        tree_id: str,
        request: InvocationRequest,
        *,
        invocation_source: str = "api",
        submitted_by_user_id: str | None = None,
    ) -> RunDetailRead:
        run = self.prepare(
            tree_id, request, invocation_source=invocation_source, submitted_by_user_id=submitted_by_user_id,
        )
        return self.execute(run.id)

    def prepare(
        self,
        tree_id: str,
        request: InvocationRequest,
        *,
        invocation_source: str = "api",
        submitted_by_user_id: str | None = None,
        submitted_by_token_id: str | None = None,
        commit: bool = True,
        timeout_seconds: float | None = None,
        expected_version_id: str | None = None,
        require_team_execution: bool = False,
    ) -> Run:
        """Validate and persist an immutable-version queued Run without executing it."""
        tree = self._builder.get_tree(tree_id)
        version = tree.current_version
        if expected_version_id is not None and (version is None or version.id != expected_version_id):
            raise RunRequestError("LIFECYCLE_TEAM_CHANGED", "The authorized Team Version changed.", status_code=409)
        if version is not None and version.architect_provenance_json is not None and (
                tree.status != "ready" or version.status != "ready" or
                not version.architect_provenance_json.get("approved_at")):
            raise RunRequestError("ARCHITECT_APPROVAL_REQUIRED", "Approve the Architect draft before starting a run.",
                                  status_code=409)
        if version is not None and request.execution_mode.value == "deep":
            managers = {agent.id for agent in version.agents if agent.agent_type == "manager"}
            if not any(agent.agent_type == "specialist" and agent.parent_agent_id in managers for agent in version.agents):
                raise RunRequestError("DEEP_HIERARCHY_REQUIRED",
                    "Deep Mode requires a Manager with an assigned Specialist. Choose another Team or add a Specialist.",
                    status_code=409)
        validation = self._builder.validate_tree(tree)
        if not validation.valid:
            first = validation.errors[0]
            raise RunRequestError(first.code, first.message)
        assert version is not None
        now = datetime.now(timezone.utc)
        metadata = {**request.metadata, "execution_mode": request.execution_mode.value}
        if expected_version_id is None:
            metadata.pop("_conversation_lifecycle_id", None)
        metadata.pop("_require_team_execution", None)
        if require_team_execution:
            metadata["_require_team_execution"] = True
        metadata.pop("_runtime_timeout_seconds", None)
        metadata.pop("_runtime_deadline_at", None)
        from backend.services.runtime_policy import resolve
        ceiling = resolve(self._database)[0]["run_seconds"]
        timeout_seconds = min(timeout_seconds, ceiling) if timeout_seconds is not None else ceiling
        if timeout_seconds is not None:
            metadata["_runtime_timeout_seconds"] = timeout_seconds
            metadata["_runtime_deadline_at"] = (now + timedelta(seconds=timeout_seconds)).isoformat()
        run = Run(
            id=str(__import__("uuid").uuid4()),
            tree_id=tree.id,
            tree_version_id=version.id,
            status="pending",
            input_json=sanitize_for_persistence(dict(request.input)),
            metadata_json=sanitize_for_persistence(metadata),
            invocation_source=invocation_source,
            submitted_by_user_id=submitted_by_user_id,
            submitted_by_token_id=submitted_by_token_id,
            started_at=now,
        )
        self._runs.add(run)
        run.core_execution_id = run.id
        if commit:
            self._database.commit()
        else:
            self._database.flush()
        return run

    def execute(self, run_id: str, *, timeout_seconds: float | None = None, recover: bool = False) -> RunDetailRead:
        """Execute a prepared Run; safe for a background worker-owned DB session."""
        run = self._get_model(run_id)
        self._lock_run(run)
        if run.status in {"cancelled", "completed", "failed"}:
            return self._read(run, detail=True)
        tree, version = run.tree, run.tree_version
        prepared_input = dict(run.input_json)
        caller_metadata = dict(run.metadata_json or {})
        deadline = self._pending_deadline(run, caller_metadata)
        if run.status != "cancellation_requested":
            run.status = "running"
        self._database.commit()

        started = perf_counter()
        bundle: RuntimeBundle | None = None
        handle = None
        stage = "runtime_build"
        try:
            from backend.services.team_lifecycle import check_run
            if run.status != "cancellation_requested":
                check_run(self._database, run)
            if not recover:
                self._remaining_timeout(deadline, timeout_seconds)
            bundle = self._builder.build(tree.id, version.id)
            stage = "execution"
            run.input_json = sanitize_for_persistence(prepared_input, bundle.sensitive_values)
            run.metadata_json = sanitize_for_persistence(caller_metadata, bundle.sensitive_values)
            self._database.commit()
            objective = self._task_objective(tree.name, version, prepared_input)
            context = prepared_input
            if run.invocation_source in {"studio_live", "public_api_v2", "public_api_v1"} and set(prepared_input) == {"input"}:
                if isinstance(prepared_input["input"], str) and prepared_input["input"].strip():
                    objective = prepared_input["input"]
            if run.invocation_source == "user_chat":
                text = prepared_input.get("input")
                if isinstance(text, str):
                    objective = text
                    try:
                        conversation = json.loads(text) if caller_metadata.get("_chat_context_envelope") else None
                    except ValueError:
                        conversation = None
                    if (isinstance(conversation, dict) and isinstance(conversation.get("current_request"), str)
                            and isinstance(conversation.get("conversation"), list)):
                        objective = conversation["current_request"]
                        context = conversation
            task = Task(
                execution_mode=caller_metadata.get("execution_mode", "fast"),
                id=run.id,
                objective=objective,
                context=TaskContext(data=context),
                metadata={
                    "studio_run_id": run.id,
                    "allow_direct_correction": run.invocation_source == "user_chat",
                    **({"require_team_execution": True} if caller_metadata.get("_require_team_execution") is True else {}),
                    **({"chat_session_id": caller_metadata["chat_session_id"]} if caller_metadata.get("chat_session_id") else {}),
                    **({"_chat_time_budget": True} if caller_metadata.get("_chat_time_budget") is True else {}),
                    **({"disable_manager_fallback": True} if caller_metadata.get("disable_manager_fallback") is True else {}),
                    "tree_id": tree.id,
                    "tree_version_id": version.id,
                    "invocation_source": run.invocation_source,
                    "caller_metadata": caller_metadata,
                },
            )
            if self._execution is not None:
                result = self._execution.execute(bundle, task)
            else:
                from contextlib import nullcontext
                from backend.services.local_provider_guard import (
                    acquire_local_ollama_slots,
                    local_ollama_connection_ids,
                )

                local_ollama_ids = local_ollama_connection_ids(version)

                def _on_local_ollama_wait(conn_id: str) -> None:
                    self._append_public_event(run, "provider.local_queue.waiting", {
                        "run_id": run.id,
                        "provider_connection_id": conn_id,
                        "reason": "local_ollama_gpu_busy",
                    })
                    self._database.commit()

                local_guard = (
                    acquire_local_ollama_slots(
                        local_ollama_ids,
                        timeout=self._remaining_timeout(deadline, timeout_seconds),
                        on_waiting=_on_local_ollama_wait,
                    )
                    if local_ollama_ids
                    else nullcontext()
                )
                with local_guard:
                    self._lock_run(run)
                    if run.status == "cancelled":
                        return self._read(run, detail=True)
                    handle = (self._core_runtime.recover(run.id, bundle) if recover
                              else self._core_runtime.submit(
                                  run.id, bundle, task, timeout=self._remaining_timeout(deadline, timeout_seconds)))
                    self._database.commit()
                    while True:
                        try:
                            result = handle.result(timeout=0.1)
                            break
                        except ExecutionFailed:
                            # A negative framework result remains inspectable; actual runtime
                            # exceptions still propagate and retain their safe error category.
                            state = bundle.runtime.last_state
                            if state is None or state.final_result is None:
                                raise
                            result = state.final_result
                            break
                        except TimeoutError:
                            info = handle.status()
                            self._lock_run(run)
                            if run.status not in {"cancelled", "cancellation_requested"}:
                                run.status = (
                                    "cancellation_requested"
                                    if info.state is ExecutionState.CANCELLATION_REQUESTED
                                    else "running"
                                )
                                run.cancellation_requested_at = info.cancellation_requested_at
                            run.metrics_json = sanitize_for_persistence(
                                info.metrics, bundle.sensitive_values,
                            )
                            self._drain_core_events(run, handle, bundle)
                            self._persist_artifact_refs(
                                run, handle.artifacts(), bundle.sensitive_values,
                            )
                            self._database.commit()
            # Cancellation may have been committed by another request while
            # this worker waited for Core. Reload before writing a late result.
            self._lock_run(run)
            if run.status in {"cancelled", "cancellation_requested"}:
                run.status = "cancelled"
                if self._execution is None:
                    self._drain_core_events(run, handle, bundle)
                    self._persist_artifact_refs(run, handle.artifacts(), bundle.sensitive_values)
                return self._read(run, detail=True)
            state = bundle.runtime.last_state
            serialized_state = state.to_dict() if state is not None else None
            stop_reason = (result.metadata.get("candidate_selection") or {}).get("stop_reason")
            if result.metadata.get("termination_reason") == "deadline":
                serialized_state = {**(serialized_state or {}), "termination_reason": "deadline",
                                    "candidate_selection": result.metadata.get("candidate_selection")}
            if (result.status.value == "failed" or not result.success) and stop_reason:
                review_fb = (
                    result.final_review.feedback.strip()[:600]
                    if getattr(result, "final_review", None) and getattr(result.final_review, "feedback", None)
                    else None
                )
                serialized_state = {
                    **(serialized_state or {}),
                    "failure_reason": stop_reason,
                    **({"review_feedback": review_fb} if review_fb else {}),
                    **({"subtask_revision_exhausted": True,
                        "exhausted_subtask_ids": list(result.metadata.get("exhausted_subtask_ids") or ())}
                       if result.metadata.get("subtask_revision_exhausted") else {}),
                    **({"failed_subtask_ids": list(result.metadata.get("failed_subtask_ids") or ())}
                       if result.metadata.get("failed_subtask_ids") else {}),
                }
            run.output_json = sanitize_for_persistence(
                self._format_output(version, result),
                bundle.sensitive_values,
            )
            run.state_json = sanitize_for_persistence(serialized_state, bundle.sensitive_values)
            run.final_status = result.status.value
            run.usage_json = sanitize_for_persistence(result.usage, bundle.sensitive_values)
            if self._execution is None:
                run.metrics_json = sanitize_for_persistence(handle.status().metrics, bundle.sensitive_values)
                self._drain_core_events(run, handle, bundle)
                self._persist_missing_trace(run, result.trace, bundle)
            else:
                self._persist_trace(run, result.trace, bundle.agents_by_id, bundle.sensitive_values)
            artifact_history = handle.artifacts() if self._execution is None else result.artifacts
            self._persist_artifacts(
                run, result, bundle.sensitive_values, artifact_history=artifact_history,
            )
            if result.status.value == "failed" or not result.success:
                run.status = "failed"
                run.error_code = "EXECUTION_ERROR"
                run.error_message = "AgentTree execution failed"
                error_type = result.error.get("type") if isinstance(result.error, dict) else None
                tb_diag = (
                    result.metadata.get("token_budget_diagnostic")
                    or (result.error.get("diagnostic") if isinstance(result.error, dict) and error_type == "TokenBudgetError" else None)
                )
                is_partial = result.status.value == "partial" and bool(result.partial_output)
                if error_type == "NoWork":
                    run.error_code = "NO_MATCHING_AGENT"
                    run.error_message = "Tree has no matching Agent for this request"
                elif error_type == "TokenBudgetError" or stop_reason == "token_budget":
                    run.error_code = (
                        "PROVIDER_TOKEN_QUOTA"
                        if isinstance(tb_diag, dict) and tb_diag.get("limiting_factor") == "quota"
                        else "CONTEXT_BUDGET_EXCEEDED"
                    )
                    run.error_message = "Required input and completion exceed the applicable token budget"
                elif stop_reason in {"revision_limit_reached", "revision_budget"}:
                    run.error_code = "FINAL_REVIEW_LIMIT"
                    if is_partial:
                        run.error_message = "Final requirements remain unresolved after reaching revision limit. Reviewed partial work is available."
                    elif stop_reason == "revision_limit_reached":
                        run.error_message = "Execution stopped because a subtask reached the manager revision limit without acceptance"
                    else:
                        run.error_message = "Execution stopped because the final review revision limit was reached"
                elif stop_reason == "execution_budget_exhausted":
                    run.error_code = "RUN_TIMEOUT"
                    run.error_message = "Execution time budget was exhausted before remaining work could complete"
                elif stop_reason == "required_manager_work_missing":
                    run.error_code = "ROOT_REVIEW_FAILED"
                    run.error_message = "Required manager work is missing or incomplete; inspect Execution Trace"
                elif error_type == "NoUsableResult":
                    run.error_message = (
                        "This team could not deliver a verified response for this request "
                        "(its specialized instructions or scope may not match the task). "
                        "Try switching to a general team or starting a new chat."
                    )
                elif is_partial:
                    run.error_message = "Final requirements remain unresolved. Reviewed partial work is available."
                if is_partial and self._execution is not None:
                    self._append_public_event(run, "output.partial.available", {"run_id": run.id, "final_status": run.final_status})
            else:
                run.status = "completed"
                self._append_public_event(run, "output.final.available", {
                    "run_id": run.id, "final_status": run.final_status,
                })
        except Exception as error:
            self._lock_run(run)
            code, message = self._safe_execution_error(error, stage=stage)
            if run.status in {"cancelled", "cancellation_requested"}:
                run.status = "cancelled"
                run.error_code = None
                run.error_message = None
            else:
                run.status = "failed"
                run.error_code = code
                run.error_message = message
            if bundle is not None:
                state = bundle.runtime.last_state
                if state is not None:
                    run.state_json = sanitize_for_persistence(
                        state.to_dict(), bundle.sensitive_values,
                    )
                    if self._execution is not None:
                        self._persist_trace(run, state.trace, bundle.agents_by_id, bundle.sensitive_values)
                if handle is not None:
                    info = handle.status()
                    run.metrics_json = sanitize_for_persistence(info.metrics, bundle.sensitive_values)
                    if "authentication" in (info.failure_type or "").casefold() and run.status == "failed":
                        run.error_code = "PROVIDER_AUTH_ERROR"
                        run.error_message = "Provider authentication failed"
                    self._drain_core_events(run, handle, bundle)
                    if state is not None:
                        self._persist_missing_trace(run, state.trace, bundle)
                    if info.state is ExecutionState.CANCELLED:
                        run.status = "cancelled"
                        run.error_code = None
                        run.error_message = None
        finally:
            try:
                if run.status == "failed":
                    self._database.flush()
                    terminal = self._database.scalar(select(TraceEvent).where(
                        TraceEvent.run_id == run.id, TraceEvent.event_type == "execution.failed",
                    ).order_by(TraceEvent.sequence.desc()).limit(1))
                    diagnostic = (terminal.payload_json.get("metadata") or {}) if terminal else {}
                    if diagnostic.get("stop_reason") == "token_budget":
                        run.error_code = "CONTEXT_BUDGET_EXCEEDED" if diagnostic.get("limiting_factor") != "quota" else "PROVIDER_TOKEN_QUOTA"
                        run.error_message = "Required input and completion exceed the applicable token budget"
                    elif run.error_code == "EXECUTION_ERROR" and diagnostic.get("stop_reason") in {"revision_limit_reached", "revision_budget"}:
                        run.error_code = "FINAL_REVIEW_LIMIT"
                    elif run.error_code == "EXECUTION_ERROR" and diagnostic.get("stop_reason") == "execution_budget_exhausted":
                        run.error_code = "RUN_TIMEOUT"
                    if run.error_code == "PROVIDER_RATE_LIMIT":
                        raw_ra = (
                            diagnostic.get("retry_after_seconds")
                            or diagnostic.get("wait_seconds")
                            or (diagnostic.get("rate_limit") or {}).get("retry_after")
                        )
                        if isinstance(raw_ra, (int, float)) and not isinstance(raw_ra, bool) and raw_ra > 0:
                            retry_secs = max(1, int(round(float(raw_ra))))
                            run.metrics_json = {**(run.metrics_json or {}), "retry_after_seconds": retry_secs}
                            if "retry after" not in (run.error_message or "").casefold():
                                base_msg = (run.error_message or "Provider rate limit exceeded").rstrip(".")
                                run.error_message = f"{base_msg}; retry after ~{retry_secs}s"
                self._ensure_terminal_event(run)
                finished = datetime.now(timezone.utc)
                run.finished_at = finished
                run.duration_ms = max(0, round((perf_counter() - started) * 1000))
                self._database.commit()
                self._database.expire_all()
            finally:
                if handle is not None:
                    self._core_runtime.release(run_id)
                elif bundle is not None:
                    bundle.close()
        if run.status == "completed":
            self._delivery.deliver(run, sanitize_for_persistence(caller_metadata))
            self._database.expire_all()
        return self.get(run.id)

    @classmethod
    def _pending_deadline(cls, run: Run, metadata: dict[str, Any]) -> datetime | None:
        saved = metadata.get("_runtime_deadline_at")
        if isinstance(saved, str):
            try:
                return cls._utc(datetime.fromisoformat(saved))
            except ValueError:
                pass
        # Prior releases saved only the V2 timeout. Chat used a fixed limit.
        timeout = (900 if run.invocation_source == "user_chat" else
                   metadata.get("_runtime_timeout_seconds") if run.invocation_source == "public_api_v2" else None)
        if (isinstance(timeout, (int, float)) and not isinstance(timeout, bool)
                and 0 < timeout <= 86_400):
            return cls._utc(run.created_at or run.started_at) + timedelta(seconds=timeout)
        return None

    @staticmethod
    def _remaining_timeout(deadline: datetime | None, timeout_seconds: float | None) -> float | None:
        if deadline is None:
            return timeout_seconds
        remaining = (deadline - datetime.now(timezone.utc)).total_seconds()
        if remaining <= 0:
            raise RunRequestError("RUN_TIMEOUT", "Execution deadline expired before Core admission")
        return remaining

    @staticmethod
    def _task_objective(tree_name: str, version: TreeVersion, payload: dict[str, Any]) -> str:
        trigger = version.trigger
        if trigger is not None and trigger.trigger_type == "manual_form":
            fields = {
                str(item.get("id") or item.get("name")): str(item.get("name") or "Input")
                for item in trigger.config_json.get("fields", []) if isinstance(item, dict)
            }
            lines = [f"{fields.get(key, key)}: {value}" for key, value in payload.items()]
            return "\n".join(lines) or f"Execute {tree_name}"
        return f"Task for {tree_name}: {json.dumps(payload, sort_keys=True, ensure_ascii=False)}"

    @staticmethod
    def _format_output(version: TreeVersion, result: FinalResult) -> dict[str, Any]:
        output = version.output
        output_type = output.output_type if output is not None else "structured_json"
        delivery_type = output.delivery_type if output is not None else "show_in_web"
        response = {
            "type": output_type,
            "delivery_type": delivery_type,
            "value": result.final_output,
            "success": result.success,
            "core_status": result.status.value,
            "orchestration": result.orchestration,
        }
        if result.status.value == "partial" and result.partial_output:
            response["partial_output"] = result.partial_output
            response["partial_delivery"] = result.metadata.get("partial_delivery", {})
        if result.metadata.get("delivery_warning"):
            response["review_status"] = result.metadata.get("review_status", "delivered_with_warnings")
            response["delivery_warning"] = result.metadata["delivery_warning"]
        return response

    def _drain_core_events(self, run: Run, handle, bundle: RuntimeBundle) -> None:
        cursor = self._latest_core_sequence(run)
        while records := handle.events(after=cursor, limit=500):
            self._ingest_core_events(run, records, bundle)
            cursor = records[-1].sequence
            if len(records) < 500:
                break

    def _ingest_core_events(self, run: Run, records, bundle: RuntimeBundle) -> None:
        # Include rows staged by an earlier ingestion pass in the lookup.  This
        # makes overlapping pages idempotent even before the caller commits.
        self._database.flush()
        existing = set(self._database.scalars(select(TraceEvent.core_sequence).where(
            TraceEvent.run_id == run.id, TraceEvent.core_sequence.is_not(None))).all())
        next_sequence = self._database.scalar(select(func.max(TraceEvent.sequence)).where(
            TraceEvent.run_id == run.id,
        )) or 0
        terminal_types = {"execution.completed", "execution.failed", "execution.cancelled"}
        stored_terminals = set(self._database.scalars(select(TraceEvent.event_type).where(
            TraceEvent.run_id == run.id, TraceEvent.event_type.in_(terminal_types))))
        for record in records:
            event = record.event
            if record.sequence in existing or event.event_type in stored_terminals:
                continue
            if event.event_type in terminal_types:
                stored_terminals.add(event.event_type)
            next_sequence += 1
            actor_id = event.actor_id or event.metadata.get("agent_id")
            agent = bundle.agents_by_id.get(actor_id) if isinstance(actor_id, str) else None
            self._database.add(TraceEvent(
                run_id=run.id, sequence=next_sequence, core_sequence=record.sequence,
                event_type=event.event_type, agent_id=event.actor_id or (actor_id if agent else None),
                agent_name=agent.name if agent is not None else None,
                payload_json=sanitize_for_persistence(event.to_dict(), bundle.sensitive_values),
                created_at=event.timestamp,
            ))
            existing.add(record.sequence)
            if event.event_type == "execution.failed" and run.status == "failed":
                descriptions = {
                    "retry_budget": "Provider retry budget exhausted. Check account quotas or adjust the model retry policy.",
                    "deadline": "Provider cooldown exceeds the remaining operation or run deadline.",
                    "queue_budget": "Provider cooldown or queue exceeds the configured waiting budget.",
                    "permanent_failure": "Provider rejected the request. Check the failure category in Execution Trace.",
                    "stream_started": "Provider failed after output began. The stream could not safely retry.",
                    "queue_full": "Provider queue is full. Retry when capacity is available.",
                    "estimate_exceeds_limit": "Estimated tokens exceed a configured quota for one request. Check the model limit or use a shorter input.",
                }
                reason = event.metadata.get("stop_reason")
                if reason in descriptions and (reason != "permanent_failure" or event.metadata.get("category") == "quota_exhausted"):
                    run.error_message = descriptions[reason]
                    if reason == "estimate_exceeds_limit":
                        run.error_code = "PROVIDER_TOKEN_BUDGET"
                if run.error_code == "PROVIDER_RATE_LIMIT":
                    raw_ra = (
                        event.metadata.get("retry_after_seconds")
                        or event.metadata.get("wait_seconds")
                        or (event.metadata.get("rate_limit") or {}).get("retry_after")
                    )
                    if isinstance(raw_ra, (int, float)) and not isinstance(raw_ra, bool) and raw_ra > 0:
                        retry_secs = max(1, int(round(float(raw_ra))))
                        run.metrics_json = {**(run.metrics_json or {}), "retry_after_seconds": retry_secs}
                        if "retry after" not in (run.error_message or "").casefold():
                            base_msg = (run.error_message or "Provider rate limit exceeded").rstrip(".")
                            run.error_message = f"{base_msg}; retry after ~{retry_secs}s"

    def _latest_core_sequence(self, run: Run) -> int:
        return self._database.scalar(select(func.max(TraceEvent.core_sequence)).where(
            TraceEvent.run_id == run.id,
        )) or 0

    def _append_public_event(self, run: Run, event_type: str, payload: dict[str, Any]) -> None:
        self._database.flush()
        if self._database.scalar(select(TraceEvent.id).where(
            TraceEvent.run_id == run.id, TraceEvent.event_type == event_type,
        )) is not None:
            return
        core_sequence = self._latest_core_sequence(run) + 1
        sequence = (self._database.scalar(select(func.max(TraceEvent.sequence)).where(
            TraceEvent.run_id == run.id,
        )) or 0) + 1
        self._database.add(TraceEvent(
            run_id=run.id, sequence=sequence, core_sequence=core_sequence,
            event_type=event_type, agent_id=None, agent_name=None,
            payload_json=sanitize_for_persistence(payload),
            created_at=datetime.now(timezone.utc),
        ))

    def _ensure_terminal_event(self, run: Run) -> None:
        if run.status in {"completed", "failed", "cancelled"}:
            self._append_public_event(run, f"execution.{run.status}", {
                "run_id": run.id, "error_code": run.error_code,
                "final_status": run.final_status,
            })

    def _persist_artifact_refs(self, run: Run, refs,
                               sensitive_values: tuple[str, ...]) -> None:
        existing = set(self._database.scalars(select(RunArtifact.core_artifact_id).where(
            RunArtifact.run_id == run.id,
        )))
        for ref in refs:
            if ref.artifact_id in existing:
                continue
            self._database.add(RunArtifact(
                run_id=run.id, core_artifact_id=ref.artifact_id,
                artifact_type=ref.type.value, name=ref.name, logical_path=ref.path,
                operation=ref.operation.value, media_type=ref.media_type,
                size_bytes=ref.size_bytes, sha256=ref.sha256,
                producer_role=ref.producer_role, producer_agent_id=ref.producer_agent_id,
                metadata_json=sanitize_for_persistence(ref.metadata, sensitive_values),
                is_final=False, body_available=ref.operation.value != "delete",
                created_at=ref.created_at,
            ))
            existing.add(ref.artifact_id)

    def _persist_artifacts(self, run: Run, result: FinalResult,
                           sensitive_values: tuple[str, ...], *,
                           artifact_history=None) -> None:
        final_ids = {ref.artifact_id for ref in result.artifacts}
        self._persist_artifact_refs(run, artifact_history if artifact_history is not None else result.artifacts,
                                    sensitive_values)
        self._database.flush()
        for item in self._database.scalars(select(RunArtifact).where(
            RunArtifact.run_id == run.id,
        )):
            item.is_final = item.core_artifact_id in final_ids

    def _persist_missing_trace(self, run: Run, trace: ExecutionTrace,
                               bundle: RuntimeBundle) -> None:
        self._database.flush()
        stored = list(self._database.scalars(select(TraceEvent).where(
            TraceEvent.run_id == run.id)).all())
        existing = {(item.event_type, item.agent_id, self._utc(item.created_at).isoformat())
                    for item in stored}
        existing.update((item.event_type, item.agent_id, occurred_at) for item in stored
                        if isinstance(occurred_at := (item.payload_json.get("metadata") or {}).get("occurred_at"), str))
        next_sequence = max((item.sequence for item in stored), default=0)
        public_sequence = max((item.core_sequence or 0 for item in stored), default=0)
        for event in trace.events:
            identity = (event.event_type, event.actor_id, self._utc(event.timestamp).isoformat())
            if identity in existing or (event.event_type in {
                    "execution.completed", "execution.failed", "execution.cancelled"}
                    and any(item[0] == event.event_type for item in existing)):
                continue
            next_sequence += 1
            agent = bundle.agents_by_id.get(event.actor_id) if event.actor_id else None
            # Older Core journals may only have dependency/tool outcomes in the final trace.
            public_id = None
            if (event.event_type.startswith("subtask.dependency.")
                    or ".tool." in event.event_type
                    or event.event_type.startswith("tool.")):
                public_sequence += 1
                public_id = public_sequence
            self._database.add(TraceEvent(
                run_id=run.id, sequence=next_sequence, core_sequence=public_id,
                event_type=event.event_type, agent_id=event.actor_id,
                agent_name=agent.name if agent is not None else None,
                payload_json=sanitize_for_persistence(event.to_dict(), bundle.sensitive_values),
                created_at=event.timestamp,
            ))
            existing.add(identity)
        self._database.flush()
        ordered = sorted(self._database.scalars(select(TraceEvent).where(
            TraceEvent.run_id == run.id)).all(),
            key=lambda item: (self._utc(item.created_at), item.core_sequence or 0, item.id))
        for index, item in enumerate(ordered, start=1):
            item.sequence = -index
        self._database.flush()
        for index, item in enumerate(ordered, start=1):
            item.sequence = index

    def _persist_trace(
        self,
        run: Run,
        trace: ExecutionTrace,
        agents_by_id: dict[str, Any],
        sensitive_values: tuple[str, ...],
    ) -> None:
        if run.trace_events:
            return
        events = trace.events
        for sequence, event in enumerate(events, start=1):
            agent = agents_by_id.get(event.actor_id) if event.actor_id else None
            self._database.add(TraceEvent(
                run_id=run.id,
                sequence=sequence,
                core_sequence=(
                    sequence
                    if (event.event_type.startswith("subtask.dependency.")
                        or ".tool." in event.event_type
                        or event.event_type.startswith("tool."))
                    else None
                ),
                event_type=event.event_type,
                agent_id=event.actor_id,
                agent_name=agent.name if agent is not None else None,
                payload_json=sanitize_for_persistence(event.to_dict(), sensitive_values),
                created_at=event.timestamp,
            ))

    @staticmethod
    def _safe_execution_error(error: Exception, *, stage: str = "execution") -> tuple[str, str]:
        if isinstance(error, ExecutionRecoveryBlocked):
            return error.code, "Execution recovery is blocked; reconciliation is required before retrying."
        if isinstance(error, RunRequestError):
            return error.error_code, str(error)
        if stage == "runtime_build":
            return "RUNTIME_BUILD_ERROR", "AgentTree runtime could not be built"
        chain: list[BaseException] = []
        current: BaseException | None = error
        while current is not None and current not in chain:
            chain.append(current)
            current = current.__cause__ or current.__context__
        provider_categories = (
            (ProviderAuthenticationError, "PROVIDER_AUTH_ERROR", "Provider authentication failed"),
            (ProviderRateLimitError, "PROVIDER_RATE_LIMIT", "Provider rate limit exceeded"),
            (ProviderTimeoutError, "PROVIDER_TIMEOUT", "Provider request timed out"),
            (ProviderModelNotFoundError, "PROVIDER_MODEL_NOT_FOUND", "Provider model was not found"),
            (ProviderUnavailableError, "PROVIDER_UNAVAILABLE", "Provider service is unavailable"),
            (ProviderInvalidRequestError, "PROVIDER_INVALID_REQUEST", "Provider rejected the request"),
        )
        for item in chain:
            for kind, code, message in provider_categories:
                # Core background handles intentionally retain only a safe
                # failure class name, never SDK payloads or credential text.
                if isinstance(item, kind) or str(item) == kind.__name__:
                    if kind is ProviderRateLimitError:
                        diag = getattr(item, "traffic_diagnostic", None) or {}
                        raw_ra = getattr(item, "retry_after", None)
                        if raw_ra is None and isinstance(diag, dict):
                            raw_ra = (
                                diag.get("retry_after_seconds")
                                or diag.get("wait_seconds")
                                or (diag.get("rate_limit") or {}).get("retry_after")
                            )
                        if isinstance(raw_ra, (int, float)) and not isinstance(raw_ra, bool) and raw_ra > 0:
                            retry_secs = max(1, int(round(float(raw_ra))))
                            return code, f"{message}; retry after ~{retry_secs}s"
                    return code, message
        if any(str(item) == "FinalReviewFailed" for item in chain):
            return "EXECUTION_ERROR", "Stored final review could not be recovered; inspect Execution Trace"
        if any(type(item).__name__ == "ExecutionDeadlineExceeded" or str(item) == "ExecutionDeadlineExceeded"
               for item in chain):
            return "RUN_TIMEOUT", "Execution deadline expired without a usable result"
        if any(type(item).__name__ in {"DecisionOutputError", "DecisionParseError"}
               or str(item) in {"DecisionOutputError", "DecisionParseError"} for item in chain):
            return "EXECUTION_ERROR", "Provider returned an invalid structured decision; retry or verify the selected Model"
        fingerprint = " ".join(
            f"{type(item).__name__} {item}" for item in chain
        ).casefold()
        if any(token in fingerprint for token in ("authentication", "unauthorized", "invalid api key", "401")):
            return "PROVIDER_AUTH_ERROR", "Provider authentication failed"
        if any(token in fingerprint for token in ("provider", "openai", "gemini", "ollama")):
            return "EXECUTION_ERROR", "Provider execution failed"
        return "EXECUTION_ERROR", "AgentTree execution failed"

    def _get_model(self, run_id: str) -> Run:
        run = self._runs.get(run_id)
        if run is None:
            raise ResourceNotFoundError("Run not found")
        return run

    def _lock_run(self, run: Run) -> None:
        """Serialize terminal writes and cancellation before refreshing a Run."""
        if self._database.get_bind().dialect.name == "sqlite":
            # SQLite omits FOR UPDATE. Reserve the writer before taking the
            # snapshot so cancellation cannot overwrite a terminal transition.
            self._database.execute(update(Run).where(Run.id == run.id)
                                   .values(status=Run.status)
                                   .execution_options(synchronize_session=False))
        self._database.execute(
            select(Run).where(Run.id == run.id).with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one()

    @staticmethod
    def _trace_read(event: TraceEvent) -> TraceEventRead:
        return TraceEventRead(
            id=event.id,
            run_id=event.run_id,
            sequence=event.sequence,
            core_sequence=event.core_sequence,
            event_type=event.event_type,
            agent_id=event.agent_id,
            agent_name=event.agent_name,
            payload=event.payload_json,
            created_at=RunService._utc(event.created_at),
        )

    @staticmethod
    def _utc(value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)

    @classmethod
    def _read(cls, run: Run, *, detail: bool = False) -> RunRead | RunDetailRead:
        values = dict(
            id=run.id,
            tree_id=run.tree_id,
            tree_name=run.tree.name,
            tree_version_id=run.tree_version_id,
            tree_version_number=run.tree_version.version_number,
            status=run.status,
            core_execution_id=run.core_execution_id,
            final_status=run.final_status,
            input=run.input_json,
            metadata={k:v for k,v in (run.metadata_json or {}).items() if k not in {"_runtime_deadline_at","_runtime_timeout_seconds","_chat_context_envelope","_conversation_lifecycle_id"}},
            execution_mode=(run.metadata_json or {}).get("execution_mode", "fast"),
            invocation_source=run.invocation_source,
            output=run.output_json,
            error_code=run.error_code,
            error_message=run.error_message,
            started_at=cls._utc(run.started_at),
            finished_at=cls._utc(run.finished_at),
            duration_ms=run.duration_ms,
            usage=run.usage_json,
            metrics=run.metrics_json,
            created_at=cls._utc(run.created_at),
        )
        if detail:
            return RunDetailRead(
                **values,
                state=run.state_json,
                trace=[cls._trace_read(item) for item in run.trace_events],
                delivery_results=[ResultDeliveryService.read(item) for item in run.delivery_results],
                artifacts=[RunArtifactRead(
                    id=item.id, core_artifact_id=item.core_artifact_id,
                    artifact_type=item.artifact_type, name=item.name,
                    logical_path=item.logical_path, operation=item.operation,
                    media_type=item.media_type, size_bytes=item.size_bytes,
                    sha256=item.sha256, producer_role=item.producer_role,
                    producer_agent_id=item.producer_agent_id,
                    metadata=item.metadata_json, is_final=item.is_final,
                    created_at=cls._utc(item.created_at),
                ) for item in run.artifacts],
            )
        return RunRead(**values)

    def list(self, *, status: str | None = None, tree_id: str | None = None, viewer_id: str | None = None) -> list[RunRead]:
        if tree_id:
            if self._database.get(Tree, tree_id) is None:
                raise ResourceNotFoundError("Tree not found")
        return [self._read(item) for item in self._runs.list(status=status, tree_id=tree_id)
                if viewer_id is None or AuthService.can_view_conversation_run(viewer_id, item)]

    def page(self, *, allowed_tree_ids: set[str], page: int, page_size: int,
             status: str | None = None, tree_id: str | None = None,
             search: str = "", after: datetime | None = None,
             before: datetime | None = None, viewer_id: str | None = None) -> RunPageRead:
        """Apply current access and filters before counting/paging; no trace loads."""
        statement = select(Run).join(Tree).where(Run.tree_id.in_(allowed_tree_ids))
        if viewer_id is not None:
            statement = statement.where(AuthService.run_scope(viewer_id))
        if status:
            statement = statement.where(Run.status == status)
        if tree_id:
            statement = statement.where(Run.tree_id == tree_id)
        if search.strip():
            term = search.strip().lower()
            statement = statement.where(or_(
                func.lower(Run.id).contains(term, autoescape=True),
                func.lower(Tree.name).contains(term, autoescape=True),
            ))
        if after:
            statement = statement.where(Run.started_at >= after)
        if before:
            statement = statement.where(Run.started_at <= before)
        total = self._database.scalar(select(func.count()).select_from(statement.subquery())) or 0
        rows = self._database.scalars(statement.options(
            selectinload(Run.tree), selectinload(Run.tree_version),
        ).order_by(Run.created_at.desc(), Run.id.desc()).offset(
            (page - 1) * page_size).limit(page_size)).all()
        return RunPageRead(items=[self._read(row) for row in rows], total=total,
                           page=page, page_size=page_size)

    def get(self, run_id: str) -> RunDetailRead:
        return self._read(self._get_model(run_id), detail=True)

    def trace(self, run_id: str) -> list[TraceEventRead]:
        return [self._trace_read(item) for item in self._get_model(run_id).trace_events]

    def cancel_run(self, run_id: str) -> RunDetailRead:
        run = self._get_model(run_id)
        self._lock_run(run)
        if run.status not in {"pending", "running", "cancellation_requested"}:
            return self._read(run, detail=True)
        if run.status == "pending" and not self._core_runtime.is_active(run.core_execution_id or run.id):
            run.status = "cancelled"
            run.cancellation_requested_at = datetime.now(timezone.utc)
            run.finished_at = run.cancellation_requested_at
            self._ensure_terminal_event(run)
            self._database.commit()
            return self._read(run, detail=True)
        try:
            info = self._core_runtime.cancel(run.core_execution_id or run.id)
        except KeyError:
            # Runtime construction happens before Core submission. Cancellation
            # during that window is a real pre-execution cancellation; the worker
            # refreshes this row immediately before submitting to Core.
            run.status = "cancelled"
            run.cancellation_requested_at = datetime.now(timezone.utc)
            run.finished_at = run.cancellation_requested_at
            self._ensure_terminal_event(run)
            self._database.commit()
            return self._read(run, detail=True)
        if info.state in {ExecutionState.COMPLETED, ExecutionState.FAILED}:
            # The worker still owns the terminal projection. Cancellation is too late.
            self._database.commit()
            return self._read(run, detail=True)
        run.status = "cancelled" if info.state is ExecutionState.CANCELLED else "cancellation_requested"
        run.cancellation_requested_at = info.cancellation_requested_at or datetime.now(timezone.utc)
        if run.status == "cancelled":
            run.finished_at = info.finished_at or datetime.now(timezone.utc)
            # An active queued Core run can cancel immediately. Import its actual
            # events before assigning any synthetic public cursor.
            execution_id = run.core_execution_id or run.id
            try:
                handle = self._core_runtime.handle(execution_id)
                bundle = self._core_runtime.bundle(execution_id)
            except KeyError:
                pass
            else:
                self._drain_core_events(run, handle, bundle)
        self._ensure_terminal_event(run)
        self._database.commit()
        return self._read(run, detail=True)

    def stream_output(self, run_id: str, *, timeout: float | None = None):
        run = self._get_model(run_id)
        return self._core_runtime.stream_output(run.core_execution_id or run.id, timeout=timeout)

    def artifact_metadata(self, run_id: str) -> tuple[RunArtifactRead, ...]:
        self._get_model(run_id)
        artifacts = self._database.scalars(
            select(RunArtifact).where(RunArtifact.run_id == run_id)
            .order_by(RunArtifact.created_at, RunArtifact.id)
        ).all()
        return tuple(RunArtifactRead(
            id=item.id, core_artifact_id=item.core_artifact_id,
            artifact_type=item.artifact_type, name=item.name,
            logical_path=item.logical_path, operation=item.operation,
            media_type=item.media_type, size_bytes=item.size_bytes,
            sha256=item.sha256, producer_role=item.producer_role,
            producer_agent_id=item.producer_agent_id,
            metadata=item.metadata_json, is_final=item.is_final,
            created_at=self._utc(item.created_at),
        ) for item in artifacts)

    def artifact_content(self, run_id: str, artifact_id: str) -> tuple[RunArtifact, bytes]:
        run = self._get_model(run_id)
        artifact = self._database.scalar(select(RunArtifact).where(
            RunArtifact.id == artifact_id, RunArtifact.run_id == run_id,
        ))
        if artifact is None:
            raise ResourceNotFoundError("Artifact not found")
        if artifact.operation == "delete" or not artifact.body_available:
            raise RunRequestError("ARTIFACT_NOT_FOUND", "Artifact content is not available")
        try:
            content = self._core_runtime.artifact(run.core_execution_id or run.id,
                                                  artifact.core_artifact_id)
        except KeyError:
            raise RunRequestError("ARTIFACT_NOT_FOUND", "Artifact content is not available") from None
        except Exception:
            raise RunRequestError("ARTIFACT_CORRUPT", "Artifact content failed integrity validation") from None
        return artifact, content

    def live(self, tree_id: str, *, viewer_id: str | None = None) -> TreeLiveRead:
        tree = self._database.get(Tree, tree_id)
        if tree is None:
            raise ResourceNotFoundError("Tree not found")
        runs = [run for run in self._runs.list(tree_id=tree_id)
                if viewer_id is None or AuthService.can_view_conversation_run(viewer_id, run)]
        executions: list[LiveExecutionRead] = []
        activity: list[TraceEvent] = []
        for run in runs:
            # Trace is persisted per execution; no Tree-global current Agent exists.
            latest = run.trace_events[-1] if run.trace_events else None
            metadata = latest.payload_json.get("metadata", {}) if latest else {}
            if not isinstance(metadata, dict):
                metadata = {}
            executions.append(LiveExecutionRead(
                run=self._read(run),
                current_agent=latest.agent_name if run.status == "running" and latest else None,
                current_stage=latest.event_type if run.status == "running" and latest else None,
                current_tool=str(metadata["tool_name"]) if run.status == "running" and metadata.get("tool_name") else None,
            ))
            activity.extend(run.trace_events)
        activity.sort(key=lambda event: (self._utc(event.created_at), event.run_id, event.sequence), reverse=True)
        return TreeLiveRead(
            tree_id=tree.id,
            tree_name=tree.name,
            # There is no authoritative long-running Tree Runtime controller yet.
            runtime_status="unavailable",
            active_count=sum(run.status == "running" for run in runs),
            queued_count=sum(run.status == "pending" for run in runs),
            completed_count=sum(run.status == "completed" for run in runs),
            failed_count=sum(run.status == "failed" for run in runs),
            executions=executions,
            recent_activity=[self._trace_read(event) for event in activity[:12]],
        )
