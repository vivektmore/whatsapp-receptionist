# Swanvik WhatsApp Receptionist (`whatsapp-receptionist`)

AI WhatsApp receptionist for **Swanvik Dental Studio**: answers clinic questions from grounded facts, checks real-time availability, books/reschedules/cancels appointments with two-step confirmation, captures leads, sends template reminders, and hands urgent or human-requested chats to the front desk.

## What It Does
- **Meta WhatsApp Cloud API + Built-in Simulator:** Runs zero-key locally via a two-pane WhatsApp Simulator and Front-Desk Admin Inbox UI (`/`), or connects live to Meta WhatsApp Cloud API (`WHATSAPP_TRANSPORT=meta`) with `X-Hub-Signature-256` verification.
- **Reliable Messaging & Scheduling:** Enforces `wamid` webhook deduplication, Postgres per-sender advisory locking, WhatsApp's 24-hour customer-care window (routing proactive reminders through approved templates), and deterministic clinic hours/holiday checks (`clinic.yaml`).
- **Human Handoff Silencing:** Emergency keywords or explicit human requests alert the front-desk inbox and silence automated replies until staff resolve the thread.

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
cp .env.example .env
docker compose up -d --build
uv run python scripts/smoke.py
```

## Failure Modes
| Failure / Edge Case | Handling |
|---|---|
| Duplicate Meta webhook delivery | `wamid` uniqueness check returns idempotently without double-booking |
| Invalid webhook HMAC signature | Rejected with HTTP `401` before parsing |
| Outbound message past 24-hour window | Blocked for freeform text; routed through approved template reminder |
| Cancel / reschedule request | Requires explicit two-step patient confirmation before mutating booking |
| Dental emergency or human request | Triggers `handoff_to_human` and silences bot until front desk resolves |

## Numbers (Measured 2026-12-19, Offline Suite)
| Metric | Result |
|---|---|
| Unit & integration tests | 33 passed |
| Branch coverage | 86.12% (gate >= 80%) |
| Scripted eval scenarios | 21 / 21 passed (100.0%) |
| Avg offline turn latency | 3.4 ms |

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
Provision the Azure Container App (with Postgres 16 sidecar and `min_replicas = 0`) from `infra/` via `terraform init && terraform apply` (set `budget_contact_emails` in a git-ignored `terraform.tfvars` so the $20/$40 budget alerts reach you), then push a semantic version tag (`git tag v1.0.0 && git push origin v1.0.0`) to trigger `.github/workflows/deploy.yml` (GHCR push, Azure OIDC update, and `/health` + smoke verification). Tear down all cloud resources cleanly at any time with `terraform destroy` inside `infra/`.

## Possible Next Steps
- Connect a live Meta Cloud API test number and record a live Azure OpenAI eval run.
- Add multilingual WhatsApp templates and calendar sync with `voice-receptionist`.

## Production & Engineering Standards
- **Privacy-Safe Structured Logging:** A shared redaction filter ([`log_setup.py`](src/whatsapp_receptionist/log_setup.py)) scrubs URL query strings, `Authorization` headers, API keys, emails, and phone numbers before log emission, verified by unit tests ([`test_logging.py`](tests/unit/test_logging.py)).
- **Deterministic Messaging & Booking Guardrails:** Meta webhook HMAC verification ([`security.py`](src/whatsapp_receptionist/security.py)), `wamid` idempotency, Postgres per-sender advisory locks, 24-hour template rules, and clinic hours ([`scheduling.py`](src/whatsapp_receptionist/scheduling.py)) are enforced in application code rather than prompt instructions alone.
- **Automated Quality Gates & Offline Evals:** Every pull request runs `ruff`, `mypy --strict`, `pytest` (`>= 80%` branch coverage gate), real PostgreSQL tests, 21 scripted multi-turn scenarios ([`evals/scenarios.yaml`](evals/scenarios.yaml)), `gitleaks` secret scanning, `pip-audit`, a banned-word check, Docker build + Trivy image scan, and Terraform validation ([`ci.yml`](.github/workflows/ci.yml)).
- **Least-Privilege Data & Zero-Secret Azure Delivery:** Database migrations ([`migrations/`](migrations/)) enforce a least-privilege application role, `compose.yaml` binds ports strictly to `127.0.0.1`, and [`deploy.yml`](.github/workflows/deploy.yml) gates releases on CI using SHA-pinned actions and passwordless Azure OIDC against [`infra/`](infra/) Terraform.

## Adapting This for Your Team
This codebase is structured for fast client rollout: configure your live Meta WhatsApp Cloud API phone number and approved templates, customize business rules and hours in `clinic.yaml`, connect your existing booking system, EHR, or CRM behind the tool layer, choose Azure OpenAI or self-hosted Ollama, and provision directly into your Azure subscription via `infra/`.

---
*All clinic names, schedules, patients, and contacts belong to fictional Swanvik Dental Studio (Swanvik Group) and use synthetic data.*

**Hire me:** [LinkedIn](https://www.linkedin.com/in/vivektmore/) · vivektmore@gmail.com
