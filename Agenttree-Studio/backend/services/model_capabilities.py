"""Shared role gating for readiness and runtime; qualification is evidence."""
import json

# Reserved identifier used by Studio's historical HTTP QA adapter.
RESERVED_TEST_MODELS = frozenset({"fixture-token-adapter"})

ROLE_CHECKS = {
    "root": ("structured_output", "root_planning", "triage", "final_review"),
    "manager": ("structured_output", "decomposition", "manager_review"),
    "specialist": (),
}


def supports_agent_role(model, role: str) -> bool:
    if getattr(model, "model_id", None) in RESERVED_TEST_MODELS or role not in ROLE_CHECKS or not (model.is_available and model.generation_candidate
                                      and model.qualification_status in {"qualified", "limited"}):
        return False
    try:
        metadata = json.loads(model.metadata_json or "{}")
    except (TypeError, ValueError):
        return False
    evidence = metadata.get("agenttree_qualification") if isinstance(metadata, dict) else None
    # Legacy successful text-generation checks certify only Specialist output.
    if evidence is None:
        return role == "specialist"
    if not isinstance(evidence, dict) or evidence.get("version") != 1 or evidence.get("generation") != "passed":
        return False
    checks = evidence.get("checks")
    return isinstance(checks, dict) and all(
        isinstance(checks.get(name), dict) and checks[name].get("status") == "passed"
        for name in ROLE_CHECKS[role]
    )


def model_disallows_tools(model) -> bool:
    """An explicit negative catalog flag is meaningful; absent evidence is unknown."""
    try:
        metadata = json.loads(model.metadata_json or "{}")
    except (TypeError, ValueError):
        return False
    capabilities = metadata.get("capabilities") if isinstance(metadata, dict) else None
    return isinstance(capabilities, dict) and any(
        capabilities.get(key) is False for key in ("function_calling", "tool_calling", "tools")
    )
