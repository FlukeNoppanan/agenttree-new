"""Bound optional historical detail in the planning request on budget pressure."""

from dataclasses import replace


def compact_planning_request(request):
    """Keep the full current request, attachments, and prior user instructions."""
    task = request.context.get("task")
    data = task.get("context") if isinstance(task, dict) else None
    history = data.get("conversation") if isinstance(data, dict) else None
    if not isinstance(history, list):
        return request, 0
    reduced = []
    changes = 0
    seen = set()
    for item in reversed(history):
        if not isinstance(item, dict) or item.get("role") != "assistant" or not isinstance(item.get("content"), str):
            reduced.append(item)
            continue
        content = item["content"]
        if content in seen:
            changes += 1
            continue
        seen.add(content)
        if len(content.encode()) > 480:
            content = content.encode()[:480].decode(errors="ignore")
            reduced.append({**item, "content": content + "\n[Historical assistant reply shortened]"})
            changes += 1
        else:
            reduced.append(item)
    if not changes:
        return request, 0
    return replace(request, context={**request.context,
        "task": {**task, "context": {**data, "conversation": list(reversed(reduced))}}},
        metadata={**request.metadata, "context_compacted": True}), changes
