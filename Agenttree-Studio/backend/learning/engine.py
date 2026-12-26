"""Prepare advisory learning context for the existing Architect generator."""

import json
from datetime import datetime, timedelta, timezone
from threading import BoundedSemaphore
from time import monotonic
from uuid import uuid4

from agenttree.core.external_calls import ExternalCallCapacityError, ExternalCallPool
from pydantic import ValidationError

from backend.learning import akaa
from backend.learning.contracts import (LearningEvidence, LearningRecommendation, ResearchEvidence,
                                        RetrievalThresholds, SourceEvidence)
from backend.learning.embeddings import OllamaEmbeddings
from backend.learning.requirements import analyse, research_queries
from backend.learning.research import (
    ResearchDiagnostics, SearXNG, configured_search, research, sanitize_untrusted_text,
    search_provider_display_name, useful_source_text,
)
from backend.learning.retrieval import PARTIAL_FACET_THRESHOLD, PARTIAL_THRESHOLD, assess_cases, embedding_input
from backend.learning.store import policy, visible_cases
from backend.models.experience import ExperienceCase

_IO = ExternalCallPool(2)
_EMBED_SLOT = BoundedSemaphore(1)


def _resolve_search(db):
    try:
        return configured_search(db)
    except TypeError:
        return configured_search()


def embed(text, timeout, *, model=None, digest=None):
    if not _EMBED_SLOT.acquire(blocking=False):
        return None
    try:
        provider = OllamaEmbeddings()
        if model:
            provider.model = model
        vector = provider.embed(text, timeout)
        return vector if not digest or (vector and vector.digest==digest) else None
    finally:
        _EMBED_SLOT.release()


def _cached_sources(db, user, queries, effective):
    queries = set(queries)
    cutoff = datetime.now(timezone.utc) - timedelta(days=effective.freshness_days)
    seen, sources = set(), []
    for row in db.scalars(visible_cases(user).where(ExperienceCase.archived.is_(False))
                          .order_by(ExperienceCase.updated_at.desc()).limit(60)):
        if row.provenance.get("learning_quarantine"):
            continue
        for record in row.provenance.get("sources", []):
            try:
                source = SourceEvidence.model_validate(record)
                received = datetime.fromisoformat(source.retrieved_at)
            except (ValueError, ValidationError):
                continue
            if (received.tzinfo and received >= cutoff and source.query in queries
                    and source.content_hash not in seen and useful_source_text(source.excerpt)):
                sources.append(source)
                seen.add(source.content_hash)
                if len(sources) >= effective.fetched_documents:
                    return sources
    return sources


