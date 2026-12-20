"""Bounded local Ollama embeddings; the model digest and dimensions come from Ollama."""

from dataclasses import dataclass
import math
from os import getenv
from urllib.parse import urlsplit

import httpx


@dataclass(frozen=True)
class Vector:
    model: str
    digest: str
    values: list[float]


def trusted_origin(value: str) -> str:
    parsed = urlsplit(value)
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username
            or parsed.password or parsed.query or parsed.fragment or parsed.path not in {"", "/"}):
        raise ValueError("Expected a configured HTTP(S) origin.")
    return value.rstrip("/")


def bounded_json(response: httpx.Response, limit: int) -> dict:
    import json

    response.raise_for_status()
    result = bytearray()
    for data in response.iter_bytes(chunk_size=8192):
        result.extend(data)
        if len(result) > limit:
            raise ValueError("Connector response exceeds its byte limit.")
    value = json.loads(result)
    if not isinstance(value, dict):
        raise ValueError("Expected a JSON object.")
    return value


class OllamaEmbeddings:
    def __init__(self):
        self.origin = getenv("AGENTTREE_LEARNING_OLLAMA_ORIGIN", "")
        self.model = getenv("AGENTTREE_LEARNING_EMBED_MODEL", "")

    def _digest(self, client: httpx.Client, origin: str) -> str:
        with client.stream("GET", f"{origin}/api/tags") as response:
            tags = bounded_json(response, 128 * 1024)
        entry = next(item for item in tags["models"] if item.get("name") == self.model)
        digest = entry["digest"]
        if not isinstance(digest, str) or not digest or len(digest) > 100:
            raise ValueError("The configured Embedding Model has no valid digest.")
        return digest

    def identity(self, timeout: float) -> tuple[str, str] | None:
        if not self.origin or not self.model or timeout <= 0:
            return None
        try:
            with httpx.Client(trust_env=False, follow_redirects=False, timeout=timeout) as client:
                return self.model, self._digest(client, trusted_origin(self.origin))
        except (ValueError, StopIteration, KeyError, TypeError, httpx.HTTPError):
            return None

    def embed(self, text: str, timeout: float) -> Vector | None:
        if not self.origin or not self.model or timeout <= 0:
            return None
        try:
            origin = trusted_origin(self.origin)
            with httpx.Client(trust_env=False, follow_redirects=False, timeout=timeout) as client:
                digest = self._digest(client, origin)
                with client.stream("POST", f"{origin}/api/embed", json={
                    "model": self.model, "input": text[:3500], "truncate": False,
                }) as response:
                    value = bounded_json(response, 192 * 1024)
                returned = value.get("model")
                if returned and returned not in {self.model, self.model.removesuffix(":latest"), f"{self.model}:latest"}:
                    return None
                values, = value["embeddings"]
                if (not 1 <= len(values) <= 4096 or not all(
                    isinstance(n, (int, float)) and not isinstance(n, bool) and math.isfinite(n) for n in values
                )):
                    return None
                norm = math.hypot(*values)
                return Vector(self.model, digest, [n / norm for n in values]) if norm and math.isfinite(norm) else None
        except (ValueError, StopIteration, KeyError, TypeError, httpx.HTTPError, OverflowError):
            return None
