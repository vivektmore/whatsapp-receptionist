"""Shared pytest fixtures for Swanvik WhatsApp Receptionist tests."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from whatsapp_receptionist.api import create_app
from whatsapp_receptionist.bootstrap import seed_synthetic_data
from whatsapp_receptionist.config import Settings, load_clinic_facts
from whatsapp_receptionist.db import build_engine, build_session_factory, session_scope
from whatsapp_receptionist.models import Base
from whatsapp_receptionist.providers import FakeProvider
from whatsapp_receptionist.service import WhatsAppService
from whatsapp_receptionist.transport import SimulatorTransport

FIXED_NOW = datetime(2026, 12, 16, 14, 0, 0, tzinfo=UTC)


@pytest.fixture()
def settings() -> Settings:
    return Settings(
        provider="fake",
        whatsapp_transport="simulator",
        database_url_admin="sqlite:///:memory:",
        database_url_app="sqlite:///:memory:",
        admin_api_key="test-admin-key",
        whatsapp_verify_token="test-verify-token",
        whatsapp_app_secret="test-app-secret",
    )


@pytest.fixture()
def sqlite_engine() -> Iterator[Engine]:
    engine = build_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture()
def session_factory(sqlite_engine: Engine) -> sessionmaker[Session]:
    factory = build_session_factory(sqlite_engine)
    with session_scope(factory) as session:
        seed_synthetic_data(session, now_utc=FIXED_NOW)
    return factory


@pytest.fixture()
def transport() -> SimulatorTransport:
    return SimulatorTransport()


@pytest.fixture()
def service(
    session_factory: sessionmaker[Session],
    transport: SimulatorTransport,
    settings: Settings,
) -> WhatsAppService:
    return WhatsAppService(
        session_factory=session_factory,
        provider=FakeProvider(),
        transport=transport,
        settings=settings,
        facts=load_clinic_facts(),
        clock=lambda: FIXED_NOW,
    )


@pytest.fixture()
def api_client(tmp_path: object, settings: Settings) -> Iterator[TestClient]:
    from pathlib import Path

    db_file = Path(str(tmp_path)) / "test.db"
    cfg = settings.model_copy(
        update={
            "database_url_admin": f"sqlite:///{db_file}",
            "database_url_app": f"sqlite:///{db_file}",
        }
    )
    engine = build_engine(cfg.effective_app_database_url)
    Base.metadata.create_all(engine)
    factory = build_session_factory(engine)
    with session_scope(factory) as session:
        seed_synthetic_data(session, now_utc=FIXED_NOW)
    engine.dispose()

    app = create_app(
        settings=cfg,
        provider=FakeProvider(),
        transport=SimulatorTransport(),
        clock=lambda: FIXED_NOW,
    )
    with TestClient(app) as client:
        yield client
