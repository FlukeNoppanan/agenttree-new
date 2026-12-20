"""Reproducible multi-stage AKAA experiment with scripted evidence and teams."""

from hashlib import sha256
import json
import os
from pathlib import Path
from threading import Event

from backend.learning import engine
from backend.learning.akaa import SemanticClaim, SemanticVerification
from backend.learning.contracts import LearningOptions, SourceEvidence
from backend.models.common import utc_now
from backend.models.runtime_policy import RuntimePolicy
from backend.services import team_architect
from tests.test_team_architect import ScriptedArchitect, architecture, design  # noqa: F401


def test_akaa_controlled_growth(database, architecture, monkeypatch):
    models, user, base = architecture
    database.add(RuntimePolicy(scope="studio:experience-memory", values={
        "research_enabled": True, "search_queries": 1, "research_iterations": 1,
    }))
    database.commit()
    training = (
        ("network-training", "Design a team that must verify VLAN segmentation.", "network-segmentation"),
        ("terminology-training", "A translation team must test glossary terminology.", "translation-terminology"),
    )
    first_holdout = (
        ("network-review", "The network design team must test VLAN isolation.", "network-segmentation"),
        ("network-scale", "The network design team must verify VLAN segmentation for 1200 users.", "network-segmentation"),
    )
    second_holdout = (
        ("network-audit", "An enterprise network team must audit VLAN segmentation rules.", "network-segmentation"),
        ("terminology-review", "A translation team must verify glossary consistency.", "translation-terminology"),
        ("offline-review", "A software team must verify offline delivery.", "offline-delivery"),
    )
    statements = {
        "vlan": "A VLAN segmentation engineer should verify routing boundaries with a documented test of inter-subnet connectivity.",
        "glossary": "A translation glossary editor should verify terminology consistency across sections and document the review.",
        "wireless": "A wireless engineer should verify coverage by testing a representative set of rooms and recording the results.",
    }
    query_log = []

    def search(_, queries, policy, deadline, check, diagnostics):
        query_log.extend(queries)
        diagnostics.queries_attempted += len(queries)
        for topic, statement in statements.items():
            if topic in queries[0].lower():
                return [SourceEvidence(
                    title=f"Scripted {topic} evidence", url=f"https://developer.mozilla.org/fixture/{topic}",
                    query=queries[0], content_hash=sha256(statement.encode()).hexdigest(),
                    retrieved_at=utc_now().isoformat(), reliability="primary", license="CC-BY-SA-4.0",
                    excerpt=statement,
                )]
        return []

    def verify_sources(self, model, dataset, deadline, cancelled):
        return SemanticVerification(claims=[
            SemanticClaim(requirement_id=req["id"], criterion_id=criterion["id"], evidence_id=item["id"],
                          quote=item["excerpt"], disposition="supported", rationale="Controlled evidence")
            for item in dataset["evidence"] if item["kind"] in {"source", "knowledge"}
            for req in dataset["requirements"]
            for criterion in req["criteria"]
        ])

    monkeypatch.setattr(engine, "embed", lambda *_: None)
    monkeypatch.setattr(engine, "configured_search", object)
    monkeypatch.setattr(engine, "research", search)
    monkeypatch.setattr(team_architect.TeamArchitect, "_verify_learning", verify_sources)
    architect = team_architect.TeamArchitect(database, user)

    def run(stage, cases, *, learn=False):
        rows = []
        for case, brief, capability in cases:
            team = design(case, [("review", capability)])
            monkeypatch.setattr(team_architect, "create_generation_provider", lambda *_: ScriptedArchitect([team]))
            start = len(query_log)
            proposal = architect.generate(base.model_copy(update={
                "requirements": brief, "max_agents": 4, "preferred_model_id": models.role,
                "learning": LearningOptions(knowledge_mode="akaa", external_research=learn),
            }), Event()).proposal
            audit = proposal.learning.akaa
            decision = audit["decision"]
            assert proposal.validation.valid
            rows.append({
                "stage": stage, "case": case, "brief": brief, "coverage": decision["coverage"],
                "initial_coverage": audit["initial"]["coverage"],
                "sufficient": decision["sufficient"], "critical_met": decision["critical_met"],
                "critical_total": decision["critical_total"], "reasons": decision["reasons"],
                "team_valid": proposal.validation.valid, "termination": audit["termination"],
                "queries": query_log[start:], "retained_count": len(audit["retained_ids"]),
            })
        return rows

    cold = run("cold_baseline", first_holdout + second_holdout)
    batch_one = run("training_one", training[:1], learn=True)
    evaluation_one = run("heldout_one", first_holdout)
    batch_two = run("training_two", training[1:], learn=True)
    evaluation_two = run("heldout_two", second_holdout)

    assert [row["sufficient"] for row in cold] == [False] * 5
    assert [row["sufficient"] for row in evaluation_one] == [True, False]
    assert [row["sufficient"] for row in evaluation_two] == [True, True, False]
    assert [row["retained_count"] for row in batch_one + batch_two] == [1, 1]
    assert len(query_log) == 2

    targeted = run("mixed_topic_research", (
        ("network-mixed", "Network design must verify VLAN segmentation. Must test wireless coverage.", "network-segmentation"),
    ), learn=True)[0]
    assert targeted["initial_coverage"] == 50 and targeted["sufficient"]
    assert len(targeted["queries"]) == 1 and "wireless" in targeted["queries"][0].lower()

    destination = os.environ.get("AKAA_GROWTH_OUTPUT")
    if destination:
        Path(destination).write_text(json.dumps({
            "mode": "offline scripted provider, search and verifier, isolated SQLite",
            "rows": cold + batch_one + evaluation_one + batch_two + evaluation_two + [targeted],
        }, indent=2) + "\n")
