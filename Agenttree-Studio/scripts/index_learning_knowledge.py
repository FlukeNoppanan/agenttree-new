"""Operator-authorized, bounded local-model indexing for one owner/generation per invocation."""

import argparse
import os
import time

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from backend.learning.embeddings import OllamaEmbeddings

ELIGIBLE = """k.owner_id=:owner AND k.status='active' AND k.expires_at>statement_timestamp()
    AND EXISTS (SELECT 1 FROM learning_knowledge_sources s WHERE s.knowledge_id=k.id
                AND s.evidence->>'supporting_quote'=k.statement)
    AND NOT (k.native_state='ready' AND k.embedding->>'model'=:model AND k.embedding->>'digest'=:digest)
    AND NOT EXISTS (SELECT 1 FROM learning_knowledge_vectors v WHERE v.knowledge_id=k.id
                    AND v.model=:model AND v.digest=:digest)"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--owner", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--digest", required=True)
    parser.add_argument(
        "--limit", type=int, default=20, choices=range(1, 201), metavar="1..200"
    )
    args = parser.parse_args()
    params = vars(args)
    engine = create_engine(
        os.environ["RETRIEVAL_MAINTENANCE_DSN"].replace(
            "postgresql://", "postgresql+psycopg://", 1
        ),
        hide_parameters=True,
    )
    model = OllamaEmbeddings()
    if model.identity(3) != (args.model, args.digest):
        raise SystemExit("Configured local model does not match authorized generation")
    with Session(engine) as db:
        db.execute(
            text(f"""INSERT INTO learning_index_jobs(knowledge_id,model,digest)
            SELECT k.id,CAST(:model AS text),CAST(:digest AS text) FROM learning_knowledge k WHERE {ELIGIBLE}
            AND NOT EXISTS (SELECT 1 FROM learning_index_jobs j WHERE j.knowledge_id=k.id
                        AND j.model=:model AND j.digest=:digest)
            ORDER BY k.id LIMIT :limit ON CONFLICT DO NOTHING"""),
            params,
        )
        db.commit()
        for _ in range(args.limit):
            with db.begin():
                # Two maintenance workers maximum across processes. Interactive embedding has separate admission.
                if not any(
                    db.scalar(
                        text("SELECT pg_try_advisory_xact_lock(76321,:slot)"),
                        {"slot": n},
                    )
                    for n in (0, 1)
                ):
                    break
                row = (
                    db.execute(
                        text("""SELECT j.knowledge_id,j.attempts,k.statement FROM learning_index_jobs j
                    JOIN learning_knowledge k ON k.id=j.knowledge_id
                    WHERE k.owner_id=:owner AND j.model=:model AND j.digest=:digest AND j.state='pending'
                    AND j.available_at<=statement_timestamp() ORDER BY j.available_at,j.knowledge_id
                    LIMIT 1 FOR UPDATE OF k,j SKIP LOCKED"""),
                        params,
                    )
                    .mappings()
                    .first()
                )
                if not row:
                    break
                data = {**params, "id": row["knowledge_id"]}
                job = "knowledge_id=:id AND model=:model AND digest=:digest"
                if db.scalar(
                    text(
                        f"SELECT EXISTS(SELECT 1 FROM learning_knowledge k WHERE k.id=:id AND {ELIGIBLE})"
                    ),
                    data,
                ):
                    vec = model.embed(row["statement"], 8)
                    if (
                        not vec
                        or (vec.model, vec.digest) != (args.model, args.digest)
                        or len(vec.values) != 1024
                    ):
                        db.execute(
                            text(f"""UPDATE learning_index_jobs SET attempts=attempts+1,
                            state=CASE WHEN attempts>=3 THEN 'failed' ELSE 'pending' END,
                            available_at=now()+make_interval(secs=>power(2,attempts+1)*15)
                            WHERE {job}"""),
                            data,
                        )
                        continue
                    db.execute(
                        text("""INSERT INTO learning_knowledge_vectors(knowledge_id,model,digest,native_embedding)
                        VALUES (:id,:model,:digest,CAST(:v AS public.vector)) ON CONFLICT DO NOTHING"""),
                        {**data, "v": str(vec.values)},
                    )
                db.execute(text(f"DELETE FROM learning_index_jobs WHERE {job}"), data)
            time.sleep(0.05)
        print(
            "Index batch finished",
            db.execute(
                text("""SELECT j.state,count(*) FROM learning_index_jobs j
            JOIN learning_knowledge k ON k.id=j.knowledge_id WHERE k.owner_id=:owner GROUP BY 1"""),
                params,
            ).all(),
        )


if __name__ == "__main__":
    main()
