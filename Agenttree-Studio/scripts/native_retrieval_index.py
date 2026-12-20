"""Projection backfill and per-generation concurrent HNSW build on an explicit DSN."""

import argparse
import os
import time

import psycopg
from psycopg import sql

from backend.learning.retrieval_indexes import STRATEGIES, index_name, legacy_name

TABLES = (
    ("learning_knowledge", "embedding", ("id",)),
    ("learning_embeddings", "vector", ("case_id", "model", "digest")),
)


def build(db, args, table, model_column, digest_column, *, shadow=False):
    scope = args.owner if table == "learning_knowledge" else None
    if args.owner and not scope:
        return
    strategy = args.strategy
    name = (
        legacy_name(table, args.model, args.digest)
        if strategy == "fp32_hnsw" and not scope
        else index_name(table, args.model, args.digest, strategy, scope)
    )
    status = db.execute(
        "SELECT indisvalid, indisready FROM pg_index WHERE indexrelid=to_regclass(%s)",
        ("public." + name,),
    ).fetchone()
    if status and not all(status):
        raise RuntimeError(
            f"Invalid index {name}; inspect and remove it concurrently before retry"
        )
    condition = sql.SQL(model_column + "={} AND " + digest_column + "={}").format(
        sql.Literal(args.model), sql.Literal(args.digest)
    )
    if not shadow:
        condition = sql.SQL("native_state='ready' AND {}").format(condition)
    if scope:
        condition = sql.SQL("{} AND owner_id={} AND status='active'").format(
            condition, sql.Literal(scope)
        )
    expression = sql.SQL(
        "native_embedding vector_cosine_ops"
        if strategy == "fp32_hnsw"
        else "(native_embedding::public.halfvec(1024)) halfvec_cosine_ops"
    )
    if strategy == "half_ivf":
        method = sql.SQL("ivfflat")
        options = sql.SQL("lists={}").format(sql.Literal(args.lists))
        eligible = db.execute(
            sql.SQL(
                "SELECT count(*) FROM (SELECT 1 FROM {} WHERE {} LIMIT %s) AS eligible"
            ).format(sql.Identifier("public", table), condition),
            (args.lists * 40,),
        ).fetchone()[0]
        if eligible < args.lists * 40:
            print(table, "IVFFlat skipped: insufficient training rows")
            return
    else:
        method = sql.SQL("hnsw")
        options = sql.SQL("m={},ef_construction={}").format(
            sql.Literal(args.m), sql.Literal(args.ef_construction)
        )
    db.execute(
        sql.SQL(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS {} ON {} USING {} ({}) WITH ({}) WHERE {}"
        ).format(
            sql.Identifier(name),
            sql.Identifier("public", table),
            method,
            expression,
            options,
            condition,
        )
    )
    print(table, name, strategy)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=["backfill", "index", "status"])
    parser.add_argument(
        "--batch", type=int, default=64, choices=range(1, 1001), metavar="1..1000"
    )
    parser.add_argument("--model")
    parser.add_argument("--digest")
    parser.add_argument("--strategy", choices=STRATEGIES, default="fp32_hnsw")
    parser.add_argument(
        "--owner", help="Build only one partial Knowledge index in this tenant"
    )
    parser.add_argument(
        "--lists", type=int, choices=range(16, 1025), default=64, metavar="16..1024"
    )
    parser.add_argument("--m", type=int, choices=(16, 32, 48), default=16)
    parser.add_argument(
        "--ef-construction", type=int, choices=(64, 128, 256), default=64
    )
    args = parser.parse_args()
    if args.ef_construction < 2 * args.m:
        parser.error("ef-construction must be at least twice m")
    if args.operation == "index" and not (args.model and args.digest):
        parser.error("supply --model and --digest for a single index generation")
    with psycopg.connect(
        os.environ["RETRIEVAL_MAINTENANCE_DSN"], autocommit=True
    ) as db:
        if (
            args.operation == "index"
            and not args.owner
            and db.execute(
                "SELECT EXISTS(SELECT 1 FROM learning_knowledge_vectors WHERE model=%s AND digest=%s)",
                (args.model, args.digest),
            ).fetchone()[0]
        ):
            build(
                db, args, "learning_knowledge_vectors", "model", "digest", shadow=True
            )
        for table, field, keys in TABLES:
            if args.operation == "backfill":
                # A committed state change removes the row from the pending partial index.
                # Crashes roll the whole batch back; another worker may pick it up.
                while True:
                    cols = ",".join(keys)
                    rows = db.execute(
                        f"""WITH batch AS (SELECT {cols} FROM {table}
                        WHERE native_state='pending' ORDER BY {cols} LIMIT %s FOR UPDATE SKIP LOCKED)
                        UPDATE {table} t SET {field}=t.{field} FROM batch b
                        WHERE {" AND ".join("t." + k + "=b." + k for k in keys)}""",
                        (args.batch,),
                    ).rowcount
                    if not rows:
                        break
                    time.sleep(0.02)
            if args.operation == "index":
                if field == "embedding":
                    build(
                        db, args, table, "embedding->>'model'", "embedding->>'digest'"
                    )
                else:
                    build(db, args, table, "model", "digest")
            print(
                table,
                db.execute(
                    f"SELECT native_state,count(*) FROM {table} GROUP BY 1 ORDER BY 1"
                ).fetchall(),
            )


if __name__ == "__main__":
    main()
