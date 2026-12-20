"""Phase 6.3.1 Consolidated Master Bugfix — 25-Scenario Verification Suite.

Primary Regression Fixture: Enterprise Network Assurance Team (300-350 users)
covering Network Architecture, VLAN, IP Addressing, Subnetting, Routing, DHCP,
DNS, Network Security, Firewall, ACL, and Network Segmentation.
"""

from __future__ import annotations

import json
from uuid import uuid4

import pytest
from agenttree.providers import ProviderResponse
from agenttree.providers.cerebras import CerebrasProvider
from agenttree.providers.compatible import OpenAICompatibleProvider
from agenttree.providers.exceptions import MalformedProviderResponseError
from agenttree.providers.models import ProviderConfig, ProviderRequest
from agenttree.providers.traffic_failure import CANONICAL_PROVIDER_ERROR_CODES, ProviderFailure, canonical_error_code
from pydantic import ValidationError
from sqlalchemy import select

from backend.learning import akaa, engine as learning_engine, knowledge, rksa
from backend.learning.contracts import SourceEvidence
from backend.learning.evidence_integrity import SufficiencyDetailStatus, SufficiencyGateStatus
from backend.learning.requirements import REQUIREMENT_CATEGORIES, analyse, classify_clause, split_clauses_with_spans
from backend.learning.retrieval import assess_cases
from backend.learning.store import policy as learning_policy
from backend.models.auth import User
from backend.models.common import utc_now
from backend.models.experience import ExperienceCase
from backend.models.knowledge import KnowledgeItem, KnowledgeSource
from backend.schemas.architect import LearningGateOverride
from backend.services import team_architect
from backend.services.architect_multistage import FAILOVER_ELIGIBLE_CATEGORIES
from backend.services.architect_multistage_runner import _DEFAULT_STUDIO_SKILLS
from backend.services.team_pipeline import (
    AgentDefinition,
    BlueprintAgentSlot,
    ModelRegistryEntry,
    SkillRegistryEntry,
    TaskNode,
    TeamBlueprint,
    assign_capabilities_skills_tools,
    build_dependency_dag,
    validate_team_pipeline,
)
from tests.test_phase631_final_stabilization import _fake_learning_recommendation
from tests.test_phase631_multistage import _agent_contract, _seed_dual_models, _wait_job
from tests.test_public_api import clients  # noqa: F401
from tests.test_team_architect import ScriptedArchitect, seed


ENTERPRISE_NETWORK_BRIEF = """
ต้องการสร้างทีม AI Enterprise Network Assurance Team สำหรับองค์กรขนาด 300-350 คน
ครอบคลุม Network Architecture, VLAN Segmentation, IP Addressing, Subnetting, Routing, DHCP, DNS, Network Security, Firewall และ ACL

โครงสร้างทีมและกระบวนการทำงาน:
- ต้องมีโครงสร้างแบบ Root -> Manager -> Specialists แบ่งหน้าที่ชัดเจนไม่ซ้ำซ้อน
- Root Agent ตรวจทานคุณภาพและอนุมัติแผนสุดท้าย
- Manager Agent ประสานงานและตรวจสอบความสอดคล้องของ VLAN, IP Subnet, DHCP/DNS และ Firewall/ACL
- Specialist ออกแบบโครงสร้าง VLAN, IP Addressing, Subnetting, Routing, DHCP, DNS สำหรับผู้ใช้งาน 300-350 คน
- Specialist ด้าน Network Security ออกแบบ Firewall Policy, ACL และ Network Segmentation
- ทุก Agent ต้องระบุความรับผิดชอบ, Dependencies, Skills และ Tools อย่างชัดเจน โดยไม่สร้าง Tool ปลอม
- ข้อมูลออกแบบต้องไม่มี Subnet ซ้อนทับกันและต้องผ่านเกณฑ์ความปลอดภัย (Zero Trust Segmentation)
- รองรับการรันบน Runtime จริงแบบ Sequential/Parallel และตรวจสอบ Trace ได้ครบทุกขั้นตอน
""".strip()


