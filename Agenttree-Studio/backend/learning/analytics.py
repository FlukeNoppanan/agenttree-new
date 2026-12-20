"""Owner-scoped projections for the Knowledge Center."""

from collections import Counter
from datetime import timezone

from sqlalchemy import String, case, cast, distinct, func, select

from backend.learning.requirements import domain as classify_domain
from backend.learning.store import visible_cases
from backend.models.common import utc_now
from backend.models.experience import ExperienceCase
from backend.models.knowledge import KnowledgeAudit, KnowledgeItem, KnowledgePattern, KnowledgeSource


def workspace_analytics(db, user, now=None):
    now = now or utc_now()
    verified = (KnowledgeItem.status == "active") & (KnowledgeItem.expires_at >= now)
    groups = select(
        KnowledgeItem.domain.label("domain"),
        KnowledgeItem.statement.label("statement"),
        cast(KnowledgeItem.conditions, String).label("conditions"),
        func.max(case((verified, 1), else_=0)).label("verified"),
        func.max(KnowledgeItem.verified_at).label("latest"),
        func.sum(KnowledgeItem.usage_count).label("uses"),
    ).where(KnowledgeItem.owner_id == user.id).group_by(
        KnowledgeItem.domain, KnowledgeItem.statement, cast(KnowledgeItem.conditions, String),
    ).subquery()

    verified_ids = select(KnowledgeItem.id).where(KnowledgeItem.owner_id == user.id, verified)
    source_url = KnowledgeSource.evidence["url"].as_string()
    unique_sources = db.scalar(select(func.count(distinct(source_url))).where(
        KnowledgeSource.knowledge_id.in_(verified_ids),
    ))
    experience_domain = ExperienceCase.requirements["category"].as_string()
    experience_counts = dict(db.execute(visible_cases(user).where(ExperienceCase.archived.is_(False))
        .with_only_columns(experience_domain, func.count()).group_by(experience_domain)).all())
    for stored, objective in db.execute(visible_cases(user).with_only_columns(
        experience_domain, ExperienceCase.requirements["objective"].as_string(),
    ).where(ExperienceCase.archived.is_(False), experience_domain.in_(("document", "general")))):
        if objective and classify_domain(objective) == "rpg_open":
            experience_counts[stored] -= 1
            experience_counts["rpg_open"] = experience_counts.get("rpg_open", 0) + 1
    experience_total = db.scalar(select(func.count()).select_from(visible_cases(user).subquery()))
    readiness = {
        name: {"domain": name, "state": "not_evaluated", "knowledge": count,
               "verified": verified_count, "reuse_count": uses or 0, "latest": latest,
               "experiences": experience_counts.get(name, 0), "topics": [], "gaps": []}
        for name, count, verified_count, uses, latest in db.execute(
            select(groups.c.domain, func.count(), func.sum(groups.c.verified), func.sum(groups.c.uses), func.max(groups.c.latest)).group_by(groups.c.domain)
        )
    }
    for name, topic in db.execute(select(KnowledgeItem.domain, KnowledgeItem.topic).distinct().where(
        KnowledgeItem.owner_id == user.id, verified,
    ).order_by(KnowledgeItem.domain, KnowledgeItem.topic).limit(240)):
        if name in readiness and len(readiness[name]["topics"]) < 12:
            readiness[name]["topics"].append(topic)
    for name, count in experience_counts.items():
        if name and count and name not in readiness:
            readiness[name] = {"domain": name, "state": "not_evaluated", "knowledge": 0, "verified": 0,
                "reuse_count": 0, "latest": None, "experiences": count, "topics": [], "gaps": []}

    domain_sources = dict(db.execute(select(KnowledgeItem.domain, func.count(distinct(source_url)))
        .join(KnowledgeSource, KnowledgeSource.knowledge_id == KnowledgeItem.id)
        .where(KnowledgeItem.owner_id == user.id, verified).group_by(KnowledgeItem.domain)).all())
    experience_dates = db.scalars(visible_cases(user).with_only_columns(ExperienceCase.created_at)
        .order_by(ExperienceCase.created_at.desc(), ExperienceCase.id).limit(501)).all()
    experience_flow = Counter(day.date().isoformat() for day in experience_dates[:500])
    timeline = Counter()
    retention, reuse, search = Counter(), Counter(), Counter()
    observed_retained = set()
    origins = Counter()
    durations = []
    outcomes = Counter()
    external = 0
    sample = list(db.scalars(select(KnowledgeAudit).where(KnowledgeAudit.owner_id == user.id)
        .order_by(KnowledgeAudit.created_at.desc(), KnowledgeAudit.id).limit(201)))
    for audit in reversed(sample[:200]):
        date = audit.created_at
        day = (date if date.tzinfo else date.replace(tzinfo=timezone.utc)).date().isoformat()
        timeline[day] += 1
        session = audit_session(audit)
        origins[session["origin"]] += 1
        if session["queries"]:
            search[day] += 1
        if session["internal_reused"]:
            reuse[day] += 1
        if session["duration_ms"] is not None and session["queries"]:
            durations.append(session["duration_ms"])
        outcomes[session["outcome"]] += 1
        external += int(bool(session["queries"]))
        if session["outcome"] == "review":
            continue
        saved = set(audit.result.get("retained_ids") or ())
        retention[day] += len(saved - observed_retained)
        observed_retained.update(saved)
        for item in (audit.result.get("decision") or {}).get("requirements", []):
            if not isinstance(item, dict) or item.get("score", 1) >= 1:
                continue
            req = next((req for req in audit.result.get("specification", {}).get("requirements", [])
                        if req.get("id") == item.get("requirement_id")), {})
            name, title = req.get("domain"), req.get("title") or req.get("topic")
            if name in readiness and title and title not in readiness[name]["gaps"] and len(readiness[name]["gaps"]) < 6:
                readiness[name]["gaps"].append(title)
    pending = db.scalar(select(func.count()).select_from(KnowledgeItem).where(
        KnowledgeItem.owner_id == user.id, KnowledgeItem.status == "quarantined"))
    for name, row in readiness.items():
        row["sources"] = domain_sources.get(name, 0)
    patterns = db.scalar(select(func.count()).select_from(KnowledgePattern).where(
        KnowledgePattern.owner_id == user.id, KnowledgePattern.facts["status"].as_string() == "supported"))
    days = sorted(set(timeline) | set(experience_flow))
    totals = Counter()
    growth = []
    for day in days:
        added = {"experience": experience_flow[day], "knowledge": retention[day],
                 "reuse": reuse[day], "search": search[day]}
        totals.update(added)
        growth.append({"date": day, **added, "accumulated_knowledge": totals["knowledge"],
                       "accumulated_experiences": totals["experience"]})
    return {
        "experiences": experience_total, "patterns": patterns,
        "origin_distribution": origins, "growth": growth,
        "experience_sample_limited": len(experience_dates) > 500,
        "average_external_session_ms": round(sum(durations) / len(durations)) if durations else None,
        "external_duration_samples": len(durations),
        "verified": sum(domain["verified"] or 0 for domain in readiness.values()),
        "sources": unique_sources,
        "domains": sum(bool(domain["knowledge"]) for domain in readiness.values()),
        "reused": sum(domain["reuse_count"] for domain in readiness.values()),
        "external_sessions": external,
        "pending": pending,
        "sample_limited": len(sample) > 200,
        "sessions": [{"date": day, "count": count} for day, count in sorted(timeline.items())],
        "outcomes": outcomes,
        "readiness": sorted(readiness.values(), key=lambda domain: (-domain["verified"], domain["domain"])),
    }


