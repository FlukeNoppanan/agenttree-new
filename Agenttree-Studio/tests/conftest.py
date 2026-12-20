"""Isolated database and ASGI fixtures for Studio API tests."""

from collections.abc import Iterator

import pytest
from cryptography.fernet import Fernet
from pathlib import Path
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

import backend.models  # noqa: F401
from backend.db.base import Base


@pytest.fixture(autouse=True)
def encryption_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "AGENTTREE_STUDIO_ENCRYPTION_KEY",
        Fernet.generate_key().decode("utf-8"),
    )


@pytest.fixture(autouse=True)
def isolated_core_storage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    from backend.services.core_runtime import shutdown_studio_runtime

    storage = tmp_path / "default-core-storage"
    monkeypatch.setenv("AGENTTREE_STUDIO_RUNTIME_STORE", str(storage / "runtime.sqlite3"))
    monkeypatch.setenv("AGENTTREE_STUDIO_ARTIFACT_ROOT", str(storage / "artifacts"))
    try:
        yield
    finally:
        shutdown_studio_runtime()


@pytest.fixture
def database_factory(tmp_path: Path) -> Iterator[sessionmaker[Session]]:
    db_file = tmp_path / "studio_test.db"
    engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragmas(dbapi_conn, _connection_record):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.execute("PRAGMA busy_timeout=30000")
        cur.close()

    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    Base.metadata.create_all(engine)
    yield factory
    Base.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture
def database(database_factory: sessionmaker[Session]) -> Iterator[Session]:
    with database_factory() as session:
        yield session