def _network_blueprint() -> dict:
    return {
        "name": "Enterprise Network Assurance Team",
        "description": "300-350 user enterprise network architecture, IP/VLAN/DHCP/DNS, and security team",
        "objectives": [
            "Design non-overlapping VLAN and IP subnet architecture for 300-350 users",
            "Specify DHCP, DNS, L3 routing, Firewall policies, and ACL segmentation",
        ],
        "assumptions": ["Campus runs redundant core switches with L3 routing"],
        "clarifications": [],
        "agents": [
            {
                "key": "root",
                "role": "root",
                "parent": None,
                "name": "Chief Network Architect",
                "description": "Approves final enterprise network architecture and security posture",
                "responsibilities": ["Perform final architecture synthesis and compliance sign-off"],
                "task_summary": "Approve consolidated 300-350 user network architecture blueprint",
            },
            {
                "key": "mgr",
                "role": "manager",
                "parent": "root",
                "name": "Network Assurance Manager",
                "description": "Coordinates IP/VLAN architecture and Firewall/ACL specialists",
                "responsibilities": ["Decompose network design deliverables and review specialist consistency"],
                "task_summary": "Coordinate and cross-verify VLAN, IP, DHCP/DNS, and Security designs",
            },
            {
                "key": "spec_net",
                "role": "specialist",
                "parent": "mgr",
                "name": "VLAN IP Routing Specialist",
                "description": "Designs VLAN segmentation, IP addressing, subnetting, routing, DHCP, and DNS",
                "responsibilities": ["Design VLAN table, CIDR subnets, L3 routing, DHCP scopes, and internal DNS"],
                "task_summary": "Produce VLAN, IP subnetting, routing, DHCP, and DNS plan for 350 users",
            },
            {
                "key": "spec_sec",
                "role": "specialist",
                "parent": "mgr",
                "name": "Network Security Firewall Specialist",
                "description": "Designs Firewall policies, ACL rules, and network security segmentation",
                "responsibilities": ["Define inter-VLAN firewall policies, ACLs, and zero-trust segmentation"],
                "task_summary": "Produce Firewall rule matrix, ACLs, and security segmentation controls",
            },
        ],
        "execution": {
            "max_manager_revisions": 2,
            "max_final_revisions": 2,
            "constraints": ["Zero overlapping CIDRs", "Default-deny inter-VLAN ACLs"],
        },
    }


def _scripted_network_responses() -> list[dict]:
    bp = _network_blueprint()
    return [
        bp,
        {"agents": [_agent_contract("root", cap="network architecture governance")]},
        {"agents": [_agent_contract("mgr", cap="network assurance coordination")]},
        {"agents": [_agent_contract("spec_net", cap="vlan subnetting dhcp dns routing")]},
        {"agents": [_agent_contract("spec_sec", cap="firewall acl network security")]},
    ]


# ---------------------------------------------------------------------------
# PART 1 & 2: Atomic Requirements, Classification & Domain-Only Routing
# ---------------------------------------------------------------------------


def test_01_atomic_requirement_splitting_and_classification():
    spans = split_clauses_with_spans(ENTERPRISE_NETWORK_BRIEF)
    assert len(spans) >= 6
    for text, start, end in spans:
        assert text.strip()
        assert 0 <= start < end <= len(ENTERPRISE_NETWORK_BRIEF)

    assert classify_clause("ออกแบบโครงสร้าง VLAN, IP Addressing, Subnetting, DHCP, DNS สำหรับ 300-350 คน")[0] == "DOMAIN_KNOWLEDGE"
    assert classify_clause("ต้องมีโครงสร้างแบบ Root -> Manager -> Specialists แบ่งหน้าที่ชัดเจน")[0] == "TEAM_STRUCTURE"
    assert classify_clause("Execute tasks in a sequential workflow pipeline with handoff and review stages")[0] == "WORKFLOW"
    assert classify_clause("ทุก Agent ต้องระบุ Skills และ Tools อย่างชัดเจน โดยไม่สร้าง Tool ปลอม")[0] == "CAPABILITY"
    assert classify_clause("Deliverables must satisfy strict quality accuracy, completeness, and no placeholder constraints")[0] == "QUALITY_CONSTRAINT"
    assert classify_clause("รองรับการรันบน Runtime จริงและตรวจสอบ Execution Trace ได้ครบ")[0] == "RUNTIME_REQUIREMENT"
    assert set(REQUIREMENT_CATEGORIES) == {
        "DOMAIN_KNOWLEDGE",
        "TEAM_STRUCTURE",
        "WORKFLOW",
        "CAPABILITY",
        "QUALITY_CONSTRAINT",
        "RUNTIME_REQUIREMENT",
        "OUTPUT_CONTRACT",
    }


def test_02_rksa_freeze_routes_only_domain_knowledge_to_learning_gate():
    spec = rksa.freeze(analyse(ENTERPRISE_NETWORK_BRIEF, 6), freshness_days=90)
    assert "network" in spec.domains
    assert len(spec.requirements) >= 2
    assert len(spec.non_domain_requirements) >= 1

    # Every requirement in spec.requirements MUST be DOMAIN_KNOWLEDGE with unique IDs and source spans
    ids = [r.id for r in spec.requirements]
    assert len(ids) == len(set(ids))
    for req in spec.requirements:
        assert req.category == "DOMAIN_KNOWLEDGE"
        assert req.source_text
        assert req.source_span is None or (len(req.source_span) == 2 and req.source_span[0] < req.source_span[1])

    # Non-domain directives are preserved separately without polluting Domain Knowledge Gate
    for nd in spec.non_domain_requirements:
        assert nd.category != "DOMAIN_KNOWLEDGE"
        assert nd.category in REQUIREMENT_CATEGORIES


# ---------------------------------------------------------------------------
# PART 2 & 3: Scale Compatibility, Primary Source Verification & Retention
# ---------------------------------------------------------------------------


