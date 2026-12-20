"""Bounded reusable Skills normalization and context-budgeted prompt injection.

Skills provide reusable instructions, procedures, or capability guidance for an Agent.
Skills are strictly advisory context: referencing a Tool inside a Skill NEVER grants
runtime Tool execution permissions.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from backend.core.sanitization import sanitize_value

MAX_SKILL_INSTRUCTIONS_CHARS = 800
MAX_TOTAL_SKILLS_BUDGET_CHARS = 2000
MAX_SKILLS_PER_AGENT = 8


@dataclass(frozen=True)
class AgentSkill:
    id: str
    name: str
    version: str
    instructions: str
    domain: str = "general"
    referenced_tools: tuple[str, ...] = ()


def normalize_skills(raw_skills: Any) -> tuple[AgentSkill, ...]:
    if not isinstance(raw_skills, list):
        return ()
    result: list[AgentSkill] = []
    seen: set[str] = set()
    for index, entry in enumerate(raw_skills[:MAX_SKILLS_PER_AGENT]):
        if isinstance(entry, str):
            text = str(sanitize_value(entry)).strip()
            if not text:
                continue
            skill_id = f"skill-{index + 1}"
            if skill_id in seen:
                continue
            seen.add(skill_id)
            result.append(AgentSkill(
                id=skill_id,
                name=f"Skill {index + 1}",
                version="1.0",
                instructions=text[:MAX_SKILL_INSTRUCTIONS_CHARS],
            ))
        elif isinstance(entry, Mapping):
            name = str(sanitize_value(entry.get("name") or "")).strip()
            instructions = str(sanitize_value(entry.get("instructions") or entry.get("procedure") or "")).strip()
            if not name or not instructions:
                continue
            skill_id = str(sanitize_value(entry.get("id") or f"skill-{index + 1}")).strip()[:64]
            if skill_id in seen:
                continue
            seen.add(skill_id)
            version = str(sanitize_value(entry.get("version") or "1.0")).strip()[:32]
            domain = str(sanitize_value(entry.get("domain") or "general")).strip()[:64]
            refs = entry.get("referenced_tools")
            referenced_tools = tuple(
                str(sanitize_value(item)).strip()[:80]
                for item in (refs if isinstance(refs, list) else ())
                if isinstance(item, str) and item.strip()
            )[:8]
            result.append(AgentSkill(
                id=skill_id,
                name=name[:120],
                version=version,
                instructions=instructions[:MAX_SKILL_INSTRUCTIONS_CHARS],
                domain=domain,
                referenced_tools=referenced_tools,
            ))
    return tuple(result)


def render_skills_context(
    skills: tuple[AgentSkill, ...],
    *,
    budget_chars: int = MAX_TOTAL_SKILLS_BUDGET_CHARS,
) -> tuple[str, dict[str, Any]]:
    """Render bound Skills into a bounded prompt section and return audit metadata."""
    if not skills or budget_chars <= 0:
        return "", {"applied": [], "skipped": [], "budget_chars": budget_chars, "used_chars": 0, "truncated": False}
    header = "Applied Skills (advisory procedures only; do not assume unauthorized tool access):"
    parts = [header]
    used = len(header)
    applied: list[dict[str, Any]] = []
    skipped: list[str] = []
    truncated = False
    for skill in skills:
        block = f"\n- [{skill.name} v{skill.version}]: {skill.instructions}"
        if used + len(block) > budget_chars:
            remaining = budget_chars - used - len(f"\n- [{skill.name} v{skill.version}]: ") - 3
            if remaining >= 40:
                clipped = f"\n- [{skill.name} v{skill.version}]: {skill.instructions[:remaining]}..."
                parts.append(clipped)
                used += len(clipped)
                applied.append({"id": skill.id, "name": skill.name, "version": skill.version, "truncated": True})
                truncated = True
            else:
                skipped.append(skill.id)
                truncated = True
            continue
        parts.append(block)
        used += len(block)
        applied.append({"id": skill.id, "name": skill.name, "version": skill.version, "truncated": False})
    if not applied:
        return "", {"applied": [], "skipped": skipped, "budget_chars": budget_chars, "used_chars": 0, "truncated": True}
    return "".join(parts), {
        "applied": applied,
        "skipped": skipped,
        "budget_chars": budget_chars,
        "used_chars": used,
        "truncated": truncated,
    }
