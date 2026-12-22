# Swanvik WhatsApp Receptionist

[![CI](https://github.com/vivektmore/whatsapp-receptionist/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/vivektmore/whatsapp-receptionist/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

AI WhatsApp receptionist for **Swanvik Dental Studio**: answers clinic questions from grounded facts, checks real-time availability, books/reschedules/cancels appointments with two-step confirmation, captures leads, sends template reminders, and hands urgent or human-requested chats to the front desk.

[![A patient moves an appointment and confirms it, then an emergency goes to the front desk and staff reply](docs/media/confirm-and-handoff.gif)](https://youtu.be/Cygkn1_Q3UE)

*Recorded against the deployed service on Azure Container Apps with `gpt-6.1-terra`, using the built-in WhatsApp simulator. The waits for the model are sped up; each reply shows its real latency and cost.*

▶ **[Watch the 2.5-minute walkthrough](https://youtu.be/Cygkn1_Q3UE)**: a visit moved, a new booking and an emergency handoff, then how it works, the test results and how it runs and deploys.

## What It Does
- **Meta WhatsApp Cloud API + Built-in Simulator:** Runs zero-key locally via a two-pane WhatsApp Simulator and Front-Desk Admin Inbox UI (`/`), or connects live to Meta WhatsApp Cloud API (`WHATSAPP_TRANSPORT=meta`) with `X-Hub-Signature-256` verification.
- **Reliable Messaging & Scheduling:** Enforces `wamid` webhook deduplication, Postgres per-sender advisory locking, WhatsApp's 24-hour customer-care window (routing proactive reminders through approved templates), and deterministic clinic hours/holiday checks (`clinic.yaml`).
- **Human Handoff Silencing:** Emergency keywords or explicit human requests alert the front-desk inbox and silence automated replies until staff resolve the thread.

## Production Readiness

| Quality | What's in place | Where to look |
|---|---|---|
| **Security** | Every webhook's signature is checked; bookings change only after the patient confirms in a new message, enforced in code; CI scans for secrets, known vulnerabilities and code issues (CodeQL) and lists every dependency (SBOM); a [security policy](SECURITY.md) explains how to report a problem | [`security.py`](src/whatsapp_receptionist/security.py), [`service.py`](src/whatsapp_receptionist/service.py), [`ci.yml`](.github/workflows/ci.yml) |
| **Resilience** | Repeated messages are handled once; two patients cannot take one slot; if the model fails, the front desk gets the chat | [Failure modes](#failure-modes), [`test_service.py`](tests/unit/test_service.py) |
| **Observability** | JSON events with personal data masked; latency, tokens and cost kept in an audit table | [`log_setup.py`](src/whatsapp_receptionist/log_setup.py), [`models.py`](src/whatsapp_receptionist/models.py) |
| **Scalability** | Scales to zero when idle and up to **one replica**, by design: the database runs beside the app and is temporary. Bookings are already serialized in Postgres, so the main step past it is a managed database | [ADR 0002](docs/adr/0002-postgres-advisory-locks-and-wamid-idempotency.md), [ADR 0005](docs/adr/0005-azure-postgres-sidecar-and-least-privilege-roles.md) |
| **Maintainability** | Strict types, 87% branch coverage, 21 scripted conversations on every pull request, and a record of each major decision | [Numbers](#numbers-measured-2026-12-19), [Decisions](#adrs--design-docs) |
| **Operational ownership** | A kill switch pauses the automation without a redeploy; a guide for health checks, logs, common faults, rollback and key changes; releases wait for CI; failure and budget alerts | [Operating the service](docs/operations.md), [`deploy.yml`](.github/workflows/deploy.yml) |

## Architecture
```mermaid
flowchart LR
  U[Patient WhatsApp / Simulator] --> API[FastAPI Webhook & API]
  API --> SEC[HMAC & wamid Dedupe]
  SEC --> SVC[Receptionist Service]
  SVC --> LLM[Azure OpenAI / Ollama / Fake]
  SVC --> DB[(Postgres 16)]
  SVC --> INBOX[Front-Desk Admin Inbox]
```
Inbound messages enter via Meta `/webhook` or `/api/simulator/send`, pass HMAC and `wamid` idempotency guards, and run through the receptionist service backed by Postgres 16 (`whatsapp_app` least-privilege role). Outbound replies honor the 24-hour messaging window and handoff silencing state.

## Quick Start
```bash
cp .env.example .env          # then update .env for your own configuration
docker compose up -d --build
uv run python scripts/smoke.py
```
Open http://127.0.0.1:8000. The example settings run offline without any keys. To use your own model, set `PROVIDER=azure` (or `ollama`) and fill in its settings in `.env`.

## Failure Modes
| Failure / Edge Case | Handling |
|---|---|
| Duplicate Meta webhook delivery | `wamid` uniqueness check returns idempotently without double-booking |
| Invalid webhook HMAC signature | Rejected with HTTP `401` before parsing |
| Outbound message past 24-hour window | Blocked for freeform text; routed through approved template reminder |
| Cancel / reschedule request | Nothing changes until the patient confirms in a new message; the model can't confirm on their behalf in the same turn |
| Two patients want the same slot at once | Calendar writes are serialized in Postgres: one is booked, the other is told the slot is taken |
| Model throttled, down or returns a broken reply | Retries network and server errors, then hands the chat to the front desk |
| Message blocked by the content filter | No reply is generated; the chat goes to the front desk |
| Dental emergency or human request | Triggers `handoff_to_human` and silences bot until front desk resolves |

## Numbers (Measured 2026-12-19)
| Metric | Result |
|---|---|
| Automated tests | 47 passed |
| Branch coverage | 87% (gate >= 80%) |
| Scripted scenarios, offline rules (CI) | 21 / 21 |
| Scripted scenarios, Azure OpenAI `gpt-6.1-terra` | 21 / 21 in three runs in a row |
| Average reply time, live model | 2.1 s |
| Average model cost per patient message | $0.0019 |

Live runs accept equivalent wordings of the same fact ("8 AM" for "08:00"); tool calls and conversation status are checked exactly.

## Tech Stack
Python 3.12, `uv`, FastAPI, SQLAlchemy 2.x, Alembic, PostgreSQL 16, Pydantic v2, Tenacity, Docker, Terraform (Azure Container Apps), GitHub Actions.

## Project Structure
- `src/whatsapp_receptionist/` — API, service, scheduling, tools, providers, Meta/Simulator transport, static UI
- `migrations/` — Alembic schema & least-privilege `whatsapp_rw` role
- `evals/` — 21 scripted multi-turn scenarios (`scenarios.yaml`) and measured results (`latest_results.json`)
- `docs/specs/`, `docs/plans/`, `docs/adr/` — accepted design spec, implementation plan, and 5 ADRs
- `infra/` — Azure Container Apps Terraform with Postgres 16 sidecar

## ADRs & Design Docs
- Design Spec: `docs/specs/2026-12-16-whatsapp-receptionist-design.md`
- Implementation Plan: `docs/plans/2026-12-16-whatsapp-receptionist-plan.md`
- `docs/adr/0001-meta-cloud-api-with-simulator-transport.md`
- `docs/adr/0002-postgres-advisory-locks-and-wamid-idempotency.md`
- `docs/adr/0003-24-hour-window-and-template-guard.md`
- `docs/adr/0004-human-handoff-silencing.md`
- `docs/adr/0005-azure-postgres-sidecar-and-least-privilege-roles.md`

## Deploy to Azure
Terraform creates the app (scales to zero when idle) and a version tag deploys it through GitHub Actions without stored Azure passwords. [docs/deploying.md](docs/deploying.md) has the steps, the costs to watch and how to connect a real WhatsApp number.

## Possible Next Steps
- Connect a live Meta Cloud API number.
- Add multilingual WhatsApp templates and calendar sync with `voice-receptionist`.
- **Data retention:** chat messages, phone numbers, names and appointment details stay in Postgres until deleted. Before real use, agree a retention period with the clinic (for example 12 months after the last message, in line with GDPR or India's DPDP Act, and any health-record rules that apply) and add a scheduled purge.

## Production & Engineering Standards
- **Privacy-Safe Structured Logging:** A shared redaction filter ([`log_setup.py`](src/whatsapp_receptionist/log_setup.py)) scrubs URL query strings, `Authorization` headers, API keys, emails, and phone numbers before log emission, verified by unit tests ([`test_logging.py`](tests/unit/test_logging.py)).
- **Deterministic Messaging & Booking Guardrails:** Meta webhook HMAC verification ([`security.py`](src/whatsapp_receptionist/security.py)), `wamid` idempotency, Postgres per-sender advisory locks, 24-hour template rules, and clinic hours ([`scheduling.py`](src/whatsapp_receptionist/scheduling.py)) are enforced in application code rather than prompt instructions alone.
- **Automated Quality Gates & Offline Evals:** Every pull request runs `ruff`, `mypy --strict`, `pytest` (`>= 80%` branch coverage gate), real PostgreSQL tests, 21 scripted multi-turn scenarios ([`evals/scenarios.yaml`](evals/scenarios.yaml)), `gitleaks` secret scanning, `pip-audit`, a banned-word check, Docker build + Trivy image scan, and Terraform validation ([`ci.yml`](.github/workflows/ci.yml)).
- **Least-Privilege Data & Zero-Secret Azure Delivery:** Database migrations ([`migrations/`](migrations/)) enforce a least-privilege application role, `compose.yaml` binds ports strictly to `127.0.0.1`, and [`deploy.yml`](.github/workflows/deploy.yml) gates releases on CI using SHA-pinned actions and passwordless Azure OIDC against [`infra/`](infra/) Terraform.
- **Kill Switch:** `AUTOMATION_PAUSED=true` stops AI replies and reminders within a minute without a redeploy; new chats go straight to the front desk inbox ([operations guide](docs/operations.md#pause-automation-kill-switch)).

## Adapting This for Your Team
This codebase is structured for fast client rollout: configure your live Meta WhatsApp Cloud API phone number and approved templates, customize business rules and hours in `clinic.yaml`, connect your existing booking system, EHR, or CRM behind the tool layer, choose Azure OpenAI or self-hosted Ollama, and provision directly into your Azure subscription via `infra/`.

---
*All clinic names, schedules, patients, and contacts belong to fictional Swanvik Dental Studio (Swanvik Group) and use synthetic data.*

**Hire me:** [Upwork](https://www.upwork.com/freelancers/~01415381fb8bfbf8bb) · [LinkedIn](https://www.linkedin.com/in/vivektmore/) · vivektmore@gmail.com