def test_03_akaa_scale_compatibility_allows_general_reference_docs_and_rejects_conflicting_scale():
    spec = rksa.freeze(analyse(ENTERPRISE_NETWORK_BRIEF, 6), freshness_days=90)
    now_iso = utc_now().isoformat()

    # General reference doc (no headcount mentioned) must NOT fail with incompatible_scale
    general_src = SourceEvidence(
        url="https://datatracker.ietf.org/doc/html/rfc1918",
        title="RFC 1918 Private Internets",
        excerpt=(
            "Enterprise VLAN segmentation, IP addressing, CIDR subnetting, L3 routing, DHCP, DNS, "
            "firewall policy, and ACL design should isolate user, server, and management planes "
            "with redundant core switching, avoiding overlapping RFC 1918 subnets. "
            "Review routing tables and enforce default-deny firewall rules across segments."
        ),
        query="enterprise VLAN subnetting firewall",
        retrieved_at=now_iso,
        content_hash="hash-gen-rfc1918",
        reliability="primary",
        license="IETF-TRUST",
    )
    general_doc = akaa.Evidence(
        id="source:ietf-rfc1918",
        kind="source",
        domain="network",
        topic="vlan",
        text=general_src.excerpt,
        verified_at=now_iso,
        source=general_src,
    )

    # Explicit conflicting scale (e.g., 15 users vs 350 users, >2x mismatch) MUST still be rejected
    tiny_src = SourceEvidence(
        url="https://example.org/soho",
        title="SOHO 15-user guide",
        excerpt="Simple SOHO router setup for 15 users flat LAN without VLAN segmentation, subnetting, DHCP, DNS, or firewall ACLs.",
        query="soho 15 users",
        retrieved_at=now_iso,
        content_hash="hash-soho-15",
        reliability="primary",
        license="CC-BY-4.0",
    )
    tiny_doc = akaa.Evidence(
        id="source:soho-15",
        kind="source",
        domain="network",
        topic="vlan",
        text=tiny_src.excerpt,
        verified_at=now_iso,
        source=tiny_src,
    )

    mappings = akaa.verify(spec, [general_doc, tiny_doc])
    gen_maps = [m for m in mappings if m.evidence_id == "source:ietf-rfc1918"]
    tiny_maps = [m for m in mappings if m.evidence_id == "source:soho-15"]

    assert gen_maps, "General primary network reference doc must be evaluated"
    assert all(m.reason != "incompatible_scale" for m in gen_maps)
    assert any(m.disposition == "supported" and m.reason == "anchored_verified_source" for m in gen_maps)

    assert tiny_maps, "Conflicting scale doc must be evaluated"
    assert any(m.disposition == "rejected" and m.reason == "incompatible_scale" for m in tiny_maps)


def test_04_knowledge_retention_accepts_verified_primary_docs_and_still_rejects_unlicensed(clients):
    _, _, Session = clients
    assert knowledge.source_license(
        "https://datatracker.ietf.org/doc/html/rfc1918", "RFC 1918 Address Allocation"
    ) == "IETF-TRUST"
    assert knowledge.source_license(
        "https://cheatsheetseries.owasp.org/cheatsheets/Network_Segmentation.html", "OWASP Network Segmentation"
    ) == "CC-BY-SA-4.0"
    assert knowledge.source_license(
        "https://www.cisco.com/c/en/us/td/docs/campus-lan.html", "Cisco Campus LAN Design"
    ) == "PRIMARY-DOC-SUMMARY"
    # Unknown personal blog with no license text MUST remain None (rejected)
    assert knowledge.source_license("https://random-untrusted-blog.example/post", "My network notes") is None

    spec = rksa.freeze(analyse(ENTERPRISE_NETWORK_BRIEF, 6), freshness_days=90)
    now_iso = utc_now().isoformat()
    with Session() as db:
        owner = db.scalar(select(User))
        assert owner is not None
        verified_src = SourceEvidence(
            url="https://datatracker.ietf.org/doc/html/rfc1918",
            title="RFC 1918 Address Allocation",
            excerpt=(
                "RFC 1918 defines private IPv4 address spaces for enterprise subnetting, VLAN allocation, "
                "DHCP pools, DNS zones, and firewall ACL segmentation to prevent address conflicts."
            ),
            query="enterprise VLAN subnetting RFC 1918",
            retrieved_at=now_iso,
            content_hash="hash-rfc1918-test",
            reliability="primary",
            license="IETF-TRUST",
        )
        unlicensed_src = SourceEvidence(
            url="https://random-blog.example/vlan",
            title="Random Blog",
            excerpt="Random blog post about VLANs with no license and plenty of text to pass length check easily.",
            query="vlan blog",
            retrieved_at=now_iso,
            content_hash="hash-unlicensed-test",
            reliability="public",
            license=None,
        )
        saved_res = knowledge.persist(
            db,
            owner.id,
            spec.requirements[0],
            verified_src,
            "RFC 1918 defines private IPv4 address spaces for enterprise subnetting, VLAN allocation",
            ttl=30,
            count=0,
            tags=["network", "vlan", "rfc1918"],
        )
        rejected_res = knowledge.persist(
            db,
            owner.id,
            spec.requirements[0],
            unlicensed_src,
            "Random blog post about VLANs",
            ttl=30,
            count=1,
        )
        db.commit()
        assert saved_res is not None
        saved_id, created = saved_res
        assert created is True
        assert rejected_res is None
        row = db.scalar(select(KnowledgeItem).where(KnowledgeItem.id == saved_id))
        assert row is not None
        assert row.domain == "network"
        src = db.scalar(select(KnowledgeSource).where(KnowledgeSource.knowledge_id == row.id))
        assert src is not None
        assert src.evidence["url"] == "https://datatracker.ietf.org/doc/html/rfc1918"
        assert src.evidence["license"] == "IETF-TRUST"
        assert "tags" in src.evidence
        assert "discovered_at" in src.evidence


