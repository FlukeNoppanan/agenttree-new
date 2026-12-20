"""Isolated pgvector scale experiment. Emits one JSON record per sample to stdout."""

import argparse
import concurrent.futures
import json
import math
import re
import os
import time

import psycopg
from uuid import uuid4

namespace = "at_bench_" + uuid4().hex

parser = argparse.ArgumentParser()
parser.add_argument(
    "--sizes", type=int, nargs="+", default=[1000, 10000, 100000, 1000000]
)
parser.add_argument("--clients", type=int, default=10)
parser.add_argument("--queries", type=int, default=30)
args = parser.parse_args()
dsn = os.environ["AGENTTREE_STUDIO_DATABASE_URL"].replace("+psycopg", "")
query = "SELECT id FROM bench_documents WHERE tenant=%s ORDER BY embedding <=> %s::vector LIMIT 50"


def emit(**fields):
    print(json.dumps(fields), flush=True)


def sample(pair):
    i, vector, tenant, gold, ef = pair
    with psycopg.connect(dsn) as worker:
        worker.execute(f"SET LOCAL search_path={namespace},public")
        worker.execute("SELECT set_config('hnsw.ef_search',%s,true)", (str(ef),))
        worker.execute("SET LOCAL hnsw.iterative_scan=strict_order")
        start = time.perf_counter()
        ids = [r[0] for r in worker.execute(query, (tenant, vector))]
        elapsed = (time.perf_counter() - start) * 1000
    return dict(
        query_id=i,
        tenant=tenant,
        ms=elapsed,
        recall=len(set(ids) & gold) / max(1, len(gold)),
        returned=len(ids),
    )


with psycopg.connect(dsn, autocommit=True) as db:
    if db.execute("select current_database()").fetchone()[0] != "retrieval_stage":
        raise SystemExit("requires isolated retrieval_stage database")
    db.execute("CREATE EXTENSION IF NOT EXISTS vector")
    db.execute(
        f"CREATE SCHEMA {namespace}"
    )  # refuse to overwrite any previous experiment
    db.execute(f"SET search_path={namespace},public")
    emit(stage="environment", schema=namespace, seed=0.417, queries=args.queries)
    db.execute("SET maintenance_work_mem='160MB'")
    db.execute("SET max_parallel_maintenance_workers=1")
    db.execute("SELECT setseed(0.417)")
    db.execute(
        "CREATE UNLOGGED TABLE bench_documents(id integer PRIMARY KEY,tenant integer NOT NULL,embedding vector(1024) NOT NULL)"
    )
    previous = 0
    for size in args.sizes:
        if not previous < size <= 1000000:
            raise ValueError("sizes must increase up to one million")
        start = time.perf_counter()
        for base in range(previous, size, 1000):
            db.execute(
                """INSERT INTO bench_documents
                SELECT i, CASE WHEN mod(i,20)=0 THEN 1 ELSE 0 END,
                ARRAY(SELECT (random()*2-1)::real FROM generate_series(1,1024) k WHERE i>0)::vector
                FROM generate_series(%s::integer,%s::integer) i""",
                (base + 1, min(base + 1000, size)),
            )
        db.execute("ANALYZE bench_documents")
        emit(
            stage="insert",
            size=size,
            seconds=time.perf_counter() - start,
            table_bytes=db.execute(
                "select pg_table_size('bench_documents')"
            ).fetchone()[0],
        )
        probes = []
        for i in range(args.queries):
            vector = db.execute(
                "SELECT ARRAY(SELECT (random()*2-1)::real FROM generate_series(1,1024))::vector::text"
            ).fetchone()[0]
            tenant = int(i % 3 == 0)
            start = time.perf_counter()
            gold = {r[0] for r in db.execute(query, (tenant, vector))}
            emit(
                stage="exact",
                size=size,
                query_id=i,
                ms=(time.perf_counter() - start) * 1000,
                tenant=tenant,
            )
            probes.append((i, vector, tenant, gold))
        start = time.perf_counter()
        db.execute(
            "CREATE INDEX bench_hnsw ON bench_documents USING hnsw(embedding vector_cosine_ops) WITH(m=16, ef_construction=64)"
        )
        emit(
            stage="build",
            size=size,
            seconds=time.perf_counter() - start,
            index_bytes=db.execute("select pg_relation_size('bench_hnsw')").fetchone()[
                0
            ],
        )
        for ef in (40, 80, 160):
            start = time.perf_counter()
            with concurrent.futures.ThreadPoolExecutor(
                max_workers=args.clients
            ) as executor:
                results = list(executor.map(sample, [(*probe, ef) for probe in probes]))
            wall = time.perf_counter() - start
            timings = sorted(x["ms"] for x in results)
            emit(
                stage="query",
                size=size,
                ef_search=ef,
                clients=args.clients,
                qps=len(results) / wall,
                percentiles_ms={
                    str(p): timings[math.ceil(p * len(timings) / 100) - 1]
                    for p in (50, 95, 99)
                },
                samples=results,
            )
        plan = db.execute(
            "EXPLAIN (ANALYZE,BUFFERS) " + query, (0, probes[0][1])
        ).fetchall()
        emit(
            stage="plan",
            size=size,
            plan=[
                re.sub(r"'\[[^\]]+\]'", "'[vector]'", row[0])
                for row in plan
            ],
        )
        if size != args.sizes[-1]:
            db.execute(f"DROP INDEX {namespace}.bench_hnsw")
        previous = size
