"""PostgreSQL candidate generation. Verification and authorization remain canonical."""

from collections import OrderedDict, defaultdict, deque
from hashlib import sha256
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from threading import BoundedSemaphore, Lock
from dataclasses import dataclass, field
from heapq import nsmallest
import logging
from math import ceil, isfinite
import re
from time import monotonic

from sqlalchemy import column, func, literal_column, select, table, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from backend.learning.retrieval_indexes import STRATEGIES, index_name, legacy_name
from backend.learning.store import visible_cases
from backend.models.auth import User
from backend.models.experience import ExperienceCase, ExperienceEmbedding
from backend.models.knowledge import KnowledgeItem

logger = logging.getLogger(__name__)


def reciprocal_ranks(lists, limit, smoothing=60, *, weights=None):
    scores = defaultdict(float)
    for position, ranked in enumerate(lists):
        weight = weights[position] if weights else 1.0
        for rank, identity in enumerate(dict.fromkeys(ranked), 1):
            scores[identity] += weight / (smoothing + rank)
    return nsmallest(limit, scores, key=lambda key: (-scores[key], key))


@dataclass
class Candidates:
    ids: list = field(default_factory=list)
    diagnostics: dict = field(default_factory=dict)
    dense_ids: tuple = ()
    sparse_ids: tuple = ()
    semantic_scores: dict[str, float] = field(default_factory=dict)


def available(db):
    return db.get_bind().dialect.name == "postgresql" and bool(
        db.scalar(text("SELECT to_regclass('learning_index_jobs') IS NOT NULL"))
    )


def experience_scores(db, ids, vector):
    if not ids or vector is None or len(vector.values) != 1024:
        return {}
    started = monotonic()
    distance = literal_column("native_embedding").op("<=>")(
        text("CAST(:embedding AS public.vector)")
    )
    query = select(ExperienceEmbedding.case_id, distance).where(
        ExperienceEmbedding.case_id.in_(ids),
        column("native_state") == "ready",
        ExperienceEmbedding.model == vector.model,
        ExperienceEmbedding.digest == vector.digest,
    )
    try:
        scores = {
            key: max(0.0, 1 - value)
            for key, value in db.execute(query, {"embedding": str(vector.values)})
        }
        _record(Candidates(list(scores), {"kind": "experience_scores", "degraded": []}), started)
        return scores
    except DBAPIError as exc:
        sqlstate = getattr(exc.orig, "sqlstate", None)
        logger.warning(
            "Native retrieval experience_scores failed with DBAPIError (sqlstate=%s): %s",
            sqlstate,
            exc,
        )
        _record(
            Candidates([], {"kind": "experience_scores", "degraded": ["experience_scores_db_error"]}),
            started,
        )
        return {}


def eligible_knowledge(owner_id, excluded):
    query = select(KnowledgeItem).where(
        KnowledgeItem.owner_id == owner_id,
        KnowledgeItem.status == "active",
        KnowledgeItem.expires_at > func.statement_timestamp(),
        KnowledgeItem.scope_tree_id.is_(None),
        KnowledgeItem.scope_room_id.is_(None),
    )
    return (
        query.where(func.lower(KnowledgeItem.domain).not_in(excluded))
        if excluded
        else query
    )


# A snapshot key changes when a writer commits, including permission and model updates.
# Bypass transactions with local writes; their results need not be visible to other sessions.
_result_cache = OrderedDict()
_cache_lock = Lock()
_sparse_workers = ThreadPoolExecutor(max_workers=2, thread_name_prefix="retrieval-fts")
_sparse_slots = BoundedSemaphore(2)


_samples = deque(maxlen=2048)


def _record(result, started):
    with _cache_lock:
        _samples.append(
            (
                monotonic(),
                (monotonic() - started) * 1000,
                bool(result.diagnostics.get("result_cache_hit")),
                bool(result.diagnostics.get("degraded")),
            )
        )
    return result


def telemetry():
    now = monotonic()
    with _cache_lock:
        samples = [item for item in _samples if item[0] >= now - 300]
    n = len(samples)
    elapsed = sorted(item[1] for item in samples)
    return {
        "window_seconds": 300,
        "sample_cap": 2048,
        "queries": n,
        "qps": n / 300,
        "cache_ratio": sum(item[2] for item in samples) / n if n else None,
        "degraded_queries": sum(item[3] for item in samples),
        "latency_ms": {
            str(p): elapsed[ceil(p * n / 100) - 1] if n else None for p in (50, 95, 99)
        },
    }