def test_05_experience_retrieval_deduplicates_duplicate_cases(clients):
    _, _, Session = clients
    with Session() as db:
        user = db.scalar(select(User))
        assert user is not None
        past_req = analyse(ENTERPRISE_NETWORK_BRIEF, 6).model_dump()
        for idx in range(2):
            db.add(
                ExperienceCase(
                    id=str(uuid4()),
                    owner_id=user.id,
                    fingerprint=f"dup-fp-{idx}",
                    origin="generated",
                    requirements=past_req,
                    blueprint={
                        "title": "Enterprise Campus VLAN & Firewall Blueprint",
                        "agents": [
                            {"role": "root", "name": "Root"},
                            {"role": "manager", "name": "Manager"},
                            {"role": "specialist", "name": "VLAN Specialist"},
                        ],
                    },
                    provenance={"source": "test"},
                    rating=5,
                )
            )
        db.commit()
        req = analyse(ENTERPRISE_NETWORK_BRIEF, 6)
        res = assess_cases(db, user, req, vector=None, policy=learning_policy(db))
        titles = [m.title for m, _case, _w in res.matches]
        assert titles.count("Enterprise Campus VLAN & Firewall Blueprint") == 1


# ---------------------------------------------------------------------------
# PART 3: Meaningful Override Validation & Non-SUFFICIENT BLOCKED Integrity
# ---------------------------------------------------------------------------


def test_06_meaningful_override_validation_rejects_placeholders_and_accepts_genuine_reason():
    for bad in ["sssss", "aaaaa", "12345", "1234567890", "test", "ok", "......."]:
        with pytest.raises(ValidationError):
            LearningGateOverride(approved=True, reason=bad)

    good_en = LearningGateOverride(
        approved=True,
        reason="Proceeding with internal VLAN baseline documented in offline corporate runbook",
    )
    assert good_en.approved is True

    good_th = LearningGateOverride(
        approved=True,
        reason="อนุมัติสร้างฉบับร่างเพื่อทดสอบโครงสร้างเครือข่ายภายในองค์กรก่อนนำเอกสารจริงเข้าระบบ",
    )
    assert good_th.approved is True


def test_07_blocked_override_never_becomes_sufficient_and_records_actor_and_gaps(clients, monkeypatch):
    admin, _, Session = clients
    with Session() as db:
        ids = seed(db)

    scripted = ScriptedArchitect(_scripted_network_responses(), native=True)
    monkeypatch.setattr(team_architect, "create_generation_provider", lambda *a: scripted)
    monkeypatch.setattr(
        learning_engine,
        "prepare",
        lambda *a, **kw: (_fake_learning_recommendation(SufficiencyGateStatus.BLOCKED), None),
    )

    r = admin.post(
        f"/api/architect/jobs?submission={uuid4()}",
        json={
            "requirements": ENTERPRISE_NETWORK_BRIEF,
            "architect_model_id": ids.architect,
            "learning": {"external_research": False, "retain": False, "model_id": None, "knowledge_mode": "akaa"},
        },
    )
    assert r.status_code == 202
    job_id = r.json()["id"]

    status = _wait_job(admin, job_id)
    assert status["state"] == "blocked"
    assert status["knowledge_sufficiency"] == "BLOCKED"
    assert status["sufficiency_detail_status"] == "BLOCKED"

    # Attempt meaningless override via HTTP API -> MUST return 422
    bad_resp = admin.post(
        f"/api/architect/jobs/{job_id}/resume",
        json={"learning_gate_override": {"approved": True, "reason": "sssss"}},
    )
    assert bad_resp.status_code == 422

    # Submit genuine override -> proceeds as draft_with_unresolved_gaps, NEVER SUFFICIENT
    good_resp = admin.post(
        f"/api/architect/jobs/{job_id}/resume",
        json={
            "learning_gate_override": {
                "approved": True,
                "reason": "Proceeding with draft network architecture while offline RFC docs are verified manually",
            }
        },
    )
    assert good_resp.status_code == 202

    completed = _wait_job(admin, job_id)
    assert completed["state"] == "completed"
    assert completed["knowledge_sufficiency"] == "BLOCKED"
    assert completed["sufficiency_detail_status"] == SufficiencyDetailStatus.OVERRIDDEN_WITH_GAPS.value
    override_meta = completed["learning_gate_override"]
    assert override_meta["approved"] is True
    assert override_meta["override_by"]
    assert override_meta["override_at"]
    assert "req-crit-1" in override_meta["missing_requirement_ids"]

    signed = admin.get(f"/api/architect/jobs/{job_id}/proposal")
    assert signed.status_code == 200
    prop = signed.json()["proposal"]
    assert prop["draft_status"] == "draft_with_unresolved_gaps"
    assert prop["knowledge_sufficiency"] == "BLOCKED"


# ---------------------------------------------------------------------------
# PART 5: Cerebras qwen-3.8-27b Fix, 9 Canonical Error Codes & Failover
# ---------------------------------------------------------------------------


