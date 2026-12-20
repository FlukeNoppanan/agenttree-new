"""Gemini model discovery through the Google Generative Language API."""

from typing import Any

import httpx

from backend.providers.base import DiscoveredModel, ProviderAdapter, ProviderDiscoveryError
from backend.providers.http import HttpDiscoveryAdapter
from backend.services.model_presets import token_field

_SPECIALIZED_MODELS = frozenset({
    "models/deep-research-preview-04-2026", "models/deep-research-pro-preview-05-2026",
    "models/deep-research-pro-preview-12-2025", "models/gemini-2.5-computer-use-preview-10-2025",
    "models/gemini-3.1-flash-image-preview", "models/gemini-2.5-flash-image", "models/gemini-3-pro-image-preview",
    "models/gemini-2.5-flash-preview-tts", "models/gemini-2.5-pro-preview-tts",
})

class GeminiAdapter(HttpDiscoveryAdapter, ProviderAdapter):
    provider_label = "Gemini"
    endpoint = "https://generativelanguage.googleapis.com/v1beta/models"

    def __init__(self, client: httpx.Client | None = None) -> None:
        super().__init__(client)

    def discover_models(self, credential: str | None) -> tuple[DiscoveredModel, ...]:
        if not credential:
            raise ProviderDiscoveryError("Gemini requires a configured secret")
        payload = self._get(self.endpoint, params={"key": credential, "pageSize": "1000"})
        raw_models = payload.get("models")
        if not isinstance(raw_models, list):
            raise ProviderDiscoveryError("Gemini returned an invalid model catalog")
        models: list[DiscoveredModel] = []
        for item in raw_models:
            if not isinstance(item, dict) or not isinstance(item.get("name"), str):
                continue
            methods = item.get("supportedGenerationMethods", [])
            if not isinstance(methods, list):
                methods = []
            metadata: dict[str, Any] = {}
            for key in (
                "description", "supportedGenerationMethods",
            ):
                if item.get(key) is not None:
                    metadata[key] = item[key]
            for key in ("inputTokenLimit", "outputTokenLimit"):
                if (limit := token_field(item.get(key))) is not None:
                    metadata[key] = limit
            display_name = item.get("displayName")
            modalities = item.get("outputModalities", item.get("output_modalities"))
            text_output = not isinstance(modalities, list) or not modalities or any(
                isinstance(value, str) and value.casefold() == "text" for value in modalities)
            reason = ("specialized_endpoint" if item["name"] in _SPECIALIZED_MODELS else
                      "no_generate_content" if "generateContent" not in methods else
                      "non_text_output" if not text_output else None)
            if reason:
                metadata["qualification_excluded_reason"] = reason
            models.append(DiscoveredModel(
                model_id=item["name"],
                display_name=display_name if isinstance(display_name, str) else None,
                metadata=metadata,
                generation_candidate=reason is None,
            ))
        return tuple(models)