def _lookup(key):
    if key is None:
        return None
    with _cache_lock:
        entry = _result_cache.get(key)
        if entry and entry[0] > monotonic():
            _result_cache.move_to_end(key)
            return entry[1]
        _result_cache.pop(key, None)
    return None


def _remember(key, result):
    if key is None:
        return
    with _cache_lock:
        _result_cache[key] = (monotonic() + 10, result)
        if len(_result_cache) > 256:
            _result_cache.popitem(last=False)


def search(
    db,
    user,
    kind,
    query_text,
    vector,
    policy,
    deadline,
    *,
    excluded=(),
    limit=None,
    priority="required",
    expanded=False,
):
    search_started = monotonic()
    deadline = min(deadline, search_started + policy.native_search_ms / 1000)
    if deadline <= search_started:
        return _record(
            Candidates([], {"kind": kind, "degraded": ["deadline"]}), search_started
        )
    valid_vector = bool(
        vector
        and len(vector.values) == 1024
        and any(vector.values)
        and all(isfinite(value) for value in vector.values)
    )
    encoded = str(vector.values) if valid_vector else None
    mode = _rank_mode(
        query_text, policy.native_rank_mode, valid_vector, priority, expanded
    )
    limit = limit or policy.native_candidates
    user = db.get(User, user.id, populate_existing=True)
    if user is None or not user.is_active:
        return Candidates([], {"kind": kind, "degraded": ["access_revoked"]})
    if kind == "knowledge":
        base = eligible_knowledge(user.id, excluded)
        key = KnowledgeItem.id
        words = literal_column("array_to_tsvector(at_search_terms(statement))")
        generation = (
            literal_column("embedding->>'model'"),
            literal_column("embedding->>'digest'"),
        )
    elif kind == "experience":
        base = visible_cases(user).where(ExperienceCase.archived.is_(False))
        key = ExperienceCase.id
        words = literal_column(
            "array_to_tsvector(at_search_terms(requirements->>'objective'))"
        )
        generation = (ExperienceEmbedding.model, ExperienceEmbedding.digest)
    else:
        raise ValueError("unknown memory type")
    base = base.with_only_columns(key, maintain_column_froms=True)
    info = {
        "kind": kind,
        "dense": "unavailable",
        "lexical": "postgres_fts",
        "rank_mode": mode,
        "degraded": [],
    }
    info["result_cache_hit"] = False
    snapshot, writer = db.execute(
        text(
            "SELECT pg_current_snapshot()::text, pg_current_xact_id_if_assigned()::text"
        )
    ).one()
    cache_key = None
    if (
        writer is None
        and not (db.new or db.dirty or db.deleted)
        and deadline > monotonic()
    ):
        digest = sha256(query_text.encode()).digest()
        vkey = (
            (vector.model, vector.digest, sha256(encoded.encode()).digest())
            if encoded
            else None
        )
        cache_key = (
            db.get_bind(),
            snapshot,
            user.id,
            user.is_admin,
            user.tree_access_mode,
            kind,
            tuple(sorted(excluded)),
            digest,
            vkey,
            policy.native_exact_limit,
            policy.native_ann_enabled,
            policy.native_ef_search,
            policy.native_ivf_probes,
            policy.native_search_ms,
            mode,
            limit,
        )
        cached = _lookup(cache_key)
        if cached is not None:
            cached_scope = (
                set(cached.ids) | set(cached.dense_ids) | set(cached.sparse_ids)
            )
            visible = set(db.scalars(base.where(key.in_(cached_scope))))
            if visible == cached_scope:
                return _record(
                    Candidates(
                        list(cached.ids),
                        {
                            **cached.diagnostics,
                            "dense_ms": 0,
                            "lexical_ms": 0,
                            "result_cache_hit": True,
                        },
                        cached.dense_ids,
                        cached.sparse_ids,
                        dict(cached.semantic_scores),
                    ),
                    search_started,
                )
    dense_ids, sparse_ids = [], []
    best = {}

    def lexical_lookup(session):
        began = monotonic()
        with session.begin_nested():
            previous = _budget(session, deadline)
            tsquery = func.at_lexical_query(query_text[:3500])
            ranked = list(
                session.scalars(
                    base.where(words.op("@@")(tsquery))
                    .order_by(func.ts_rank(words, tsquery).desc(), key)
                    .limit(limit)
                )
            )
            _setting(session, "statement_timeout", previous)
        return ranked, round((monotonic() - began) * 1000, 2)

    engine = db.get_bind()
    future = None
    if (
        valid_vector
        and mode not in ("dense", "lexical")
        and cache_key
        and isinstance(engine, Engine)
        and _sparse_slots.acquire(blocking=False)
    ):

        def independent_lookup():
            try:
                with Session(engine) as session:
                    return lexical_lookup(session)
            finally:
                _sparse_slots.release()

        future = _sparse_workers.submit(independent_lookup)
    info["parallel"] = future is not None
    started = monotonic()
    dense_deadline = deadline
    if future is None and mode != "lexical":
        # Preserve time for keyword fallback even when all spare connections are busy.
        reserve = min(0.25, max(0.0, deadline - started) * 0.35)
        dense_deadline -= reserve
    if valid_vector and mode != "lexical":
        relation = (
            "learning_embeddings" if kind == "experience" else "learning_knowledge"
        )
        dense = (
            base.join(ExperienceEmbedding, ExperienceEmbedding.case_id == key)
            if kind == "experience"
            else base
        )
        dense = dense.where(
            column("native_state") == "ready",
            generation[0] == vector.model,
            generation[1] == vector.digest,
        )
        queries = [(relation, dense, literal_column("native_embedding"))]
        if kind == "knowledge":
            versions = table(
                "learning_knowledge_vectors",
                column("knowledge_id"),
                column("model"),
                column("digest"),
                column("native_embedding"),
            )
            aux = base.join(versions, versions.c.knowledge_id == key).where(
                versions.c.model == vector.model, versions.c.digest == vector.digest
            )
            queries.append(
                ("learning_knowledge_vectors", aux, versions.c.native_embedding)
            )
        profiles = (
            _profiles(db, [name for name, _, _ in queries], vector, user.id)
            if policy.native_ann_enabled
            else {}
        )
        params = {"embedding": encoded}
        for name, query, embedding in queries:
            try:
                pairs, route, notes = _nearest(
                    db,
                    query,
                    key,
                    embedding,
                    params,
                    policy,
                    limit,
                    dense_deadline,
                    profiles.get(name),
                )
                info["degraded"].extend(notes)
                if name == relation:
                    info["dense"] = route
                elif pairs:
                    info["additional_generation_route"] = route
                    info["additional_generation_count"] = len(pairs)
                for identity, value in pairs:
                    best[identity] = min(best.get(identity, float("inf")), value)
            except (TimeoutError, DBAPIError) as exc:
                _recover_timeout(
                    exc, info, "dense" if name == relation else "generation"
                )
        dense_ids = nsmallest(
            limit, best, key=lambda identity: (best[identity], identity)
        )
    info["dense_ms"] = round((monotonic() - started) * 1000, 2)
    try:
        if future is not None:
            sparse_ids, lexical_ms = future.result(
                timeout=max(0.0, deadline - monotonic())
            )
        elif mode != "dense" or len(dense_ids) < min(3, limit):
            sparse_ids, lexical_ms = lexical_lookup(db)
        else:
            lexical_ms = 0.0
            info["lexical"] = "skipped_dense_only"
    except (FutureTimeout, DBAPIError) as exc:
        _recover_timeout(exc, info, "lexical")
        lexical_ms = None
    info.update(
        lexical_ms=lexical_ms, dense_count=len(dense_ids), lexical_count=len(sparse_ids)
    )
    fusion_started = monotonic()
    ids = reciprocal_ranks(
        [dense_ids, sparse_ids],
        limit,
        weights=(1.0, 1.5) if mode == "weighted_rrf" else None,
    )
    info["fusion_ms"] = round((monotonic() - fusion_started) * 1000, 3)
    info["fused_count"] = len(ids)
    semantic_scores = {key: max(0.0, min(1.0, 1.0 - best[key])) for key in dense_ids if isfinite(best[key])}
    result = Candidates(ids, info, tuple(dense_ids), tuple(sparse_ids), semantic_scores)
    if not info["degraded"]:
        _remember(cache_key, result)
    return _record(result, search_started)


