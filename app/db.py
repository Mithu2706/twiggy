"""Database engine, sessions and table creation."""

from collections.abc import Iterator

from sqlalchemy import create_engine, event, inspect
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


def _add_missing_columns() -> None:
    """create_all never alters a table that already exists, so add any column a newer
    version of the code expects. Lets an older database file keep working."""
    inspector = inspect(engine)
    with engine.begin() as connection:
        for table in Base.metadata.sorted_tables:
            have = {column["name"] for column in inspector.get_columns(table.name)}
            for column in table.columns:
                if column.name not in have:
                    sql = f"ALTER TABLE {table.name} ADD COLUMN {column.name} {column.type.compile(engine.dialect)}"
                    if column.server_default is not None:
                        sql += f" DEFAULT {column.server_default.arg.text}"
                    connection.exec_driver_sql(sql)


def init_db() -> None:
    """Create any missing tables and columns."""
    from app import models  # noqa: F401  (registers the tables on Base)

    Base.metadata.create_all(engine)
    _add_missing_columns()


def get_db() -> Iterator[Session]:
    """FastAPI dependency: one session per request."""
    with SessionLocal() as session:
        yield session


configure(config.db_path())