def test_08_cerebras_disables_reasoning_only_for_qwen_structured_json():
    qwen_provider = CerebrasProvider(
        ProviderConfig(provider_name="cerebras", model="qwen-3.8-27b"),
        api_key="test-key",
    )
    _, payload_json = qwen_provider._chat_payload(
        ProviderRequest(
            prompt="Return JSON",
            response_format={"type": "json_object"},
            max_tokens=1024,
        )
    )
    assert payload_json.get("disable_reasoning") is True

    # Tool-calling calls should NOT force disable_reasoning
    _, payload_tools = qwen_provider._chat_payload(
        ProviderRequest(
            prompt="Call tool",
            tools=({"type": "function", "function": {"name": "ping", "description": "Ping host", "parameters": {"type": "object"}}},),
            response_format={"type": "json_object"},
        )
    )
    assert "disable_reasoning" not in payload_tools

    # Non-Qwen Cerebras models (e.g. gpt-oss-120b) MUST NOT receive disable_reasoning
    oss_provider = CerebrasProvider(
        ProviderConfig(provider_name="cerebras", model="gpt-oss-120b"),
        api_key="test-key",
    )
    _, payload_oss = oss_provider._chat_payload(
        ProviderRequest(
            prompt="Return JSON",
            response_format={"type": "json_object"},
        )
    )
    assert "disable_reasoning" not in payload_oss


def test_09_compatible_provider_emits_rich_diagnostics_and_all_9_error_codes_failover(monkeypatch):
    assert set(CANONICAL_PROVIDER_ERROR_CODES) == {
        "EMPTY_RESPONSE",
        "PROVIDER_ERROR",
        "RATE_LIMIT",
        "TIMEOUT",
        "INVALID_RESPONSE",
        "TRUNCATED_RESPONSE",
        "INVALID_JSON",
        "STREAM_INTERRUPTED",
        "CONTENT_FILTERED",
    }

    # Verify all empty/truncated/invalid/stream categories are failover-eligible in Studio
    for cat in ("empty_response", "truncated_response", "invalid_json", "stream_interrupted", "invalid_response", "provider_error"):
        assert cat in FAILOVER_ELIGIBLE_CATEGORIES

    provider = OpenAICompatibleProvider(
        ProviderConfig(provider_name="cerebras", model="qwen-3.8-27b"),
        base_url="https://api.cerebras.ai/v1",
        api_key="test-key",
    )
    req = ProviderRequest(prompt="Design network")

    # Case A: Cerebras reasoning-only length truncation -> TRUNCATED_RESPONSE (retryable=True)
    monkeypatch.setattr(
        provider,
        "_json_request",
        lambda *_a, **_kw: {
            "_agenttree_http_status": 200,
            "model": "qwen-3.8-27b",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "length",
                    "message": {"role": "assistant", "reasoning": "Thinking deeply about VLANs..."},
                }
            ],
            "usage": {
                "prompt_tokens": 120,
                "completion_tokens": 512,
                "completion_tokens_details": {"reasoning_tokens": 512},
            },
        },
    )
    with pytest.raises(MalformedProviderResponseError) as exc_trunc:
        provider.generate(req)
    err_t = exc_trunc.value
    assert err_t.error_code == "TRUNCATED_RESPONSE"
    assert canonical_error_code(err_t) == "TRUNCATED_RESPONSE"
    assert err_t.failure.retryable is True
    assert err_t.diagnostics["reasoning_present"] is True
    assert err_t.diagnostics["reasoning_tokens"] == 512
    assert err_t.diagnostics["finish_reason"] == "length"
    assert err_t.diagnostics["http_status"] == 200

    # Case B: Stop with empty content -> EMPTY_RESPONSE (retryable=True)
    monkeypatch.setattr(
        provider,
        "_json_request",
        lambda *_a, **_kw: {
            "_agenttree_http_status": 200,
            "model": "qwen-3.8-27b",
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": ""}}],
        },
    )
    with pytest.raises(MalformedProviderResponseError) as exc_empty:
        provider.generate(req)
    assert exc_empty.value.error_code == "EMPTY_RESPONSE"
    assert canonical_error_code(exc_empty.value) == "EMPTY_RESPONSE"

    # Case C: Content filter -> CONTENT_FILTERED (retryable=False)
    monkeypatch.setattr(
        provider,
        "_json_request",
        lambda *_a, **_kw: {
            "_agenttree_http_status": 200,
            "model": "qwen-3.8-27b",
            "choices": [{"index": 0, "finish_reason": "content_filter", "message": {"role": "assistant", "content": ""}}],
        },
    )
    with pytest.raises(MalformedProviderResponseError) as exc_cf:
        provider.generate(req)
    assert exc_cf.value.error_code == "CONTENT_FILTERED"
    assert exc_cf.value.failure.retryable is False


