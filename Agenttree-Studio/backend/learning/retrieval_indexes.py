"""Naming and distance expressions shared by retrieval and index maintenance."""

from hashlib import sha256

STRATEGIES = ("fp32_hnsw", "half_hnsw", "half_ivf")
RELATIONS = {
    "learning_knowledge": "knowledge",
    "learning_embeddings": "experience",
    "learning_knowledge_vectors": "generation",
}


def index_name(relation, model, digest, strategy, owner=None):
    identity = "\0".join((model, digest, owner or ""))
    suffix = sha256(identity.encode()).hexdigest()[:20]
    return f"ix_rt_{RELATIONS[relation]}_{strategy}_{suffix}"


def legacy_name(relation, model, digest):
    suffix = sha256((model + "\0" + digest).encode()).hexdigest()[:20]
    stem = (
        "ix_at_vectors"
        if relation == "learning_knowledge_vectors"
        else f"ix_{relation}"
    )
    return f"{stem}_{suffix}"
