"""Safe, deterministic built-in reference Tools for AgentTree Studio verification and runtime use."""

from __future__ import annotations

import ast
import json
import operator
import re
from typing import Any, Mapping

from agenttree.tools import BaseTool, ToolRecoveryPolicy, ToolResult
from agenttree.tools.mcp import normalize_mcp_input_schema


_BINARY_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}

DEFAULT_TEST_DATASET: dict[str, dict[str, Any]] = {
    "SRV-001": {
        "id": "SRV-001",
        "name": "Core Hospital Router",
        "tier": "critical",
        "rto_minutes": 15,
        "verification_code": "AT63-NET-7419",
    },
    "SRV-002": {
        "id": "SRV-002",
        "name": "Primary EHR Database",
        "tier": "critical",
        "rto_minutes": 5,
        "verification_code": "AT63-DB-2893",
    },
    "SRV-003": {
        "id": "SRV-003",
        "name": "DR Standby Cluster",
        "tier": "high",
        "rto_minutes": 30,
        "verification_code": "AT63-DR-5504",
    },
}

BUILTIN_SPECS: dict[str, dict[str, Any]] = {
    "calculator": {
        "description": "Safely evaluate a deterministic arithmetic expression (+, -, *, /, //, %, **).",
        "input_schema": {
            "type": "object",
            "properties": {
                "expression": {
                    "type": "string",
                    "description": "Arithmetic expression using numbers and +, -, *, /, //, %, **, parentheses.",
                    "minLength": 1,
                    "maxLength": 200,
                },
            },
            "required": ["expression"],
            "additionalProperties": False,
        },
        "sample_arguments": {"expression": "(125 * 4) + 37"},
    },
    "local_data_lookup": {
        "description": "Look up a record by key from a controlled local verification dataset.",
        "input_schema": {
            "type": "object",
            "properties": {
                "record_id": {
                    "type": "string",
                    "description": "Record identifier to retrieve (e.g. SRV-001, SRV-002, SRV-003).",
                    "minLength": 1,
                    "maxLength": 80,
                },
            },
            "required": ["record_id"],
            "additionalProperties": False,
        },
        "sample_arguments": {"record_id": "SRV-001"},
    },
    "text_stats": {
        "description": "Return deterministic character, word, line, and sentence counts for input text.",
        "input_schema": {
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "description": "Text to analyze.",
                    "minLength": 1,
                    "maxLength": 8000,
                },
            },
            "required": ["text"],
            "additionalProperties": False,
        },
        "sample_arguments": {"text": "AgentTree executes tools reliably. Second sentence here."},
    },
    "data_formatter": {
        "description": "Format validated structured data into json, key_value, or markdown_table output.",
        "input_schema": {
            "type": "object",
            "properties": {
                "data": {
                    "type": "object",
                    "description": "Key-value object to format.",
                },
                "format": {
                    "type": "string",
                    "enum": ["json", "key_value", "markdown_table"],
                    "description": "Target deterministic output format.",
                },
            },
            "required": ["data", "format"],
            "additionalProperties": False,
        },
        "sample_arguments": {"data": {"service": "AgentTree", "status": "verified"}, "format": "markdown_table"},
    },
}


def _safe_eval_node(node: ast.AST, depth: int = 0) -> int | float:
    if depth > 24:
        raise ValueError("Arithmetic expression is too deeply nested")
    if isinstance(node, ast.Expression):
        return _safe_eval_node(node.body, depth + 1)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _UNARY_OPS[type(node.op)](_safe_eval_node(node.operand, depth + 1))
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY_OPS:
        left = _safe_eval_node(node.left, depth + 1)
        right = _safe_eval_node(node.right, depth + 1)
        if isinstance(node.op, ast.Pow) and abs(right) > 100:
            raise ValueError("Exponent exceeds safe limit (100)")
        if isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)) and right == 0:
            raise ValueError("Division by zero")
        return _BINARY_OPS[type(node.op)](left, right)
    raise ValueError("Unsupported arithmetic syntax")