def prepare(db, user, brief, max_agents, budget, options, deadline, check, stage, analyse_model=None,
            checkpoint=None, verify_model=None, continue_research: bool = False,
            open_domain_model=None, open_domain_payload=None, pause_requested=None, stop_requested=None,
            budget_extension: dict | None = None, job_id: str | None = None, on_live_update=None,
            research_checkpoint=None, on_research_checkpoint=None, bounded_verifier=None, verification_generation=None):
    started = monotonic()
    effective = policy(db)
    if not effective.memory_enabled:
        return None, None
    check()
    requirements = analyse(brief, max_agents, budget)
    analysis = "deterministic"
    restored = None
    if checkpoint:
        try:
            restored = LearningRecommendation.model_validate(checkpoint)
        except ValidationError:
            if isinstance(checkpoint, dict) and isinstance(checkpoint.get("evidence"), dict):
                try:
                    ev = LearningEvidence.model_validate(checkpoint["evidence"])
                    restored = LearningRecommendation(requirements=requirements, evidence=ev, blueprints=[])
                except ValidationError:
                    restored = None
        if (restored and restored.requirements.objective == requirements.objective
                and restored.requirements.max_agents == max_agents and restored.requirements.budget == budget):
            requirements, analysis = restored.requirements, restored.evidence.analysis
        else:
            restored = None
    if options.knowledge_mode != "akaa" or not restored or continue_research or open_domain_payload is not None:
        stage("analysing", 0, None)
    if analyse_model and not restored and options.knowledge_mode != "akaa":
        analysed = analyse_model(requirements)
        if analysed:
            requirements = requirements.model_copy(update=analysed.model_dump())
            analysis = "structured_model"

    embed_query = embed
    if effective.retrieval_profile == "native" and effective.native_model:
        def embed_query(text, timeout):
            return embed(text,timeout,model=effective.native_model,digest=effective.native_digest)

    if options.knowledge_mode == "akaa":
        od_payload = open_domain_payload
        if od_payload is None and open_domain_model is not None and (not restored or continue_research):
            # Rehydrate prior validated open-domain payload on continue_research so we don't drift domains
            saved_akaa = (restored.evidence.akaa if restored else None) or {}
            if continue_research and (research_checkpoint or isinstance(saved_akaa.get("intent_analysis"), dict)) and not open_domain_payload:
                od_payload = None
            else:
                try:
                    od_payload = open_domain_model(requirements)
                    if od_payload is not None:
                        analysis = "structured_model"
                except Exception:
                    od_payload = None
        return akaa.prepare(
            db, user, requirements, analysis, options, effective, deadline, check, stage,
            embed=embed_query, call_io=_IO.call, search_config=lambda: _resolve_search(db), research=research,
            verifier=verify_model, restored=restored, continue_research=continue_research,
            open_domain_payload=od_payload, pause_requested=pause_requested, stop_requested=stop_requested,
            budget_extension=budget_extension, job_id=job_id, on_live_update=on_live_update,
            research_checkpoint=research_checkpoint, on_research_checkpoint=on_research_checkpoint,
            bounded_verifier=bounded_verifier, verification_generation=verification_generation,
        )

    stage("retrieving", 0, None)
    check()
    vector = None
    timeout = min(16.0, max(0.0, (deadline - monotonic()) / 4))
    if options.use_memory and timeout:
        try:
            vector = _IO.call(lambda: embed_query(embedding_input(requirements), timeout), timeout=timeout)
        except (TimeoutError, ExternalCallCapacityError):
            pass
    stage("evaluating", 0, None)
    if options.use_memory:
        from backend.learning import native_retrieval
        if effective.retrieval_profile == "native" and native_retrieval.available(db):
            hits = native_retrieval.search(db,user,"experience",requirements.objective,vector,effective,deadline)
            retrieval = assess_cases(db,user,requirements,vector,effective,candidate_ids=hits.ids)
            retrieval.method = "native_rrf"
        else:
            retrieval = assess_cases(db,user,requirements,vector,effective)
    else:
        from backend.learning.retrieval import Retrieval
        retrieval = Retrieval("lexical_metadata", 0)
    method, decision = retrieval.method, retrieval.decision
    queries = research_queries(requirements, retrieval.gaps)
    diagnostics = ResearchDiagnostics()
    search = None
    busy = False
    sources, limitations = [], []
    if method == "lexical_metadata":
        limitations.append("No compatible vector candidates were available. Retrieval uses lexical and metadata signals.")
    if decision == "sufficient":
        research_state = "not_needed"
    elif not effective.research_enabled:
        research_state = "admin_disabled"
    elif not options.external_research:
        research_state = "user_disabled"
    elif not queries:
        research_state = "no_safe_topic"
    else:
        cutoff = datetime.now(timezone.utc) - timedelta(days=effective.freshness_days)
        prior_sources = [source for source in restored.evidence.sources if source.query in queries
                         and datetime.fromisoformat(source.retrieved_at) >= cutoff
                         and useful_source_text(source.excerpt)] if restored else []
        cached = prior_sources or (_cached_sources(db, user, queries, effective) if options.use_memory else [])
        planned = queries[:effective.search_queries]
        pending = [query for query in planned if query not in {source.query for source in cached}]
        sources = cached[:effective.fetched_documents]
        research_state = "cache_hit" if sources else "unconfigured"
        retry_with_evidence = bool(prior_sources and restored.evidence.gaps == retrieval.gaps)
        search = _resolve_search(db) if pending and not retry_with_evidence else None
        if search:
            stage("researching", 0, None)
            allotted = min(effective.research_seconds, max(0.0, (deadline - monotonic()) / 3))
            new_sources = []
            if allotted:
                try:
                    new_sources = _IO.call(
                        lambda: research(search, pending, effective, monotonic() + allotted, check, diagnostics),
                        timeout=allotted,
                    )
                except TimeoutError:
                    diagnostics.budget_exhausted = True
                    diagnostics.time_limit_reached = True
                except ExternalCallCapacityError:
                    busy = True
            else:
                diagnostics.budget_exhausted = True
                diagnostics.time_limit_reached = True
            unique = {source.content_hash: source for source in [*new_sources, *sources]}
            sources = list(unique.values())[:effective.fetched_documents]
            research_state = diagnostics.outcome(new_sources)
            if sources and not new_sources:
                limitations.append("Saved sources were included. New research did not cover all remaining topics.")

    stage("synthesizing", 0, None)
    check()
    adaptation = []
    eligible = retrieval.selected
    if eligible:
        adaptation.append("Adapt past role responsibilities and review strategies to the current brief and constraints.")
    if sources:
        adaptation.append("Use public evidence to identify relevant responsibilities and design risks.")
    if not adaptation:
        limitations.append("The current design relies on the brief and Architect model.")
    observed_queries = [item.model_copy() for item in diagnostics.queries]
    observed_pages = [item.model_copy() for item in diagnostics.pages]
    limits = []
    if diagnostics.time_limit_reached:
        limits.append("time")
    if diagnostics.page_limit_reached:
        limits.append("pages")
    if len(observed_queries) >= effective.search_queries and len(queries) > effective.search_queries:
        limits.append("queries")
    evidence = LearningEvidence(
        schema_version=3, recommendation_id=str(uuid4()),
        analysis=analysis, retrieval=method, decision=decision, research=research_state,
        candidate_count=retrieval.candidates, rejected_count=retrieval.rejected_count, rejected=retrieval.rejected,
        selected_case_ids=[match.id for match, _ in eligible], gaps=retrieval.gaps,
        included_source_hashes=[source.content_hash for source in sources[:3]],
        queries_attempted=diagnostics.queries_attempted, documents_attempted=diagnostics.documents_attempted,
        matches=[row[0] for row in retrieval.matches], sources=sources, adaptation=adaptation, limitations=limitations,
        elapsed_ms=round((monotonic() - started) * 1000),
        selected_cases=[match for match, _ in eligible],
        thresholds=RetrievalThresholds(sufficient=effective.reuse_threshold, partial=PARTIAL_THRESHOLD,
                                       partial_with_facets=PARTIAL_FACET_THRESHOLD, candidate_limit=effective.candidate_limit),
        research_trace=ResearchEvidence(
            provider=search_provider_display_name(search),
            queries=observed_queries, pages=observed_pages, discovered=diagnostics.discovered,
            extracted=sum(item.outcome in {"extracted", "duplicate", "off_topic"} for item in observed_pages),
            limits_reached=limits, service_error="busy" if busy else diagnostics.service_error,
        ),
    )
    return LearningRecommendation(requirements=requirements, evidence=evidence,
        blueprints=[{"case": match.id, **case.blueprint} for match, case in eligible]), vector


