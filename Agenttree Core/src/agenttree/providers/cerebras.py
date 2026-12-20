"""Cerebras chat provider."""

from agenttree.providers.compatible import OpenAICompatibleProvider
from dataclasses import replace
from agenttree.providers.models import ProviderConfig


class CerebrasProvider(OpenAICompatibleProvider):
    DEFAULT_BASE_URL = "https://api.cerebras.ai/v1"
    _allowed_options = frozenset({"top_p", "stop", "seed"})
    _completion_parameter = "max_completion_tokens"

    def __init__(self, config: ProviderConfig, *, api_key: str,
                 timeout: float = 15, model_cache_ttl: float = 300,
                 base_url: str | None = None) -> None:
        super().__init__(config, base_url=self.DEFAULT_BASE_URL if base_url is None else base_url,
                         api_key=api_key, timeout=timeout, model_cache_ttl=model_cache_ttl,
                         streaming=True)

    @property
    def provider_type(self) -> str:
        return "cerebras"

    @property
    def capabilities(self):
        return replace(super().capabilities, structured_output=True)

    def _chat_payload(self, request):
        model, payload = super()._chat_payload(request)
        # Keep Tool turns separate from constrained response formatting.
        if payload.get("tools"):
            payload.pop("response_format", None)
            return model, payload
        response_format = payload.get("response_format") or {}
        if model.lower().startswith("qwen") and "disable_reasoning" not in payload:
            # Qwen-3 reasoning models on Cerebras spend max_completion_tokens on hidden
            # message.reasoning before emitting message.content (both structured JSON and
            # streaming Specialist turns). Emit final output directly unless explicitly overridden.
            payload["disable_reasoning"] = True
        spec = response_format.get("json_schema") or {}
        schema = spec.get("schema") or {}
        if str(spec.get("name", "")).startswith("agenttree_") and schema.get("type") == "object":
            def constrain(node):
                if isinstance(node, list):
                    return [constrain(item) for item in node]
                if not isinstance(node, dict):
                    return node
                result = {key: constrain(value) for key, value in node.items()
                          if key not in {"minLength", "maxLength", "minItems", "maxItems"}}
                if result.get("type") == "object":
                    result["additionalProperties"] = False
                return result
            spec["schema"] = constrain(schema)
            spec["strict"] = True
        return model, payload
