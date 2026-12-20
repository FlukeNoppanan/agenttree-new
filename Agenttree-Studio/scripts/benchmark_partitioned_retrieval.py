"""Bounded-build million-record HNSW experiment on the existing isolated FP32 corpus.

Partition pruning on tenant, then range partitions sized to keep construction in memory.
All query hits pass through exact FP32 reranking. No change to the application schema.
"""
from concurrent.futures import ThreadPoolExecutor
import argparse
import json
import math
import os
import re
import time
import psycopg

parser=argparse.ArgumentParser()
parser.add_argument("schema")
schema=parser.parse_args().schema
if not re.fullmatch("at_bench_[0-9a-f]{32}",schema):
    raise ValueError("invalid staging namespace")
dsn=os.environ["AGENTTREE_STUDIO_DATABASE_URL"].replace("+psycopg","")
dense_query="""WITH hits AS MATERIALIZED (
    SELECT id,embedding FROM bench_p WHERE tenant=%s
    ORDER BY (embedding::halfvec(1024)) <=> %s::halfvec(1024) LIMIT 100
) SELECT id FROM hits ORDER BY embedding <=> %s::vector,id LIMIT 50"""


def connection():
    db=psycopg.connect(dsn,autocommit=True)
    if db.execute("SELECT current_database()").fetchone()[0]!="retrieval_stage":
        raise ValueError("requires isolated scale database")
    db.execute(f"SET search_path={schema},public")
    return db


def emit(**row):
    print(json.dumps(row),flush=True)


def query(task):
    i,tenant,probe,gold,ef=task
    with connection() as db:
        db.execute("SELECT set_config('hnsw.ef_search',%s,false)",(str(ef),))
        db.execute("SET hnsw.iterative_scan=strict_order")
        start=time.perf_counter()
        result=[row[0] for row in db.execute(dense_query,(tenant,probe,probe))]
        return dict(query_id=i,tenant=tenant,ms=(time.perf_counter()-start)*1000,
                    recall=len(gold & set(result))/len(gold),returned=len(result))


with connection() as db:
    n=db.execute("select count(*) from bench_documents").fetchone()[0]
    if n!=1000000:
        raise ValueError("Expected one million source vectors")
    db.execute("SET maintenance_work_mem='160MB'")
    db.execute("SET max_parallel_maintenance_workers=0")
    db.execute("CREATE UNLOGGED TABLE IF NOT EXISTS bench_p(id int, tenant int, embedding vector(1024) NOT NULL) PARTITION BY LIST(tenant)")
    children=[]
    for tenant,step in ((0,20000),(1,400000)):
        branch=f"bench_p_t{tenant}"
        db.execute(f"CREATE UNLOGGED TABLE IF NOT EXISTS {branch} PARTITION OF bench_p FOR VALUES IN ({tenant}) PARTITION BY RANGE(id)")
        for low in range(1,n+1,step):
            high=min(low+step,n+1)
            name=f"{branch}_{low}"
            db.execute(f"CREATE UNLOGGED TABLE IF NOT EXISTS {name} PARTITION OF {branch} FOR VALUES FROM ({low}) TO ({high})")
            children.append((name,low,high,tenant))
    start=time.perf_counter()
    for name,low,high,tenant in children:
        if not db.execute(f"select exists(select 1 from {name})").fetchone()[0]:
            db.execute(f"INSERT INTO {name} SELECT id,tenant,embedding FROM bench_documents WHERE tenant=%s AND id>=%s AND id<%s",(tenant,low,high))
        index=name+"_knn"
        begin=time.perf_counter()
        db.execute(f"CREATE INDEX IF NOT EXISTS {index} ON {name} USING hnsw ((embedding::halfvec(1024)) halfvec_cosine_ops) WITH(m=16,ef_construction=64)")
        emit(stage="partition",partition=name,build_seconds=time.perf_counter()-begin,
             records=db.execute(f"select count(*) from {name}").fetchone()[0],
             index_bytes=db.execute("select pg_relation_size(%s::regclass)",(index,)).fetchone()[0])
    assert db.execute("select count(*) from bench_p").fetchone()[0]==n
    db.execute("ANALYZE bench_p")
    emit(stage="build_complete",size=n,partitions=len(children),wall_seconds=time.perf_counter()-start)
    db.execute("select setseed(0.291)")
    probes=[]
    for i in range(30):
        probe=db.execute("select array(select (random()*2-1)::real from generate_series(1,1024))::vector::text").fetchone()[0]
        tenant=int(i%3==0)
        start=time.perf_counter()
        gold={r[0] for r in db.execute("select id from bench_documents where tenant=%s order by embedding <=> %s::vector,id limit 50",(tenant,probe))}
        probes.append((i,tenant,probe,gold))
        emit(stage="exact",size=n,query_id=i,ms=(time.perf_counter()-start)*1000)
    for ef in (40,80,160):
        start=time.perf_counter()
        with ThreadPoolExecutor(max_workers=10) as pool:
            samples=list(pool.map(query,[(*probe,ef) for probe in probes]))
        latency=sorted(row["ms"] for row in samples)
        emit(stage="query",size=n,layout="partitioned_halfvec",ef_search=ef,clients=10,
             percentiles_ms={str(p):latency[math.ceil(p*len(latency)/100)-1] for p in (50,95,99)},
             qps=len(samples)/(time.perf_counter()-start),samples=samples)
    plan=db.execute("EXPLAIN (ANALYZE,BUFFERS) "+dense_query,(0,probes[1][2],probes[1][2])).fetchall()
    emit(stage="plan",plan=[re.sub(r"'\[[^\]]+\]'","'[vector]'",r[0]) for r in plan])
