"""Optional synchronous OllamaProvider SDK adapter."""

from copy import deepcopy
from dataclasses import replace
import json
from typing import Any
from uuid import uuid4

from agenttree.providers.base import BaseProvider
from agenttree.providers._adapter import create_client, field, prepare, response, validate_config
from agenttree.providers.exceptions import ProviderConfigurationError, ProviderRuntimeError, normalize_provider_error
from agenttree.providers.models import ProviderConfig, ProviderRequest, ProviderResponse, ProviderUsage, ProviderCapabilities


class OllamaProvider(BaseProvider):
    """Generate text through an optional SDK; injected clients support offline tests.

    Credentials belong to the SDK client, never ProviderConfig. No model is
    hardcoded. SDK construction does not perform generation or health checks.
    """

    supports_tools = True

    def __init__(
        self, config: ProviderConfig, *, host: str | None = None,
        client: Any = None, keep_raw_response: bool = False,
    ) -> None:
        validate_config(config)
        if not isinstance(keep_raw_response, bool):
            raise ProviderConfigurationError("keep_raw_response must be a bool")
        super().__init__(config)
        if client is None:
            kwargs = {"host": host} if host is not None else {}
            client = create_client("ollama", "Client", "ollama", **kwargs)
        self._client = client
        self._keep_raw = keep_raw_response

    @property
    def provider_type(self) -> str:
        return "ollama"

    @property
    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(chat=True, structured_output=True, streaming=False, tool_calling=self.supports_tools)

    def _chat_with_tools(
        self,
        request: ProviderRequest,
        model: str,
        prompt: str,
        options: dict[str, Any],
        fmt: Any,
    ) -> ProviderResponse:
        if not hasattr(self._client, "chat"):
            raise ProviderConfigurationError("Ollama client does not support chat tool calling")
        messages: list[dict[str, Any]] = []
        if request.system_prompt is not None:
            messages.append({"role": "system", "content": request.system_prompt})
        messages.append({"role": "user", "content": prompt})
        for turn in request.tool_history:
            calls = turn.get("calls", ())
            results = turn.get("results", ())
            assistant_calls = []
            for call in calls:
                args = call.get("arguments", {})
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except ValueError:
                        args = {}
                if not isinstance(args, dict):
                    args = {}
                assistant_calls.append({"function": {"name": call["name"], "arguments": args}})
            messages.append({"role": "assistant", "content": "", "tool_calls": assistant_calls})
            for result in results:
                messages.append({
                    "role": "tool",
                    "content": json.dumps(
                        {"success": result["success"], "output": result["output"], "error": result["error"]},
                        ensure_ascii=False, allow_nan=False,
                    ),
                })
        kwargs: dict[str, Any] = {"model": model, "messages": messages, "stream": False}
        if request.tools:
            kwargs["tools"] = [{"type": "function", "function": deepcopy(item)} for item in request.tools]
        if fmt is not None:
            kwargs["format"] = fmt
            kwargs["think"] = False
        if options:
            kwargs["options"] = options
        try:
            raw = self._client.chat(**kwargs)
            if raw is None or field(raw, "error"):
                raise ProviderRuntimeError("Ollama returned an unsuccessful response")
            input_tokens = field(raw, "prompt_eval_count")
            output_tokens = field(raw, "eval_count")
            usage = ProviderUsage(
                input_tokens=input_tokens if isinstance(input_tokens, int) else None,
                output_tokens=output_tokens if isinstance(output_tokens, int) else None,
            )
            reason = field(raw, "done_reason")
            finish = reason if isinstance(reason, str) and reason in {"stop", "length"} else None
            message = field(raw, "message")
            raw_calls = (field(message, "tool_calls") if message is not None else None) or ()
            if not isinstance(raw_calls, (list, tuple)):
                raw_calls = ()
            calls = []
            for index, item in enumerate(raw_calls):
                if item is None:
                    continue
                fn = field(item, "function")
                fn_name = field(fn, "name") if fn is not None else field(item, "name")
                fn_args = field(fn, "arguments") if fn is not None else field(item, "arguments")
                if not isinstance(fn_name, str) or not fn_name:
                    continue
                if isinstance(fn_args, str):
                    try:
                        fn_args = json.loads(fn_args)
                    except ValueError:
                        pass
                call_id = field(item, "id")
                if not isinstance(call_id, str) or not call_id:
                    call_id = f"ollama_{index}_{uuid4().hex[:8]}"
                calls.append({
                    "id": call_id,
                    "type": "function",
                    "function": {"name": fn_name, "arguments": fn_args if fn_args is not None else {}},
                })
            text = field(message, "content") if message is not None else None
            recovered_meta: dict[str, Any] = {}
            if not calls and request.tools and fmt is None and isinstance(text, str):
                from agenttree.tools.runtime import recover_text_tool_calls

                allowed_names = {
                    str(item.get("name"))
                    for item in request.tools
                    if isinstance(item, dict) and isinstance(item.get("name"), str) and item.get("name")
                }
                recovered = recover_text_tool_calls(text, allowed_names, prefix="ollama_text")
                if recovered:
                    calls = list(recovered)
                    text = ""
                    recovered_meta = {"recovered_text_tool_calls": len(recovered)}
            if calls:
                return ProviderResponse(
                    content=(text or "").strip() if isinstance(text, str) else "",
                    provider=self.name,
                    model=field(raw, "model") or model,
                    usage=usage,
                    finish_reason=finish,
                    tool_calls=tuple(calls),
                    metadata=recovered_meta,
                )
            return response(text, field(raw, "model") or model, self.name, usage,
                            request, raw, self._keep_raw, finish_reason=finish)
        except ProviderRuntimeError:
            raise
        except Exception as error:
            normalized = normalize_provider_error(error)
        raise normalized

    def generate(self, request: ProviderRequest) -> ProviderResponse:
        """Translate a generic request and normalize SDK output and failures."""
        model, prompt, temperature, tokens = prepare(self.config, request)
        if request.provider_options or request.timeout is not None:
            raise ProviderConfigurationError("Ollama adapter does not support these optional request fields")
        fmt: Any = None
        if request.response_format is not None:
            if not isinstance(request.response_format, dict):
                raise ProviderConfigurationError("Structured response format must be an object")
            if request.response_format.get("type") == "json_object":
                fmt = "json"
            elif request.response_format.get("type") == "json_schema":
                specification = request.response_format.get("json_schema")
                schema = specification.get("schema") if isinstance(specification, dict) else None
                if not isinstance(schema, dict):
                    raise ProviderConfigurationError("Structured output requires a JSON schema object")
                fmt = schema
            else:
                raise ProviderConfigurationError("Unsupported structured response format")
        options: dict[str, Any] = {}
        if temperature is not None:
            options["temperature"] = temperature
        if tokens is not None:
            options["num_predict"] = tokens
        if request.tools or request.tool_history:
            return self._chat_with_tools(request, model, prompt, options, fmt)
        kwargs: dict[str, Any] = {"model": model, "prompt": prompt, "stream": False}
        if fmt is not None:
            kwargs["format"] = fmt
            # Control decisions contain no private reasoning. Keep thinking out
            # of the answer channel and its output budget, consistently across models.
            kwargs["think"] = False
        if request.system_prompt is not None:
            kwargs["system"] = request.system_prompt
        if options:
            kwargs["options"] = options
        try:
            raw = self._client.generate(**kwargs)
            if raw is None or field(raw, "error"):
                raise ProviderRuntimeError("Ollama returned an unsuccessful response")
            input_tokens = field(raw, "prompt_eval_count")
            output_tokens = field(raw, "eval_count")
            usage = ProviderUsage(
                input_tokens=input_tokens if isinstance(input_tokens, int) else None,
                output_tokens=output_tokens if isinstance(output_tokens, int) else None,
            )
            reason = field(raw, "done_reason")
            normalized = response(field(raw, "response"), field(raw, "model") or model,
                                  self.name, usage, request, raw, self._keep_raw,
                                  finish_reason=reason if isinstance(reason, str) and reason in {"stop", "length"} else None)
            timings = {}
            for source, target in (("load_duration", "model_load_ms"), ("prompt_eval_duration", "prompt_eval_ms"),
                                   ("eval_duration", "generation_ms"), ("total_duration", "provider_total_ms")):
                value = field(raw, source)
                if type(value) is int and 0 <= value <= 86_400_000_000_000:
                    timings[target] = round(value / 1e6, 3)
            return replace(normalized, metadata={**normalized.metadata, "provider_timings": timings}) if timings else normalized
        except ProviderRuntimeError:
            raise
        except Exception as error:
            normalized = normalize_provider_error(error)
        raise normalized
