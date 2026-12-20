"""FTS + dense RRF timed on the same isolated million-vector synthetic corpus."""

import argparse
import concurrent.futures
import json
import math
import os
import re
import statistics
import time

import psycopg
from backend.learning.native_retrieval import reciprocal_ranks

parser = argparse.ArgumentParser()
parser.add_argument("schema")
parser.add_argument("--layout",choices=("global","partitioned","exact"),default="global")
args = parser.parse_args()
if not re.fullmatch("at_bench_[0-9a-f]{32}", args.schema):
    raise SystemExit("Invalid experiment namespace")
dsn = os.environ["AGENTTREE_STUDIO_DATABASE_URL"].replace("+psycopg", "")


def connect():
    db = psycopg.connect(dsn)
    if db.execute("select current_database()").fetchone()[0] != "retrieval_stage":
        raise ValueError("Requires isolated staging")
    db.execute(f"SET search_path={args.schema},public")
    return db


def run(input_query):
    i, probe = input_query
    tenant = int(i % 3 == 0)
    term = "tag" + str(i % 777)
    with connect() as db:
        db.execute("SET LOCAL hnsw.iterative_scan=strict_order")
        db.execute("SET LOCAL hnsw.ef_search=80")
        start = time.perf_counter()
        if args.layout=="partitioned":
            stmt="""WITH hits AS MATERIALIZED (SELECT id,embedding FROM bench_p WHERE tenant=%s
                   ORDER BY embedding::halfvec(1024) <=> %s::halfvec(1024) LIMIT 100)
                   SELECT id FROM hits ORDER BY embedding <=> %s::vector,id LIMIT 50"""
            params=(tenant,probe,probe)
        else:
            order = "(embedding <=> %s::vector)+0.0,id" if args.layout=="exact" else "embedding <=> %s::vector"
            stmt=f"SELECT id FROM bench_documents WHERE tenant=%s ORDER BY {order} LIMIT 50"
            params=(tenant,probe)
        dense=[r[0] for r in db.execute(stmt,params)]
        mid = time.perf_counter()
        lex = [
            r[0]
            for r in db.execute(
                """SELECT id FROM bench_words WHERE tenant=%s AND words @@ plainto_tsquery('simple',%s)
            ORDER BY ts_rank(words,plainto_tsquery('simple',%s)) DESC,id LIMIT 50""",
                (tenant, term, term),
            )
        ]
        fused_start = time.perf_counter()
        ranked = reciprocal_ranks([dense, lex], 50)
        end = time.perf_counter()
        return dict(
            id=i,
            tenant=tenant,
            dense_ms=(mid - start) * 1000,
            lexical_ms=(fused_start - mid) * 1000,
            fusion_ms=(end - fused_start) * 1000,
            total_ms=(end - start) * 1000,
            returned=len(ranked),
        )


with connect() as db:
    n = db.execute("select count(*) from bench_documents").fetchone()[0]
    if n != 1000000:
        raise ValueError("Run the million-record dense experiment first")
    db.execute(
        """CREATE UNLOGGED TABLE IF NOT EXISTS bench_words(id integer primary key, tenant integer, words tsvector)"""
    )
    db.execute("""INSERT INTO bench_words SELECT id,tenant,to_tsvector('simple','version v2 tag'||mod(id,777)::text)
                  FROM bench_documents ON CONFLICT DO NOTHING""")
    db.execute(
        "CREATE INDEX IF NOT EXISTS bench_words_gin ON bench_words USING gin(words)"
    )
    db.execute("ANALYZE bench_words")
    db.commit()
    db.execute("select setseed(0.291)")
    probes = [
        (
            i,
            db.execute(
                "select array(select (random()*2-1)::real from generate_series(1,1024))::vector::text"
            ).fetchone()[0],
        )
        for i in range(30)
    ]
    print(
        json.dumps(
            {
                "stage": "lexical_setup",
                "rows": n,
                "table_bytes": db.execute(
                    "select pg_table_size('bench_words')"
                ).fetchone()[0],
                "gin_bytes": db.execute(
                    "select pg_relation_size('bench_words_gin')"
                ).fetchone()[0],
            }
        ),
        flush=True,
    )
    if args.layout=="partitioned" and db.execute("select count(*) from bench_p").fetchone()[0]!=n:
        raise ValueError("partition load incomplete")
    if args.layout=="global" and not db.execute(
        "select exists(select 1 from pg_index where indexrelid=to_regclass('bench_hnsw') and indisvalid)"
    ).fetchone()[0]:
        raise SystemExit(
            "Dense index build is pending: repeat after the benchmark finishes"
        )
start = time.perf_counter()
with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
    rows = list(pool.map(run, probes))
duration = time.perf_counter() - start
timings = sorted(r["total_ms"] for r in rows)
print(
    json.dumps(
        dict(
            stage="hybrid",
            corpus="synthetic",layout=args.layout,
            clients=10,
            samples=rows,
            qps=len(rows) / duration,
            percentiles_ms={
                str(p): timings[math.ceil(p * len(rows) / 100) - 1]
                for p in (50, 95, 99)
            },
        )
    )
)
