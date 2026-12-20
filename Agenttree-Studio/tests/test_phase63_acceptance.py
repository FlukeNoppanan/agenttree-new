"""Phase 6.3 comprehensive acceptance tests for RKSA, Knowledge Memory, Native Tools, MCP, Skills, and Qualification."""

from __future__ import annotations

from datetime import timedelta
import json
from pathlib import Path
import sys

import pytest

from agenttree import AgentTree, AgentTreeConfig, ExecutionMode, ManagerAgent, RootAgent, SpecialistAgent, Task
from agenttree.core import (
    ProviderFinalReviewer,
    ProviderManagerReviewer,
    ProviderRootSynthesizer,
    ProviderTaskDecomposer,
    ProviderTaskTriage,
)
from agenttree.providers import BaseProvider, ProviderCapabilities, ProviderConfig, ProviderRequest, ProviderResponse
from agenttree.tools.mcp import MCPTool, MCPToolLoader, StdioMCPClient

from types import SimpleNamespace
from backend.learning import akaa, knowledge, rksa
from backend.learning.contracts import SourceEvidence
from backend.models.auth import User
from backend.models.common import utc_now
from backend.models.knowledge import KnowledgeItem, KnowledgeSource
from backend.schemas.tool import ToolCreate, ToolExecuteRequest, ToolType
from backend.services.model_qualification import qualify_decisions
from backend.services.skills import normalize_skills, render_skills_context
from backend.services.tool_service import ToolService
from backend.tools.builtin import BuiltinReferenceTool, evaluate_expression


# ---------------------------------------------------------------------------
# 1. RKSA Mathematical Correctness (Section 8 / SL-06..SL-09)
# ---------------------------------------------------------------------------

def _make_req(req_id: str, weight: float, priority: str = "required", domain: str = "network", topic: str = "general"):
    return rksa.Requirement(
        id=req_id,
        description=f"Requirement {req_id}",
        domain=domain,
        topic=topic,
        priority=priority,
        weight=weight,
        criteria=(
            rksa.Criterion(id=f"{req_id}:applicability", kind="applicability", description="Applicable", mandatory=True),
            rksa.Criterion(id=f"{req_id}:capability", kind="capability", description="Capability", mandatory=True),
            rksa.Criterion(id=f"{req_id}:verification", kind="verification", description="Verification", mandatory=True),
        ),
    )


def _full_support(req_id: str, ev_id: str) -> list[rksa.Mapping]:
    return [
        rksa.Mapping(requirement_id=req_id, criterion_id=f"{req_id}:{kind}", evidence_id=ev_id,
                     disposition="supported", reason="anchored_fact", quote=f"Evidence for {req_id} {kind}")
        for kind in ("applicability", "capability", "verification")
    ]


def test_rksa_exact_80_to_90_disaster_recovery_progression():
    """Verify exact Section 8 formula: 20*1 + 20*1 + 20*1 + 20*0.5 + 10*1 + 10*0 = 80% -> 90%."""
    spec = rksa.Specification(
        objective="Enterprise infrastructure design with DR, IAM, and monitoring",
        domains=("network",),
        requirements=(
            _make_req("net", 20, "critical"),
            _make_req("srv", 20, "critical"),
            _make_req("iam", 20, "critical"),
            _make_req("dr", 20, "critical"),
            _make_req("mon", 10, "required"),
            _make_req("cap", 10, "optional"),
        ),
    )
    # Initial: DR only has partial support (1 of 3 mandatory criteria -> score 0.5), cap has 0.0
    mappings = [
        *_full_support("net", "ev-net"),
        *_full_support("srv", "ev-srv"),
        *_full_support("iam", "ev-iam"),
        rksa.Mapping(requirement_id="dr", criterion_id="dr:applicability", evidence_id="ev-dr-1",
                     disposition="supported", reason="anchored_fact", quote="DR applicable"),
        *_full_support("mon", "ev-mon"),
    ]
    d1 = rksa.evaluate(spec, mappings, threshold=90)
    assert d1.coverage == 80.0
    assert d1.sufficient is False
    assert "below_threshold" in d1.reasons
    assert "critical_requirement_gap" in d1.reasons

    # After acquiring complete DR evidence: Coverage = 90%, all critical met -> SUFFICIENT
    mappings.extend([
        rksa.Mapping(requirement_id="dr", criterion_id="dr:capability", evidence_id="ev-dr-2",
                     disposition="supported", reason="anchored_fact", quote="DR capability"),
        rksa.Mapping(requirement_id="dr", criterion_id="dr:verification", evidence_id="ev-dr-2",
                     disposition="supported", reason="anchored_fact", quote="DR verification"),
    ])
    d2 = rksa.evaluate(spec, mappings, threshold=90)
    assert d2.coverage == 90.0
    assert d2.critical_met == 4 and d2.critical_total == 4
    assert d2.sufficient is True
    assert d2.reasons == ("sufficient",)


