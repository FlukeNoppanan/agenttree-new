"""Transport schemas for existing decisions; strategy validators own semantics."""

from typing import Any


def decision_format(strategy: str, context: dict[str, Any], collaboration: bool = False) -> dict[str, Any] | None:
    text = {"type": "string", "minLength": 1}
    capability = {"type": "string", "minLength": 1}
    scope = context.get("available_manager_capabilities" if strategy == "triage" else "available_specialist_capabilities")
    if isinstance(scope, (tuple, list)) and scope:
        capability = {**capability, "enum": list(scope)}
    labels = {"type": "array", "items": capability}
    if isinstance(scope, (tuple, list)) and not scope:
        labels["maxItems"] = 0
    if strategy == "root_planning":
        from agenttree.core.root import ROOT_DECISION_REASONS
        properties = {"delegate": {"type": "boolean"}, "direct_output": {"type": "string"},
                      "decision_reason": {"type": "string", "enum": sorted(ROOT_DECISION_REASONS)}}
        required = ["delegate"]
    elif strategy == "triage":
        properties = {"objective": text, "required_capabilities": labels, "preferred_manager_ids": {"type":"array", "items":{"type":"string", "enum":[item["id"] for item in context.get("available_managers", [])]}}}
        if context.get("available_managers") and context.get("task", {}).get("metadata", {}).get("reviewed_delivery_route") is True:
            properties["required_manager_ids"] = properties["preferred_manager_ids"]
        required = ["objective", "required_capabilities"]
    elif strategy == "decomposition":
        if context.get("available_specialists") and context.get("task", {}).get("metadata", {}).get("reviewed_delivery_route") is True:
            labels["minItems"] = 1
        properties = {"subtasks": {"type": "array", "items": {
            "type": "object", "properties": {"objective": text, "required_capabilities": labels,
            "depends_on": {"type":"array", "items":{"type":"integer", "minimum":0}},
            "specialist_id": {"type":"string", "enum":[item["id"] for item in context.get("available_specialists", [])]}},
            "required": ["objective", "required_capabilities"]}}}
        required = ["subtasks"]
    elif strategy in {"manager_review", "final_review"}:
        properties = {"decision": {"type": "string", "enum": ["pass", "revise", "fail"]}, "feedback": {"type": "string"}}
        properties["metadata"] = {"type": "object", "properties": {
            "preferred_revision": {"type": "integer", "minimum": 0},
            "deliverable_usable": {"type": "boolean"},
            "target_subtask_ids": {"type": "array", "items": text},
        }}
        if strategy == "final_review" and context.get("manager_review_result", {}).get("metadata", {}).get("review_stage"):
            properties["metadata"]["properties"].update({
                "revision_scope": {"type": "string", "enum": ["root_synthesis", "manager_synthesis", "specialist", "unrecoverable"]},
                "target_manager_ids": {"type": "array", "items": text},
                "partial_delivery_allowed": {"type": "boolean"},
            })
        required = ["decision", "feedback"]
    elif strategy == "manager_synthesis":
        properties = {"kind": {"type": "string", "enum": ["handoff", "deliverable"]},
                      "content": text, "missing_requirements": {"type": "array", "items": text, "maxItems": 24}}
        required = ["kind", "content", "missing_requirements"]
    else:
        return None
    if strategy == "triage" and not context.get("available_managers"):
        properties.pop("preferred_manager_ids", None)
    if strategy == "decomposition" and not context.get("available_specialists"):
        properties["subtasks"]["items"]["properties"].pop("specialist_id", None)
    schema = {"type": "object", "properties": properties, "required": required}
    if collaboration:
        schema = {"anyOf": [schema, {"type": "object", "properties": {
            "collaboration_request": {"type": "object", "properties": {
                "target_manager_id": text, "type": {"type": "string", "enum": ["request", "context", "review_request"]},
                "subject": text, "content": text}, "required": ["target_manager_id", "type", "subject", "content"]}},
            "required": ["collaboration_request"]}]}
    return {"type": "json_schema", "json_schema": {"name": "agenttree_" + strategy, "schema": schema}}
