"""Measure small indexed writes in rolled-back tables and first/repeated reads."""

import json
import os
from time import perf_counter

import psycopg

dsn = os.environ["AGENTTREE_STUDIO_DATABASE_URL"].replace("+psycopg", "")
source = "at_bench_e6dee24c6f544fe78d5e8f630f308a37.bench_documents"
with psycopg.connect(dsn) as db:
    if db.execute("SELECT current_database()").fetchone()[0] != "retrieval_stage":
        raise SystemExit("Requires isolated retrieval_stage")
    count = 1000
    db.execute(
        "CREATE TEMP TABLE writes(id int PRIMARY KEY, embedding vector(1024), status bool default true)"
    )
    db.execute(
        "CREATE INDEX ON writes USING hnsw ((embedding::halfvec(1024)) halfvec_cosine_ops)"
    )
    measured = {}
    for stage, stmt in (
        (
            "insert",
            f"INSERT INTO writes(id,embedding) SELECT id,embedding FROM {source} WHERE id<=1000",
        ),
        ("update", "UPDATE writes SET status=false WHERE id<=1000"),
    ):
        start = perf_counter()
        actual = db.execute(stmt).rowcount
        measured[stage] = dict(rows=actual, ms=(perf_counter() - start) * 1000)
        assert actual == count
    probe = db.execute("SELECT embedding::text FROM writes WHERE id=1").fetchone()[0]
    measured["cache"] = []
    for tag in ("first_observed", "repeat"):
        statement = f"""SELECT id FROM {source} WHERE tenant=0 AND id<=1000
                     ORDER BY (embedding <=> %s::vector)+0.0,id LIMIT 50"""
        root = db.execute(
            "EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) " + statement, (probe,)
        ).fetchone()[0][0]
        plan = root["Plan"]
        measured["cache"].append(
            dict(
                run=tag,
                ms=root["Execution Time"],
                read=plan["Shared Read Blocks"],
                hit=plan["Shared Hit Blocks"],
            )
        )
    db.rollback()
print(json.dumps(measured))
