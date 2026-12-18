# Swanvik WhatsApp Receptionist — Design Specification

- **Status:** Accepted
- **Date:** 2026-12-16
- **Reference business:** Swanvik Dental Studio (fictional dental clinic; all data is synthetic)

## 1. Problem & Scope

Dental clinics receive high volumes of repetitive WhatsApp messages—hours, accepted insurance, new-patient pricing, appointment bookings, reschedules, cancellations, and urgent pain inquiries. Staff lose time copying details into calendars and spreadsheets, while naive chatbots hallucinate open slots, cancel appointments without confirmation, violate Meta's 24-hour customer-service window, or keep replying after a human takes over.

**In scope:**
- Meta WhatsApp Cloud API webhook (`GET` verification + `POST` HMAC-SHA256 signature verification) with a `WhatsAppTransport` protocol (`meta` and local `simulator`).
- Idempotent inbound message handling (`wamid` unique constraint) and per-conversation turn serialization (`pg_advisory_xact_lock` on Postgres).
- Pure timezone-aware clinic scheduling (`scheduling.py`) backed by `clinic.yaml` (hours, services, insurance plans, holidays).
- Tool-calling receptionist supporting: patient lookup, availability checks, booking, two-step confirmed rescheduling and cancellation, new-patient lead capture (`leads`), and human handoff (`handoffs`).
- 24-hour Meta customer-service window enforcement: free-form messages allowed within 24 hours of the last inbound patient message; outbound messages outside 24 hours (such as appointment reminders) must use an approved template payload.
- Handoff silencing: once a conversation is `handed_off`, automated replies stay silent until staff resolves the thread in the Admin Inbox UI.
- Two-pane web UI: WhatsApp Chat Simulator (left) + Admin Front-Desk Inbox, Handoffs, Leads, Appointments, and Reminder runner (right).
- 20-scenario YAML evaluation suite (`--offline` deterministic CI + `--live` against Azure OpenAI or Ollama).
- Scale-to-zero Azure Container Apps Terraform deployment with Postgres sidecar and least-privilege roles.

**Out of scope (documented as possible next steps):**
- Media/voice-note transcription and image attachments.
- Real practice-management system (Open Dental / Dentrix) sync; Postgres is the system of record.
- Multi-replica horizontal scaling with an external queue (Azure Service Bus); FastAPI `BackgroundTasks` handles single-clinic webhook concurrency.
- Payment collection and insurance eligibility verification.

## 2. Architecture

```text
Meta WhatsApp Cloud API / Browser Simulator
        │  POST /webhook (X-Hub-Signature-256) or POST /api/simulator/send
        ▼
  FastAPI API Layer (api.py)
        │  200 OK immediately on webhook -> BackgroundTasks
        ▼
  WhatsAppService (service.py)
    ├── wamid deduplication + Postgres advisory lock per phone
    ├── Handoff silence check (skip LLM if status == handed_off)
    ├── Emergency keyword guardrail (immediate handoff before LLM)
    ├── LLMProvider Protocol (azure | ollama | fake)
    ├── Tool Registry (tools.py) + Pure Scheduler (scheduling.py)
    ├── Two-step Confirmation Tokens (cancel / reschedule)
    └── WhatsAppTransport Protocol (meta | simulator) + 24h Window Guard
        │
        ▼
  PostgreSQL 16 (patients, providers, appointments, conversations,
                 messages, leads, handoffs, pending_confirmations, audit_log)
```

## 3. Data Model

- `providers`: clinic dentists/hygienists (`id`, `name`, `specialty`, `active`).
- `patients`: registered patients (`id`, `phone` unique, `full_name`, `email`, `insurance_plan`, `created_at`).
- `appointments`: booked slots (`id`, `patient_id`, `provider_id`, `service_code`, `start_at`, `end_at`, `status` [`booked`|`cancelled`|`rescheduled`], `reminder_sent_at`, `notes`, `created_at`).
- `conversations`: WhatsApp threads (`id`, `phone` unique, `status` [`active`|`handed_off`|`resolved`], `last_inbound_at`, `created_at`, `updated_at`).
- `messages`: full audit trail (`id`, `conversation_id`, `wamid` unique nullable, `direction` [`inbound`|`outbound`], `sender_type` [`patient`|`assistant`|`staff`|`system`], `message_type` [`text`|`template`], `template_name`, `body`, `created_at`).
- `leads`: new-patient sales inquiries (`id`, `phone`, `full_name`, `interest`, `preferred_window`, `insurance_plan`, `status` [`new`|`contacted`|`converted`], `notes`, `created_at`).
- `handoffs`: escalations (`id`, `conversation_id`, `reason`, `urgency` [`normal`|`emergency`], `summary`, `status` [`open`|`resolved`], `created_at`, `resolved_at`).
- `pending_confirmations`: server-stored single-use tokens (`token`, `conversation_id`, `action` [`cancel`|`reschedule`], `appointment_id`, `payload_json`, `expires_at`, `consumed_at`).
- `audit_log`: append-only per-turn record (`id`, `conversation_id`, `event_type`, `provider`, `model`, `tools_called`, `latency_ms`, `prompt_tokens`, `completion_tokens`, `estimated_cost_usd`, `details_json`, `created_at`).

## 4. Guardrails & Failure Modes

| Failure mode | Handling |
|---|---|
| Duplicate Meta webhook delivery | Unique index on `messages.wamid`; duplicate deliveries return early as `duplicate=True` with zero side effects. |
| Forged webhook POST | `X-Hub-Signature-256` verified with constant-time HMAC-SHA256 against `WHATSAPP_APP_SECRET`; invalid signatures return `401`. |
| Rapid concurrent messages from same user | `pg_advisory_xact_lock` keyed on normalized phone hash prevents interleaved reads/writes. |
| Accidental cancel or reschedule | Two-step confirmation token stored server-side; model cannot cancel/move without patient confirmation. |
| Emergency message | Deterministic keyword check triggers immediate `handoff_to_human` with `urgency=emergency` before calling the LLM. |
| Bot talking over front-desk staff | Once `conversation.status == "handed_off"`, inbound messages are recorded for staff but automated replies are suppressed until staff resolves the thread. |
| Outbound message outside 24h Meta window | Transport layer enforces `last_inbound_at` check; free-form text raises `WindowClosedError` and reminders send structured `appointment_reminder_v1` templates. |
| Prompt injection in user message | System prompt is hydrated strictly from `clinic.yaml` and current date; tool outputs and user messages are strictly separated. |
| LLM outage / timeout | `tenacity` bounded retry with exponential backoff; on failure, creates a handoff and sends a safe fallback message. |

## 5. Verification Plan

- Unit tests: scheduling rules, HMAC signature verification, 24h window guard, transport adapters, fake provider, service flows (booking, confirm cancel/move, lead capture, handoff silencing, dedup, reminders).
- API integration tests: FastAPI endpoints (`/health`, `/webhook`, `/api/simulator/send`, `/api/admin/*`).
- Eval suite: 20 scripted multi-turn YAML scenarios verifying intent, tool calls, confirmation gating, handoff accuracy, and safety refusal.
- Postgres integration tests (`@pytest.mark.postgres`): Alembic upgrade, least-privilege role grants, and `wamid` uniqueness on `postgres:16-alpine` via Testcontainers.
- Live Compose E2E (`@pytest.mark.e2e`): full `docker compose up --build --wait` stack smoke test.
