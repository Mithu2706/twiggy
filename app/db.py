"""Database engine, sessions and table creation."""

from collections.abc import Iterator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app import config


class Base(DeclarativeBase):
    pass


engine = None
SessionLocal = sessionmaker()


def _enable_foreign_keys(dbapi_connection, _record) -> None:
    # SQLite ignores foreign keys unless asked to check them.
    dbapi_connection.execute("PRAGMA foreign_keys=ON")


def configure(path: str) -> None:
    """Point the app at a SQLite file. Tests call this again with a temporary file."""
    global engine
    if engine is not None:
        engine.dispose()
    # timeout: how long a writer waits for another writer to finish.
    engine = create_engine(
        f"sqlite:///{path}",
        connect_args={"check_same_thread": False, "timeout": 15},
    )
    event.listen(engine, "connect", _enable_foreign_keys)
    SessionLocal.configure(bind=engine)


def init_db() -> None:
    """Create any missing tables."""
    from app import models  # noqa: F401  (registers the tables on Base)

    Base.metadata.create_all(engine)


def get_db() -> Iterator[Session]:
    """FastAPI dependency: one session per request."""
    with SessionLocal() as session:
        yield session


configure(config.db_path())
