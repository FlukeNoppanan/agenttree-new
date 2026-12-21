"""Ollama local-server model discovery."""

from functools import lru_cache
import re
from time import monotonic
from typing import Any

import httpx

from backend.providers.base import DiscoveredModel, ProviderAdapter, ProviderDiscoveryError
from backend.providers.http import HttpDiscoveryAdapter, url_targets_loopback


_NON_GENERATION_PATTERNS = (
    "embed",
    "embedding",
    "rerank",
    "bge-",
    "e5-",
    "nomic-embed",
    "mxbai-embed",
    "all-minilm",
    "snowflake-arctic-embed",
)


def is_ollama_generation_candidate(model_id: str, details: dict[str, Any] | None = None) -> bool:
    """Return False for embedding/rerank models that cannot serve text generation."""
    haystacks = [model_id.lower()]
    if isinstance(details, dict):
        family = details.get("family")
        if isinstance(family, str):
            haystacks.append(family.lower())
        families = details.get("families")
        if isinstance(families, list):
            haystacks.extend(str(item).lower() for item in families if isinstance(item, str))
    return not any(token in text for text in haystacks for token in _NON_GENERATION_PATTERNS)


class OllamaAdapter(HttpDiscoveryAdapter, ProviderAdapter):
    provider_label = "Ollama"

    def __init__(self, base_url: str, client: httpx.Client | None = None) -> None:
        super().__init__(client)
        self._base_url = base_url.rstrip("/")
        # Proxy environment variables can redirect localhost traffic away from
        # the Ollama process. Keep environment proxy support for remote hosts.
        self.trust_env = not url_targets_loopback(self._base_url)

    def discover_models(self, credential: str | None) -> tuple[DiscoveredModel, ...]:
        del credential
        payload = self._get(f"{self._base_url}/api/tags")
        raw_models = payload.get("models")
        if not isinstance(raw_models, list):
            raise ProviderDiscoveryError("Ollama returned an invalid model catalog")
        models: list[DiscoveredModel] = []
        for item in raw_models:
            if not isinstance(item, dict) or not isinstance(item.get("name"), str):
                continue
            metadata: dict[str, Any] = {}
            for key in ("modified_at", "size", "digest", "details"):
                if item.get(key) is not None:
                    metadata[key] = item[key]
            models.append(DiscoveredModel(
                model_id=item["name"],
                display_name=item["name"],
                metadata=metadata,
                generation_candidate=is_ollama_generation_candidate(item["name"], item.get("details")),
            ))
        return tuple(models)


def _context_limit(value):
    return value if type(value) is int and 512 <= value <= 1048576 else None


def ollama_context_limits(base_url, model):
    """Read non-secret context facts from one configured Ollama connection."""
    return dict(_ollama_context_snapshot(base_url, model, int(monotonic() // 60)))


@lru_cache(maxsize=128)
def _ollama_context_snapshot(base_url, model, _minute):
    origin = (base_url or "http://localhost:11434").rstrip("/")
    facts = {}
    with httpx.Client(timeout=1.25, follow_redirects=False, trust_env=not url_targets_loopback(origin)) as client:
        try:
            response = client.post(f"{origin}/api/show", json={"model": model})
            response.raise_for_status()
            doc = response.json()
            advertised = [limit for key, value in doc.get("model_info", {}).items()
                          if key.endswith(".context_length") and (limit := _context_limit(value))]
            if advertised:
                facts["advertised_context"] = min(advertised)
            configured = re.search(r"(?m)^\s*num_ctx\s+(\d+)\s*$", doc.get("parameters") or "")
            if configured and (limit := _context_limit(int(configured[1]))):
                facts["configured_context"] = limit
        except (httpx.HTTPError, TypeError, ValueError, AttributeError):
            pass
        try:
            response = client.get(f"{origin}/api/ps")
            response.raise_for_status()
            running = response.json().get("models", [])
            for item in running:
                if item.get("name") == model or item.get("model") == model:
                    if limit := _context_limit(item.get("context_length")):
                        facts["allocated_context"] = limit
                    break
        except (httpx.HTTPError, TypeError, ValueError, AttributeError):
            pass
    return tuple(facts.items())
