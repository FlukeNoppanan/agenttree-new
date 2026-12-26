"""Persistent owner-local claims and independently observed design patterns."""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import re
from urllib.parse import urlsplit

from sqlalchemy import or_, select, text, update
from sqlalchemy.exc import IntegrityError

from backend.learning.contracts import SourceEvidence
from backend.learning.research import public_url, useful_source_text
from backend.learning.rksa import canonical, identity
from backend.learning.semantic_verification import VERIFIER_PASSAGE_CHARS, select_passage
from backend.learning.store import fixture_bound, outcomes, visible_cases
from backend.models.common import utc_now
from backend.models.experience import ExperienceCase
from backend.models.tree import TreeVersion
from backend.models.knowledge import KnowledgeAudit, KnowledgeItem, KnowledgePattern, KnowledgeSource

_PATTERN_MINIMUM = 2
_MAX_ACTIVE_ITEMS = 1000
LICENSES = {"CC0-1.0", "CC-BY-4.0", "CC-BY-SA-4.0", "US-GOV-PD", "IETF-TRUST", "PRIMARY-DOC-SUMMARY"}
_VERSION = re.compile(r"\b(?:version\s+|v)(\d+(?:\.\d+){0,3})\b", re.I)


def timestamp(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    from math import sqrt
    denom = sqrt(sum(x * x for x in a) * sum(y * y for y in b))
    return sum(x * y for x, y in zip(a, b)) / denom if denom else 0.0


def source_license(url: str, text: str) -> str | None:
    """Recognize explicit open licensing or authoritative primary technical/scientific standards for factual summaries."""
    host = (urlsplit(url).hostname or "").lower()
    if host == "developer.mozilla.org" and "/docs/" in urlsplit(url).path:
        return "CC-BY-SA-4.0"
    if host.endswith(".wikipedia.org") or host == "wikipedia.org":
        return "CC-BY-SA-4.0"
    if host in {"www.nist.gov", "csrc.nist.gov", "nvlpubs.nist.gov"} or host.endswith(".nist.gov"):
        return "US-GOV-PD"
    if re.search(r"creativecommons\.org/publicdomain/zero/1\.0|CC0[\s-]1\.0", text, re.I):
        return "CC0-1.0"
    if re.search(r"creativecommons\.org/licenses/by-sa/4\.0|CC BY-SA 4\.0", text, re.I):
        return "CC-BY-SA-4.0"
    if re.search(r"creativecommons\.org/licenses/by/4\.0|CC BY 4\.0", text, re.I):
        return "CC-BY-4.0"
    if host in {"pmc.ncbi.nlm.nih.gov", "pubmed.ncbi.nlm.nih.gov"} or (
        host == "www.ncbi.nlm.nih.gov" and urlsplit(url).path.startswith("/pmc/")
    ):
        # An index or archive hosted by a government agency may carry third-party copyrights.
        return None
    if any(host.endswith(tld) for tld in (".gov", ".gov.uk", ".gov.au", ".go.th")):
        return "US-GOV-PD" if host.endswith(".gov") else "PRIMARY-DOC-SUMMARY"
    if host in {"www.rfc-editor.org", "rfc-editor.org", "datatracker.ietf.org", "www.ietf.org", "ietf.org"} or host.endswith(".ietf.org"):
        return "IETF-TRUST"
    if host in {"owasp.org", "www.owasp.org", "cheatsheetseries.owasp.org"} or host.endswith(".owasp.org"):
        return "CC-BY-SA-4.0"
    if host in {"kubernetes.io", "www.kubernetes.io"}:
        return "CC-BY-4.0"
    if any(host.endswith(tld) for tld in (".edu", ".ac.uk", ".ac.th", ".ac.jp", ".edu.au", ".int")):
        return "PRIMARY-DOC-SUMMARY"
    if any(host == p or host.endswith("." + p) for p in (
        "docs.python.org", "w3.org", "unesco.org", "postgresql.org",
        "cisco.com", "juniper.net", "fortinet.com", "paloaltonetworks.com", "arista.com",
        "standards.ieee.org", "ieee.org", "acm.org", "learn.microsoft.com",
        "docs.aws.amazon.com", "cloudflare.com", "developers.cloudflare.com",
        "pandas.pydata.org", "scikit-learn.org", "scipy.org", "matplotlib.org",
        "iso.org", "cloud.google.com", "martinfowler.com",
        "fao.org", "unep.org", "iucn.org", "ramsar.org", "who.int", "esa.int", "wmo.int",
        "worldbank.org", "wwf.org", "nature.com", "sciencedirect.com", "springer.com",
        "mdpi.com", "plos.org", "frontiersin.org", "wiley.com", "tandfonline.com",
        "oup.com", "cambridge.org", "science.org", "pnas.org", "arxiv.org", "biorxiv.org",
        "globalmangrovewatch.org", "mangrovealliance.org", "gbif.org", "obis.org", "copernicus.eu",
    )):
        return "PRIMARY-DOC-SUMMARY"
    return None


def _upsert(database, query, new):
    result = database.scalar(query)
    if result is not None:
        return result, False
    try:
        with database.begin_nested():
            database.add(new)
            database.flush()
        return new, True
    except IntegrityError:
        existing = database.scalar(query)
        if existing is None:
            raise
        return existing, False


def _claim_compatible(left: str, right: str) -> bool:
    """Conservative lexical veto for merges, including polarity, modality, values and units."""
    if canonical(left) == canonical(right):
        return True
    guards = re.compile(
        r"\bv\d+(?:\.\d+)*|(?<!\w)[+-]?\d+(?:[.,]\d+)*(?:\s*(?:%|ms|s|kb|mb|gb|hz|°c|km|m|kg))?\b"
        r"|[<>≤≥=±%]|\b(?:not|no|never|only|except|without|cannot|may|optional|before|after|increase|decrease|"
        r"enable[ds]?|disable[ds]?|allow(?:s|ed)?|den(?:y|ies|ied)|encrypt(?:ed)?|unencrypted)\b"
        r"|ไม่|ห้าม|ยกเว้น|ต้อง|เท่านั้น|ก่อน|หลัง|เพิ่ม|ลด")
    a,b=canonical(left),canonical(right)
    if guards.findall(a)!=guards.findall(b):
        return False
    terms = lambda value: set(re.findall(r"\w+",value)) - {"and","the","of","to","with","a","in","plus"}
    first,second=terms(a),terms(b)
    return len(first & second)>=5 and len(first & second)/max(1,min(len(first),len(second)))>=.6


def _find_semantic_duplicate(database, owner_id, domain: str, topic: str, vector, statement: str, threshold: float = 0.92):
    if not vector or not getattr(vector, "values", None):
        return None
    candidates = database.scalars(
        select(KnowledgeItem).where(
            KnowledgeItem.owner_id == owner_id,
            KnowledgeItem.domain == domain,
            KnowledgeItem.topic == topic,
            KnowledgeItem.status == "active",
        ).order_by(KnowledgeItem.verified_at.desc(), KnowledgeItem.id).limit(50)
    )
    best, best_sim = None, threshold
    for candidate in candidates:
        stored = candidate.embedding
        if (not isinstance(stored, dict)
                or stored.get("model") != vector.model
                or stored.get("digest") != vector.digest):
            continue
        # Vector proximity alone cannot establish equivalence of factual claims.
        if not _claim_compatible(candidate.statement, statement):
            continue
        sim = _cosine(vector.values, stored.get("values") or [])
        if sim >= best_sim:
            best, best_sim = candidate, sim
    return best


def persist(database, owner_id, requirement, source: SourceEvidence, statement: str, ttl: int, *, count: int,
            vector=None, tags: list[str] | None = None, related_case_ids: list[str] | None = None,
            embedding_status: str | None = None, quota: int = _MAX_ACTIVE_ITEMS, generation=None, verification=None,
            scope_tree_id: str | None = None, scope_room_id: str | None = None):
    """Keep the original attribution and rich provenance for every independently verified source."""
    if source.license not in LICENSES or not useful_source_text(source.excerpt):
        return None
    try:
        url = public_url(source.url)
        received = timestamp(source.retrieved_at)
    except ValueError:
        return None
    now = utc_now()
    if not timedelta(0) <= now - received <= timedelta(days=ttl):
        return None
    if canonical(statement) not in canonical(source.excerpt) or len(statement) > 280:
        return None
    passage = select_passage(source.excerpt, statement)
    if canonical(statement) not in canonical(passage):
        passage = statement
    conditions = sorted(set(_VERSION.findall(statement)))
    if re.search(r"\b(unless|except|only when)\b", statement, re.I) or conditions:
        # Unmodeled conditional exclusions or version-locked claims stay in the current decision.
        return None
    # Canonical token order avoids merging explicitly negated or qualified statements.
    # Punctuation can express a sign, interval or decimal; keep it in new identities.
    legacy_key = identity(requirement.domain, requirement.topic, re.sub(r"[^\w\s]", "", canonical(statement)), conditions)
    scope_parts = [p for p in (f"tree:{scope_tree_id}" if scope_tree_id else "", f"room:{scope_room_id}" if scope_room_id else "") if p]
    key = identity("claim-v2", requirement.domain, requirement.topic, canonical(statement), conditions, *scope_parts)
    query = select(KnowledgeItem).where(KnowledgeItem.owner_id == owner_id, KnowledgeItem.fingerprint == key)
    existing = database.scalar(query)
    if existing is None and not scope_parts:
        previous = database.scalar(select(KnowledgeItem).where(KnowledgeItem.owner_id == owner_id,
                                                                 KnowledgeItem.fingerprint == legacy_key))
        if previous is not None and canonical(previous.statement) == canonical(statement):
            existing = previous
    if existing is None and vector is not None and not scope_parts:
        existing = _find_semantic_duplicate(database, owner_id, requirement.domain, requirement.topic, vector, statement)
    if existing is not None:
        row, created = existing, False
    else:
        if count >= quota:
            return None
        row, created = _upsert(database, query, KnowledgeItem(owner_id=owner_id, domain=requirement.domain,
            topic=requirement.topic, statement=statement, fingerprint=key, conditions=conditions,
            verified_at=received, expires_at=received + timedelta(days=ttl),
            scope_tree_id=scope_tree_id, scope_room_id=scope_room_id))
    if row.status != "active":
        return None
    had_embedding = bool(row.embedding)
    if vector and not row.embedding:
        row.embedding = {"model": vector.model, "digest": vector.digest, "values": vector.values}
    resolved_emb_status = (
        "reused" if had_embedding
        else "generated" if row.embedding
        else (embedding_status or "skipped_not_provided")
    )
    if received > timestamp(row.verified_at):
        row.verified_at = received
        row.expires_at = received + timedelta(days=ttl)
    if row.embedding:
        database.flush()
    digest = identity(url, source.content_hash)
    source_query = select(KnowledgeSource).where(KnowledgeSource.knowledge_id == row.id,
        KnowledgeSource.fingerprint == digest)
    evidence = {
        **source.model_dump(mode="json", exclude={"excerpt", "query"}),
        "requirement_id": requirement.id,
        "requirement_title": getattr(requirement, "title", "") or requirement.topic,
        "supporting_quote": statement,
        "verified_passage": passage,
        "category": requirement.domain,
        "topic": requirement.topic,
        "discovered_at": source.retrieved_at,
        "verified_at": now.isoformat(),
        "tags": sorted(set([requirement.domain, requirement.topic, *(tags or ())])),
        "related_case_ids": sorted(set(related_case_ids or ()))[:10],
        "has_embedding": bool(row.embedding),
        "embedding_status": resolved_emb_status,
        **({"embedding_model": row.embedding.get("model")} if isinstance(row.embedding, dict) and row.embedding.get("model") else {}),
    }
    record, _ = _upsert(database, source_query.with_for_update(), KnowledgeSource(knowledge_id=row.id, fingerprint=digest,
        evidence=evidence, retrieved_at=received))
    if row.embedding and not record.evidence.get("has_embedding"):
        record.evidence = {
            **record.evidence,
            "has_embedding": True,
            "embedding_status": resolved_emb_status,
            **({"embedding_model": row.embedding.get("model")} if isinstance(row.embedding, dict) and row.embedding.get("model") else {}),
        }
    previous_passage = retained_passage(record.evidence)
    if canonical(record.evidence.get("supporting_quote", "")) == canonical(statement) and len(passage) > len(previous_passage):
        record.evidence = {**record.evidence, "verified_passage": passage}
    if verification:
        assessment = {**verification, "owner_id": owner_id, "knowledge_version": row.fingerprint,
                      "source_digest": source.content_hash, "quote_digest": identity(canonical(statement)),
                      "evidence_digest": identity(source.content_hash, source.url, canonical(statement))}
        saved_passage = retained_passage(record.evidence)
        if saved_passage and canonical(record.evidence.get("supporting_quote", "")) == canonical(statement):
            assessment["passage_digest"] = identity(saved_passage)
        previous = record.evidence.get("verification", [])
        if assessment not in previous:
            record.evidence = {**record.evidence, "verification": [*previous[-31:], assessment]}
    if generation and database.get_bind().dialect.name == "postgresql":
        model, model_digest = generation
        has_matching_vector = (
            isinstance(row.embedding, dict)
            and row.embedding.get("model") == model
            and row.embedding.get("digest") == model_digest
            and isinstance(row.embedding.get("values"), list)
            and len(row.embedding["values"]) == 1024
        )
        if has_matching_vector:
            database.execute(
                text("""INSERT INTO learning_knowledge_vectors(knowledge_id,model,digest,native_embedding)
                    VALUES (:id,:model,:digest,CAST(:v AS public.vector)) ON CONFLICT DO NOTHING"""),
                {"id": row.id, "model": model, "digest": model_digest, "v": str(row.embedding["values"])},
            )
            database.execute(
                text("DELETE FROM learning_index_jobs WHERE knowledge_id=:id AND model=:model AND digest=:digest"),
                {"id": row.id, "model": model, "digest": model_digest},
            )
        else:
            database.execute(text("""INSERT INTO learning_index_jobs(knowledge_id,model,digest)
                SELECT id,CAST(:model AS varchar),CAST(:digest AS varchar) FROM learning_knowledge k
                WHERE k.id=:id AND k.statement=:statement AND k.status='active'
                  AND NOT (k.native_state='ready' AND k.embedding->>'model'=CAST(:model AS text)
                           AND k.embedding->>'digest'=CAST(:digest AS text))
                  AND NOT EXISTS(SELECT 1 FROM learning_knowledge_vectors v WHERE v.knowledge_id=k.id
                                 AND v.model=:model AND v.digest=:digest)
                ON CONFLICT DO NOTHING"""),{"model":model,"digest":model_digest,"id":row.id,"statement":statement})
    return row.id, created


def drain_pending_index_jobs(
    database,
    *,
    owner_id: str | None = None,
    generation: tuple[str, str] | None = None,
    embed=None,
    call_io=None,
    limit: int = 32,
    timeout_per_item: float = 8.0,
    deadline: float | None = None,
) -> dict[str, int]:
    """Drain queued learning_index_jobs synchronously so KnowledgeItems gain native pgvector embeddings immediately."""
    from time import monotonic

    stats = {"drained": 0, "failed": 0, "skipped": 0}
    if database.get_bind().dialect.name != "postgresql":
        return stats
    if not database.scalar(text("SELECT to_regclass('learning_index_jobs') IS NOT NULL")):
        return stats

    if embed is None or generation is None:
        from backend.learning.embeddings import OllamaEmbeddings
        connector = OllamaEmbeddings()
        if not connector.origin or not connector.model:
            return stats
        if embed is None:
            embed = connector.embed
        if generation is None:
            ident = connector.identity(timeout=3.0)
            if not ident:
                return stats
            generation = ident

    model_name, model_digest = generation
    if not model_name or not model_digest or not callable(embed):
        return stats

    where_owner = "AND k.owner_id = :owner_id" if owner_id else ""
    params: dict = {"model": model_name, "digest": model_digest, "limit": max(1, int(limit))}
    if owner_id:
        params["owner_id"] = owner_id
    pending_rows = list(
        database.execute(
            text(f"""SELECT j.knowledge_id, j.attempts, k.statement
                FROM learning_index_jobs j
                JOIN learning_knowledge k ON k.id = j.knowledge_id
                WHERE j.model = :model AND j.digest = :digest AND j.state = 'pending'
                  AND k.status = 'active' {where_owner}
                ORDER BY j.available_at, j.knowledge_id
                LIMIT :limit"""),
            params,
        ).mappings()
    )
    if not pending_rows:
        return stats

    for pending in pending_rows:
        if deadline is not None and monotonic() >= deadline:
            stats["skipped"] += 1
            break
        kid = pending["knowledge_id"]
        statement = pending["statement"]
        allowance = timeout_per_item if deadline is None else min(timeout_per_item, max(0.5, deadline - monotonic()))
        try:
            vec = call_io(lambda s=statement, a=allowance: embed(s, a), timeout=allowance) if callable(call_io) else embed(statement, allowance)
        except Exception:
            vec = None
        if (
            not vec
            or getattr(vec, "model", None) != model_name
            or getattr(vec, "digest", None) != model_digest
            or not isinstance(getattr(vec, "values", None), list)
            or len(vec.values) != 1024
        ):
            database.execute(
                text("""UPDATE learning_index_jobs SET attempts = attempts + 1,
                    state = CASE WHEN attempts >= 3 THEN 'failed' ELSE 'pending' END,
                    available_at = now() + make_interval(secs => power(2, attempts + 1) * 15)
                    WHERE knowledge_id = :id AND model = :model AND digest = :digest"""),
                {"id": kid, "model": model_name, "digest": model_digest},
            )
            stats["failed"] += 1
            continue

        item_row = database.get(KnowledgeItem, kid)
        if item_row is not None and item_row.status == "active":
            item_row.embedding = {"model": vec.model, "digest": vec.digest, "values": vec.values}
            for src_row in database.scalars(select(KnowledgeSource).where(KnowledgeSource.knowledge_id == kid)):
                ev = dict(src_row.evidence or {})
                ev["has_embedding"] = True
                ev["embedding_status"] = "generated"
                ev["embedding_model"] = vec.model
                src_row.evidence = ev
        database.execute(
            text("""INSERT INTO learning_knowledge_vectors(knowledge_id, model, digest, native_embedding)
                VALUES (:id, :model, :digest, CAST(:v AS public.vector)) ON CONFLICT DO NOTHING"""),
            {"id": kid, "model": model_name, "digest": model_digest, "v": str(vec.values)},
        )
        database.execute(
            text("DELETE FROM learning_index_jobs WHERE knowledge_id = :id AND model = :model AND digest = :digest"),
            {"id": kid, "model": model_name, "digest": model_digest},
        )
        stats["drained"] += 1

    database.commit()
    return stats


def retained_passage(source):
    passage = source.get("verified_passage")
    quote = source.get("supporting_quote")
    if (isinstance(passage, str) and isinstance(quote, str) and quote and
            len(passage) <= VERIFIER_PASSAGE_CHARS and canonical(quote) in canonical(passage)
            and useful_source_text(passage)):
        return passage
    return ""


def sources_for(database, ids, *, include_passage=False):
    result = defaultdict(list)
    for row in database.scalars(select(KnowledgeSource).where(KnowledgeSource.knowledge_id.in_(ids))
                                 .order_by(KnowledgeSource.retrieved_at.desc(), KnowledgeSource.id)):
        result[row.knowledge_id].append(row.evidence if include_passage else
                                        {key: value for key, value in row.evidence.items() if key != "verified_passage"})
    return result


def list_items(owner_id):
    return select(KnowledgeItem).where(KnowledgeItem.owner_id == owner_id)


def _scope_filters(scope_tree_id: str | None = None, scope_room_id: str | None = None):
    clauses = []
    if scope_tree_id is not None:
        clauses.append(or_(KnowledgeItem.scope_tree_id.is_(None), KnowledgeItem.scope_tree_id == scope_tree_id))
    else:
        clauses.append(KnowledgeItem.scope_tree_id.is_(None))
    if scope_room_id is not None:
        clauses.append(or_(KnowledgeItem.scope_room_id.is_(None), KnowledgeItem.scope_room_id == scope_room_id))
    else:
        clauses.append(KnowledgeItem.scope_room_id.is_(None))
    return clauses


def retrieve(database, owner_id, spec, limit, *, scope_tree_id: str | None = None, scope_room_id: str | None = None):
    """Retrieve owner-scoped KnowledgeItems for spec.domains plus open-domain concept/tag matches.

    Enforces Cross-Domain Knowledge Protection, active TTL expiry checks, and optional
    per-tree / per-room namespace isolation.
    """
    now = utc_now()
    ttl_filter = or_(KnowledgeItem.expires_at.is_(None), KnowledgeItem.expires_at > now)
    scope_clauses = _scope_filters(scope_tree_id, scope_room_id)
    spec_domains = tuple(spec.domains or ())
    excluded: set[str] = set()
    for desc in getattr(spec, "domain_descriptors", ()) or ():
        if isinstance(desc, dict):
            for ex in desc.get("excluded_contexts") or ():
                excluded.add(str(ex).casefold())
    # Exact domain match first
    primary_rows = list(database.scalars(
        list_items(owner_id)
        .where(KnowledgeItem.domain.in_(spec_domains), KnowledgeItem.status == "active", ttl_filter, *scope_clauses)
        .order_by(KnowledgeItem.verified_at.desc(), KnowledgeItem.id)
        .limit(limit)
    )) if spec_domains else []
    primary_rows = [r for r in primary_rows if r.expires_at is None or timestamp(r.expires_at) > now]
    seen_ids = {r.id for r in primary_rows}
    results = [r for r in primary_rows if r.domain.casefold() not in excluded]

    # Open-domain sibling/subdomain match: check related domains declared in intent/descriptors
    related_domains: set[str] = set()
    intent = getattr(spec, "intent_analysis", None)
    if isinstance(intent, dict):
        from backend.learning.open_domain import slugify_domain
        for descriptor in (intent.get("primary_domain"), *(intent.get("secondary_domains") or ())):
            if not isinstance(descriptor, dict):
                continue
            names = (descriptor.get("domain_name"), *(descriptor.get("related_disciplines") or ()),
                     *(descriptor.get("subdomains") or ()))
            related_domains.update(slugify_domain(name) for name in names if isinstance(name, str) and name.strip())
    for domain in spec_domains:
        parts = domain.rsplit("_", 1)
        if len(parts) == 2 and "_" in parts[0]:
            related_domains.add(parts[0])
    extra_domains = sorted(d for d in related_domains if d and d not in spec_domains and d.casefold() not in excluded)
    if extra_domains and len(results) < limit:
        extra_rows = list(database.scalars(
            list_items(owner_id)
            .where(KnowledgeItem.domain.in_(extra_domains), KnowledgeItem.status == "active", ttl_filter, *scope_clauses)
            .order_by(KnowledgeItem.verified_at.desc(), KnowledgeItem.id)
            .limit(max(1, limit - len(results)))
        ))
        for r in extra_rows:
            if r.expires_at is not None and timestamp(r.expires_at) <= now:
                continue
            if r.id not in seen_ids:
                seen_ids.add(r.id)
                results.append(r)
    return results[:limit]


def quarantine_item(database, owner_id: str, knowledge_id: str, reason: str) -> bool:
    """Non-destructively quarantine a contaminated KnowledgeItem while preserving audit history (Part 7.4)."""
    row = database.get(KnowledgeItem, knowledge_id)
    if row is None or row.owner_id != owner_id:
        return False
    row.status = "quarantined"
    for src in database.scalars(select(KnowledgeSource).where(KnowledgeSource.knowledge_id == row.id)):
        ev = dict(src.evidence or {})
        history = list(ev.get("audit_history") or [])
        history.append({"action": "quarantined", "reason": reason[:300], "at": utc_now().isoformat()})
        ev["audit_history"] = history[-10:]
        ev["validity_status"] = "quarantined"
        src.evidence = ev
    database.commit()
    return True


def _case_signature(case):
    roles = sorted((agent["role"], tuple(sorted(agent.get("capabilities", [])))) for agent in case.blueprint.get("agents", []))
    return identity(roles), [[role, list(capabilities)] for role, capabilities in roles]


def refresh_patterns(database, user, domains, limit=40):
    """Recompute eligibility from current authorized, evaluated, independent tree executions."""
    groups = defaultdict(list)
    seen = set()
    rows = database.scalars(visible_cases(user).where(
        ExperienceCase.archived.is_(False), ExperienceCase.tree_version_id.is_not(None), ExperienceCase.rating >= 4,
        ExperienceCase.requirements["category"].as_string().in_(domains))
        .order_by(ExperienceCase.updated_at.desc(), ExperienceCase.id).limit(limit))
    for case in rows:
        # An approved blueprint and a rated, successful execution are both required.
        if not case.provenance.get("approved_blueprint_hash") or fixture_bound(database, case):
            continue
        result = outcomes(database, case, user)
        version = database.get(TreeVersion, case.tree_version_id)
        if result["state"] != "validated" or version is None or version.status != "ready":
            continue
        tree_id = version.tree_id
        signature, roles = _case_signature(case)
        category = case.requirements["category"]
        key = category, signature
        if (key, tree_id) not in seen:
            groups[key].append((case.id, roles))
            seen.add((key, tree_id))
    indexed = {(row.domain, row.signature): row for row in database.scalars(select(KnowledgePattern).where(
        KnowledgePattern.owner_id == user.id, KnowledgePattern.domain.in_(domains)))}
    for key in sorted(set(groups) | set(indexed)):
        support = groups[key]
        status = "supported" if len(support) >= _PATTERN_MINIMUM else "proposed" if support else "excluded"
        saved = indexed.get(key)
        facts = {"status": status, "observations": len(support), "experience_ids": sorted(item[0] for item in support),
            "knowledge_ids": [], "roles": support[0][1] if support else [], "requirements": ["approved", "executed", "rated"],
            "excluded": ["archived", "quarantined", "inaccessible", "unrated"], "minimum_observations": _PATTERN_MINIMUM}
        if saved is None:
            query = select(KnowledgePattern).where(KnowledgePattern.owner_id == user.id,
                KnowledgePattern.domain == key[0], KnowledgePattern.signature == key[1])
            saved, _ = _upsert(database, query, KnowledgePattern(owner_id=user.id, domain=key[0],
                signature=key[1], facts=facts))
        if saved.facts != facts:
            saved.facts = facts
            saved.version += 1
        indexed[key] = saved
    return [item for item in indexed.values() if item.facts["status"] == "supported"]


def save_audit(database, owner_id, audit_id, result, used_ids=()):
    row = database.get(KnowledgeAudit, audit_id)
    previous = row.result if row else {}
    if row is None:
        database.add(KnowledgeAudit(id=audit_id, owner_id=owner_id, result=result))
    else:
        if row.owner_id != owner_id:
            raise ValueError("Audit owner does not match")
        row.result = result
    if used_ids and "used_evidence_ids" not in previous:
        database.execute(update(KnowledgeItem).where(KnowledgeItem.owner_id == owner_id,
            KnowledgeItem.id.in_(used_ids)).values(usage_count=KnowledgeItem.usage_count + 1))
    database.commit()