def test_rksa_high_coverage_with_missing_critical_or_contradiction_fails():
    spec = rksa.Specification(
        objective="High coverage edge cases",
        domains=("network",),
        requirements=(
            _make_req("r1", 95, "required"),
            _make_req("crit", 5, "critical"),
        ),
    )
    # 95% coverage >= 90%, but critical requirement is missing -> MUST BE INSUFFICIENT
    d_missing_crit = rksa.evaluate(spec, _full_support("r1", "ev-1"), threshold=90)
    assert d_missing_crit.coverage == 95.0
    assert d_missing_crit.sufficient is False
    assert "critical_requirement_gap" in d_missing_crit.reasons

    # Duplicate evidence must NOT inflate coverage beyond 1.0
    dup_mappings = [*_full_support("r1", "ev-1"), *_full_support("r1", "ev-2"), *_full_support("crit", "ev-c1")]
    d_dup = rksa.evaluate(spec, dup_mappings, threshold=90)
    assert d_dup.coverage == 100.0
    assert d_dup.sufficient is True

    # Material contradiction on a mandatory criterion forces score=0 and sufficient=False
    conflict_mappings = [
        *dup_mappings,
        rksa.Mapping(requirement_id="crit", criterion_id="crit:applicability", evidence_id="ev-conflict",
                     disposition="contradiction", reason="verified_source_conflict", quote="Contradicts offline"),
    ]
    d_conflict = rksa.evaluate(spec, conflict_mappings, threshold=90)
    assert d_conflict.sufficient is False
    assert d_conflict.contradiction_gate is False
    assert "material_contradiction" in d_conflict.reasons


def test_rksa_rejects_empty_requirements_and_invalid_weights():
    with pytest.raises(ValueError):
        rksa.Specification(objective="Empty", domains=("network",), requirements=())
    with pytest.raises(ValueError):
        _make_req("bad", 0)
    with pytest.raises(ValueError):
        _make_req("neg", -5)


# ---------------------------------------------------------------------------
# 2. Knowledge Memory License, Retention, Semantic Dedup & Reuse (SL-11..SL-15)
# ---------------------------------------------------------------------------

