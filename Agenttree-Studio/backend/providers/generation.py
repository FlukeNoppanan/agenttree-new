"""Construct AgentTree Core generation providers from Studio connections."""

from urllib.parse import urlsplit

from agenttree.providers import (
    BaseProvider,
    CerebrasProvider,
    GeminiProvider,
    GroqProvider,
    OllamaProvider,
    OpenAICompatibleProvider,
    OpenAIProvider,
    OpenRouterProvider,
    ProviderConfig,
)
from ollama import Client as OllamaClient

from backend.services.runtime_policy import CONTROLS, active_policy
from backend.models.provider import ProviderConnection
from backend.providers.http import url_targets_loopback
from backend.providers.ollama import ollama_context_limits


def _official_limit_endpoint(connection):
    host = {"openai": "api.openai.com", "groq": "api.groq.com"}.get(connection.provider_type)
    if host is None:
        return False
    url = urlsplit(connection.base_url or f"https://{host}")
    return url.scheme == "https" and url.hostname == host and url.port in (None, 443)


def _create_generation_provider(
    connection: ProviderConnection,
    model_id: str,
    credential: str | None,
    provider_name: str | None = None,
) -> BaseProvider:
    """Create a public AgentTree provider without placing secrets in its config."""
    config = ProviderConfig(provider_name=provider_name or connection.name, model=model_id)
    policy = active_policy.get() or {}
    timeout = policy.get("transport_seconds", 900)
    if connection.provider_type == "openai":
        return OpenAIProvider(
            config,
            api_key=credential, timeout=timeout,
            base_url=connection.base_url, capture_traffic=_official_limit_endpoint(connection),
        )
    if connection.provider_type == "gemini":
        # Planning and review can take longer than a connection smoke test.
        # The Run's existing deadline/cancellation still bounds execution.
        return GeminiProvider(config, api_key=credential, timeout=timeout)
    if connection.provider_type == "groq":
        return GroqProvider(config, api_key=credential or "", base_url=connection.base_url, timeout=timeout)
    if connection.provider_type == "openrouter":
        return OpenRouterProvider(config, api_key=credential or "", base_url=connection.base_url, timeout=timeout)
    if connection.provider_type == "cerebras":
        return CerebrasProvider(config, api_key=credential or "", base_url=connection.base_url, timeout=timeout)
    if connection.provider_type in {"openai_compatible", "custom_openai"}:
        if not connection.base_url:
            raise ValueError("Custom OpenAI-compatible provider requires a base URL")
        return OpenAICompatibleProvider(
            config, base_url=connection.base_url, api_key=credential,
            streaming=True, timeout=timeout,
        )
    if connection.provider_type == "ollama":
        client_options = {"timeout": policy.get("local_seconds", 1800)}
        if url_targets_loopback(connection.base_url or ""):
            # The Ollama SDK also builds an httpx client that otherwise inherits
            # proxy variables. Bypass them for local servers during verification
            # and generation, while leaving proxy support enabled for remote URLs.
            client_options["trust_env"] = False
        client = OllamaClient(host=connection.base_url, **client_options)
        return OllamaProvider(config, client=client)
    raise ValueError("Unsupported provider type")


def provider_supports_tool_calling(provider_type: str) -> bool:
    """Return the adapter's declared tool-call capability for a Studio type.

    Unknown provider families are conservative: runtime adapters default to
    unsupported unless they explicitly advertise the capability.
    """
    provider = {
        "openai": OpenAIProvider, "gemini": GeminiProvider, "groq": GroqProvider,
        "openrouter": OpenRouterProvider, "cerebras": CerebrasProvider, "ollama": OllamaProvider,
        "openai_compatible": OpenAICompatibleProvider, "custom_openai": OpenAICompatibleProvider,
    }.get(provider_type)
    return provider is not None and provider.supports_tools


def traffic_scope_key(connection, credential):
    """Private process key: same family/endpoint/credential shares traffic.

    Neither plaintext nor this fingerprint is emitted in diagnostics.
    """
    from hashlib import sha256
    group = (active_policy.get() or {}).get("quota_group", 0)
    if group:
        return sha256(f"studio:explicit-quota-group:{group}".encode()).hexdigest()
    endpoint = urlsplit(connection.base_url or "").netloc
    return sha256((connection.provider_type + ":" + endpoint + ":" +
                   (credential or connection.id or connection.name)).encode()).hexdigest()


def traffic_policy(overrides=None):
    from agenttree.providers.traffic import TrafficPolicy
    values = active_policy.get() if overrides is None else overrides
    if values is None:
        return None
    return TrafficPolicy(concurrency=values.get("provider_concurrency", 2), rpm=values.get("provider_rpm", 0),
                         rpd=values.get("provider_rpd", 0), tpm=values.get("provider_tpm", 0), tpd=values.get("provider_tpd", 0),
                         rph=values.get("provider_rph", 0), tph=values.get("provider_tph", 0),
                         uncached_tpm=values.get("uncached_tpm", 0), uncached_tpd=values.get("uncached_tpd", 0),
                         interval_seconds=values.get("provider_interval_ms", 0) / 1000, burst=values.get("burst_capacity", 0),
                         retries=values.get("provider_retries", 2), queue_seconds=values.get("queue_seconds", 45),
                         queue_capacity=values.get("queue_capacity", 256), backoff=values.get("backoff_seconds", 2),
                         max_backoff=values.get("backoff_max", 30), jitter_seconds=values.get("backoff_jitter_ms", 500) / 1000)


def generation_budget(values, context_facts=None):
    from agenttree.providers.token_budget import TokenBudget
    model_metadata = values.get("_model_metadata") or {}
    metadata = model_metadata.get("effective", {})
    return TokenBudget(**metadata, **(context_facts or {}), local_context=values.get("unknown_context_tokens", 32768),
                         local_output=values.get("_active_output_ceiling", values.get("runtime_output_ceiling", 8192)),
                         context_reserve=values.get("context_reserve", 64), stage_output=values.get("_stage_output", {}),
                         local_context_ceiling=values.get("context_ceiling_tokens") or None,
                         local_context_source=values.get("_context_policy_source"),
                         settings_scope=values.get("_context_settings_scope"),
                         settings_control=values.get("_context_settings_control"),
                         discovered_context_ceiling=(values.get("context_ceiling_tokens") or
                             CONTROLS["unknown_context_tokens"].default) if context_facts else None,
                         model_context_source=model_metadata.get("effective_sources", {}).get("context")) if values else None


def govern_generation(provider, connection, credential):
    from agenttree.providers.traffic import governed
    values = active_policy.get() or {}
    scope = traffic_scope_key(connection, credential)
    layers = tuple((scope if name == "aggregate" else (scope, name, provider.config.model) if name == "account" else (scope, name), traffic_policy(limits))
                   for name, limits in values.get("_traffic_layers", ()))
    context_facts = ollama_context_limits(connection.base_url, provider.config.model) if values and connection.provider_type == "ollama" else {}
    budget = generation_budget(values, context_facts)
    headroom = (values.get("auto_headroom")
                if values.get("profile_mode") == 1 and _official_limit_endpoint(connection) else None)
    return governed(provider, key=scope, policy=traffic_policy(), quota_layers=layers,
                    policy_source=values.get("_traffic_sources"), token_budget=budget, headroom=headroom, exact_model=True,
                    transport_limit=values.get("local_seconds" if connection.provider_type == "ollama" else "transport_seconds"))


def create_generation_provider(connection, model_id, credential, provider_name=None):
    return govern_generation(_create_generation_provider(connection, model_id, credential, provider_name),
                             connection, credential)
