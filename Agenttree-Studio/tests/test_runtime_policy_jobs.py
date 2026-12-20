"""Phase 3.2 checks through actual HTTP policy routes, Core adapters and durable jobs."""
from datetime import timedelta
from threading import Event
from time import monotonic, sleep
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from backend.db.base import Base
from backend.models.auth import User
from backend.models.common import utc_now
from backend.models.runtime_policy import ArchitectJob, PolicyChange, RuntimePolicy
from backend.schemas.architect import ArchitectRequest
from backend.services import architect_jobs as jobs, team_architect
from backend.services.errors import ResourceNotFoundError, RunRequestError
from backend.services.runtime_policy import CONTROLS
from tests.test_public_api import clients
from tests.test_team_architect import ScriptedArchitect, design, seed


def test_admin_policy_validation_inheritance_audit_and_reset(clients):
    admin, other, factory = clients
    with factory() as db:
        ids = seed(db)
    path = "/api/runtime-settings"
    assert other.get(path).status_code == 401
    account = admin.post("/api/users", json={"username":"policy-reader","password":"fixture-member-password",
        "permissions":["manage_providers_models"],"allowed_tree_ids":[]}).json()
    assert other.post("/api/auth/login",json={"username":account["username"],"password":"fixture-member-password"}).status_code == 200
    assert other.put(path,json={"revision":0,"values":{}}).status_code == 403
    for key,spec in CONTROLS.items():
        scope = "?scope=provider/"+ids.connection if key == "quota_group" else ""
        assert admin.put(path+scope,json={"revision":0,"values":{key:spec.high+1}}).status_code == 422
    assert admin.put(path,json={"revision":0,"values":{"architect_seconds":700}}).status_code == 200
    assert admin.put(path,json={"revision":0,"values":{}}).status_code == 409
    cp = path+"?scope=provider/"+ids.connection
    mp = path+"?scope=model/"+ids.architect
    assert admin.put(cp,json={"revision":0,"values":{"architect_seconds":800}}).status_code == 200
    inherited = admin.get(mp).json()["controls"]["architect_seconds"]
    assert (inherited["value"],inherited["source"]) == (800,"provider/"+ids.connection)
    assert admin.put(mp,json={"revision":0,"values":{"architect_seconds":900}}).status_code == 200
    assert admin.put(mp,json={"revision":1,"values":{}}).json()["controls"]["architect_seconds"]["value"] == 800
    with factory() as db:
        assert len(db.scalars(select(PolicyChange)).all()) == 4


def test_job_deadline_capacity_cancel_isolation_and_recovery(tmp_path, monkeypatch):
    factory = sessionmaker(bind=create_engine(f"sqlite:///{tmp_path / 'jobs.sqlite'}"), expire_on_commit=False)
    Base.metadata.create_all(factory.kw["bind"])
    started, release = Event(), Event()
    def slow(request):
        started.set()
        release.wait(5)
        return design("Slow", [("review","writing")])
    monkeypatch.setattr(team_architect,"create_generation_provider", lambda *args: ScriptedArchitect([slow]))
    with factory() as db:
        ids = seed(db)
        user = User(username="author",username_key="author",password_hash="fixture",is_admin=True)
        other = User(username="other",username_key="other",password_hash="fixture",is_admin=True)
        db.add_all([user, other, RuntimePolicy(scope="system",values={"architect_seconds":1,"job_workers":1,"job_queue":0})])
        db.commit()
        request = ArchitectRequest(requirements="Create a team for checking evidence.",architect_model_id=ids.architect)
        key = str(uuid4())
        job = jobs.submit(db,user,request,key)
        assert started.wait(2)
        assert jobs.submit(db,user,request,key)["id"] == job["id"]
        with pytest.raises(ResourceNotFoundError):
            jobs.owned(db,other,job["id"])
        with pytest.raises(RunRequestError,match="queue is full"):
            jobs.submit(db,user,request,str(uuid4()))
        end = monotonic()+3
        while monotonic()<end:
            db.expire_all()
            row = db.get(ArchitectJob,job["id"])
            if row.state=="timed_out": break
            sleep(.025)
        assert row.state=="timed_out" and row.result is None
        release.set()
        row.state="running"; row.heartbeat=utc_now()-timedelta(minutes=5); db.commit()
        jobs.recover(db); db.refresh(row)
        assert row.state=="interrupted"
        assert jobs.cancel(db,row)["state"]=="interrupted"