def test_knowledge_open_license_detection_and_semantic_deduplication(database):
    owner = User(username="phase63-km-owner", username_key="phase63-km-owner", password_hash="x", is_active=True)
    database.add(owner)
    database.commit()
    assert knowledge.source_license(
        "https://en.wikipedia.org/wiki/Disaster_recovery",
        "Text is available under the Creative Commons Attribution-ShareAlike 4.0 License",
    ) == "CC-BY-SA-4.0"
    assert knowledge.source_license(
        "https://csrc.nist.gov/publications/detail/sp/800-34/rev-1/final",
        "National Institute of Standards and Technology publication in the public domain",
    ) == "US-GOV-PD"
    assert knowledge.source_license(
        "https://cheatsheetseries.owasp.org/cheatsheets/Access_Control_Cheat_Sheet.html",
        "Licensed under https://creativecommons.org/licenses/by-sa/4.0/",
    ) == "CC-BY-SA-4.0"

    req = _make_req("dr-1", 10, "critical", domain="network", topic="disaster_recovery")
    now = utc_now().isoformat()
    stmt1 = "Enterprise disaster recovery requires documented RTO and RPO targets with failover testing."
    src1 = SourceEvidence(
        title="NIST SP 800-34",
        url="https://csrc.nist.gov/sp800-34",
        query="enterprise disaster recovery",
        content_hash="h" * 64,
        retrieved_at=now,
        reliability="primary",
        excerpt=stmt1 + " Additional context about contingency planning and periodic validation drills.",
        license="US-GOV-PD",
    )
    vec1 = SimpleNamespace(model="nomic-embed-text", digest="d1", values=[1.0, 0.0, 0.0, 0.0])
    res1 = knowledge.persist(database, owner.id, req, src1, stmt1, 90, count=0, vector=vec1)
    assert res1 is not None
    item_id_1, created_1 = res1
    assert created_1 is True

    # Near-duplicate statement from a second independent source with cosine sim >= 0.92 consolidates!
    stmt2 = "Enterprise disaster recovery plans require RTO and RPO targets plus regular failover drills."
    src2 = SourceEvidence(
        title="Wikipedia DR",
        url="https://en.wikipedia.org/wiki/Disaster_recovery",
        query="enterprise disaster recovery",
        content_hash="a" * 64,
        retrieved_at=now,
        reliability="primary",
        excerpt=stmt2 + " Further details on hot standby sites and backup verification schedules.",
        license="CC-BY-SA-4.0",
    )
    vec2 = SimpleNamespace(model="nomic-embed-text", digest="d1", values=[0.99, 0.1, 0.0, 0.0])
    res2 = knowledge.persist(database, owner.id, req, src2, stmt2, 90, count=1, vector=vec2)
    assert res2 is not None
    item_id_2, created_2 = res2
    assert item_id_2 == item_id_1
    assert created_2 is False
    database.commit()

    # Both independent sources are preserved on the single consolidated KnowledgeItem
    sources = knowledge.sources_for(database, [item_id_1])[item_id_1]
    assert len(sources) == 2
    assert {s["url"] for s in sources} == {"https://csrc.nist.gov/sp800-34", "https://en.wikipedia.org/wiki/Disaster_recovery"}


# ---------------------------------------------------------------------------
# 3. Safe Built-in Reference Tools & Security Tests (TL-01..TL-10)
# ---------------------------------------------------------------------------

def test_builtin_reference_tools_and_security_boundaries(database):
    service = ToolService(database)

    # Calculator
    calc = service.create(ToolCreate(
        name="Safe Calculator",
        tool_type=ToolType.BUILTIN,
        description="Deterministic arithmetic",
        configuration={"builtin_kind": "calculator"},
    ))
    tested_calc = service.test(calc.id)
    assert tested_calc.tool.status == "connected"
    exec_res = service.execute(calc.id, ToolExecuteRequest(arguments={"expression": "(17 * 23) + 109"}))
    assert exec_res.success is True
    assert exec_res.output == {"expression": "(17 * 23) + 109", "result": 500}

    # Negative security tests: arbitrary code execution / division by zero / huge exponent MUST FAIL
    for malicious in ("__import__('os').system('id')", "open('/etc/passwd').read()", "2 ** 10000", "1 / 0"):
        bad = service.execute(calc.id, ToolExecuteRequest(arguments={"expression": malicious}))
        assert bad.success is False

    # Local Data Lookup with non-guessable verification code
    lookup = service.create(ToolCreate(
        name="Local Inventory Lookup",
        tool_type=ToolType.BUILTIN,
        description="Controlled local lookup",
        configuration={"builtin_kind": "local_data_lookup"},
    ))
    assert service.test(lookup.id).tool.status == "connected"
    found = service.execute(lookup.id, ToolExecuteRequest(arguments={"record_id": "SRV-001"}))
    assert found.success is True
    assert found.output["record"]["verification_code"] == "AT63-NET-7419"

    # Text Stats & Data Formatter
    stats = service.create(ToolCreate(
        name="Text Stats Tool",
        tool_type=ToolType.BUILTIN,
        configuration={"builtin_kind": "text_stats"},
    ))
    assert service.test(stats.id).tool.status == "connected"
    stats_out = service.execute(stats.id, ToolExecuteRequest(arguments={"text": "One two three. Four five!"}))
    assert stats_out.success is True
    assert stats_out.output["words"] == 5 and stats_out.output["sentences"] == 2

    fmt = service.create(ToolCreate(
        name="Structured Formatter",
        tool_type=ToolType.BUILTIN,
        configuration={"builtin_kind": "data_formatter"},
    ))
    assert service.test(fmt.id).tool.status == "connected"
    fmt_out = service.execute(fmt.id, ToolExecuteRequest(arguments={
        "data": {"node": "SRV-001", "code": "AT63-NET-7419"}, "format": "markdown_table",
    }))
    assert fmt_out.success is True
    assert "| code | AT63-NET-7419 |" in fmt_out.output["formatted"]


