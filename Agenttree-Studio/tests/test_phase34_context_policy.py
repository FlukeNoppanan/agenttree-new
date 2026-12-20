from agenttree.agents import RootAgent
from agenttree.core.final_review import ProviderFinalReviewer
from agenttree.models import ReviewDecision, Task
from agenttree.orchestration.models import ManagerReviewStatus, TaskManagerReviewResult
from agenttree.models.execution import ExecutionTrace
from agenttree.providers import MockProvider, ProviderConfig, ProviderRequest
from agenttree.providers.exceptions import ProviderConfigurationError
from agenttree.providers.token_budget import TokenBudgetError
from agenttree.providers.traffic import traffic_context
from sqlalchemy import select
import pytest

from backend.models.provider import ProviderConnection, ProviderModel
from backend.models.runtime_policy import RuntimePolicy
from backend.providers.generation import govern_generation
from backend.services.runtime_policy import describe, model_policy, use_policy
from tests.test_public_api import clients


ACCOUNT_QWEN = {
    "account_context_tokens":131072, "account_completion_tokens":40960, "account_rpm":450,
    "account_rpd":648000, "account_tpm":750000, "account_tpd":1080000000,
    "account_uncached_tpm":150000, "account_uncached_tpd":216000000,
}
ACCOUNT_GPT_OSS = {
    "account_context_tokens":131000, "account_completion_tokens":40000, "account_rpm":5,
    "account_rpd":2400, "account_tpm":90000, "account_tpd":3000000,
    "account_uncached_tpm":30000, "account_uncached_tpd":1000000,
}


def seed(database, name="qwen-3.8-27b"):
    provider = ProviderConnection(name="Cerebras fixture", provider_type="cerebras", status="connected")
    database.add(provider)
    database.flush()
    model = ProviderModel(provider_connection_id=provider.id, model_id=name)
    database.add(model)
    database.flush()
    return provider, model


def build(db, connection, model):
    delegate = MockProvider(ProviderConfig("cerebras-fixture", model=model.model_id),
                            response_content='{"decision":"revise","feedback":"Evidence needs review."}')
    with use_policy(model_policy(db, connection.id, model.model_id)):
        return govern_generation(delegate, connection, None), delegate


def test_observed_40900_token_incident_uses_exact_model_and_preserves_intentional_context_cap(database):
    connection, model = seed(database)
    database.add(RuntimePolicy(scope=f"model/{model.id}", values=ACCOUNT_QWEN))
    database.add(RuntimePolicy(scope="system", values={"provider_retries":0}))
    database.commit()
    root = RootAgent(id="root", name="Root")
    task = Task(id="task", objective="Check the written evidence")
    trace = ExecutionTrace(task_id=task.id)
    packet = TaskManagerReviewResult(task_id=task.id, manager_results=(),
        status=ManagerReviewStatus.PASSED, trace=trace, metadata={"manager_checkpoint_evidence":"x"})
    gov, mock = build(database, connection, model)
    recorded = []
    def capture(event, values):
        if event == "token_budget.planned":
            recorded.append(values)
    with traffic_context(observer=capture):
        ProviderFinalReviewer(gov).review(task, root, packet)
    evidence = "x" * (40900-recorded[0]["estimated_input_tokens"]+1)
    packet = TaskManagerReviewResult(task_id=task.id, manager_results=(),
        status=ManagerReviewStatus.PASSED, trace=trace, metadata={"manager_checkpoint_evidence":evidence})
    with traffic_context(observer=capture):
        result = ProviderFinalReviewer(gov).review(task, root, packet)
    actual = recorded[-1]
    assert (actual["estimated_input_tokens"],actual["requested_output_tokens"]) == (40900,6144)
    assert (actual["context_window"],actual["model_completion_limit"]) == (131072,40960)
    assert actual["effective_output_tokens"] == 6144 and actual["quota_token_limit"] == 127500
    assert result.decision is ReviewDecision.REVISE
    assert mock.requests[-1].context["manager_review_result"]["metadata"]["manager_checkpoint_evidence"] == evidence
    assert mock.requests[-1].max_tokens == 6144
    assert actual["retry_limit"] == 0
    system=database.get(RuntimePolicy,"system")
    system.values={**system.values,"unknown_context_tokens":32768}
    database.commit()
    constrained, never_called=build(database,connection,model)
    with pytest.raises(ProviderConfigurationError) as rejected:
        ProviderFinalReviewer(constrained).review(task,root,packet)
    assert rejected.value.traffic_diagnostic["limiting_factor"] == "administrator_context"
    assert not never_called.requests


def test_default_tier_floor_alias_and_account_scoped_headroom(database):
    connection, model=seed(database)
    base=model_policy(database,connection.id,model.model_id)
    assert base["_model_metadata"]["effective"] == {"context":64000}
    assert base["_model_metadata"]["effective_sources"]["context"] == "published_tier_floor"
    assert base["burst_capacity"] == 1 and base["queue_capacity"] == 64
    other=ProviderModel(provider_connection_id=connection.id,model_id="gpt-oss-120b")
    database.add(other)
    database.flush()
    database.add(RuntimePolicy(scope=f"model/{other.id}",values={**ACCOUNT_GPT_OSS,"provider_tpm":0}))
    database.commit()
    gov, _ = build(database,connection,other)
    policy=model_policy(database,connection.id,other.model_id)
    assert policy["provider_tpm"] == 0
    assert policy["_traffic_layers"][-1][1]["provider_tpm"] == 76500
    assert policy["provider_rpm"] == 4
    planned, diag=gov.plan_generation(ProviderRequest("short"))
    assert diag["quota_token_limit"] == 25500 and diag["context_window"] == 131000
    with pytest.raises(TokenBudgetError) as error:
        gov.plan_generation(ProviderRequest("x" * 26000,max_tokens=6144))
    assert error.value.diagnostic["limiting_factor"] == "quota"
    with pytest.raises(ProviderConfigurationError, match="authorized provider binding"):
        gov.generate(ProviderRequest("short",model=model.model_id))
    assert model_policy(database,connection.id,model.model_id)["_model_metadata"]["account_quota"] is None


def test_admin_preview_verifies_account_capacity_and_preserves_zero(clients):
    admin, _, factory = clients
    with factory() as database:
        connection, model = seed(database)
        scope = "model/"+model.id
        database.add(RuntimePolicy(scope=scope, values={"provider_tpm":0}))
        database.commit()
    url = "/api/runtime-settings"
    view = admin.get(url, params={"scope":scope}).json()
    payload = {"revision":view["revision"],"values":{**ACCOUNT_QWEN,"provider_tpm":0,"profile_mode":0}}
    preview = admin.post(url+"/preview",params={"scope":scope},json=payload).json()
    assert preview["model_metadata"]["effective"]["completion"] == 40960
    assert preview["controls"]["provider_tpm"]["value"] == 0
    assert preview["controls"]["provider_tpm"]["quota_ceilings"][-1] == {"scope":"account","value":637500}
    assert admin.get(url,params={"scope":scope}).json()["overrides"] == {"provider_tpm":0}
    written=admin.put(url,params={"scope":scope},json=payload)
    assert written.status_code == 200
    with factory() as database:
        row=database.scalar(select(RuntimePolicy).where(RuntimePolicy.scope==scope))
        assert row.values["account_context_tokens"] == 131072
        assert row.values["provider_tpm"] == 0