def evaluate_expression(expression: str) -> dict[str, Any]:
    if not isinstance(expression, str) or not expression.strip() or len(expression) > 200:
        raise ValueError("expression must be a non-empty string up to 200 characters")
    try:
        tree = ast.parse(expression.strip(), mode="eval")
    except SyntaxError as error:
        raise ValueError("Invalid arithmetic expression") from error
    value = _safe_eval_node(tree)
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return {"expression": expression.strip(), "result": value}


class BuiltinReferenceTool(BaseTool):
    """Safe deterministic built-in Tool with no shell, network, or arbitrary filesystem access."""

    def __init__(
        self,
        *,
        tool_id: str,
        name: str,
        description: str,
        configuration: Mapping[str, Any],
    ) -> None:
        builtin_kind = str(configuration.get("builtin_kind") or "").strip()
        if builtin_kind not in BUILTIN_SPECS:
            raise ValueError(f"Unsupported built-in tool kind: {builtin_kind!r}")
        spec = BUILTIN_SPECS[builtin_kind]
        self._builtin_kind = builtin_kind
        self._dataset = dict(DEFAULT_TEST_DATASET)
        custom_records = configuration.get("records")
        if isinstance(custom_records, Mapping):
            for key, value in custom_records.items():
                if isinstance(key, str) and isinstance(value, Mapping):
                    self._dataset[key] = dict(value)
        self._input_schema = spec["input_schema"]
        super().__init__(
            tool_id=tool_id,
            name=name,
            description=description or spec["description"],
            input_spec=normalize_mcp_input_schema(self._input_schema),
            metadata={"source": "builtin", "builtin_kind": builtin_kind},
            recovery_policy=ToolRecoveryPolicy.PURE,
        )

    @property
    def builtin_kind(self) -> str:
        return self._builtin_kind

    def invoke(self, arguments: Mapping[str, Any]) -> ToolResult:
        if not isinstance(arguments, Mapping):
            return ToolResult(tool_id=self.id, success=False, error="Arguments must be a mapping",
                              error_type="ToolArgumentValidationError")
        try:
            if self._builtin_kind == "calculator":
                output = evaluate_expression(str(arguments["expression"]))
            elif self._builtin_kind == "local_data_lookup":
                record_id = str(arguments["record_id"]).strip()
                record = self._dataset.get(record_id)
                if record is None:
                    return ToolResult(
                        tool_id=self.id,
                        success=True,
                        output={"found": False, "record_id": record_id, "available_ids": sorted(self._dataset)},
                    )
                output = {"found": True, "record_id": record_id, "record": dict(record)}
            elif self._builtin_kind == "text_stats":
                text = str(arguments["text"])
                words = re.findall(r"\S+", text)
                lines = text.splitlines() or ([text] if text else [])
                sentences = [s for s in re.split(r"[.!?]+", text) if s.strip()]
                output = {
                    "characters": len(text),
                    "characters_no_spaces": len(re.sub(r"\s+", "", text)),
                    "words": len(words),
                    "unique_words": len({w.casefold() for w in words}),
                    "lines": len(lines),
                    "sentences": len(sentences),
                }
            elif self._builtin_kind == "data_formatter":
                data = arguments["data"]
                if not isinstance(data, Mapping):
                    raise ValueError("data must be an object")
                fmt = str(arguments["format"])
                if fmt == "json":
                    formatted = json.dumps(dict(data), ensure_ascii=False, indent=2, sort_keys=True)
                elif fmt == "key_value":
                    formatted = "\n".join(f"{k}: {v}" for k, v in sorted(data.items()))
                elif fmt == "markdown_table":
                    rows = ["| Key | Value |", "| --- | --- |"]
                    rows.extend(f"| {k} | {v} |" for k, v in sorted(data.items()))
                    formatted = "\n".join(rows)
                else:
                    raise ValueError("Unsupported format")
                output = {"format": fmt, "formatted": formatted, "keys": sorted(str(k) for k in data)}
            else:
                raise ValueError("Unsupported built-in tool")
            return ToolResult(tool_id=self.id, success=True, output=output)
        except Exception as error:
            return ToolResult(
                tool_id=self.id,
                success=False,
                error=str(error)[:200],
                error_type="ToolExecutionError",
            )