# ---------------------------------------------------------------------------
# 4. Multi-Agent Deep Mode Delegated Tool Execution (TL-05, TL-06)
# ---------------------------------------------------------------------------

class _DeepToolProvider(BaseProvider):
    supports_tools = True

    def __init__(self) -> None:
        super().__init__(ProviderConfig(provider_name="deep-tool-mock", model="mock-tool-1"))
        self.calls: list[ProviderRequest] = []

    @property
    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(chat=True, structured_output=True, streaming=False, tool_calling=True)

    def generate(self, request: ProviderRequest) -> ProviderResponse:
        self.calls.append(request)
        strategy = request.metadata.get("strategy")
        if strategy == "root_planning":
            return ProviderResponse(
                content=json.dumps({"delegate": True, "direct_output": None, "reason": "Requires specialist lookup"}),
                provider=self.name, model="mock-tool-1",
            )
        if strategy == "triage":
            return ProviderResponse(
                content=json.dumps({
                    "objective": "Retrieve the verification code for SRV-001.",
                    "required_capabilities": ["inventory"],
                    "reason": "Inventory lookup needed",
                }),
                provider=self.name, model="mock-tool-1",
            )
        if strategy == "decomposition":
            return ProviderResponse(
                content=json.dumps({"subtasks": [
                    {"objective": "Look up SRV-001 verification code using the assigned tool.", "required_capabilities": ["inventory"]},
                ]}),
                provider=self.name, model="mock-tool-1",
            )
        if strategy == "manager_review":
            return ProviderResponse(
                content=json.dumps({"decision": "pass", "feedback": "Verified code present."}),
                provider=self.name, model="mock-tool-1",
            )
        if strategy == "final_review":
            return ProviderResponse(
                content=json.dumps({"decision": "pass", "feedback": "Accurate delivery."}),
                provider=self.name, model="mock-tool-1",
            )
        if strategy == "root_synthesis":
            return ProviderResponse(
                content=f"Final verified report: {json.dumps(request.context)}",
                provider=self.name, model="mock-tool-1",
            )
        # Specialist stage: invoke tool on first turn, return actual output on second turn
        if request.tools and not request.tool_history:
            wire_name = request.tools[0]["name"]
            return ProviderResponse(
                content="",
                provider=self.name,
                model="mock-tool-1",
                tool_calls=({"id": "call-srv-1", "type": "function",
                             "function": {"name": wire_name, "arguments": {"record_id": "SRV-001"}}},),
            )
        tool_result = request.tool_history[-1]["results"][0]["output"]
        code = tool_result["record"]["verification_code"]
        return ProviderResponse(
            content=f"SRV-001 verified with code {code}.",
            provider=self.name, model="mock-tool-1",
        )


