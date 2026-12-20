from collections import Counter
from datetime import timedelta
import json
from time import monotonic, sleep
from types import SimpleNamespace

import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.db.base import Base
from backend.models.auth import User
from backend.models.common import utc_now
from backend.models.provider import ProviderConnection, ProviderModel
from backend.models.runtime_policy import RuntimePolicy
from backend.providers.gemini import GeminiAdapter
from backend.services import qualification_jobs as jobs


def test_catalog_excludes_specialized_models_and_keeps_normal_preview():
    entries = [{"name": f"models/text-preview-{n}", "supportedGenerationMethods": ["generateContent"]} for n in range(36)]
    entries += [{"name": "models/deep-research-preview-04-2026", "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/embedding-001", "supportedGenerationMethods": ["embedContent"]},
                {"name": "models/audio-fixture", "supportedGenerationMethods": ["generateContent"], "outputModalities":["AUDIO"]}]
    client = httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, json={"models":entries})))
    found = GeminiAdapter(client).discover_models("fixture")
    assert len(found) == 39 and sum(model.generation_candidate for model in found) == 36
    assert found[-3].metadata["qualification_excluded_reason"] == "specialized_endpoint"


def test_durable_batch_defers_exact_model_and_runs_independent_work(tmp_path, monkeypatch):
    factory = sessionmaker(create_engine(f"sqlite:///{tmp_path/'jobs.sqlite'}"), expire_on_commit=False)
    Base.metadata.create_all(factory.kw["bind"])
    calls = []

    class ModelFixture:
        def __init__(self, db):
            self.db = db

        def verify_model(self, provider, model, **opts):
            calls.append(model)
            deferred = model == "a" and calls.count("a") == 1
            attempt = {"status":"pending", "scope":"model", "reason_code":"model_rate_limited",
                       "retry_at": (utc_now()+timedelta(seconds=.2)).isoformat(),
                       "checkpoint":{"checks":{"structured_output":{"status":"passed"}}}} if deferred else {}
            status = "transient_error" if deferred else "qualified"
            return SimpleNamespace(model=SimpleNamespace(metadata={"qualification_attempt":attempt}, qualification_status=status))

    monkeypatch.setattr(jobs, "ModelDiscoveryService", ModelFixture)
    with factory() as db:
        owner = User(username="operator",username_key="operator",password_hash="fixture",is_admin=True)
        provider = ProviderConnection(name="Fixture",provider_type="ollama",status="connected")
        db.add_all([owner,provider])
        db.flush()
        identity = provider.id
        db.add_all([ProviderModel(provider_connection_id=identity,model_id=model) for model in ("a","b")])
        db.add(RuntimePolicy(scope=f"provider/{identity}", values={"qualification_cooldown":1,"batch_seconds":15}))
        db.commit()
        initial = jobs.submit(db, identity, owner)
        assert jobs.submit(db, identity, owner)["id"] == initial["id"]
    until = monotonic()+8
    waiting = None
    while monotonic() < until:
        with factory() as db:
            view = jobs.progress(db, identity)
        if view["state"] == "waiting":
            waiting = view
        if view["state"] == "completed":
            break
        sleep(.025)
    assert view["state"] == "completed"
    assert waiting and waiting["completed"] == 1 and waiting["remaining"] == 1 and waiting["deferred"] == 1
    assert calls == ["a","b","a"] and Counter(calls) == {"a":2,"b":1}
    assert view["outcomes"]["qualified"] == 2 and view["remaining"] == 0


def test_onboarding_retries_connection_before_discovery(tmp_path, monkeypatch):
    from agenttree.providers.exceptions import ProviderUnavailableError
    factory = sessionmaker(create_engine(f"sqlite:///{tmp_path/'onboarding.sqlite'}"), expire_on_commit=False)
    Base.metadata.create_all(factory.kw["bind"])
    calls = []

    class ModelFixture:
        def __init__(self, db):
            self.db = db

        def test_connection(self, provider):
            calls.append("connect")
            if calls.count("connect") == 1:
                raise ProviderUnavailableError("transient fixture")

        def discover_catalog(self, provider):
            calls.append("discover")
            self.db.add(ProviderModel(provider_connection_id=provider, model_id="text"))
            self.db.commit()

        def verify_model(self, provider, model, **settings):
            calls.append(model)
            return SimpleNamespace(model=SimpleNamespace(metadata={}, qualification_status="qualified"))

    monkeypatch.setattr(jobs, "ModelDiscoveryService", ModelFixture)
    with factory() as db:
        owner = User(username="operator", username_key="operator", password_hash="fixture", is_admin=True)
        provider = ProviderConnection(name="Fixture", provider_type="ollama")
        db.add_all([owner, provider])
        db.flush()
        identity = provider.id
        db.add(RuntimePolicy(scope=f"provider/{identity}", values={"qualification_cooldown":1, "batch_seconds":15}))
        db.commit()
        initial = jobs.submit(db, identity, owner, inventory_refresh=True, validate_connection=True)
        assert initial["phase"] == "connecting"
    stop = monotonic() + 8
    while monotonic() < stop:
        with factory() as db:
            status = jobs.progress(db, identity)
        if status["state"] == "completed":
            break
        sleep(.025)
    assert status["state"] == "completed" and status["outcomes"]["qualified"] == 1
    assert calls == ["connect", "connect", "discover", "text"]
