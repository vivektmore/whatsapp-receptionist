# ADR 0002: Postgres Advisory Locks and `wamid` Idempotency

- **Status:** Accepted
- **Date:** 2026-12-16

## Context

Meta WhatsApp webhooks use at-least-once delivery and frequently retry if a response takes more than a few seconds. Patients also send multiple consecutive messages in quick succession.

## Decision

1. Acknowledge `POST /webhook` immediately after HMAC signature verification and process turns asynchronously via FastAPI `BackgroundTasks`.
2. Enforce a unique database constraint on `messages.wamid` so retried webhooks are ignored idempotently.
3. Acquire a transaction-scoped Postgres advisory lock (`pg_advisory_xact_lock`) keyed on a stable 64-bit hash of the normalized phone number during turn processing.

## Consequences

- No Redis or external distributed lock is required for single-instance clinic deployments.
- If horizontal scaling across multiple containers is needed later, inbound events can be moved to Azure Service Bus partitioned by phone number without changing domain logic.
