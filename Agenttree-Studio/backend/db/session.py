"""Configurable SQLAlchemy engine and request-scoped session factory."""

from collections.abc import Generator

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from backend.core.config import PROJECT_ROOT, settings

def create_database_engine(database_url: str) -> Engine:
    """Build a portable engine while retaining SQLite and PostgreSQL concurrency safeguards."""
    is_sqlite = database_url.startswith("sqlite")
    if is_sqlite:
        options = {"connect_args": {"check_same_thread": False, "timeout": 30}}
    else:
        options = {"pool_pre_ping": True, "pool_recycle": 1800, "pool_size": 10, "max_overflow": 20}
    database_engine = create_engine(database_url, hide_parameters=True, **options)
    if database_engine.dialect.name == "sqlite":
        is_memory = ":memory:" in database_url

        @event.listens_for(database_engine, "connect")
        def configure_sqlite_connection(dbapi_connection, _) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA busy_timeout=30000")
            if not is_memory:
                cursor.execute("PRAGMA journal_mode=WAL")
                cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.close()
    return database_engine


engine = create_database_engine(settings.database_url)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    """Yield one transaction-capable database session per API request."""
    database = SessionLocal()
    try:
        yield database
    finally:
        database.close()


def initialize_database() -> None:
    """Upgrade the configured database to the latest versioned schema."""
    from alembic import command
    from alembic.config import Config

    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", settings.database_url.replace("%", "%%"))
    command.upgrade(config, "head")
