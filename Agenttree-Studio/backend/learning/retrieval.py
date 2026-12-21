"""Rank authorized historical cases, then determine what the brief still needs."""

from dataclasses import dataclass, field
from datetime import datetime, timezone
import re

from sqlalchemy import select

from backend.learning.contracts import CaseMatch, Requirements
from backend.learning.requirements import CAPACITY_GAP, TOPICS, domain, facets
from backend.learning.semantic_index import cosine_scores
from backend.learning.store import outcomes, ranking_outcomes, visible_cases
from backend.models.experience import ExperienceCase
from backend.models.tree import AgentConfig
from backend.services.model_capabilities import RESERVED_TEST_MODELS

_GENERIC = frozenset("a an the of and for to with that in on by from ai agent agents team teams design create "
                     "build root manager specialist review planning collaboration coordinate support supporting".split())
_OFFLINE = ("offline", "no external", "without internet", "ออฟไลน์", "ห้ามใช้อินเทอร์เน็ต", "ห้ามส่งข้อมูลภายนอก")
_SELECTION_LIMIT = 2
PARTIAL_THRESHOLD = .33
PARTIAL_FACET_THRESHOLD = .29


def tokens(text: str) -> set[str]:
    folded = text.casefold()
    words = re.findall(r"[a-z0-9]+", folded)
    thai = re.findall(r"[ก-๙]+", folded)
    return set(words) | {word[i:i+3] for word in thai for i in range(max(1, len(word)-2))}


def _intent_tokens(text: str) -> set[str]:
    return {word for word in tokens(text) - _GENERIC if len(word) >= 2 and not word.isdecimal()}


def _overlap(left, right):
    return len(left & right) / max(1, len(left | right))


def embedding_input(requirement: Requirements) -> str:
    category = domain(requirement.objective)
    topic = TOPICS.get(category, ("", ()))[0]
    # The immutable brief is shared by indexing and queries, even when a
    # selected learning model adds its own analysis.
    return "\n".join(part for part in (topic, requirement.objective) if part)


@dataclass
class Retrieval:
    method: str
    candidates: int
    decision: str = "insufficient"
    matches: list[tuple[CaseMatch, ExperienceCase, float]] = field(default_factory=list)
    rejected: list[CaseMatch] = field(default_factory=list)
    rejected_count: int = 0
    selected: list[tuple[CaseMatch, ExperienceCase]] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)


def _constraint_reason(requirement, agents):
    if len(agents) > requirement.max_agents:
        return "team_size"
    if any(phrase in requirement.objective.casefold() for phrase in _OFFLINE) and any(
        agent.get("tool_kind") in {"http_api", "mcp"} for agent in agents
    ):
        return "external_binding_conflict"
    return None


def _scale(text: str) -> set[str]:
    return set(re.findall(r"\d+(?=\s*(?:employees?|departments?|users?|พนักงาน|คน|แผนก))", text.casefold()))


