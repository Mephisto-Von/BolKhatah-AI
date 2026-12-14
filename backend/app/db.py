"""SQLAlchemy engine, session factory and declarative base."""

from typing import Generator

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import settings

connect_args = {}
if settings.database_url.startswith("sqlite"):
    # timeout lets a second writer wait instead of failing with "database is locked".
    connect_args["check_same_thread"] = False
    connect_args["timeout"] = 30

engine = create_engine(settings.database_url, connect_args=connect_args, future=True)


if settings.database_url.startswith("sqlite"):

    @event.listens_for(Engine, "connect")
    def _sqlite_pragmas(dbapi_connection, _connection_record):  # pragma: no cover - driver hook
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=30000")
            cursor.execute("PRAGMA synchronous=NORMAL")
        finally:
            cursor.close()
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _ensure_columns() -> None:
    """Add columns and the unique rule that older bolkhata.db files do not have.

    create_all() only creates missing tables, so an existing shop database needs
    the login and client_id columns added by hand. SQLite supports ADD COLUMN.
    """
    if not settings.database_url.startswith("sqlite"):
        return
    wanted = {
        "shopkeepers": {
            "username": "VARCHAR(64)",
            "password_hash": "VARCHAR(200)",
        },
        "transactions": {
            "items_json": "VARCHAR(1000)",
            "shopkeeper_id": "INTEGER",
            "client_id": "VARCHAR(64)",
        },
    }
    with engine.begin() as conn:
        for table, columns in wanted.items():
            rows = conn.exec_driver_sql(f"PRAGMA table_info({table})").fetchall()
            if not rows:
                continue
            present = {row[1] for row in rows}
            for name, ddl in columns.items():
                if name not in present:
                    conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")

        # The unique rule that stops a second entry with the same client_id also
        # has to exist in an upgraded file: create_all() does not add an index to
        # a table that is already there. Old rows have no client_id, and empty
        # values never clash, so making the index cannot fail on old data.
        if conn.exec_driver_sql("PRAGMA table_info(transactions)").fetchall():
            if not _has_unique_shop_client_index(conn):
                conn.exec_driver_sql(
                    "CREATE UNIQUE INDEX uq_transactions_shop_client "
                    "ON transactions (shopkeeper_id, client_id)"
                )


def _has_unique_shop_client_index(conn) -> bool:
    """True when transactions already has a unique index on shop and client id."""
    for row in conn.exec_driver_sql("PRAGMA index_list(transactions)").fetchall():
        if not row[2]:  # 2 is the "unique" flag
            continue
        columns = [c[2] for c in conn.exec_driver_sql(f"PRAGMA index_info('{row[1]}')")]
        if sorted(columns) == ["client_id", "shopkeeper_id"]:
            return True
    return False


def init_db() -> None:
    from . import models  # noqa: F401  (register mappers)

    Base.metadata.create_all(bind=engine)
    _ensure_columns()
