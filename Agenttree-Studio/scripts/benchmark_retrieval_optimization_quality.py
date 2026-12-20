"""Small licensed English/Thai corpus. Generate vectors on localhost, evaluate in isolated PG."""

import json
from time import monotonic
import sys
from uuid import uuid4
from datetime import timedelta
from math import log, log2
from collections import Counter
import re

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
docs += [
    ("dictget", dict.get.__doc__),
    ("rsplit", str.rsplit.__doc__),
    ("count", str.count.__doc__),
    ("bounded", "Sampling every 10 ms means collecting 100 measurements per second."),
    (
        "ttl",
        "A DNS TTL of 300 s permits a caching resolver to keep the record for five minutes.",
    ),
    ("volt", "แรงดันไฟฟ้าวัดเป็นโวลต์ โดย 1 kV เท่ากับ 1,000 V"),
    ("solar", "เซลล์แสงอาทิตย์เปลี่ยนพลังงานแสงเป็นไฟฟ้ากระแสตรง"),
    ("ph", "เมื่อวัดที่อุณหภูมิ 25 °C น้ำบริสุทธิ์มีค่า pH ประมาณ 7"),
    ("litre", "ปริมาตร 1 L เท่ากับ 1,000 mL ใช้แปลงหน่วยงานห้องปฏิบัติการ"),
    (
        "dew",
        "The dew point is the temperature at which air becomes saturated with water vapor.",
    ),
    (
        "humidity",
        "Relative humidity expresses the ratio of actual vapor pressure to saturation vapor pressure.",
    ),
    ("solar-th", "อินเวอร์เตอร์แปลงไฟฟ้ากระแสตรงจากแผงโซลาร์เซลล์เป็นไฟฟ้ากระแสสลับ"),
]
queries += [
    (
        "Python dictionary value returned with a default when the key is missing",
        "dictget",
    ),
    ("Split a string from the right with a maximum number of splits", "rsplit"),
    ("Count non-overlapping occurrences of a substring in a string", "count"),
    ("How many samples per second if the interval is 10 ms?", "bounded"),
    ("DNS TTL 300 s มีผลกับตัวเก็บแคชอย่างไร", "ttl"),
    ("แปลง 1 kV เป็น V", "volt"),
    ("เซลล์แสงอาทิตย์เปลี่ยนแสงเป็นไฟฟ้าชนิดใด", "solar"),
    ("น้ำบริสุทธิ์มีค่า pH เท่าไรที่ 25 °C", "ph"),
    ("แปลงปริมาตร 1 L เป็น mL", "litre"),
    ("what temperature causes air to become saturated", "dew"),
    ("ratio of actual vapor pressure to saturation pressure", "humidity"),
    ("แปลง DC เป็น AC จากแผงโซลาร์เซลล์ด้วยอุปกรณ์ใด", "solar-th"),
]
CALIBRATION = {"strip", "thai", "dictget", "ph", "humidity"}


def lexemes(s):
    english = re.findall(r"[a-z0-9]+(?:[._-][a-z0-9]+)*", s.lower())
    thai = re.findall(r"[ก-๙]+", s)
    return english + [
        word[i : i + 3] for word in thai for i in range(max(1, len(word) - 2))
    ]