def _bounded_text(value: str, size: int) -> str:
    return value.encode()[:size].decode(errors="ignore")


def design_context(recommendation: LearningRecommendation) -> dict:
    """Bound the validated Knowledge Package separately from the existing catalogue and brief (Part 12)."""
    trace = recommendation.evidence.akaa
    if trace:
        chosen = set(trace["used_evidence_ids"])
        decision = trace["decision"]
        requirements = {row["id"]: row for row in trace["specification"]["requirements"]}
        gaps = [
            [row["requirement_id"], requirements[row["requirement_id"]].get("title") or requirements[row["requirement_id"]]["topic"],
             requirements[row["requirement_id"]]["priority"],
             ",".join(value.rsplit(":", 1)[-1] for value in row["unsupported"]),
             bool(row["contradictions"])]
            for row in decision["requirements"] if row["score"] < 1
        ]
        ordered_gaps = sorted(gaps, key=lambda row: row[2] != "critical")
        facts = {}
        for row in trace["mappings"]:
            if row["evidence_id"] in chosen and row["disposition"] == "supported" and row["quote"]:
                facts.setdefault((row["requirement_id"], row["evidence_id"]), _bounded_text(row["quote"], 170))
        pkg = trace.get("knowledge_package") or {}
        intent = trace.get("intent_analysis") or pkg.get("intent_analysis") or {}
        primary_dom = intent.get("primary_domain") if isinstance(intent, dict) else None
        domain_summary = None
        if isinstance(primary_dom, dict):
            domain_summary = {
                "primary_domain": primary_dom.get("domain_name"),
                "display_name": primary_dom.get("display_name"),
                "subdomains": (primary_dom.get("subdomains") or [])[:5],
                "secondary_domains": [
                    d.get("domain_name") for d in (intent.get("secondary_domains") or [])
                    if isinstance(d, dict) and d.get("domain_name")
                ][:5],
            }
        source_refs = [
            {"title": _bounded_text(str(ref.get("title") or ""), 90), "url": ref.get("url"), "reliability": ref.get("reliability")}
            for ref in (pkg.get("source_references") or [])[:6]
            if isinstance(ref, dict) and ref.get("url")
        ]
        return {
            "rksa": {
                "coverage": decision["coverage"],
                "sufficient": decision["sufficient"],
                "sufficiency_status": pkg.get("sufficiency_status", "READY" if decision["sufficient"] else "BLOCKED"),
                **({"domain_context": domain_summary} if domain_summary else {}),
                "required_constraints": "Use all mandatory constraints in the original brief.",
                "gap_columns": ["requirement_id", "topic", "priority", "missing_criteria", "conflict"],
                "gaps": ordered_gaps,
                "fact_columns": ["requirement_id", "evidence_id", "verified_quote"],
                "verified_facts": [[req, eid, text] for (req, eid), text in list(facts.items())[:8]],
                "source_references": source_refs,
                "assumptions": (pkg.get("assumptions") or [])[:5],
                "limitations": (pkg.get("limitations") or [])[:4],
                "pending_candidates_excluded": len(pkg.get("pending_candidates") or []),
            },
            "recommendation_id": recommendation.evidence.recommendation_id,
        }
    analysis = {}
    for key, value in recommendation.requirements.model_dump(exclude={"objective"}).items():
        if key == "objectives":
            continue
        analysis[key] = [_bounded_text(item, 210) for item in value[:4]] if isinstance(value, list) else value
    if len(json.dumps(analysis, ensure_ascii=False).encode()) > 2600:
        analysis = {key: analysis[key] for key in ("language", "category", "max_agents", "budget",
                    "explicit_constraints", "capabilities", "deliverables", "unresolved")}
    return {
        "recommendation_id": recommendation.evidence.recommendation_id,
        "decision": recommendation.evidence.decision,
        "required_constraints": "Current user brief and explicit constraints always override historical patterns.",
        "knowledge_gaps": recommendation.evidence.gaps,
        "analysis": analysis,
        "historical_patterns": [{
            "case": blueprint["case"],
            "title": _bounded_text(sanitize_untrusted_text(str(blueprint.get("title", ""))), 120),
            "summary": _bounded_text(sanitize_untrusted_text(str(blueprint.get("summary", ""))), 240),
            "objectives": [
                _bounded_text(sanitize_untrusted_text(str(obj)), 180)
                for obj in (blueprint.get("objectives") or [])[:4]
                if sanitize_untrusted_text(str(obj))
            ],
            "roles": [{
                "role": agent["role"], "key": agent["key"], "parent": agent["parent"],
                "responsibility": _bounded_text(
                    " ".join(
                        cleaned
                        for item in (agent.get("responsibilities") or ())
                        if (cleaned := sanitize_untrusted_text(str(item)))
                    ),
                    190,
                ),
                "review": _bounded_text(sanitize_untrusted_text(str(agent.get("review", ""))), 110),
                "capabilities": agent.get("capabilities", [])[:4],
            } for agent in blueprint.get("agents", [])[:8]],
        } for blueprint in recommendation.blueprints[:2]
            if blueprint.get("experience_lifecycle") != "candidate"],
        "public_evidence": [{"reference": source.content_hash, "reliability": source.reliability,
                             "excerpt": _bounded_text(sanitize_untrusted_text(source.excerpt), 480)}
                            for source in recommendation.evidence.sources[:3]
                            if sanitize_untrusted_text(source.excerpt)],
        "limitations": recommendation.evidence.limitations,
    }
