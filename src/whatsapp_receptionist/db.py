"""Database engine, session factory, and Postgres advisory lock helper."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker


def build_engine(database_url: str) -> Engine:
    """Create a SQLAlchemy 2.0 engine configured for Postgres or SQLite."""
    connect_args: dict[str, object] = {}
    if database_url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
    return create_engine(database_url, pool_pre_ping=True, connect_args=connect_args)


def build_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create a configured sessionmaker bound to the given engine."""
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def check_database_health(engine: Engine) -> bool:
    """Run a lightweight SELECT 1 health check."""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


def phone_lock_key(phone: str) -> int:
    """Derive a signed 64-bit integer key for pg_advisory_xact_lock."""
    digest = hashlib.blake2b(phone.encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(digest, byteorder="big", signed=True)


def acquire_conversation_lock(session: Session, phone: str) -> None:
    """Serialize concurrent turns for the same phone number on Postgres."""
    bind = session.get_bind()
    if bind.dialect.name == "postgresql":
        session.execute(
            text("SELECT pg_advisory_xact_lock(:key)"),
            {"key": phone_lock_key(phone)},
        )


def acquire_schedule_lock(session: Session) -> None:
    """Serialize calendar writes so two patients can't book the same slot at once."""
    acquire_conversation_lock(session, "clinic-schedule")


@contextmanager
def session_scope(factory: sessionmaker[Session]) -> Iterator[Session]:
    """Provide a transactional scope around a series of operations."""
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
