"""Offline specifications and local defaults. Discovery cannot assert account quotas."""
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache

SCHEMA_VERSION = 2
VERIFIED = date(2026, 11, 26)
MAX_AGE = timedelta(days=120)


@dataclass(frozen=True)
class Specification:
    provider: str
    model: str
    source: str
    aliases: tuple = ()
    revision: str | None = None
    context: int | None = None
    input_limit: int | None = None
    completion: int | None = None
    reasoning: bool | None = None
    reasoning_accounting: str | None = None
    structured: bool | None = None
    tools: bool | None = None
    streaming: bool | None = None
    parameters: tuple = ()
    lifecycle: str = "active"
    retire_at: str | None = None
    published_tiers: tuple = ()
    architect_initial: int = 4096
    minimum_published_context: int | None = None
    context_by_tier: tuple = ()


_GROQ = "https://console.groq.com/docs/models"
_CEREBRAS = "https://inference-docs.cerebras.ai/models/overview"
_OPENAI = "https://developers.openai.com/api/docs/models/"
_GROQ_FREE = (("Free", "organization_model", "rpm", 30), ("Free", "organization_model", "rpd", 1000),
              ("Free", "organization_model", "tpm", 8000), ("Free", "organization_model", "tpd", 200000))
_REGISTRY = (
    Specification("cerebras", "qwen-3.8-27b", _CEREBRAS, minimum_published_context=64000,
                  context_by_tier=(("Free Trial", "64k"), ("Pay as You Go", "128k")),
                  parameters=("max_completion_tokens",), architect_initial=6144),
    Specification("cerebras", "gpt-oss-120b", _CEREBRAS, reasoning=True,
                  reasoning_accounting="completion", parameters=("max_completion_tokens",), architect_initial=6144,
                  minimum_published_context=65000, context_by_tier=(("Free Trial", "65k"), ("Pay as You Go", "131k"))),
    Specification("cerebras", "zai-glm-4.7", "https://inference-docs.cerebras.ai/resources/glm-47-migration",
                  context=131072, completion=40000, reasoning=True, reasoning_accounting="completion",
                  parameters=("max_completion_tokens",), architect_initial=6144),
    Specification("groq", "qwen/qwen3.8-27b", _GROQ, context=131072, completion=16384,
                  published_tiers=(*_GROQ_FREE, ("Developer", "plan_model", "rpm", 1000),
                                   ("Developer", "plan_model", "tpm", 250000))),
    Specification("groq", "openai/gpt-oss-120b", _GROQ, context=131072, completion=65536, reasoning=True,
                  architect_initial=4096, published_tiers=(*_GROQ_FREE, ("Developer", "plan_model", "rpm", 1000),
                                                            ("Developer", "plan_model", "tpm", 250000))),
    Specification("gemini", "gemini-2.5-flash", "https://ai.google.dev/gemini-api/docs/models/gemini-2.5-flash",
                  aliases=("models/gemini-2.5-flash",), input_limit=1048576, completion=65536, reasoning=True,
                  reasoning_accounting="completion", structured=True, tools=True, streaming=True,
                  parameters=("maxOutputTokens",), lifecycle="deprecated", retire_at="2026-12-01", architect_initial=6144),
    Specification("gemini", "gemini-3.5-flash-lite", "https://ai.google.dev/gemini-api/docs/models/gemini-3.5-flash-lite",
                  aliases=("models/gemini-3.5-flash-lite",), input_limit=1048576, completion=65536,
                  reasoning=True, reasoning_accounting="completion", structured=True, tools=True, streaming=True,
                  parameters=("maxOutputTokens",)),
    Specification("openai", "gpt-5-mini", _OPENAI + "gpt-5-mini", aliases=("gpt-5-mini-2025-08-07",),
                  revision="2025-08-07", context=400000, completion=128000, reasoning=True,
                  reasoning_accounting="completion", structured=True, tools=True, streaming=True,
                  parameters=("max_output_tokens",), lifecycle="deprecated", retire_at="2026-12-11", architect_initial=6144),
    Specification("openai", "gpt-4.1-mini", _OPENAI + "gpt-4.1-mini", aliases=("gpt-4.1-mini-2025-04-14",),
                  revision="2025-04-14", context=1047576, completion=32768, structured=True, tools=True,
                  streaming=True, parameters=("max_output_tokens",), lifecycle="deprecated", retire_at="2027-01-14"),
)

