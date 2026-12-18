"""Idempotent database migration, least-privilege role setup, and synthetic seed data."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from whatsapp_receptionist.config import Settings
from whatsapp_receptionist.db import build_engine, build_session_factory, session_scope
from whatsapp_receptionist.models import Appointment, Base, Patient, Provider

ALEMBIC_INI_PATH = Path(__file__).resolve().parents[2] / "alembic.ini"


def run_migrations(database_url: str) -> None:
    """Run Alembic migrations up to head, or create tables directly on SQLite."""
    if database_url.startswith("sqlite"):
        engine = build_engine(database_url)
        Base.metadata.create_all(engine)
        engine.dispose()
        return

    cfg = Config(str(ALEMBIC_INI_PATH))
    cfg.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(cfg, "head")


def ensure_postgres_app_role(engine: Engine, app_password: str) -> None:
    """Create or update the least-privilege whatsapp_app login role on Postgres."""
    if engine.dialect.name != "postgresql":
        return
    with engine.begin() as conn:
        exists = conn.execute(
            text("SELECT 1 FROM pg_roles WHERE rolname = 'whatsapp_app'")
        ).scalar()
        if exists:
            conn.execute(
                text("ALTER ROLE whatsapp_app WITH LOGIN PASSWORD :pw"),
                {"pw": app_password},
            )
        else:
            conn.execute(
                text("CREATE ROLE whatsapp_app WITH LOGIN PASSWORD :pw"),
                {"pw": app_password},
            )
        conn.execute(text("GRANT whatsapp_rw TO whatsapp_app"))


def seed_synthetic_data(session: Session, now_utc: datetime | None = None) -> None:
    """Idempotently seed synthetic Swanvik Dental Studio providers, patients, and appointments."""
    now = now_utc or datetime.now(UTC)

    providers_spec = [
        ("Dr. Maya Patel", "General Dentistry"),
        ("Dr. Daniel Brooks", "Restorative & Cosmetic Dentistry"),
    ]
    providers: dict[str, Provider] = {}
    for name, specialty in providers_spec:
        existing = session.scalar(select(Provider).where(Provider.name == name))
        if existing is None:
            existing = Provider(name=name, specialty=specialty, active=True)
            session.add(existing)
            session.flush()
        providers[name] = existing

    patients_spec = [
        ("+15550101", "Aarav Sharma", "aarav.sharma@example.com", "Swanvik Dental PPO"),
        ("+15550102", "Hannah Morales", "hannah.morales@example.com", "Swanvik Family Dental Plan"),
        ("+15550103", "Marcus Reid", "marcus.reid@example.com", "Swanvik Dental HMO"),
    ]
    patients: dict[str, Patient] = {}
    for phone, full_name, email, plan in patients_spec:
        existing_patient = session.scalar(select(Patient).where(Patient.phone == phone))
        if existing_patient is None:
            existing_patient = Patient(
                phone=phone,
                full_name=full_name,
                email=email,
                insurance_plan=plan,
            )
            session.add(existing_patient)
            session.flush()
        patients[phone] = existing_patient

    # Seed one upcoming booked appointment ~24 hours out for Aarav (weekday morning)
    existing_appts = session.scalar(select(Appointment.id).limit(1))
    if existing_appts is None:
        next_day = (now + timedelta(days=1)).replace(hour=14, minute=0, second=0, microsecond=0)
        while next_day.weekday() >= 5:
            next_day += timedelta(days=1)
        session.add(
            Appointment(
                patient_id=patients["+15550101"].id,
                provider_id=providers["Dr. Maya Patel"].id,
                service_code="checkup",
                start_at=next_day,
                end_at=next_day + timedelta(minutes=30),
                status="booked",
                notes="Seeded six-month routine checkup",
            )
        )


def bootstrap(settings: Settings) -> None:
    """Run migrations, configure Postgres roles, and seed synthetic clinic data."""
    run_migrations(settings.database_url_admin)
    admin_engine = build_engine(settings.database_url_admin)
    try:
        ensure_postgres_app_role(admin_engine, settings.postgres_app_password)
        factory = build_session_factory(admin_engine)
        with session_scope(factory) as session:
            seed_synthetic_data(session)
    finally:
        admin_engine.dispose()