def bm25(query, lexical, k1=1.2, b=0.75):
    n = len(lexical)
    average = sum(sum(counts.values()) for counts in lexical.values()) / n
    weights = {
        t: log(1 + (n - df + 0.5) / (df + 0.5))
        for t in set(lexemes(query))
        if (df := sum(t in counts for counts in lexical.values()))
    }
    result = []
    for identity, counts in lexical.items():
        denominator = k1 * (1 - b + b * sum(counts.values()) / average)
        score = sum(
            w * counts[t] * (k1 + 1) / (counts[t] + denominator)
            for t, w in weights.items()
        )
        if score > 0:
            result.append((score, identity))
    return [
        identity for _, identity in sorted(result, key=lambda row: (-row[0], row[1]))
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
    from backend.learning.native_retrieval import reciprocal_ranks, search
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
            doc_by_label = dict(docs)
            lexical = {
                key: Counter(lexemes(doc_by_label[label]))
                for key, label in labels.items()
            }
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
                    db,
                    user,
                    "knowledge",
                    q,
                    vector,
                    policy.model_copy(update={"native_rank_mode": "rrf"}),
                    monotonic() + 10,
                )
                calibration = label in CALIBRATION
                start = monotonic()
                bm = bm25(q, lexical)
                bm_ms = (monotonic() - start) * 1000
                for method, items in (
                    ("legacy", [r.id for r in pool]),
                    ("exact", result.dense_ids),
                    ("fts", result.sparse_ids),
                    ("bm25_reference", bm),
                    ("rrf_bm25", reciprocal_ranks([result.dense_ids, bm], 20)),
                    (
                        "weighted_rrf",
                        reciprocal_ranks(
                            [result.dense_ids, result.sparse_ids],
                            20,
                            weights=(1.0, 1.5),
                        ),
                    ),
                    ("rrf", result.ids),
                ):
                    ranked = [labels[x] for x in items]
                    pos = ranked.index(label) + 1 if label in ranked else None
                    results.append(
                        dict(
                            method=method,
                            expected=label,
                            split="calibration" if calibration else "held_out",
                            rank=pos,
                            ndcg10=1 / log2(pos + 1) if pos and pos <= 10 else 0,
                            precision5=(0.2 if pos and pos <= 5 else 0),
                            recall5=int(bool(pos and pos <= 5)),
                            mrr=1 / pos if pos else 0,
                            stage_ms=result.diagnostics,
                            bm25_ms=bm_ms,
                        )
                    )
            from unittest.mock import patch
            from backend.learning import native_retrieval

            def architect_run(config):
                start = monotonic()
                rec, _ = akaa.prepare(
                    db, user, requirement, "deterministic", LearningOptions(knowledge_mode="akaa", retain=False),
                    config, monotonic()+60, lambda:None, lambda *a, **k:None, embed=embed,
                    call_io=lambda f,timeout:f(), search_config=lambda:None, research=None,
                )
                audit=rec.evidence.akaa
                return dict(profile=audit.get("retrieval_diagnostics"),gate=audit["sufficiency_status"],
                            coverage=audit["decision"]["coverage"],evidence=len(audit["evidence"]),
                            used_evidence=len(audit["used_evidence_ids"]),
                            timings=audit["timing_ms"],elapsed_ms=(monotonic()-start)*1000)

            full = architect_run(policy)
            legacy = architect_run(policy.model_copy(update={"retrieval_profile":"legacy"}))
            original_search = native_retrieval.search

            def skip_expansion(*a, **kwargs):
                if kwargs.get("expanded"):
                    return native_retrieval.Candidates([],{"stage":"ablation_skip_expansion"})
                return original_search(*a,**kwargs)

            def top_ranked(rows,requirements,related,applicable,tokens,max_items,max_tokens,**kwargs):
                selected=[]
                for row in rows:
                    cost=max(1,len(row.text.encode("utf-8")))
                    if cost<=max_tokens:
                        selected.append(row)
                        max_tokens-=cost
                    if len(selected)==max_items:
                        break
                return selected

            with patch.object(native_retrieval,"search",skip_expansion):
                without_expansion=architect_run(policy)
            with patch.object(native_retrieval,"allocate_evidence",top_ranked):
                without_selection=architect_run(policy)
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
                        akaa=full,
                        ablation={"full":full,"legacy":legacy,"no_expansion":without_expansion,
                                  "no_coverage_selection":without_selection},
                    ),
                    ensure_ascii=False,
                )
            )
        conn.rollback()


if __name__ == "__main__":
    {"encode": encode, "evaluate": evaluate}[sys.argv[1]]()
