"""Static local-development settings for the initial Studio foundation."""

from dataclasses import dataclass, field
import os
from pathlib import Path
from urllib.parse import urlsplit


PROJECT_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Settings:
    app_name: str = "AgentTree Studio API"
    app_version: str = "0.1.0"
    database_url: str = field(default_factory=lambda: (
        os.getenv("AGENTTREE_STUDIO_DATABASE_URL")
        or os.getenv("DATABASE_URL")
        or f"sqlite:///{PROJECT_ROOT / 'agenttree_studio.db'}"
    ).replace("postgresql://", "postgresql+psycopg://", 1).replace("postgres://", "postgresql+psycopg://", 1))
    cors_origins: tuple[str, ...] = (
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    )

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
