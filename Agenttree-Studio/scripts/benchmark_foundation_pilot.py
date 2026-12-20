"""Controlled, small PostgreSQL pilot against one frozen synthetic corpus."""

import json
import math
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import psycopg

DSN = os.environ["AGENTTREE_STUDIO_DATABASE_URL"].replace("+psycopg", "")
SOURCE = "at_bench_e6dee24c6f544fe78d5e8f630f308a37.bench_documents"
SCOPES = ((0, None), (0, 4), (0, 0), (1, None), (1, 4), (1, 0))
VECTOR = "embedding <=> %(vector)s::vector"
HALF = "embedding::halfvec(1024) <=> %(vector)s::halfvec(1024)"


def connect(schema):
    conn = psycopg.connect(DSN, autocommit=True)
    if conn.execute("SELECT current_database()").fetchone()[0] != "retrieval_stage":
        conn.close()
        raise RuntimeError("Requires isolated synthetic staging")
    conn.execute(f"SET search_path={schema},public")
    conn.execute("SET statement_timeout='12s'")
    return conn


def emit(**data):
    print(json.dumps(data), flush=True)


def query(scope, mode):
    owner, bound = scope
    where = f"tenant={owner}" + (f" AND bucket<={bound}" if bound is not None else "")
    if mode == "exact":
        return f"SELECT id FROM pilot WHERE {where} ORDER BY ({VECTOR})+0.0,id LIMIT 50"
    if mode == "legacy_cap":
        return f"""WITH recent AS MATERIALIZED (
            SELECT id,embedding FROM pilot WHERE {where} ORDER BY id DESC LIMIT 240)
            SELECT id FROM recent ORDER BY ({VECTOR})+0.0,id LIMIT 50"""
    return f"""WITH ann AS MATERIALIZED (SELECT id FROM pilot WHERE {where} ORDER BY {HALF} LIMIT 100)
        SELECT p.id FROM ann JOIN pilot p USING(id) WHERE {where} ORDER BY p.{VECTOR},p.id LIMIT 50"""


def samples(schema, scope, mode, jobs, clients):
    stmt = query(scope, mode)

    def worker(batch):
        with connect(schema) as connection:
            connection.execute("SET hnsw.ef_search=160")
            connection.execute("SET hnsw.iterative_scan=strict_order")
            result = []
            for i, vector, gold in batch:
                start = time.perf_counter()
                found = {r[0] for r in connection.execute(stmt, {"vector": vector})}
                result.append(
                    dict(
                        query=i,
                        ms=(time.perf_counter() - start) * 1000,
                        recall=len(found & gold) / len(gold),
                        returned=len(found),
                    )
                )
            return result

    # Each client's setup is amortized over its queries.
    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=clients) as pool:
        data = sum(pool.map(worker, [jobs[i::clients] for i in range(clients)]), [])
    wall = time.perf_counter() - started
    times = sorted(row["ms"] for row in data)
    return dict(
        samples=data,
        qps=len(data) / wall,
        latency_ms={
            p: times[math.ceil(p * len(times) / 100) - 1] for p in (50, 95, 99)
        },
    )


def main():
    schema = "at_foundation_" + uuid4().hex
    with connect(schema) as db:
        db.execute(f"CREATE SCHEMA {schema}")
        db.execute("SET statement_timeout='90s'")
        db.execute("SET maintenance_work_mem='96MB'")
        db.execute("SET max_parallel_maintenance_workers=0")
        db.execute(f"""CREATE UNLOGGED TABLE pilot AS SELECT id,tenant,mod(id/20,20) AS bucket,embedding
                    FROM {SOURCE} WHERE id<=10000""")
        db.execute("ALTER TABLE pilot ADD PRIMARY KEY(id)")
        db.execute("CREATE INDEX pilot_scope ON pilot(tenant,bucket,id)")
        db.execute("ANALYZE pilot")
        db.execute("SELECT setseed(0.621)")
        vectors = [
            db.execute("""SELECT ARRAY(SELECT (random()*2-1)::real
                    FROM generate_series(1,1024))::vector::text""").fetchone()[0]
            for _ in range(20)
        ]
        jobs = {}
        counts = {}
        for scope in SCOPES:
            term = query(scope, "exact")
            jobs[scope] = [
                (i, v, {row[0] for row in db.execute(term, {"vector": v})})
                for i, v in enumerate(vectors)
            ]
            owner, bound = scope
            counts[scope] = db.execute(
                "SELECT count(*) FROM pilot WHERE tenant=%s AND bucket<=%s",
                (owner, bound if bound is not None else 19),
            ).fetchone()[0]
        emit(
            stage="environment",
            schema=schema,
            seed=0.621,
            records=10000,
            queries=20,
            version=db.execute("SELECT current_setting('server_version')").fetchone()[
                0
            ],
        )
        for mode in ("exact", "legacy_cap", "tenant_half_hnsw", "filter_half_hnsw"):
            if mode == "tenant_half_hnsw":
                for owner in (0, 1):
                    start = time.perf_counter()
                    db.execute(f"""CREATE INDEX pilot_owner_{owner} ON pilot USING hnsw
                            ((embedding::halfvec(1024)) halfvec_cosine_ops) WITH(m=16,ef_construction=64)
                            WHERE tenant={owner}""")
                    emit(
                        stage="build",
                        mode=mode,
                        tenant=owner,
                        seconds=time.perf_counter() - start,
                        bytes=db.execute(
                            f"SELECT pg_relation_size('pilot_owner_{owner}')"
                        ).fetchone()[0],
                    )
            if mode == "filter_half_hnsw":
                for owner, bound in SCOPES:
                    if bound is not None:
                        start = time.perf_counter()
                        db.execute(f"""CREATE INDEX pilot_filter_{owner}_{bound} ON pilot USING hnsw
                            ((embedding::halfvec(1024)) halfvec_cosine_ops) WITH(m=16,ef_construction=64)
                            WHERE tenant={owner} AND bucket<={bound}""")
                        emit(
                            stage="build",
                            mode=mode,
                            tenant=owner,
                            bucket=bound,
                            seconds=time.perf_counter() - start,
                            bytes=db.execute(
                                f"SELECT pg_relation_size('pilot_filter_{owner}_{bound}')"
                            ).fetchone()[0],
                        )
            for scope in SCOPES:
                for clients in (1, 10):
                    emit(
                        stage="measure",
                        mode=mode,
                        tenant=scope[0],
                        bucket=scope[1],
                        eligible=counts[scope],
                        clients=clients,
                        **samples(schema, scope, mode, jobs[scope], clients),
                    )
                db.execute("SET hnsw.ef_search=160")
                db.execute("SET hnsw.iterative_scan=strict_order")
                stmt = query(scope, mode)
                plan = db.execute(
                    "EXPLAIN (ANALYZE,BUFFERS) " + stmt, {"vector": vectors[0]}
                ).fetchall()
                emit(
                    stage="plan",
                    mode=mode,
                    tenant=scope[0],
                    bucket=scope[1],
                    plan=[re.sub(r"'\[[^\]]+\]'", "'[vector]'", r[0]) for r in plan],
                )


if __name__ == "__main__":
    main()