def _rank_mode(query, mode, vector_available, priority, expanded):
    if not vector_available or mode == "lexical":
        return "lexical"
    if mode != "adaptive":
        return mode
    # Standards, technical identifiers and measurements benefit from literal matches.
    if re.search(
        r"(?i)\b[a-z]+[-.]?\d+[a-z0-9.-]*\b|\b\d+(?:[.,]\d+)?\s*(?:ms|gb|kg|mm|%)",
        query,
    ):
        return "weighted_rrf"
    return "rrf" if expanded or priority == "critical" else "dense"


def _profiles(db, relations, vector, owner):
    names = {}
    for relation in relations:
        scopes = (owner, None) if relation == "learning_knowledge" else (None,)
        for scope in scopes:
            for strategy in STRATEGIES:
                names[
                    index_name(relation, vector.model, vector.digest, strategy, scope)
                ] = (relation, strategy, scope is not None)
        names[legacy_name(relation, vector.model, vector.digest)] = (
            relation,
            "fp32_hnsw",
            False,
        )
    ready = set(
        db.scalars(
            text("""SELECT idx.relname FROM pg_index i JOIN pg_class idx ON idx.oid=i.indexrelid
        WHERE idx.relname=ANY(:names) AND idx.relnamespace='public'::regnamespace
        AND i.indisvalid AND i.indisready"""),
            {"names": list(names)},
        )
    )
    profiles = {}
    for name, (relation, strategy, tenant_scoped) in names.items():
        if name in ready and relation not in profiles:
            profiles[relation] = strategy, tenant_scoped
    return profiles


