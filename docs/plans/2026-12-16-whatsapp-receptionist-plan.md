# Implementation Plan — Swanvik WhatsApp Receptionist (`whatsapp-receptionist`)

> Companion to `docs/specs/2026-12-16-whatsapp-receptionist-design.md`.

## Phase 1: Foundation & Database Schema
- Initialize `pyproject.toml` (Python 3.12, `uv`, `ruff`, `mypy --strict`, `pytest-cov >= 80%`).
- Implement `config.py`, `errors.py`, `models.py`, `db.py`, Alembic migration `0001_initial.py` (with least-privilege `whatsapp_rw` role), and `bootstrap.py`.
- Verify: `uv sync --python 3.12 && uv run mypy`.

## Phase 2: Scheduling, Tools & Transport Protocols
- Implement `clinic.yaml` and `scheduling.py` (Swanvik Dental Studio hours, holiday calendar, slot generation).
- Implement `tools.py` (availability, booking, two-step cancel/reschedule confirmation, lead capture, human handoff).
- Implement `security.py` (Meta `X-Hub-Signature-256` HMAC + Admin `X-API-Key`) and `transport.py` (`SimulatorTransport`, `MetaCloudTransport`).
- Verify: `uv run pytest tests/unit/`.

## Phase 3: Orchestration, API & Workbench UI
- Implement `service.py` (`wamid` idempotency, Postgres advisory locks, 24-hour customer-care window guard, human-handoff silencing, reminder runner).
- Implement `api.py` and two-pane Simulator + Front-Desk Admin Inbox UI (`static/index.html`).
- Verify: `uv run pytest tests/integration/test_api.py`.

## Phase 4: Evals, Containerization & Cloud Infra
- Build 20-scenario scripted evaluation suite (`evals/scenarios.yaml`, `eval_runner.py`).
- Add multi-stage `Dockerfile` (non-root uid 10001), `compose.yaml`, `scripts/smoke.py`, Terraform (`infra/`), and GitHub Actions (`ci.yml`, `deploy.yml`).
- Verify: `uv run ruff format --check . && uv run ruff check . && uv run mypy && uv run pytest && uv run whatsapp-receptionist eval --offline`.
