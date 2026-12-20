"""Small licensed English/Thai corpus. Generate vectors on localhost, evaluate in isolated PG."""

import json
from time import monotonic
import sys
from uuid import uuid4
from datetime import timedelta
from math import log2

from backend.learning.contracts import LearningOptions, LearningPolicy
from backend.learning.embeddings import OllamaEmbeddings, Vector
from backend.learning.retrieval import embedding_input
from backend.learning.requirements import analyse
from backend.learning.rksa import freeze

# English reference strings from CPython built-in documentation (PSF-2.0).
# Original Thai and networking fixture texts and queries are dedicated to CC0-1.0.
docs = [
    ("strip", str.strip.__doc__),
    ("fold", str.casefold.__doc__),
    ("split", str.split.__doc__),
    ("thai", "การแบ่งเครือข่ายด้วย VLAN ช่วยแยกโดเมนบรอดคาสต์บนสวิตช์"),
    ("cidr", "CIDR represents an IP address prefix and its prefix length."),
    ("vlan", "VLAN segmentation separates broadcast domains on a switched network."),
    ("fruit", "กล้วยสุกมีรสหวานและนำไปใช้ทำขนมได้"),
    ("mask", "A subnet mask identifies the network portion of an IPv4 address."),
]
queries = [
    ("remove spaces at both ends of a string", "strip"),
    ("case-insensitive matching in Python", "fold"),
    ("แยกโดเมนบรอดคาสต์บนสวิตช์อย่างไร", "thai"),
    ("How are broadcast domains separated?", "vlan"),
    ("ความยาว prefix ของ IP เรียกว่าอะไร", "cidr"),
]
brief = "Design a team for enterprise network segmentation, VLANs, IP subnetting and firewall policy. The team must verify VLAN isolation and validate CIDR addressing."
requirement = analyse(brief, 6)
spec = freeze(requirement, 30)


def encode():
    texts = (
        [s for _, s in docs] + [q for q, _ in queries] + [embedding_input(requirement)]
    )
    for r in spec.requirements:
        texts += [
            " ".join([r.description, *r.search_concepts]),
            " ".join(
                [r.topic, *r.required_knowledge, *(c.description for c in r.criteria)]
            ),
        ]
    model = OllamaEmbeddings()
    records = {}
    for s in dict.fromkeys(" ".join(x.split()) for x in texts):
        start = monotonic()
        vec = model.embed(s, 30)
        if vec is None or len(vec.values) != 1024:
            raise RuntimeError("compatible local model unavailable")
        records[s] = dict(
            model=vec.model,
            digest=vec.digest,
            values=vec.values,
            ms=(monotonic() - start) * 1000,
        )
    json.dump(records, sys.stdout)


def evaluate():
    from sqlalchemy import text
    from sqlalchemy.orm import Session
    from backend.db.session import engine
    from backend.learning import akaa, knowledge
    from backend.learning.retrieval import tokens
    from types import SimpleNamespace
    from backend.learning.native_retrieval import search
    from backend.models.auth import User
    from backend.models.common import utc_now
    from backend.models.knowledge import KnowledgeItem, KnowledgeSource

    vectors = json.load(sys.stdin)

    def embed(query, _timeout):
        record = vectors[" ".join(query.split())]
        return Vector(record["model"], record["digest"], record["values"])

    with engine.connect() as conn:
        assert conn.scalar(text("SELECT current_database()")) in {
            "retrieval_stage",
            "retrieval_app_stage",
        }
        # Includes commits made by the normal AKAA path inside a parent rollback.
        with Session(bind=conn, join_transaction_mode="create_savepoint") as db:
            name = uuid4().hex
            user = User(username=name, username_key=name, password_hash="disabled")
            db.add(user)
            db.flush()
            labels = {}
            for label, statement in docs:
                vec = embed(statement, 10)
                row = KnowledgeItem(
                    owner_id=user.id,
                    domain="network"
                    if label in {"thai", "cidr", "vlan", "mask"}
                    else "general",
                    topic="network_segmentation"
                    if label in {"thai", "vlan"}
                    else label,
                    statement=statement,
                    embedding=vars(vec),
                    fingerprint=uuid4().hex,
                    verified_at=utc_now(),
                    expires_at=utc_now() + timedelta(days=30),
                )
                db.add(row)
                db.flush()
                labels[row.id] = label
                if label == "vlan":
                    db.add(
                        KnowledgeSource(
                            knowledge_id=row.id,
                            fingerprint=uuid4().hex,
                            retrieved_at=utc_now(),
                            evidence={
                                "supporting_quote": statement,
                                "url": "https://example.org/cc0-network-fixture",
                                "license": "CC0-1.0",
                                "title": "Staging fixture",
                            },
                        )
                    )
            db.commit()
            policy = LearningPolicy(retrieval_profile="native", research_enabled=False)
            results = []
            for q, label in queries:
                vector = embed(q, 5)
                # Both declared domains are eligible for every query, independent of its label.
                pool = knowledge.retrieve(
                    db, user.id, SimpleNamespace(domains=("general", "network")), 240
                )
                terms = tokens(q)
                pool.sort(
                    key=lambda row: (
                        row.status != "active",
                        -len(terms & tokens(row.statement)),
                        -akaa._semantic_similarity(vector, row.embedding),
                        row.id,
                    )
                )
                result = search(
                    db, user, "knowledge", q, vector, policy, monotonic() + 10
                )
                for method, items in (
                    ("legacy", [r.id for r in pool]),
                    ("exact", result.dense_ids),
                    ("fts", result.sparse_ids),
                    ("rrf", result.ids),
                ):
                    ranked = [labels[x] for x in items]
                    pos = ranked.index(label) + 1 if label in ranked else None
                    results.append(
                        dict(
                            method=method,
                            expected=label,
                            split="calibration"
                            if label in {"strip", "thai"}
                            else "held_out",
                            rank=pos,
                            ndcg10=1 / log2(pos + 1) if pos and pos <= 10 else 0,
                        )
                    )
            start = monotonic()
            rec, _ = akaa.prepare(
                db,
                user,
                requirement,
                "deterministic",
                LearningOptions(knowledge_mode="akaa", retain=False),
                policy,
                monotonic() + 60,
                lambda: None,
                lambda *a, **k: None,
                embed=embed,
                call_io=lambda f, timeout: f(),
                search_config=lambda: None,
                research=None,
            )
            audit = rec.evidence.akaa
            print(
                json.dumps(
                    dict(
                        corpus=len(docs),
                        queries=len(queries),
                        quality=results,
                        digest=vec.digest,
                        model=vec.model,
                        dimensions=len(vec.values),
                        embed_ms=[r["ms"] for r in vectors.values()],
                        akaa=dict(
                            profile=audit["retrieval_diagnostics"],
                            gate=audit["sufficiency_status"],
                            coverage=audit["decision"]["coverage"],
                            evidence=len(audit["evidence"]),
                            timings=audit["timing_ms"],
                            elapsed_ms=(monotonic() - start) * 1000,
                        ),
                    ),
                    ensure_ascii=False,
                )
            )
        conn.rollback()


if __name__ == "__main__":
    {"encode": encode, "evaluate": evaluate}[sys.argv[1]]()
