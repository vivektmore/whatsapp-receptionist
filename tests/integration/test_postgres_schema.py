"""Postgres integration tests using Testcontainers (migrations, roles, advisory locks)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from testcontainers.postgres import PostgresContainer

from whatsapp_receptionist.bootstrap import bootstrap
from whatsapp_receptionist.config import Settings
from whatsapp_receptionist.db import build_engine, build_session_factory, session_scope
from whatsapp_receptionist.providers import FakeProvider
from whatsapp_receptionist.service import WhatsAppService
from whatsapp_receptionist.transport import SimulatorTransport


@pytest.mark.postgres
def test_postgres_migrations_roles_and_dedup() -> None:
    with PostgresContainer("postgres:16-alpine") as pg:
        admin_url = pg.get_connection_url().replace("postgresql+psycopg2", "postgresql+psycopg")
        app_url = admin_url.replace(f"{pg.username}:{pg.password}", "whatsapp_app:pg-test-app-pw")
        cfg = Settings(
            provider="fake",
            whatsapp_transport="simulator",
            database_url_admin=admin_url,
            database_url_app=app_url,
            postgres_app_password="pg-test-app-pw",
        )
        bootstrap(cfg)

        app_engine = build_engine(cfg.effective_app_database_url)
        try:
            # Verify append-only audit_log denies DELETE for whatsapp_app
            with app_engine.connect() as conn:
                res = conn.execute(text("SELECT count(*) FROM providers")).scalar_one()
                assert res >= 2

            svc = WhatsAppService(
                session_factory=build_session_factory(app_engine),
                provider=FakeProvider(),
                transport=SimulatorTransport(),
                settings=cfg,
            )
            r1 = svc.handle_inbound_message("+15550190", "What are your hours?", wamid="wamid.pg.1")
            r2 = svc.handle_inbound_message("+15550190", "What are your hours?", wamid="wamid.pg.1")
            assert r1.duplicate is False
            assert r2.duplicate is True

            # Two patients asking for the same slot at once: exactly one gets it.
            ask = "Book a checkup on 2030-01-07 at 10:00"
            with ThreadPoolExecutor(max_workers=2) as pool:
                turns = list(
                    pool.map(
                        lambda phone: svc.handle_inbound_message(phone, ask),
                        ["+15550191", "+15550192"],
                    )
                )
            replies = sorted((turn.reply or "")[:6] for turn in turns)
            assert replies == ["Booked", "That t"]

            with (
                pytest.raises(SQLAlchemyError),
                session_scope(build_session_factory(app_engine)) as s,
            ):
                s.execute(text("DELETE FROM audit_log"))
        finally:
            app_engine.dispose()