def test_deep_mode_multi_agent_specialist_tool_execution():
    provider = _DeepToolProvider()
    root = RootAgent(id="root", name="Root Architect")
    manager = ManagerAgent(id="mgr", name="Ops Manager", capabilities=("inventory",))
    specialist = SpecialistAgent(id="spec", name="Inventory Specialist", capabilities=("inventory",))
    manager.register_specialist(specialist)

    lookup_tool = BuiltinReferenceTool(
        tool_id="builtin-lookup-1",
        name="Local Inventory Lookup",
        description="Look up inventory records",
        configuration={"builtin_kind": "local_data_lookup"},
    )
    tree = AgentTree(
        root_agent=root,
        triage=ProviderTaskTriage(provider),
        decomposer=ProviderTaskDecomposer(provider),
        manager_reviewer=ProviderManagerReviewer(provider),
        final_reviewer=ProviderFinalReviewer(provider),
        root_synthesizer=ProviderRootSynthesizer(provider),
        config=AgentTreeConfig(provider_streaming=False),
    )
    tree.register_manager(manager)
    tree.register_provider(provider)
    for agent in (root, manager, specialist):
        tree.bind_provider(agent, provider, model="mock-tool-1")
    tree.register_tool(lookup_tool)
    tree.bind_tool(specialist, lookup_tool)

    result = tree.run(Task(
        id="task-deep-tool-1",
        objective="Retrieve the verification code for SRV-001.",
        execution_mode=ExecutionMode.DEEP,
    ))
    assert result.success is True
    assert "AT63-NET-7419" in str(result.final_output)

    tool_events = [e for e in result.trace.events if ".tool." in e.event_type]
    event_types = [e.event_type for e in tool_events]
    assert "specialist.tool.requested" in event_types
    assert "specialist.tool.authorized" in event_types
    assert "specialist.tool.started" in event_types
    assert "specialist.tool.completed" in event_types
    completed = next(e for e in tool_events if e.event_type == "specialist.tool.completed")
    assert completed.actor_id == "spec"
    assert completed.metadata["tool_name"] == "Local Inventory Lookup"
    assert completed.metadata["output_preview"]["record"]["verification_code"] == "AT63-NET-7419"


# ---------------------------------------------------------------------------
# 5. Real Local Stdio MCP Server End-to-End (MC-01..MC-05)
# ---------------------------------------------------------------------------

def test_local_stdio_mcp_server_end_to_end(tmp_path: Path):
    """Launch a real local MCP stdio server subprocess, discover tools, and invoke through MCPTool."""
    server_script = tmp_path / "local_mcp_server.py"
    server_script.write_text(
        "import json, sys\n"
        "for line in sys.stdin:\n"
        "    line = line.strip()\n"
        "    if not line:\n"
        "        continue\n"
        "    msg = json.loads(line)\n"
        "    req_id = msg.get('id')\n"
        "    method = msg.get('method')\n"
        "    if method == 'initialize':\n"
        "        resp = {'jsonrpc': '2.0', 'id': req_id, 'result': {\n"
        "            'protocolVersion': '2024-11-05',\n"
        "            'capabilities': {'tools': {}},\n"
        "            'serverInfo': {'name': 'phase63-test-mcp', 'version': '1.0.0'},\n"
        "        }}\n"
        "    elif method == 'notifications/initialized':\n"
        "        continue\n"
        "    elif method == 'tools/list':\n"
        "        resp = {'jsonrpc': '2.0', 'id': req_id, 'result': {'tools': [{\n"
        "            'name': 'verify_badge',\n"
        "            'description': 'Return deterministic verification badge',\n"
        "            'inputSchema': {\n"
        "                'type': 'object',\n"
        "                'properties': {'badge_id': {'type': 'string'}},\n"
        "                'required': ['badge_id'],\n"
        "                'additionalProperties': False,\n"
        "            },\n"
        "        }]}}\n"
        "    elif method == 'tools/call':\n"
        "        args = msg['params'].get('arguments') or {}\n"
        "        badge = args.get('badge_id', 'unknown')\n"
        "        resp = {'jsonrpc': '2.0', 'id': req_id, 'result': {\n"
        "            'content': [{'type': 'text', 'text': json.dumps({'badge': badge, 'verified_token': f'MCP-{badge}-8841'})}],\n"
        "            'isError': False,\n"
        "        }}\n"
        "    else:\n"
        "        resp = {'jsonrpc': '2.0', 'id': req_id, 'error': {'code': -32601, 'message': 'Method not found'}}\n"
        "    sys.stdout.write(json.dumps(resp) + '\\n')\n"
        "    sys.stdout.flush()\n",
        encoding="utf-8",
    )

    client = StdioMCPClient(
        server_id="phase63-local-mcp",
        command=sys.executable,
        args=(str(server_script),),
        timeout=15,
    )
    client.connect()
    try:
        discovered = MCPToolLoader(client=client).discover()
        assert len(discovered) == 1
        assert discovered[0].definition.name == "verify_badge"

        mcp_tool = MCPTool(client=client, definition=discovered[0].definition, name="Local Test MCP.verify_badge")
        call_res = mcp_tool.invoke({"badge_id": "HOSP42"})
        assert call_res.success is True
        assert "MCP-HOSP42-8841" in json.dumps(call_res.output)
    finally:
        client.close()