def test_multiple_minute_simulated_local_generation_and_total_repair_deadline(database,monkeypatch):
    ids = seed(database)
    user = User(username="author",username_key="author",password_hash="fixture",is_admin=True)
    database.add(user); database.commit()
    request = ArchitectRequest(requirements="Design a team for reviewing long documents.",architect_model_id=ids.architect)
    now = [1000.]
    monkeypatch.setattr(team_architect,"monotonic",lambda:now[0])
    def slow(request):
        now[0] += 360
        return design("Local",[("review","writing")])
    monkeypatch.setattr(team_architect,"create_generation_provider",lambda *args:ScriptedArchitect([slow]))
    service=team_architect.TeamArchitect(database,user)
    assert service.generate(request,Event()).proposal.provenance.attempts==1
    def invalid(request):
        now[0] += 45
        return "broken JSON"
    database.add(RuntimePolicy(scope="system",values={"architect_seconds":50}))
    database.commit()
    monkeypatch.setattr(team_architect,"create_generation_provider",lambda *args:ScriptedArchitect([invalid,slow]))
    with pytest.raises(RunRequestError) as failure:
        service.generate(request,Event())
    assert failure.value.error_code=="ARCHITECT_TIMEOUT"


def test_scoped_policy_reaches_adapter_and_bounded_fixed_clock_governor(clients):
    from agenttree.providers import ProviderRequest, ProviderResponse
    from agenttree.providers.exceptions import ProviderRateLimitError
    from agenttree.providers.traffic import GovernedProvider, ProviderRequestGovernor
    from backend.models.provider import ProviderConnection
    from backend.providers.generation import traffic_policy, traffic_scope_key
    from backend.services.runtime_policy import model_policy, use_policy
    admin, _, factory = clients
    with factory() as db:
        ids = seed(db)
    path = "/api/runtime-settings?scope="
    assert admin.put(path+"provider/"+ids.connection,json={"revision":0,"values":{"quota_group":17}}).is_success
    assert admin.put(path+"quota/17",json={"revision":0,"values":{"provider_rpm":1,"provider_concurrency":1}}).is_success
    assert admin.put(path+"model/"+ids.architect,json={"revision":0,"values":{"queue_seconds":1,"provider_retries":0}}).is_success
    with factory() as db:
        row = db.get(ProviderConnection,ids.connection)
        policy = model_policy(db,ids.connection,"architect-text")
        with use_policy(policy):
            scope = traffic_scope_key(row,"one")
            assert scope==traffic_scope_key(row,"two")
            actual = traffic_policy()
        assert actual.concurrency==1 and actual.rpm==1 and actual.retries==0
    governor=ProviderRequestGovernor(clock=lambda:10)
    adapter=GovernedProvider(ScriptedArchitect([ProviderResponse("ok","fixture")]),governor=governor,key=scope,policy=actual)
    assert adapter.generate(ProviderRequest("one")).content=="ok"
    with pytest.raises(ProviderRateLimitError):
        adapter.generate(ProviderRequest("two"))
    assert len(adapter.delegate.requests)==1


def test_qualification_probe_uses_persisted_wall_clock_limit(database):
    from backend.services.model_discovery_service import ModelDiscoveryService
    from backend.providers.generation import active_policy
    ids=seed(database)
    from backend.models.provider import ProviderConnection
    row=database.get(ProviderConnection,ids.connection)
    row.provider_type="groq"
    database.add(RuntimePolicy(scope="model/"+ids.architect,values={"probe_seconds":1,"qualification_seconds":2}))
    database.commit()
    released=Event()
    class Slow:
        def generate(self, request):
            released.wait(5)
            from agenttree.providers import ProviderResponse
            return ProviderResponse("late","fixture")
    seen=[]
    def generation(*args):
        seen.append(active_policy.get()["transport_seconds"])
        return Slow()
    try:
        start=monotonic()
        result=ModelDiscoveryService(database,generation_factory=generation).verify_model(ids.connection,"architect-text")
        assert monotonic()-start<4
        assert result.model.metadata["qualification_attempt"]["reason_code"]=="verification_timeout"
        assert seen and max(seen)<=1
    finally:
        released.set()


