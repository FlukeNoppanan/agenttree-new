"""Optional synchronous OpenAIProvider SDK adapter."""

import json
import re
from hashlib import sha256
from typing import Any

from agenttree.providers.base import BaseProvider
from agenttree.providers._adapter import create_client, field, prepare, response, tool_argument_limit, validate_config
from agenttree.providers.exceptions import (
    MalformedProviderResponseError, ProviderConfigurationError, ProviderRuntimeError,
    normalize_provider_error,
)
from agenttree.providers.models import (
    ProviderCapabilities, ProviderConfig, ProviderRequest, ProviderResponse, ProviderUsage,
)
from agenttree.providers.traffic_failure import safe_headers


class OpenAIProvider(BaseProvider):
    """Generate text through an optional SDK; injected clients support offline tests.

    Credentials belong to the SDK client, never ProviderConfig. No model is
    hardcoded. SDK construction does not perform generation or health checks.
    """

    def __init__(
        self, config: ProviderConfig, *, api_key: str | None = None, base_url: str | None = None,
        client: Any = None, timeout: float | None = None, keep_raw_response: bool = False,
        capture_traffic: bool = False,
    ) -> None:
        validate_config(config)
        if not isinstance(keep_raw_response, bool):
            raise ProviderConfigurationError("keep_raw_response must be a bool")
        super().__init__(config)
        if client is None:
            kwargs = {"api_key": api_key} if api_key is not None else {}
            kwargs["max_retries"] = 0
            if timeout is not None:
                kwargs["timeout"] = timeout
            if base_url is not None:
                kwargs["base_url"] = base_url
            client = create_client("openai", "OpenAI", "openai", **kwargs)
        self._client = client
        self._keep_raw = keep_raw_response
        self._capture_traffic = capture_traffic

    supports_tools = True

    @property
    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(tool_calling=self.supports_tools, streaming=False)

    @staticmethod
    def _tool_names(request: ProviderRequest) -> dict[str, str]:
        names = {definition["name"] for definition in request.tools}
        names.update(call["name"] for turn in request.tool_history for call in turn["calls"])
        aliases = {name: name for name in names if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name)}
        occupied = set(aliases.values())
        for name in sorted(names - aliases.keys()):
            digest = sha256(name.encode()).hexdigest()
            alias = f"at_{digest[:48]}"
            suffix = 0
            while alias in occupied:
                suffix += 1
                alias = f"at_{digest[:48]}_{suffix}"
            aliases[name] = alias
            occupied.add(alias)
        return aliases

    @staticmethod
    def _tool_input(prompt: str, request: ProviderRequest, aliases: dict[str, str]) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = [{"role": "user", "content": prompt}]
        for turn in request.tool_history:
            continuation = turn.get("continuation") or {}
            if continuation.get("provider") == "openai":
                items.extend(continuation["reasoning"])
            for call in turn["calls"]:
                items.append({"type": "function_call", "call_id": call["id"], "name": aliases[call["name"]],
                              "arguments": json.dumps(call["arguments"], ensure_ascii=False, allow_nan=False)})
            for result in turn["results"]:
                items.append({"type": "function_call_output", "call_id": result["call_id"],
                              "output": json.dumps({key: result[key] for key in ("success", "output", "error")},
                                                   ensure_ascii=False, allow_nan=False)})
        return items

    @staticmethod
    def _tool_response(raw: Any, request: ProviderRequest, names: dict[str, str]):
        calls = []
        reasoning = []
        encrypted_size = 0
        seen = set()
        for item in field(raw, "output") or ():
            kind = field(item, "type")
            if kind == "function_call":
                call_id, name, arguments = (field(item, key) for key in ("call_id", "name", "arguments"))
                if (not all(isinstance(value, str) and value for value in (call_id, name, arguments))
                        or len(call_id) > 256 or len(name) > 128 or call_id in seen):
                    raise MalformedProviderResponseError("Invalid OpenAI function call")
                name = names.get(name, name)
                if len(arguments.encode("utf-8")) > tool_argument_limit(request, name):
                    raise MalformedProviderResponseError("OpenAI function arguments exceeded size limit")
                seen.add(call_id)
                calls.append({"id": call_id, "function": {"name": name, "arguments": arguments}})
            elif kind == "reasoning":
                encrypted = field(item, "encrypted_content")
                item_id = field(item, "id")
                if not isinstance(encrypted, str) or not encrypted or not isinstance(item_id, str):
                    raise MalformedProviderResponseError("OpenAI tool reasoning cannot be continued")
                encrypted_size += len(encrypted)
                if encrypted_size > 262_144 or len(reasoning) >= 32:
                    raise MalformedProviderResponseError("OpenAI continuation exceeded size limit")
                reasoning.append({"type": "reasoning", "id": item_id, "summary": [],
                                  "encrypted_content": encrypted})
        return tuple(calls), {"provider": "openai", "reasoning": reasoning} if reasoning else None

    def generate(self, request: ProviderRequest) -> ProviderResponse:
        """Translate a generic request and normalize SDK output and failures."""
        model, prompt, temperature, tokens = prepare(self.config, request)
        if request.provider_options or request.response_format is not None or request.timeout is not None:
            raise ProviderConfigurationError("OpenAI adapter does not support these optional request fields")
        kwargs: dict[str, Any] = {"model": model, "input": prompt}
        aliases = self._tool_names(request)
        if request.tools or request.tool_history:
            if request.tool_choice not in (None, "auto", "none", "required"):
                raise ProviderConfigurationError("Unsupported OpenAI tool choice")
            kwargs.update(input=self._tool_input(prompt, request, aliases), store=False,
                          include=["reasoning.encrypted_content"])
            if request.tools:
                kwargs["tools"] = [{**definition, "name": aliases[definition["name"]],
                                    "type": "function", "strict": False}
                                   for definition in request.tools]
                kwargs["tool_choice"] = request.tool_choice or "auto"
        if request.system_prompt is not None:
            kwargs["instructions"] = request.system_prompt
        if temperature is not None:
            kwargs["temperature"] = temperature
        if tokens is not None:
            kwargs["max_output_tokens"] = tokens
        try:
            headers = {}
            if self._capture_traffic:
                kwargs["store"] = False
                envelope = self._client.responses.with_raw_response.create(**kwargs)
                raw, headers = envelope.parse(), safe_headers(envelope.headers)
            else:
                raw = self._client.responses.create(**kwargs)
            if field(raw, "error") is not None or field(raw, "status") in ("failed", "cancelled"):
                raise ProviderRuntimeError("OpenAI returned an unsuccessful response")
            reported = field(raw, "usage")
            usage = None if reported is None else ProviderUsage(
                input_tokens=field(reported, "input_tokens"),
                output_tokens=field(reported, "output_tokens"),
                total_tokens=field(reported, "total_tokens"),
                cached_input_tokens=field(field(reported, "input_tokens_details"), "cached_tokens"),
                reasoning_tokens=field(field(reported, "output_tokens_details"), "reasoning_tokens"),
            )
            reason = field(field(raw, "incomplete_details"), "reason") if field(raw, "status") == "incomplete" else None
            finish = reason if isinstance(reason, str) and reason in {"max_output_tokens", "content_filter"} else None
            if any(field(item, "type") == "function_call" for item in field(raw, "output") or ()):
                if not request.tools or request.tool_choice == "none" or field(raw, "status") == "incomplete":
                    raise MalformedProviderResponseError("OpenAI returned an unexpected or incomplete function call")
                calls, continuation = self._tool_response(raw, request, {alias: name for name, alias in aliases.items()})
                return ProviderResponse(content=field(raw, "output_text") or "", provider=self.name,
                                        model=field(raw, "model") or model, usage=usage,
                                        tool_calls=calls, tool_continuation=continuation,
                                        metadata={"traffic_headers": headers} if headers else {})
            return response(field(raw, "output_text"), field(raw, "model") or model,
                            self.name, usage, request, raw, self._keep_raw, finish_reason=finish, headers=headers)
        except ProviderRuntimeError:
            raise
        except Exception as error:
            normalized = normalize_provider_error(error)
        raise normalized
