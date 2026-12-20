"""Static local-development settings for the initial Studio foundation."""

from dataclasses import dataclass, field
import os
from pathlib import Path
from urllib.parse import urlsplit


PROJECT_ROOT = Path(__file__).resolve().parents[2]


def resolve_cors_origins() -> tuple[str, ...]:
    """Build allowed Studio browser origins from env (AGENTTREE_STUDIO_CORS_ORIGINS / FRONTEND_PORT / PUBLIC_ORIGIN)."""
    configured = os.getenv("AGENTTREE_STUDIO_CORS_ORIGINS", "").strip()
    origins: list[str] = []
    if configured:
        for raw in configured.split(","):
            origin = raw.strip().rstrip("/")
            if origin and origin != "*" and origin not in origins:
                origins.append(origin)
    else:
        raw_port = os.getenv("FRONTEND_PORT", "5173").strip()
        port = raw_port if raw_port.isdigit() and 1 <= int(raw_port) <= 65535 else "5173"
        origins.extend((f"http://localhost:{port}", f"http://127.0.0.1:{port}"))
    public = os.getenv("AGENTTREE_STUDIO_PUBLIC_ORIGIN", "").strip().rstrip("/")
    if public and public.startswith("https://") and public not in origins:
        origins.append(public)
    return tuple(origins)


@dataclass(frozen=True)
class Settings:
    app_name: str = "AgentTree Studio API"
    app_version: str = "0.1.0"
    database_url: str = field(default_factory=lambda: (
        os.getenv("AGENTTREE_STUDIO_DATABASE_URL")
        or os.getenv("DATABASE_URL")
        or f"sqlite:///{PROJECT_ROOT / 'agenttree_studio.db'}"
    ).replace("postgresql://", "postgresql+psycopg://", 1).replace("postgres://", "postgresql+psycopg://", 1))
    cors_origins: tuple[str, ...] = field(default_factory=resolve_cors_origins)

    @property
    def trust_proxy_headers(self) -> bool:
        """Trust X-Forwarded-For / X-Real-IP only when explicitly deployed behind a reverse proxy."""
        return os.getenv("AGENTTREE_STUDIO_TRUST_PROXY_HEADERS", "false").strip().lower() in {"1", "true", "yes"}

    @property
    def public_origin(self) -> str | None:
        value = os.getenv("AGENTTREE_STUDIO_PUBLIC_ORIGIN", "").strip().rstrip("/")
        if not value:
            return None
        parsed = urlsplit(value)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username
                or parsed.password or parsed.path or parsed.query or parsed.fragment):
            raise ValueError("AGENTTREE_STUDIO_PUBLIC_ORIGIN must be an HTTPS origin")
        return value

    @property
    def public_api_cors_origins(self) -> tuple[str, ...]:
        return tuple(origin.strip().rstrip("/") for origin in os.getenv(
            "AGENTTREE_PUBLIC_API_CORS_ORIGINS", "",
        ).split(",") if origin.strip() and origin.strip() != "*")

    @property
    def encryption_key(self) -> str | None:
        """Read the secret key at use time so deployments can inject it safely."""
        return os.getenv("AGENTTREE_STUDIO_ENCRYPTION_KEY")

    @property
    def artifact_store_root(self) -> Path:
        return Path(os.getenv(
            "AGENTTREE_STUDIO_ARTIFACT_ROOT",
            str(PROJECT_ROOT / "data" / "artifacts"),
        )).resolve()

    @property
    def execution_store_path(self) -> Path:
        return Path(os.getenv("AGENTTREE_STUDIO_RUNTIME_STORE",
                              str(self.artifact_store_root.parent / "runtime.sqlite3"))).resolve()

    @property
    def max_artifact_bytes(self) -> int:
        return int(os.getenv("AGENTTREE_STUDIO_MAX_ARTIFACT_BYTES", "10485760"))


settings = Settings()
