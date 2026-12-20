"""Reject exact restatements of the objective or the input envelope."""

import json
import re
import ast
import operator
from fractions import Fraction
from unicodedata import normalize


def _text(value):
    return " ".join(normalize("NFKC", value).strip().strip('`"\'“”‘’').casefold().split())


_FAILURE_CLAIM = re.compile(
    r"\b(?:this|the\s+(?:current|overall|actual)|agenttree(?:'s)?)\s+(?:run|execution)\s+"
    r"(?:(?:has|was|is|ultimately)\s+)*(?:failed|unsuccessful)\b"
    r"|\b(?:final|runtime|execution|run)\s+status\b[^\n.!?]{0,80}[:=]\s*failed\b"
    r"|(?:การรัน|การดำเนินงาน)(?:นี้|ทั้งหมด)\s*(?:ล้มเหลว|ไม่สำเร็จ)",
    re.IGNORECASE | re.MULTILINE,
)


def claims_runtime_failure(output: str) -> bool:
    """Identify explicit overall run claims while leaving scoped findings intact."""
    prose = re.sub(r"(?ms)^\s*(?:```|~~~).*?^\s*(?:```|~~~)[^\n]*", "", output)
    prose = re.sub(r"(?m)^\s*>[^\n]*", "", prose).replace("`", "").replace("**", "")
    return bool(_FAILURE_CLAIM.search(prose) or re.match(r"\s*status\s*[:=]\s*failed\b", prose, re.I))


def deliverable(output, task):
    if not isinstance(output, str) or not output.strip():
        return False
    originals = {_text(task.objective)}
    originals.update(_text(value) for key in ("input", "current_request")
                     if isinstance(value := task.context.data.get(key), str) and value.strip())
    if _text(output) in originals:
        return False
    try:
        value = json.loads(output.strip().removeprefix("```json").removesuffix("```").strip())
    except (ValueError, RecursionError):
        return True
    if isinstance(value, str):
        return bool(value.strip()) and _text(value) not in originals
    if value is None or value == [] or value == {}:
        return False
    if isinstance(value, dict):
        if value == task.context.data:
            return False
        if set(value) <= {"objective", "current_request", "input", "prompt", "request", "conversation", "attached_documents"}:
            return not any(isinstance(value.get(key), str) and _text(value[key]) in originals
                           for key in ("objective", "current_request", "input", "prompt", "request"))
    return True


_JSON_KEYS = re.compile(
    r"\b(?:return|provide|output)\s+(?:a\s+)?(?:final\s+)?JSON\s+object\s+with\s+exactly\s+keys\s+"
    r"([A-Za-z_][\w-]*(?:(?:\s*,\s*(?:and\s+)?|\s+and\s+)[A-Za-z_][\w-]*)*)",
    re.I,
)
_NUMERIC_ONLY = re.compile(r"\b(?:answer|respond|return)\s+(?:with\s+)?(?:just\s+|only\s+)(?:the\s+)?(?:number|numeric\s+result|integer)\b", re.I)
_EXPRESSION = re.compile(r"\b(?:calculate|what\s+is|evaluate|compute)\s+([\d.()+*/\s-]{3,80})(?=[?!.\n]|\s+answer\b|$)", re.I)
_ARITHMETIC = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}


def _arithmetic_value(expression):
    """Evaluate only bounded, explicit arithmetic. Never evaluate Python code."""
    def evaluate(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return Fraction(str(node.value))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            value = evaluate(node.operand)
            return -value if isinstance(node.op, ast.USub) else value
        if isinstance(node, ast.BinOp) and type(node.op) in _ARITHMETIC:
            return _ARITHMETIC[type(node.op)](evaluate(node.left), evaluate(node.right))
        raise ValueError("Arithmetic expression contains an unsupported operation")
    parsed = ast.parse(expression.strip().rstrip("."), mode="eval")
    if sum(1 for _ in ast.walk(parsed)) > 32:
        raise ValueError("Arithmetic expression is too complex")
    return evaluate(parsed.body)


def deterministic_acceptance_issues(task, output):
    """Verify only explicit, machine-checkable output constraints.

    Unrecognized or ambiguous natural-language tasks remain with the reviewer.
    """
    if not isinstance(output, str):
        return []
    request = task.context.data.get("current_request")
    if not isinstance(request, str) and set(task.context.data) == {"input"}:
        request = task.context.data.get("input")
    if not isinstance(request, str):
        request = task.objective
    issues = []
    from agenttree.tools.runtime import _active_tool_session
    session = _active_tool_session.get()
    if session is not None and session.missing_required_tools():
        names = sorted(session.registry.get(tool_id).name for tool_id in session.missing_required_tools())
        issues.append("Required tools lack successful invocation evidence: " + ", ".join(names) + ".")
    match = _JSON_KEYS.search(request)
    if match:
        keys = set(re.split(r"\s*,\s*(?:and\s+)?|\s+and\s+", match.group(1), flags=re.I))
        candidate = output.strip()
        if candidate.startswith("```") and candidate.endswith("```"):
            candidate = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", candidate, flags=re.I)
        try:
            decoded = json.loads(candidate)
        except (ValueError, RecursionError):
            decoded = None
        if not isinstance(decoded, dict) or set(decoded) != keys:
            issues.append(f"Return a valid JSON object with exactly these keys: {', '.join(sorted(keys))}.")
    if _NUMERIC_ONLY.search(request):
        expressions = _EXPRESSION.findall(request)
        if len(expressions) == 1 and any(op in expressions[0] for op in ("+", "-", "*", "/")):
            try:
                expected = _arithmetic_value(expressions[0])
            except (ValueError, SyntaxError, ZeroDivisionError, OverflowError):
                return issues
            try:
                actual = Fraction(output.strip())
            except (ValueError, ZeroDivisionError, OverflowError):
                actual = None
            if actual != expected:
                issues.append("The numeric-only result does not match the independently evaluated arithmetic expression.")
    return issues