_FAMILY_LOCAL = {
    "cerebras": (12, 1, 500), "groq": (16, 1, 400), "gemini": (12, 1, 500),
    "openai": (24, 2, 250), "openrouter": (12, 1, 500), "ollama": (0, 1, 0),
    "openai_compatible": (12, 1, 500),
}


@lru_cache(maxsize=512)
def specification(provider, model):
    return next((item for item in _REGISTRY if item.provider == provider and
                 (model == item.model or model in item.aliases)), None)


def local_defaults(provider, model):
    rpm, concurrency, interval = _FAMILY_LOCAL.get(provider, (12, 1, 500))
    spec = specification(provider, model)
    defaults = {"provider_rpm": rpm, "provider_concurrency": concurrency, "provider_interval_ms": interval,
            "output_tokens": spec.architect_initial if spec else 4096,
            "unknown_context_tokens": 32768 if provider != "ollama" else 16384,
            "queue_capacity":64 if provider != "ollama" else 16,
            **({"queue_seconds": 300} if provider == "ollama" else {}),
            **({"burst_capacity":2 if concurrency > 1 else 1} if rpm else {})}
    if spec and provider == "groq" and spec.published_tiers:
        defaults.update(provider_tpm=6800, provider_rpd=850, provider_tpd=170000)
    return defaults


def token_field(value):
    return value if type(value) is int and 0 < value <= 100_000_000 else None


def discovery_limits(provider, payload):
    if provider == "gemini":
        return {"input_limit": token_field(payload.get("inputTokenLimit")),
                "completion": token_field(payload.get("outputTokenLimit"))}
    if provider in {"openrouter", "openai_compatible", "groq", "cerebras", "openai"}:
        return {"context": token_field(payload.get("reported_context_window")),
                "input_limit": token_field(payload.get("reported_input_limit")),
                "completion": token_field(payload.get("reported_completion_limit"))}
    return {}


def model_metadata(provider, model_id, payload=None, discovered_at=None, *, now=None, account=None):
    now = now or datetime.now(timezone.utc)
    spec = specification(provider, model_id)
    bundled = asdict(spec) if spec else {}
    retired = bool(spec and spec.retire_at and spec.retire_at <= now.date().isoformat())
    if retired:
        bundled["lifecycle"] = "retired"
    candidate = discovery_limits(provider, payload or {}) if discovered_at else {}
    observed = {key: value for key, value in candidate.items() if value is not None}
    if discovered_at and discovered_at.tzinfo is None:
        discovered_at = discovered_at.replace(tzinfo=timezone.utc)
    recent = bool(discovered_at and timedelta(0) <= now - discovered_at <= MAX_AGE)
    # Discovery can tighten a bundled limit. Expired discovery remains visible,
    # while an expired registry is historical and cannot expand local bounds.
    effective, sources = {}, {}
    account = account or {}
    for key in ("context", "input_limit", "completion"):
        bounds = [(value, source) for value, source in (
            (bundled.get(key) if not retired and now.date() - VERIFIED <= MAX_AGE else None, "official_specification"),
            (observed.get(key) if recent else None, "provider_catalog"),
            (account.get(key), "administrator_account"),
        ) if value]
        if bounds:
            effective[key], sources[key] = min(bounds)
    if "context" not in effective and spec and spec.minimum_published_context and not retired and now.date() - VERIFIED <= MAX_AGE:
        effective["context"] = spec.minimum_published_context
        sources["context"] = "published_tier_floor"
    return {"schema_version": SCHEMA_VERSION, "verified_at": VERIFIED.isoformat() if spec else None,
            "bundled": bundled or None, "bundled_stale": bool(spec and now.date() - VERIFIED > MAX_AGE),
            "discovery": observed, "discovered_at": discovered_at.isoformat() if discovered_at else None,
            "discovery_stale": bool(discovered_at and not recent), "effective": effective,
            "effective_sources": sources, "account_quota": account.get("quota") or None,
            "account_limits": {key:value for key,value in account.items() if key != "quota"},
            "recommended": local_defaults(provider, model_id)}
