"""Repeatable filtered-ANN experiments against existing, synthetic staging data."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import math
import os
import re
from time import perf_counter

from backend.learning.native_retrieval import reciprocal_ranks

import psycopg
from psycopg import sql

SOURCE = "at_bench_e6dee24c6f544fe78d5e8f630f308a37"
DISTANCE = "embedding <=> %(query)s::vector"
CONFIGS = {
    "hnsw-fp32": (
        "hnsw",
        "embedding vector_cosine_ops",
        "m=16,ef_construction=64",
        DISTANCE,
        (40, 80, 160, 320),
    ),
    "hnsw-half": (
        "hnsw",
        "(embedding::halfvec(1024)) halfvec_cosine_ops",
        "m=32,ef_construction=128",
        "embedding::halfvec(1024) <=> %(query)s::halfvec(1024)",
        (40, 80, 160, 320),
    ),
    "hnsw-m48": (
        "hnsw",
        "(embedding::halfvec(1024)) halfvec_cosine_ops",
        "m=48,ef_construction=256",
        "embedding::halfvec(1024) <=> %(query)s::halfvec(1024)",
        (80, 160, 320),
    ),
    "hnsw-binary": (
        "hnsw",
        "(binary_quantize(embedding)::bit(1024)) bit_hamming_ops",
        "m=32,ef_construction=128",
        "binary_quantize(embedding)::bit(1024) <~> binary_quantize(%(query)s::vector)::bit(1024)",
        (160, 320, 640),
    ),
    "ivf": (
        "ivfflat",
        "(embedding::halfvec(1024)) halfvec_cosine_ops",
        "",
        "embedding::halfvec(1024) <=> %(query)s::halfvec(1024)",
        (4, 16, 48, 96),
    ),
}


def emit(**row):
    print(json.dumps(row), flush=True)


def summarize(samples):
    ms = sorted(s["ms"] for s in samples)
    return {str(p): ms[math.ceil(p * len(ms) / 100) - 1] for p in (50, 95, 99)}


def run(args):
    dsn = os.environ["AGENTTREE_STUDIO_DATABASE_URL"].replace("+psycopg", "")
    with psycopg.connect(dsn, autocommit=True) as db:
        if db.execute("select current_database()").fetchone()[0] != "retrieval_stage":
            raise SystemExit("Only isolated retrieval_stage is supported")
        db.execute("SET maintenance_work_mem='384MB'")
        db.execute("SET max_parallel_maintenance_workers=2")
        schema = f"at_opt_{args.size}"
        db.execute(
            sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(schema))
        )
        db.execute(f"SET search_path={schema},public")
        present = db.execute("SELECT to_regclass('corpus')").fetchone()[0]
        if not present:
            start = perf_counter()
            db.execute(
                f"""CREATE UNLOGGED TABLE corpus AS SELECT * FROM {SOURCE}.bench_documents WHERE id<={args.size}"""
            )
            db.execute("ALTER TABLE corpus ADD PRIMARY KEY(id)")
            db.execute("ANALYZE corpus")
            emit(
                stage="load",
                size=args.size,
                ms=(perf_counter() - start) * 1000,
                bytes=db.execute("select pg_table_size('corpus')").fetchone()[0],
            )
        if db.execute("select count(*) from corpus").fetchone()[0] != args.size:
            raise RuntimeError("Corpus size mismatch")
        db.execute("""CREATE TABLE IF NOT EXISTS probe_gold(seed float, q int, tenant int, ids int[] NOT NULL,
                     ms double precision NOT NULL, PRIMARY KEY(seed,q))""")
        db.execute("select setseed(0.291)")
        probes = []
        exact = f"SELECT id FROM corpus WHERE tenant=%(tenant)s ORDER BY ({DISTANCE})+0.0,id LIMIT 50"
        for i in range(args.queries):
            vector = db.execute(
                "select array(select (random()*2-1)::real from generate_series(1,1024))::vector::text"
            ).fetchone()[0]
            p = {"query": vector, "tenant": int(i % 3 == 0)}
            saved = db.execute(
                "SELECT ids,ms FROM probe_gold WHERE seed=0.291 AND q=%s", (i,)
            ).fetchone()
            if not saved:
                start = perf_counter()
                gold = [r[0] for r in db.execute(exact, p)]
                ms = (perf_counter() - start) * 1000
                db.execute(
                    "INSERT INTO probe_gold VALUES (0.291,%s,%s,%s,%s)",
                    (i, p["tenant"], gold, ms),
                )
            else:
                gold, ms = saved
            emit(stage="exact", size=args.size, query_id=i, tenant=p["tenant"], ms=ms)
            probes.append((i, p, set(gold)))
        for config in args.methods:
            am, expression, options, order, knobs = CONFIGS[config]
            lists = min(256, max(16, round(math.sqrt(args.size) / 4)))
            if am == "ivfflat":
                options = f"lists={lists}"
            names = []
            start = perf_counter()
            for tenant in (0, 1):
                name = f"opt_{config.replace('-', '_')}_{tenant}"
                names.append(name)
                db.execute(
                    f"CREATE INDEX IF NOT EXISTS {name} ON corpus USING {am} ({expression}) WITH ({options}) WHERE tenant={tenant}"
                )
            emit(
                stage="build",
                size=args.size,
                method=config,
                options=options,
                seconds=perf_counter() - start,
                bytes=sum(
                    db.execute(
                        "select pg_relation_size(%s::regclass)", (nm,)
                    ).fetchone()[0]
                    for nm in names
                ),
            )

            fetch = 300 if config == "hnsw-binary" else 100

            def stmt(tenant):
                return f"""WITH ids AS MATERIALIZED (SELECT id FROM corpus WHERE tenant={tenant}
                         ORDER BY {order} LIMIT {fetch})
                      SELECT c.id FROM ids JOIN corpus c USING(id) WHERE c.tenant={tenant}
                      ORDER BY c.{DISTANCE},c.id LIMIT 50"""

            knob_name = "hnsw.ef_search" if am == "hnsw" else "ivfflat.probes"

            def query(batch, knob):
                with psycopg.connect(dsn, autocommit=True) as conn:
                    conn.execute(f"SET search_path={schema},public")
                    conn.execute(
                        "SELECT set_config(%s,%s,false)", (knob_name, str(knob))
                    )
                    rows = []
                    for i, p, gold in batch:
                        started = perf_counter()
                        found = [r[0] for r in conn.execute(stmt(p["tenant"]), p)]
                        rows.append(
                            dict(
                                query_id=i,
                                tenant=p["tenant"],
                                ms=(perf_counter() - started) * 1000,
                                recall=len(gold.intersection(found)) / len(gold),
                                returned=len(found),
                            )
                        )
                    return rows

            if args.hybrid and config == "ivf":
                hybrid_knob = 16

                def hybrid(batch):
                    with psycopg.connect(dsn, autocommit=True) as conn:
                        conn.execute(f"SET search_path={schema},public")
                        conn.execute(
                            "SELECT set_config('ivfflat.probes',%s,false)",
                            (str(hybrid_knob),),
                        )
                        rows = []
                        for i, p, gold in batch:
                            start = perf_counter()
                            dense = [r[0] for r in conn.execute(stmt(p["tenant"]), p)]
                            mid = perf_counter()
                            sparse = [
                                r[0]
                                for r in conn.execute(
                                    f"""SELECT id FROM {SOURCE}.bench_words WHERE tenant=%s
                              AND words @@ plainto_tsquery('simple',%s)
                              ORDER BY ts_rank(words,plainto_tsquery('simple',%s)) DESC,id LIMIT 50""",
                                    (p["tenant"], f"tag{i % 777}", f"tag{i % 777}"),
                                )
                            ]
                            fusion_start = perf_counter()
                            combined = reciprocal_ranks([dense, sparse], 50)
                            end = perf_counter()
                            rows.append(
                                dict(
                                    query_id=i,
                                    tenant=p["tenant"],
                                    ms=(end - start) * 1000,
                                    dense_ms=(mid - start) * 1000,
                                    fts_ms=(fusion_start - mid) * 1000,
                                    fusion_ms=(end - fusion_start) * 1000,
                                    recall=len(set(dense) & gold) / len(gold),
                                    returned=len(combined),
                                )
                            )
                        return rows

                for clients in args.clients:
                    started = perf_counter()
                    with ThreadPoolExecutor(max_workers=clients) as pool:
                        samples = sum(
                            pool.map(
                                hybrid, [probes[n::clients] for n in range(clients)]
                            ),
                            [],
                        )
                    emit(
                        stage="hybrid",
                        size=args.size,
                        method=config,
                        knob=hybrid_knob,
                        clients=clients,
                        percentiles_ms=summarize(samples),
                        qps=len(samples) / (perf_counter() - started),
                        samples=samples,
                    )
            for knob in () if args.hybrid else knobs:
                if am == "ivfflat" and knob >= lists:
                    continue
                for clients in args.clients:
                    started = perf_counter()
                    with ThreadPoolExecutor(max_workers=clients) as pool:
                        samples = sum(
                            pool.map(
                                lambda batch: query(batch, knob),
                                [probes[n::clients] for n in range(clients)],
                            ),
                            [],
                        )
                    emit(
                        stage="query",
                        size=args.size,
                        method=config,
                        knob=knob,
                        clients=clients,
                        percentiles_ms=summarize(samples),
                        qps=len(samples) / (perf_counter() - started),
                        samples=samples,
                    )
            largest_knob = max(
                knob for knob in knobs if am != "ivfflat" or knob < lists
            )
            db.execute("SELECT set_config(%s,%s,false)", (knob_name, str(largest_knob)))
            for tenant in (0, 1):
                p = next(p for _, p, _ in probes if p["tenant"] == tenant)
                plan = db.execute(
                    "EXPLAIN (ANALYZE,BUFFERS) " + stmt(tenant), p
                ).fetchall()
                emit(
                    stage="plan",
                    size=args.size,
                    method=config,
                    tenant=tenant,
                    plan=[re.sub(r"'\[[^\]]+\]'", "'[vector]'", r[0]) for r in plan],
                )
            # Each benchmark layout gets its own planner opportunity.
            for name in names:
                db.execute(f"DROP INDEX {name}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--size", type=int, choices=(1000, 10000, 100000, 1000000), required=True
    )
    parser.add_argument("--methods", nargs="+", choices=CONFIGS, required=True)
    parser.add_argument(
        "--clients", nargs="+", type=int, choices=(1, 10), default=[1, 10]
    )
    parser.add_argument("--queries", type=int, choices=range(3, 101), default=12)
    parser.add_argument(
        "--hybrid",
        action="store_true",
        help="Measure dense/FTS/RRF on the million-record corpus",
    )
    run(parser.parse_args())