def assess_cases(db, user, requirement, vector, policy, *, category_override=None, candidate_ids=None) -> Retrieval:
    scoped = visible_cases(user).where(ExperienceCase.archived.is_(False))
    if candidate_ids is None:
        scoped = scoped.order_by(ExperienceCase.updated_at.desc(), ExperienceCase.id).limit(policy.candidate_limit)
    else:
        scoped = scoped.where(ExperienceCase.id.in_(candidate_ids))
    cases = list(db.scalars(scoped))
    if candidate_ids is None:
        similarities = cosine_scores(db, [case.id for case in cases], vector)
    else:
        from backend.learning.native_retrieval import experience_scores
        similarities = experience_scores(db, [case.id for case in cases], vector)
    result = Retrieval("semantic_hybrid" if similarities else "lexical_metadata", len(cases))
    fixture_versions = set(db.scalars(select(AgentConfig.tree_version_id).where(
        AgentConfig.tree_version_id.in_([case.tree_version_id for case in cases if case.tree_version_id]),
        AgentConfig.model_id.in_(RESERVED_TEST_MODELS),
    ).distinct()))
    category = category_override or domain(requirement.objective)
    requested = facets(requirement.objective, category)
    request_words = _intent_tokens(requirement.objective)
    needs = {"capability_gap": [_intent_tokens(item) for item in requirement.capabilities],
             "deliverable_gap": [_intent_tokens(item) for item in requirement.deliverables]}
    scaled = _scale(requirement.objective)
    ranked = []

    def reject(case, reason, score, score_kind):
        result.rejected_count += 1
        if len(result.rejected) < 5:
            result.rejected.append(CaseMatch(id=case.id, title=case.blueprint["title"], score=round(score, 4),
                                             evidence="rejected", reasons=[reason], score_kind=score_kind,
                                             domain=domain(case.requirements["objective"])))

    for case in cases:
        past = Requirements.model_validate(case.requirements)
        past_domain = domain(past.objective)
        if category_override and (facets(past.objective, category) or any(
                term in past.objective.casefold() for term in TOPICS.get(category, ("", ()))[1])):
            past_domain = category
        agents = case.blueprint.get("agents", [])
        past_words = _intent_tokens(past.objective)
        lexical = _overlap(request_words, past_words)
        semantic = similarities.get(case.id)
        # Preserve the existing early-rejection signal, including its lexical fallback at zero.
        rejection_signal = (semantic, "semantic_similarity") if semantic else (lexical, "lexical_overlap")
        aligned = category == past_domain and category != "general"
        safety = _constraint_reason(requirement, agents)
        if case.tree_version_id in fixture_versions or case.provenance.get("learning_quarantine"):
            reject(case, "fixture_binding", *rejection_signal)
            continue
        if safety:
            reject(case, safety, *rejection_signal)
            continue
        if category != past_domain and "general" not in {category, past_domain}:
            reject(case, "domain_mismatch", *rejection_signal)
            continue
        if (case.rating or 0) in {1, 2}:
            reject(case, "poor_outcome", *rejection_signal)
            continue
        details = " ".join([past.objective, *past.capabilities, *past.deliverables,
            *(text for agent in agents for text in (*agent.get("capabilities", []), *agent.get("responsibilities", [])))])
        present = facets(details, category)
        supported = requested & present
        if not supported and lexical < (.16 if aligned else .24):
            if not aligned or semantic is None or semantic < .70:
                reject(case, "weak_objective_match", *rejection_signal)
                continue
        details_words = _intent_tokens(details)
        gaps = sorted(requested - present)
        for reason, constraints in needs.items():
            if any(words and len(words & details_words) / len(words) < .5 for words in constraints):
                gaps.append(reason)
        if category == "network" and scaled and _scale(past.objective) and _scale(past.objective) != scaled:
            gaps.append(CAPACITY_GAP)
        facet_coverage = len(supported) / len(requested) if requested else (1 if aligned or lexical >= .40 else 0)
        score = .40 * (semantic if semantic is not None else lexical) + .25 * lexical + .20 * aligned + .15 * facet_coverage
        reasons = ["category_match"] if aligned else []
        reasons += ["semantic_similarity"] if semantic is not None else []
        reasons += ["objective_facets"] if supported else []
        reasons += ["multiple_objective_facets"] if aligned and len(supported) >= 2 else []
        ranked.append((score, gaps, reasons, case, past_domain, sorted(supported)))

    eligible = []
    shortlist = sorted(ranked, key=lambda row: (-row[0], row[3].id))[:20]
    quality = ranking_outcomes(db, [row[3] for row in shortlist], user) if candidate_ids is not None else {}
    for score, gaps, reasons, case, past_domain, supported in shortlist:
        evidence = quality[case.id] if candidate_ids is not None else outcomes(db, case, user)
        if evidence["state"] == "poor":
            reject(case, "poor_outcome", score, "preliminary_relevance")
            continue
        updated = case.updated_at if case.updated_at.tzinfo else case.updated_at.replace(tzinfo=timezone.utc)
        age = max(0, (datetime.now(timezone.utc) - updated).days)
        score += (.09 if evidence["state"] == "validated" else 0) - min(age, 365) / 3650
        if evidence["failed"]:
            score -= .06 * evidence["failed"] / (evidence["failed"] + evidence["completed"])
        match = CaseMatch(id=case.id, title=case.blueprint["title"], score=round(max(0., min(1., score)), 4),
                          evidence=evidence["state"], reasons=reasons + gaps, score_kind="hybrid_relevance",
                          domain=past_domain, matched_facets=supported)
        eligible.append((match, case, gaps))
    eligible.sort(key=lambda row: (-row[0].score, row[0].id))
    # Deduplicate near-identical historical cases (e.g., repeated drafts of the same brief)
    # keeping the highest-scored / best-validated case.
    dedup_eligible = []
    seen_case_sigs: set[tuple[str, str]] = set()
    for match, case, gaps in eligible:
        past_obj = " ".join((case.requirements.get("objective") or "").casefold().split())[:180]
        title_key = " ".join((match.title or "").casefold().split())
        sig = (title_key, past_obj)
        if sig in seen_case_sigs:
            continue
        seen_case_sigs.add(sig)
        dedup_eligible.append((match, case, gaps))
    eligible = dedup_eligible
    reusable_eligible = [
        row for row in eligible
        if not (
            (row[1].provenance or {}).get("experience_lifecycle") == "candidate"
            and row[0].evidence == "generated"
        )
    ]
    sufficient = [row for row in reusable_eligible if row[0].score >= policy.reuse_threshold
                  and row[0].evidence == "validated" and not row[2]]
    # Matching multiple bilingual facets supports provisional reuse even
    # when the briefs share few literal words. Sufficient still needs evidence.
    # Unapproved/unexecuted candidate drafts stay out of reusable patterns (RC-P5-4).
    usable = sufficient or [row for row in reusable_eligible if row[0].score >= PARTIAL_THRESHOLD or (
        row[0].score >= PARTIAL_FACET_THRESHOLD and "multiple_objective_facets" in row[0].reasons
    )]
    result.selected = [(match, case) for match, case, _ in usable[:_SELECTION_LIMIT]]
    result.matches = [(match, case, 1. if not gaps else .5) for match, case, gaps in eligible[:5]]
    result.decision = "sufficient" if sufficient else "partial" if usable else "insufficient"
    result.gaps = usable[0][2] if usable else sorted(requested)
    if not sufficient and not result.gaps:
        if usable:
            result.gaps = ["unvalidated_experience"]
        elif eligible:
            result.gaps = ["unapproved_candidate"]
        else:
            result.gaps = ["no_domain_evidence"]
    return result


def rank_cases(db, user, requirement, vector, policy):
    """Legacy callers receive the ranked shortlist; Architect uses assess_cases."""
    result = assess_cases(db, user, requirement, vector, policy)
    return result.method, result.decision, result.matches