def audit_session(audit):
    result = audit.result
    specification = result.get("specification") or {}
    decision = result.get("decision") or {}
    requirements = specification.get("requirements") or []
    termination = result.get("termination")
    rejected = result.get("integrity_review") or {}
    outcome = ("review" if rejected else "not_required" if termination == "not_required"
               else "ready" if decision.get("sufficient") is True
               else "blocked" if decision.get("sufficient") is False and requirements
               else "not_evaluated")
    source_keys = set(result.get("used_evidence_ids") or ()) - set(rejected.get("excluded_evidence_ids") or ())
    internal = sum(key.startswith(("knowledge:", "experience:", "pattern:")) for key in source_keys if isinstance(key, str))
    external = sum(key.startswith("source:") for key in source_keys if isinstance(key, str))
    origin = ("mixed" if internal and external else "internal" if internal else "external" if external else "none")
    duration = (result.get("timing_ms") or {}).get("total")
    return {
        "id": audit.id, "origin": origin, "internal_reused": internal, "external_used": external, "created_at": audit.created_at, "domains": specification.get("domains") or [],
        "title": next((row.get("title") or row.get("topic") for row in requirements if row.get("title") or row.get("topic")), None),
        "outcome": outcome,
        "coverage": decision.get("coverage") if outcome in {"ready", "blocked"} else None,
        "sufficient": decision.get("sufficient"),
        "termination": termination,
        "queries": len([item for item in result.get("iterations", []) if item.get("query")]),
        "supported": len({row["evidence_id"] for row in result.get("mappings", [])
                          if row.get("evidence_id") and row.get("disposition") == "supported"
                          and row["evidence_id"] not in rejected.get("excluded_evidence_ids", [])}),
        "retained": len(set(result.get("retained_ids") or ()) - set(rejected.get("quarantined_knowledge_ids") or ())),
        "duration_ms": duration if type(duration) in (int, float) and duration >= 0 else None,
    }