def _nearest(db, base, key, embedding, params, policy, limit, deadline, profile):
    exact_distance = embedding.op("<=>")(text("CAST(:embedding AS public.vector)"))
    exact = (
        base.add_columns(exact_distance.label("distance"))
        .order_by(exact_distance + 0.0, key)
        .limit(limit)
    )

    def run(statement, effort=None):
        with db.begin_nested():
            previous = _budget(db, deadline)
            settings = {}
            if effort is not None:
                strategy, _ = profile
                settings = (
                    {
                        "ivfflat.probes": str(effort),
                        "ivfflat.iterative_scan": "relaxed_order",
                    }
                    if strategy == "half_ivf"
                    else {
                        "hnsw.ef_search": str(effort),
                        "hnsw.iterative_scan": "strict_order",
                        "hnsw.max_scan_tuples": "5000",
                    }
                )
                settings["plan_cache_mode"] = "force_custom_plan"
                for name in settings:
                    prior = db.scalar(select(func.current_setting(name, True)))
                    _setting(db, name, settings[name])
                    settings[name] = prior
            result = list(db.execute(statement, params))
            for name, prior in settings.items():
                if prior:
                    _setting(db, name, prior)
                else:
                    db.execute(text(f"SET LOCAL {name} TO DEFAULT"))
            _setting(db, "statement_timeout", previous)
        return result

    if not profile:
        return run(exact), "exact", []
    # Tenant-wide indexes can use ANN without scanning a count prefix. Other indexes
    # still get an exact option for narrowly filtered ACLs.
    if not profile[1]:
        threshold = policy.native_exact_limit
        with db.begin_nested():
            previous = _budget(db, deadline)
            more = db.scalar(select(base.offset(threshold).limit(1).exists()))
            _setting(db, "statement_timeout", previous)
        if not more:
            return run(exact), "exact", []

    strategy, tenant_scoped = profile
    effort = (
        policy.native_ivf_probes if strategy == "half_ivf" else policy.native_ef_search
    )
    fetch = limit if strategy == "fp32_hnsw" else 2 * limit
    # Cast through SQLAlchemy so both base columns and joined generations bind correctly.
    if strategy == "fp32_hnsw":
        approximate = (
            base.add_columns(exact_distance.label("distance"))
            .order_by(exact_distance)
            .limit(fetch)
        )
    else:
        from sqlalchemy import cast
        from sqlalchemy.types import UserDefinedType

        class HalfVector(UserDefinedType):
            cache_ok = True

            def get_col_spec(self, **kw):
                return "public.halfvec(1024)"

        distance = cast(embedding, HalfVector()).op("<=>")(
            text("CAST(:embedding AS public.halfvec(1024))")
        )
        pool = (
            base.add_columns(exact_distance.label("distance"))
            .order_by(distance)
            .limit(fetch)
            .cte("nearest")
            .prefix_with("MATERIALIZED")
        )
        approximate = select(*pool.c).order_by(pool.c.distance, pool.c[0]).limit(limit)
    route = strategy + ("_tenant" if tenant_scoped else "")
    rows = run(approximate, effort)
    if len(rows) >= limit:
        return rows, route, []
    if deadline - monotonic() >= 0.1:
        ceiling = 96 if strategy == "half_ivf" else 320
        wider_effort = min(ceiling, effort * 2)
        if wider_effort > effort:
            try:
                wider = run(approximate, wider_effort)
                if len(wider) >= limit:
                    return wider, route + "_expanded", []
                if len(wider) > len(rows):
                    rows = wider
            except (TimeoutError, DBAPIError) as exc:
                notes = {"degraded": ["ann_shortage"]}
                _recover_timeout(exc, notes, "ann_expansion")
                return rows, route, notes["degraded"]
    if deadline - monotonic() >= 0.05:
        try:
            return run(exact), "exact_after_shortage", []
        except (TimeoutError, DBAPIError) as exc:
            notes = {"degraded": ["ann_shortage"]}
            _recover_timeout(exc, notes, "exact_fallback")
            return rows, route, notes["degraded"]
    return rows, route, ["ann_shortage"]