def test_10_multistage_bounded_retry_and_transparent_failover_on_empty_response(clients, monkeypatch):
    from backend.models.provider import ProviderConnection
    admin, _, Session = clients
    with Session() as db:
        ids, cloud_conn_id, _cloud_model_id = _seed_dual_models(db)
        cloud_conn = db.get(ProviderConnection, cloud_conn_id)
        cloud_conn.secret_id = "dummy-secret"
        db.commit()
    primary_id = ids.architect

    calls: list[tuple[str, int | None]] = []

    class FlakyPrimary(ScriptedArchitect):
        def __init__(self) -> None:
            super().__init__([], native=True)

        def generate(self, request):
            calls.append(("primary", getattr(request, "max_tokens", None)))
            err = MalformedProviderResponseError("Provider returned reasoning tokens without final content.")
            err.error_code = "EMPTY_RESPONSE"
            err.failure = ProviderFailure("empty_response", True, 200, reason_code="EMPTY_RESPONSE")
            err.diagnostics = {"http_status": 200, "finish_reason": "length", "reasoning_tokens": 512}
            raise err

    secondary_inst = ScriptedArchitect(_scripted_network_responses(), native=True)

    def _provider_factory(conn, model_name, *args, **kwargs):
        if model_name == "architect-text":
            return FlakyPrimary()
        return secondary_inst

    monkeypatch.setattr(team_architect, "create_generation_provider", _provider_factory)
    monkeypatch.setattr("backend.services.architect_multistage_runner.SecretService.reveal", lambda self, sid: "test-key")

    r = admin.post(
        f"/api/architect/jobs?submission={uuid4()}",
        json={
            "requirements": ENTERPRISE_NETWORK_BRIEF,
            "architect_model_id": primary_id,
        },
    )
    assert r.status_code == 202
    job_id = r.json()["id"]

    status = _wait_job(admin, job_id)
    assert status["state"] == "completed"
    # Primary was retried with bumped max_tokens before transparent failover to secondary
    primary_calls = [mt for who, mt in calls if who == "primary"]
    assert len(primary_calls) >= 2
    assert status["provider_failovers"], "Failover event must be transparently recorded"
    assert status["provider_failovers"][0]["to_model_id"] == "models/gemini-3-flash-preview"


# ---------------------------------------------------------------------------
# PART 6, 7 & 8: Skills, Optional Tools, DAG & Duplicate Specialist Validation
# ---------------------------------------------------------------------------


def test_11_real_network_skills_optional_tools_and_duplicate_specialist_validation():
    bp = TeamBlueprint(
        team_objective="Design 300-350 user enterprise network",
        agent_count=4,
        agents=[
            BlueprintAgentSlot(
                agent_id="root", name="Root Architect", role="root",
                responsibilities=["Final review"], task_summary="Approve network plan",
            ),
            BlueprintAgentSlot(
                agent_id="mgr", name="Network Manager", role="manager", parent_id="root",
                responsibilities=["Coordinate specialists"], task_summary="Coordinate design",
            ),
            BlueprintAgentSlot(
                agent_id="spec_ip",
                name="VLAN & IP Specialist",
                role="specialist",
                parent_id="mgr",
                responsibilities=["Design VLAN, IP addressing, subnetting, DHCP, DNS"],
                task_summary="Produce VLAN & IP addressing table",
            ),
            BlueprintAgentSlot(
                agent_id="spec_sec",
                name="Firewall & ACL Specialist",
                role="specialist",
                parent_id="mgr",
                responsibilities=["Design firewall policy, ACL, and network security segmentation"],
                task_summary="Produce Firewall & ACL matrix",
            ),
        ],
    )
    defs = [
        AgentDefinition(
            agent_id=s.agent_id,
            name=s.name,
            role=s.role,
            parent_id=s.parent_id,
            responsibilities=s.responsibilities,
            system_instructions=f"You are {s.name}",
            input_contract={"format": "brief"},
            output_contract={"format": "network_spec"},
            capabilities=(
                ["vlan", "subnet", "dhcp", "dns"]
                if s.agent_id == "spec_ip"
                else ["firewall", "acl", "network security"]
                if s.agent_id == "spec_sec"
                else ["network"]
            ),
        )
        for s in bp.agents
    ]
    assignments, missing = assign_capabilities_skills_tools(
        agent_definitions={d.agent_id: d for d in defs},
        tool_registry=[],
        skill_registry=list(_DEFAULT_STUDIO_SKILLS),
    )
    spec_ip_a = assignments["spec_ip"]
    spec_sec_a = assignments["spec_sec"]
    assert any(sk["id"] == "skill:ip-addressing-services" for sk in spec_ip_a.skills_assigned)
    assert any(sk["id"] == "skill:network-security-audit" for sk in spec_sec_a.skills_assigned)
    assert spec_ip_a.tools_assigned == []
    assert spec_sec_a.tools_assigned == []
    assert not any(m.kind == "tool" for m in missing)

    # Duplicate specialist check MUST flag duplicate responsibilities under same manager
    dup_bp = TeamBlueprint(
        team_objective="Test duplicate specialist detection",
        agent_count=4,
        agents=[
            BlueprintAgentSlot(agent_id="root", name="Root", role="root", responsibilities=["Review"], task_summary="Review"),
            BlueprintAgentSlot(agent_id="mgr", name="Manager", role="manager", parent_id="root", responsibilities=["Manage"], task_summary="Manage"),
            BlueprintAgentSlot(agent_id="s1", name="VLAN Subnet Specialist", role="specialist", parent_id="mgr", responsibilities=["Design VLAN"], task_summary="VLAN"),
            BlueprintAgentSlot(agent_id="s2", name="VLAN Subnet Specialist", role="specialist", parent_id="mgr", responsibilities=["Design VLAN"], task_summary="VLAN"),
        ],
    )
    dup_defs = [
        AgentDefinition(
            agent_id=s.agent_id, name=s.name, role=s.role, parent_id=s.parent_id,
            responsibilities=["Design VLAN"], system_instructions="Design VLAN",
            input_contract={"format": "brief"}, output_contract={"format": "vlan_plan"}, capabilities=["vlan"],
        )
        for s in dup_bp.agents
    ]
    dup_dag = build_dependency_dag(
        [TaskNode(task_id="T1", owner_agent_id="s1", description="VLAN 1"), TaskNode(task_id="T2", owner_agent_id="s2", description="VLAN 2")]
    )
    val = validate_team_pipeline(
        blueprint=dup_bp,
        agent_definitions={d.agent_id: d for d in dup_defs},
        assignments={},
        dag=dup_dag,
        tool_registry=[],
    )
    assert any(issue.code == "DUPLICATE_SPECIALIST" for issue in val.issues)


