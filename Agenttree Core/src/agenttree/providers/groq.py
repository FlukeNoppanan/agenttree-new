"""Groq chat provider."""

from agenttree.providers.compatible import OpenAICompatibleProvider
from agenttree.providers.models import ProviderConfig


class GroqProvider(OpenAICompatibleProvider):
    DEFAULT_BASE_URL = "https://api.groq.com/openai/v1"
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
        return "groq"