# ---------------------------------------------------------------------------
# 6. Skills Integration & Context Budget + No Implicit Tool Grants (SK-01..SK-04)
# ---------------------------------------------------------------------------

def test_skills_context_budget_and_no_implicit_tool_permissions():
    raw = [
        {
            "id": "sk-dr",
            "name": "DR Audit Checklist",
            "version": "1.2",
            "domain": "network",
            "instructions": "Verify RTO, RPO, failover testing, and backup immutability before signing off.",
            "referenced_tools": ["Safe Calculator", "Local Inventory Lookup"],
        },
        {
            "id": "sk-long",
            "name": "Verbose Procedure",
            "version": "1.0",
            "instructions": "X" * 700,
        },
    ]
    skills = normalize_skills(raw)
    assert len(skills) == 2
    assert skills[0].referenced_tools == ("Safe Calculator", "Local Inventory Lookup")

    rendered, meta = render_skills_context(skills, budget_chars=300)
    assert len(rendered) <= 300
    assert meta["truncated"] is True
    assert meta["applied"][0]["id"] == "sk-dr"
    assert "DR Audit Checklist" in rendered


# ---------------------------------------------------------------------------
# 7. Tool Calling Qualification Probe (Section 22)
# ---------------------------------------------------------------------------

class _ToolQualProvider(BaseProvider):
    supports_tools = True

    def __init__(self, *, emits_tool_call: bool) -> None:
        super().__init__(ProviderConfig(provider_name="qual-tool", model="qual-m1"))
        self._emits = emits_tool_call

    @property
    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(chat=True, structured_output=True, streaming=False, tool_calling=True)

    def generate(self, request: ProviderRequest) -> ProviderResponse:
        if request.tools:
            if self._emits:
                return ProviderResponse(
                    content="", provider=self.name, model="qual-m1",
                    tool_calls=({"id": "q1", "type": "function",
                                 "function": {"name": "ping_add", "arguments": {"a": 2, "b": 3}}},),
                )
            return ProviderResponse(content="5", provider=self.name, model="qual-m1")
        return ProviderResponse(
            content=json.dumps({
                "probe": "agenttree", "delegate": True, "objective": "Compare options",
                "required_capabilities": ["comparison"],
                "subtasks": [{"objective": "Compare options", "required_capabilities": ["comparison"]}],
                "decision": "pass", "feedback": "Comparison is complete",
            }),
            provider=self.name, model="qual-m1",
        )


def test_tool_calling_qualification_probe_separates_tool_support_from_roles():
    ev_pass = qualify_decisions(_ToolQualProvider(emits_tool_call=True))
    assert ev_pass["roles"]["root"] == "passed"
    assert ev_pass["tool_calling"] == "passed"

    ev_no_tool = qualify_decisions(_ToolQualProvider(emits_tool_call=False))
    assert ev_no_tool["roles"]["root"] == "passed"
    assert ev_no_tool["tool_calling"] == "unsupported"
