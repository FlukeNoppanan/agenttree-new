"""Shared role gating for readiness and runtime; qualification is evidence."""
import json
import re

# Reserved identifier used by Studio's historical HTTP QA adapter.
RESERVED_TEST_MODELS = frozenset({"fixture-token-adapter"})

LOCAL_PROVIDER_TYPES = frozenset({"ollama"})
_PARAM_SIZE_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([kmbKMB])\s*$")
_PARAM_MULTIPLIER = {"k": 1_000, "m": 1_000_000, "b": 1_000_000_000}

ROLE_CHECKS = {
    "root": ("structured_output", "root_planning", "triage", "final_review"),
    "manager": ("structured_output", "decomposition", "manager_review"),
    "specialist": (),
}


def ollama_model_footprint(metadata_json: str | None) -> int:
    """Return an approximate memory/parameter footprint for an Ollama model (0 if unknown)."""
    try:
        meta = json.loads(metadata_json or "{}")
    except (TypeError, ValueError):
        return 0
    if not isinstance(meta, dict):
        return 0
    size = meta.get("size")
    if isinstance(size, int) and not isinstance(size, bool) and size > 0:
        return size
    details = meta.get("details")
    if isinstance(details, dict):
        raw = details.get("parameter_size")
        if isinstance(raw, str):
            match = _PARAM_SIZE_RE.match(raw)
            if match:
                return int(float(match.group(1)) * _PARAM_MULTIPLIER[match.group(2).lower()])
    return 0


def ollama_vram_guard_allows(primary_footprint: int, candidate_footprint: int, *, mode: int) -> bool:
    """Prevent small local Ollama models from failing over to significantly larger models."""
    if primary_footprint <= 0 or candidate_footprint <= 0 or mode == 2:
        return True
    return candidate_footprint <= int(primary_footprint * 1.25)


def cross_connection_residency_allows(
    primary_provider_type: str,
    candidate_provider_type: str,
    *,
    allow_local_to_cloud: bool = False,
) -> bool:
    """Enforce data-residency boundaries during cross-connection failover.

    Local (Ollama) traffic never spills to cloud providers automatically unless
    explicitly authorized by the administrator/agent configuration.
    """
    primary_local = primary_provider_type in LOCAL_PROVIDER_TYPES
    candidate_local = candidate_provider_type in LOCAL_PROVIDER_TYPES
    if primary_local and not candidate_local:
        return bool(allow_local_to_cloud)
    return True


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