# ---------------------------------------------------------------------------
# PART 9: Save Draft, Reload Persistence, Approve, Ready, Duplicate & Manual
# ---------------------------------------------------------------------------


def test_12_full_lifecycle_save_reload_edit_approve_ready_duplicate_and_manual(clients, monkeypatch):
    admin, _, Session = clients
    with Session() as db:
        ids = seed(db)
    provider_id, role_model_id, architect_model_id = ids.connection, ids.role, ids.architect

    # 1. Generate Enterprise Network Assurance Team via AI Team Architect
    scripted = ScriptedArchitect(_scripted_network_responses(), native=True)
    monkeypatch.setattr(team_architect, "create_generation_provider", lambda *a: scripted)

    job_resp = admin.post(
        f"/api/architect/jobs?submission={uuid4()}",
        json={"requirements": ENTERPRISE_NETWORK_BRIEF, "architect_model_id": architect_model_id},
    )
    assert job_resp.status_code == 202
    job_id = job_resp.json()["id"]
    completed = _wait_job(admin, job_id)
    assert completed["state"] == "completed"

    signed = admin.get(f"/api/architect/jobs/{job_id}/proposal").json()

    # 2. Save Draft to DB
    saved_resp = admin.post(
        "/api/architect/drafts",
        json={**signed, "name": "Enterprise Network Assurance Team", "approved_tools": []},
    )
    assert saved_resp.status_code == 201
    draft = saved_resp.json()
    tree_id = draft["id"]
    assert draft["status"] == "draft"
    assert len(draft["version"]["agents"]) == 4

    # 3. Reload from DB and verify persistence
    reloaded = admin.get(f"/api/trees/{tree_id}").json()
    assert reloaded["name"] == "Enterprise Network Assurance Team"
    assert reloaded["status"] == "draft"
    assert len(reloaded["version"]["agents"]) == 4

    # 4. Unreviewed validate?mark_ready=true MUST return 409 (safety gate preserved)
    blocked_ready = admin.post(f"/api/trees/{tree_id}/validate?mark_ready=true")
    assert blocked_ready.status_code == 409

    # 5. Edit Draft & Save (simulating TreeWizard / Builder edit), then Approve exact revision!
    updated_agents = reloaded["version"]["agents"]
    updated_agents[0]["description"] = "Updated Root Chief Network Architect (300-350 users)"
    edit_payload = {
        "name": reloaded["name"],
        "description": reloaded["description"],
        "agents": updated_agents,
        "tool_assignments": reloaded["version"]["tool_assignments"],
        "trigger": reloaded["version"]["trigger"],
        "output": reloaded["version"]["output"],
        "expected_version_id": reloaded["current_version_id"],
        "expected_updated_at": reloaded["updated_at"],
    }
    edited = admin.put(f"/api/trees/{tree_id}/version", json=edit_payload)
    assert edited.status_code == 200
    edited_tree = edited.json()
    assert edited_tree["status"] == "draft"
    assert edited_tree["version"]["agents"][0]["description"] == "Updated Root Chief Network Architect (300-350 users)"

    # 6. Approve Draft with exact expected_version_id & expected_updated_at -> Ready!
    approve_resp = admin.post(
        f"/api/architect/drafts/{tree_id}/approve",
        json={
            "reviewed": True,
            "expected_version_id": edited_tree["current_version_id"],
            "expected_updated_at": edited_tree["updated_at"],
        },
    )
    assert approve_resp.status_code == 200
    assert approve_resp.json()["valid"] is True

    ready_tree = admin.get(f"/api/trees/{tree_id}").json()
    assert ready_tree["status"] == "ready"
    prov = ready_tree["version"]["architect_provenance"]
    assert prov["approved_at"]
    assert prov["approved_by"]
    assert prov["approved_version_id"] == ready_tree["current_version_id"]

    # 7. Duplicate Team -> independent Draft copy with new Agent UUIDs
    dup_resp = admin.post(f"/api/trees/{tree_id}/duplicate")
    assert dup_resp.status_code == 201
    dup_tree = dup_resp.json()
    assert dup_tree["id"] != tree_id
    assert dup_tree["status"] == "draft"
    assert dup_tree["name"] == "Enterprise Network Assurance Team (Copy)"
    orig_agent_ids = {a["id"] for a in ready_tree["version"]["agents"]}
    dup_agent_ids = {a["id"] for a in dup_tree["version"]["agents"]}
    assert orig_agent_ids.isdisjoint(dup_agent_ids)
    assert len(dup_agent_ids) == 4

    # 8. Manual Create Tree -> Save Draft -> Reload -> Mark Ready (zero tools required)
    manual_root = str(uuid4())
    manual_mgr = str(uuid4())
    manual_spec = str(uuid4())
    manual_create = admin.post(
        "/api/trees",
        json={
            "name": "Manual Network Design Team",
            "description": "Manually created network architecture team",
            "agents": [
                {
                    "id": manual_root, "name": "Root Lead", "agent_type": "root",
                    "description": "Root reviewer", "system_instruction": "Review final network plan.",
                    "provider_connection_id": provider_id, "model_id": "controller", "parent_agent_id": None,
                    "capabilities": ["network_review"],
                },
                {
                    "id": manual_mgr, "name": "Infra Manager", "agent_type": "manager",
                    "description": "Coordinates network work", "system_instruction": "Coordinate specialists.",
                    "provider_connection_id": provider_id, "model_id": "controller", "parent_agent_id": manual_root,
                    "capabilities": ["vlan", "routing"],
                },
                {
                    "id": manual_spec, "name": "Subnet Specialist", "agent_type": "specialist",
                    "description": "Designs CIDR subnets", "system_instruction": "Design CIDR subnets and DHCP.",
                    "provider_connection_id": provider_id, "model_id": "controller", "parent_agent_id": manual_mgr,
                    "capabilities": ["subnetting", "dhcp"],
                },
            ],
            "tool_assignments": [],
            "trigger": {"trigger_type": "manual", "config": {}},
            "output": {"output_type": "markdown", "delivery_type": "ui_preview", "config": {}},
        },
    )
    assert manual_create.status_code == 201
    manual_id = manual_create.json()["id"]
    manual_ready = admin.post(f"/api/trees/{manual_id}/validate?mark_ready=true")
    assert manual_ready.status_code == 200
    assert manual_ready.json()["valid"] is True
    assert admin.get(f"/api/trees/{manual_id}").json()["status"] == "ready"


