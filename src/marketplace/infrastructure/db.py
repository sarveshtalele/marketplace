"""Database engine, session factory, and transaction helpers."""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from marketplace.config import MarketplaceSettings, get_settings


class Base(DeclarativeBase):
    """Declarative base for all ORM models."""


def utcnow() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(UTC)


def ensure_utc(dt: datetime | None) -> datetime | None:
    """Normalize SQLite naive datetimes back to UTC."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def build_engine(settings: MarketplaceSettings | None = None) -> Engine:
    cfg = settings or get_settings()
    url = cfg.database_url
    connect_args: dict[str, Any] = {}
    if url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
        # Ensure parent directory exists for file-backed SQLite DBs
        if url.startswith("sqlite:///") and not url.endswith(":memory:"):
            db_path_str = url.removeprefix("sqlite:///")
            if db_path_str != ":memory:":
                Path(db_path_str).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
        engine = create_engine(url, echo=cfg.database_echo, connect_args=connect_args, future=True)

        @event.listens_for(engine, "connect")
        def _set_sqlite_pragmas(dbapi_connection: Any, _connection_record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON;")
            cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.close()

        return engine

    return create_engine(
        url,
        echo=cfg.database_echo,
        pool_pre_ping=True,
        future=True,
    )


def build_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


class DatabaseManager:
    """Holds engine and session factory for an app or test harness."""

    def __init__(self, settings: MarketplaceSettings | None = None) -> None:
        self.settings = settings or get_settings()
        self.engine = build_engine(self.settings)
        self.SessionLocal = build_session_factory(self.engine)

    def create_all(self) -> None:
        from marketplace.infrastructure import models  # noqa: F401

        Base.metadata.create_all(bind=self.engine)

    def check_ready(self) -> bool:
        with self.engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True

    @contextmanager
    def session_scope(self) -> Generator[Session, None, None]:
        session = self.SessionLocal()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()


_default_db: DatabaseManager | None = None


def get_db_manager() -> DatabaseManager:
    global _default_db
    if _default_db is None:
        _default_db = DatabaseManager()
    return _default_db


def reset_db_manager(settings: MarketplaceSettings | None = None) -> DatabaseManager:
    global _default_db
    if _default_db is not None:
        _default_db.engine.dispose()
    _default_db = DatabaseManager(settings)
    return _default_db


def get_db() -> Generator[Session, None, None]:
    db = get_db_manager().SessionLocal()
    try:
        yield db
    finally:
        db.close()
