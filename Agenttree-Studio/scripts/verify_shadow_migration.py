"""Exercise upgrade, interrupted backfill, model index and downgrade on isolated staging."""

from hashlib import sha256
import json
import os
import subprocess
from uuid import uuid4
from datetime import timedelta
from time import monotonic
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from backend.db.session import engine
from backend.models.auth import User
from backend.models.common import utc_now
from backend.models.knowledge import KnowledgeItem
from backend.models.experience import ExperienceCase, ExperienceEmbedding


def run(*command):
    subprocess.run(
        command,
        check=True,
        env={
            **os.environ,
            "RETRIEVAL_MAINTENANCE_DSN": os.environ[
                "AGENTTREE_STUDIO_DATABASE_URL"
            ].replace("+psycopg", ""),
        },
    )


def main():
    with Session(engine) as db:
        assert db.scalar(text("select current_database()")) in {
            "retrieval_stage",
            "retrieval_app_stage",
        }
    previous = "0024_account_display_name"
    run("alembic", "downgrade", previous)
    with Session(engine) as db:
        name = uuid4().hex
        user = User(username=name, username_key=name, password_hash="disabled")
        db.add(user)
        db.flush()
        values = [1.0] + [0.0] * 1023
        for i in range(5):
            db.add(
                KnowledgeItem(
                    owner_id=user.id,
                    domain="migration",
                    topic="migration",
                    statement=f"migration quote {i}",
                    fingerprint=uuid4().hex,
                    verified_at=utc_now(),
                    expires_at=utc_now() + timedelta(days=1),
                    embedding={
                        "model": "fixture",
                        "digest": "migration",
                        "values": values,
                    }
                    if i < 4
                    else None,
                )
            )
        case = ExperienceCase(
            owner_id=user.id,
            requirements={"objective": "migration"},
            blueprint={},
            provenance={},
            origin="generated",
            fingerprint=uuid4().hex,
        )
        db.add(case)
        db.flush()
        db.add(
            ExperienceEmbedding(
                case_id=case.id,
                model="fixture",
                digest="migration",
                dimensions=1024,
                vector=values,
            )
        )
        owner = user.id
        db.commit()

        def snapshot():
            rows = db.execute(
                text(
                    "select id,statement,embedding::text from learning_knowledge where owner_id=:id order by id"
                ),
                {"id": owner},
            ).all()
            return len(rows), sha256(repr(rows).encode()).hexdigest()

        before = snapshot()
        db.commit()
        run("alembic", "upgrade", "head")
        db.execute(
            text(
                "UPDATE learning_knowledge SET embedding=embedding WHERE id=(SELECT min(id) FROM learning_knowledge WHERE owner_id=:id)"
            ),
            {"id": owner},
        )
        db.commit()
        assert (
            db.scalar(
                text(
                    "SELECT count(*) FROM learning_knowledge WHERE owner_id=:id AND native_state='pending'"
                ),
                {"id": owner},
            )
            == 4
        )
        db.commit()
        for _ in range(2):
            run(
                "python",
                "scripts/native_retrieval_index.py",
                "backfill",
                "--batch",
                "2",
            )
        run(
            "python",
            "scripts/native_retrieval_index.py",
            "index",
            "--model",
            "fixture",
            "--digest",
            "migration",
        )
        states = dict(
            db.execute(
                text(
                    "SELECT native_state,count(*) FROM learning_knowledge WHERE owner_id=:id GROUP BY 1"
                ),
                {"id": owner},
            ).all()
        )
        assert states == {"missing": 1, "ready": 4} and snapshot() == before
        assert (
            db.scalar(
                text(
                    "SELECT count(*) FROM learning_embeddings e join learning_cases c on c.id=e.case_id WHERE c.owner_id=:id AND e.native_state='ready'"
                ),
                {"id": owner},
            )
            == 1
        )
        db.commit()
        run("alembic", "downgrade", previous)
        assert snapshot() == before
        db.commit()
        run("alembic", "upgrade", "head")
        run("python", "scripts/native_retrieval_index.py", "backfill")
        print(
            json.dumps(
                dict(
                    before=before,
                    after=snapshot(),
                    states=states,
                    resume=True,
                    dual_write=True,
                    downgrade=True,
                )
            )
        )


if __name__ == "__main__":
    main()
