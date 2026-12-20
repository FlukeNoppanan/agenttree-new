"""Optional local TEI-compatible reranker. Server and model are operator-configured."""

import math
import os
from time import monotonic
from urllib.parse import urlsplit

import httpx


def rerank(query, rows, deadline, *, transport=None):
    origin = os.getenv("AGENTTREE_RERANK_ORIGIN", "")
    model = "Qwen/Qwen3-Reranker-0.6B"
    if not origin or not rows:
        return rows, "disabled"
    parts = urlsplit(origin)
    if (
        parts.scheme not in ("http", "https")
        or parts.hostname not in {"127.0.0.1", "localhost", "::1", "reranker"}
        or parts.username
        or parts.password
    ):
        return rows, "invalid_origin"
    stop = min(deadline, monotonic() + 3)
    try:
        if stop <= monotonic():
            return rows, "timeout"
        with httpx.Client(
            transport=transport, trust_env=False, follow_redirects=False
        ) as client:
            info = client.get(
                origin.rstrip("/") + "/info", timeout=max(0.01, stop - monotonic())
            )
            info.raise_for_status()
            if info.json().get("model_id") != model:
                return rows, "model_mismatch"
            head = rows[:24]
            if stop <= monotonic():
                return rows, "timeout"
            reply = client.post(
                origin.rstrip("/") + "/rerank",
                json={
                    "query": query[:2000],
                    "texts": [row.statement[:1800] for row in head],
                    "return_text": False,
                },
                timeout=max(0.01, stop - monotonic()),
            )
            reply.raise_for_status()
            scores = reply.json()
            if (
                not isinstance(scores, list)
                or len(scores) != len(head)
                or {r["index"] for r in scores} != set(range(len(head)))
                or not all(
                    type(r["index"]) is int and math.isfinite(r["score"])
                    for r in scores
                )
            ):
                return rows, "invalid_response"
            ordered = sorted(scores, key=lambda r: (-r["score"], r["index"]))
            return [head[r["index"]] for r in ordered] + rows[len(head) :], "reranked"
    except httpx.TimeoutException:
        return rows, "timeout"
    except (httpx.HTTPError, ValueError, TypeError, KeyError):
        return rows, "unavailable"