def _setting(db, name, value):
    return db.scalar(select(func.set_config(name, value, True)))


def _budget(db, deadline):
    remaining = int(1000 * (deadline - monotonic()))
    if remaining <= 0:
        raise TimeoutError()
    previous = db.scalar(select(func.current_setting("statement_timeout")))
    _setting(db, "statement_timeout", str(min(remaining, 3000)))
    return previous


def _recover_timeout(exc, info, stage):
    if isinstance(exc, DBAPIError):
        sqlstate = getattr(exc.orig, "sqlstate", None)
        if sqlstate == "57014":
            info["degraded"].append(stage + "_timeout")
        else:
            logger.warning(
                "Native retrieval %s degraded on DBAPIError (sqlstate=%s): %s",
                stage,
                sqlstate,
                exc,
            )
            info["degraded"].append(stage + "_db_error")
        return
    info["degraded"].append(stage + "_timeout")


def _estimate_evidence_cost(text_value: str) -> int:
    """Char-weighted cost estimator preventing 3x UTF-8 byte over-counting for Thai/non-ASCII text."""
    if not text_value:
        return 1
    ascii_chars = sum(1 for ch in text_value if ord(ch) < 128)
    non_ascii_chars = len(text_value) - ascii_chars
    return max(1, ceil(ascii_chars + non_ascii_chars * 1.2))


def allocate_evidence(
    rows,
    requirements,
    related,
    applicable,
    tokens,
    max_items,
    max_tokens,
    *,
    verified_ids=frozenset(),
):
    """Greedy marginal concept coverage with relevance/diversity tie breaking."""
    requirements = sorted(
        requirements, key=lambda r: (not r.is_required, -r.weight, r.id)
    )
    concepts = [tokens(r.description) for r in requirements]
    pool = []
    for rank, row in enumerate(rows):
        words = tokens(row.text)
        costs = _estimate_evidence_cost(row.text)
        semantic = getattr(row, "semantic_by_requirement", {})
        supports = [
            max(len(words & target) / max(1, len(target)), semantic.get(r.id, 0.0) * .65)
            if related(r, row) and not applicable(r, row)
            else 0.0
            for r, target in zip(requirements, concepts)
        ]
        pool.append((rank, row, costs, supports, words))
    chosen, covered, used_words = [], [0.0] * len(requirements), set()
    while pool and len(chosen) < max_items:

        def priority(item):
            rank, row, _, supports, words = item
            required = sum(
                r.weight * max(0, s - best)
                for r, s, best in zip(requirements, supports, covered)
                if r.is_required
            )
            other = sum(
                r.weight * max(0, s - best)
                for r, s, best in zip(requirements, supports, covered)
                if not r.is_required
            )
            novelty = len(words - used_words) / max(1, len(words))
            new_required = sum(
                r.weight
                for r, s, old in zip(requirements, supports, covered)
                if r.is_required and s > 0 and old == 0
            )
            return (
                row.id in verified_ids,
                new_required,
                required,
                other,
                max(supports, default=0),
                novelty,
                -rank,
            )

        fits = [item for item in pool if item[2] <= max_tokens]
        if not fits:
            break
        best = max(fits, key=priority)
        pool.remove(best)
        _, row, cost, supports, words = best
        chosen.append(row)
        max_tokens -= cost
        covered = [max(v, s) for v, s in zip(covered, supports)]
        used_words.update(words)
    return chosen
