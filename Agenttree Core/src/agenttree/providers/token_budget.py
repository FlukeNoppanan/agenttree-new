"""Provider-neutral generation budgets, before admission or transport."""
from dataclasses import dataclass, field, replace
import json
import math

TRUNCATED = frozenset({"length", "max_tokens", "MAX_TOKENS", "max_output_tokens"})

_STAGE_OUTPUT = {
    "triage": 2048, "root_planning": 3072, "decomposition": 4096,
    "manager_review": 3072, "final_review": 4096, "root_synthesis": 4096, "specialist": 8192,
}

_NON_ASCII_TOKENS_PER_CHAR = 1.55


def _estimate_input_tokens(body) -> tuple[int, int]:
    """Estimate input tokens without 3x UTF-8 byte inflation on Thai/CJK text."""
    input_bytes = 0
    ascii_chars = 0
    non_ascii_chars = 0
    for part in body:
        input_bytes += len(part.encode())
        if part.isascii():
            ascii_chars += len(part)
        else:
            part_ascii = sum(1 for ch in part if ord(ch) < 128)
            ascii_chars += part_ascii
            non_ascii_chars += len(part) - part_ascii
    estimated = ascii_chars + math.ceil(non_ascii_chars * _NON_ASCII_TOKENS_PER_CHAR)
    return input_bytes, estimated


@dataclass(frozen=True)
class TokenBudget:
    context: int | None = None
    input_limit: int | None = None
    completion: int | None = None
    local_context: int = 32768
    local_output: int = 8192
    context_reserve: int = 64
    stage_output: dict = field(default_factory=dict)
    local_context_ceiling: int | None = None
    model_context_source: str | None = None
    local_context_source: str | None = None
    allocated_context: int | None = None
    configured_context: int | None = None
    advertised_context: int | None = None
    settings_scope: str | None = None
    settings_control: str | None = None
    discovered_context_ceiling: int | None = None


class TokenBudgetError(ValueError):
    def __init__(self, diagnostic):
        self.diagnostic = diagnostic
        super().__init__("Required input and completion cannot fit the applicable token budget")


def plan(request, policy, quota=0, operation=None):
    # Byte accounting is conservative for byte-based tokenizers. Framing is
    # estimated separately; the provider's observed usage remains authoritative.
    context_json = json.dumps(request.context, default=str, ensure_ascii=False,
                              separators=(",", ":") if request.metadata.get("compact_context") is True else None) if request.context else ""
    body = (request.prompt, request.system_prompt or "", context_json, *(
        json.dumps(value, default=str, ensure_ascii=False) for value in
        (request.tools, request.tool_history, request.response_format) if value
    ))
    input_bytes, text_estimate = _estimate_input_tokens(body)
    input_estimate = text_estimate + policy.context_reserve + 16 * len(request.tool_history)
    split_context = policy.input_limit + policy.completion if policy.input_limit and policy.completion else None
    context = policy.context or split_context or policy.local_context
    if not (policy.context or split_context) and (policy.configured_context or policy.allocated_context):
        context = policy.discovered_context_ceiling or context
    observed = [size for size in (policy.allocated_context, policy.configured_context, policy.advertised_context) if size]
    if observed:
        context = min([context, *observed])
    preferred = policy.stage_output.get(operation, _STAGE_OUTPUT.get(operation, policy.local_output))
    requested = request.max_tokens or min(policy.local_output, preferred)
    if operation in {"manager_review", "final_review"} and request.max_tokens is None and operation not in policy.stage_output:
        requested = min(policy.local_output, preferred + 1024 * (input_estimate // 16384))
    limits = {"context": context - input_estimate, "administrator": policy.local_output}
    if policy.local_context_ceiling:
        limits["administrator_context"] = policy.local_context_ceiling - input_estimate
    if policy.completion:
        limits["model_completion"] = policy.completion
    if quota:
        limits["quota"] = quota - input_estimate
    ceiling = min(limits.values())
    binding = min(limits, key=limits.get)
    if policy.input_limit and input_estimate > policy.input_limit:
        ceiling, binding = 0, "model_input"
    result = min(requested, ceiling)
    if policy.local_context_ceiling and policy.local_context_ceiling - input_estimate < min(requested, 256):
        binding = "administrator_context"
    context_source = (policy.local_context_source or "administrator_context"
                      if policy.local_context_ceiling and policy.local_context_ceiling <= context else
                      policy.model_context_source or ("model_context" if policy.context else
                      "model_input_and_completion" if split_context else "unknown_model_fallback"))
    if observed and (not policy.local_context_ceiling or context < policy.local_context_ceiling):
        if not policy.context or context <= policy.context:
            if context == policy.allocated_context:
                context_source = "ollama_runtime_allocation"
            elif context == policy.configured_context:
                context_source = "ollama_model_configuration"
            elif context == policy.advertised_context:
                context_source = "ollama_advertised_limit"
    effective_limit = min(context, policy.local_context_ceiling or context)
    required_total = input_estimate + requested
    diagnostic = dict(operation=operation or "generation", context_window=policy.context,
                      advertised_context=policy.advertised_context, configured_context=policy.configured_context,
                      allocated_context=policy.allocated_context,
                      context_compacted=bool(request.metadata.get("context_compacted")),
                      local_context=policy.local_context if not (policy.context or split_context) else None,
                      local_context_ceiling=policy.local_context_ceiling,
                      effective_context_limit=effective_limit,
                      context_policy_source=context_source, settings_scope=policy.settings_scope,
                      settings_control=policy.settings_control,
                      model_input_limit=policy.input_limit,
                      model_completion_limit=policy.completion, quota_token_limit=quota or None,
                      input_bytes=input_bytes, estimated_input_tokens=input_estimate, requested_output_tokens=requested,
                      required_total_tokens=required_total,
                      overflow_tokens=max(0, required_total - effective_limit),
                      effective_output_tokens=max(0, result), output_ceiling=max(0, ceiling),
                      limiting_factor=binding, estimate_method="char_weighted_with_framing")
    if result < min(requested, 256):
        raise TokenBudgetError(diagnostic)
    return replace(request, max_tokens=result), diagnostic
