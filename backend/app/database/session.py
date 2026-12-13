"""Database engine and session management (PostgreSQL primary, SQLite dev fallback)."""
from __future__ import annotations

from collections.abc import Generator
from typing import Any

from sqlalchemy import Engine, create_engine, event, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.config import get_settings


class Base(DeclarativeBase):
    """SQLAlchemy 2.0 declarative base."""


_engine: Engine | None = None
_SessionLocal: sessionmaker[Session] | None = None


def _attach_sqlite_pragmas(engine: Engine) -> None:
    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection: Any, _connection_record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        try:
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.execute("PRAGMA busy_timeout=5000")
        except Exception:
            pass
        cursor.close()


def configure_database(database_url: str | None = None) -> Engine:
    """Create or reconfigure the global SQLAlchemy engine and session factory."""
    global _engine, _SessionLocal
    if _engine is not None:
        _engine.dispose()

    url = database_url or get_settings().effective_database_url
    if url.startswith("sqlite"):
        connect_args = {"check_same_thread": False}
        if ":memory:" in url:
            _engine = create_engine(
                url,
                connect_args=connect_args,
                poolclass=StaticPool,
                future=True,
            )
        else:
            _engine = create_engine(url, connect_args=connect_args, future=True)
        _attach_sqlite_pragmas(_engine)
    else:
        _engine = create_engine(
            url,
            pool_pre_ping=True,
            pool_size=10,
            max_overflow=20,
            future=True,
        )

    _SessionLocal = sessionmaker(bind=_engine, autoflush=False, autocommit=False, expire_on_commit=False)
    return _engine


def get_engine() -> Engine:
    if _engine is None:
        return configure_database()
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    if _SessionLocal is None:
        configure_database()
    assert _SessionLocal is not None
    return _SessionLocal


def get_db() -> Generator[Session, None, None]:
    session_factory = get_session_factory()
    db = session_factory()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    """Ensure all ORM tables and indexes exist."""
    import backend.app.models.entities  # noqa: F401

    engine = get_engine()
    Base.metadata.create_all(bind=engine)
    if "devices" in inspect(engine).get_table_names():
        columns = {column["name"] for column in inspect(engine).get_columns("devices")}
        if "battery_valid" not in columns:
            with engine.begin() as connection:
                connection.execute(text("ALTER TABLE devices ADD COLUMN battery_valid BOOLEAN"))
    if "crew_messages" in inspect(engine).get_table_names():
        columns = {column["name"] for column in inspect(engine).get_columns("crew_messages")}
        if "lcd_received_at" not in columns:
            column_type = "TIMESTAMPTZ" if engine.dialect.name == "postgresql" else "DATETIME"
            with engine.begin() as connection:
                connection.execute(text(f"ALTER TABLE crew_messages ADD COLUMN lcd_received_at {column_type}"))


def check_db_health() -> str:
    try:
        engine = get_engine()
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return "ok"
    except Exception:
        return "unavailable"