def test_13_progressive_agent_context_handles_dict_accepted_evidence_and_cerebras_streaming():
    from backend.learning.evidence_integrity import KnowledgePackage
    from backend.services.architect_multistage import (
        assemble_progressive_agent_context,
        chunk_and_consolidate_brief,
    )

    kp = KnowledgePackage(
        original_brief="Enterprise Network Assurance Team for 300-350 users",
        sufficiency_status=SufficiencyGateStatus.READY_WITH_GAPS,
        coverage=0.67,
        confidence=0.82,
        accepted_evidence=[
            {
                "source_id": "src-fortinet-1",
                "kind": "knowledge_item",
                "domain": "network",
                "quotes": ["Segment corporate VLANs with zero-trust firewall ACLs for 300-350 users."],
                "reliability": "primary",
            },
            {
                "source_id": "src-cisco-2",
                "kind": "knowledge_item",
                "domain": "network",
                "quotes": ["Allocate non-overlapping RFC 1918 /22 and /24 subnets with redundant DHCP/DNS."],
                "reliability": "primary",
            },
        ],
    )
    slots = [
        BlueprintAgentSlot(
            agent_id="root",
            name="Chief Network Architect",
            role="root",
            responsibilities=["Review enterprise VLAN and firewall design"],
            task_summary="Approve network architecture",
        ),
        BlueprintAgentSlot(
            agent_id="spec_sec",
            name="Network Security Specialist",
            role="specialist",
            parent_id="root",
            responsibilities=["Design firewall ACL and zero-trust VLAN segmentation"],
            task_summary="Firewall ACL policy",
        ),
    ]
    consolidated = chunk_and_consolidate_brief(
        ENTERPRISE_NETWORK_BRIEF,
        available_input_budget=4000,
    )
    ctx = assemble_progressive_agent_context(
        global_objective="Enterprise Network Assurance Team for 300-350 users",
        all_slots=slots,
        target_slots=[slots[1]],
        consolidated_brief=consolidated,
        knowledge_package=kp,
        available_tools=[],
        available_input_budget=4000,
    )
    assert "confirmed_knowledge_facts" in ctx
    assert any("zero-trust firewall" in fact.lower() for fact in ctx["confirmed_knowledge_facts"])

    # Also assert Cerebras qwen disables reasoning on plain streaming calls (no response_format, no tools)
    qwen_provider = CerebrasProvider(
        ProviderConfig(provider_name="cerebras", model="qwen-3.8-27b"),
        api_key="test-key",
    )
    _, payload_plain = qwen_provider._chat_payload(
        ProviderRequest(prompt="Produce network security review", max_tokens=2048)
    )
    assert payload_plain.get("disable_reasoning") is True