def test_tree_review_caps_reach_core_config_and_run_deadline(database):
    from tests.test_runs import runtime_tree,scripted_builder
    from backend.services.run_service import RunService
    from backend.schemas.run import InvocationRequest
    from backend.models.tree import AgentConfig
    tree,_,ids=runtime_tree(database)
    root=database.get(AgentConfig,ids[0])
    root.settings_json={"max_manager_revisions":5,"max_final_revisions":4,"max_tool_calls":8}
    database.add(RuntimePolicy(scope="system",values={"manager_revisions":1,"root_revisions":2,
        "run_seconds":19,"agent_seconds":13,"tool_seconds":9,"tool_calls":4,"decision_repairs":0}))
    database.commit()
    builder=scripted_builder(database)[0]
    bundle=builder.build(tree.id)
    try:
        config=bundle.runtime.config
        assert (config.max_manager_revisions,config.max_final_revisions,config.agent_turn_timeout,
                config.tool_timeout,config.max_tool_calls,config.decision_repairs)==(1,2,13,9,4,0)
    finally: bundle.close()
    run=RunService(database,builder).prepare(tree.id,InvocationRequest(input={"input":"fixture"}),timeout_seconds=500)
    assert run.metadata_json["_runtime_timeout_seconds"]==19


def test_family_group_connection_and_model_quota_settings_reach_generation(clients, monkeypatch):
    from agenttree.providers import ProviderRequest, ProviderResponse
    from agenttree.providers.exceptions import ProviderRateLimitError
    from agenttree.providers.traffic import ProviderRequestGovernor
    from backend.models.provider import ProviderConnection
    from backend.providers import generation
    from backend.services.runtime_policy import model_policy, use_policy

    admin, _, factory = clients
    with factory() as db:
        ids = seed(db)
        connection = db.get(ProviderConnection, ids.connection)
        family = connection.provider_type
    path = "/api/runtime-settings?scope="
    assert admin.put(path+f"family/{family}", json={"revision":0,"values":{"provider_tpm":10000,"provider_retries":1}}).is_success
    assert admin.put(path+"provider/"+ids.connection,json={"revision":0,"values":{"quota_group":42,"queue_seconds":600}}).is_success
    assert admin.put(path+"quota/42",json={"revision":0,"values":{"provider_rpm":2,"provider_concurrency":1}}).is_success
    model_path = path+"model/"+ids.architect
    assert admin.put(model_path,json={"revision":0,"values":{"provider_rpd":1,"provider_retries":3}}).is_success
    view = admin.get(model_path).json()["controls"]
    assert (view["provider_retries"]["value"], view["provider_retries"]["source"]) == (3,"model/"+ids.architect)
    assert (view["queue_seconds"]["value"], view["queue_seconds"]["source"]) == (600,"provider/"+ids.connection)
    assert view["provider_tpm"]["source"] == f"family/{family}"
    assert view["provider_rpd"]["layered_limit"]
    assert admin.get(path+"quota/00042").status_code == 404

    delegate = ScriptedArchitect([ProviderResponse("ok","fixture")])
    monkeypatch.setattr(generation,"_create_generation_provider",lambda *_: delegate)
    with factory() as db, use_policy(model_policy(db,ids.connection,"architect-text")):
        provider = generation.create_generation_provider(db.get(ProviderConnection,ids.connection),"architect-text",None)
    provider.governor = ProviderRequestGovernor(clock=lambda: 100)
    assert provider.policy.queue_seconds == 600
    assert provider.policy.retries == 3
    assert provider.policy_source["queue_seconds"] == "provider"
    assert provider.generate(ProviderRequest("accept", metadata={"estimated_total_tokens":5})).content == "ok"
    with pytest.raises(ProviderRateLimitError) as result:
        provider.generate(ProviderRequest("block", metadata={"estimated_total_tokens":5}))
    assert result.value.traffic_diagnostic["stop_reason"] == "queue_budget"
    assert len(delegate.requests) == 1
