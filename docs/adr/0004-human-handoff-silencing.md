# ADR 0004: Deterministic Handoff Silencing Until Staff Resolution

- **Status:** Accepted
- **Date:** 2026-12-16

## Context

When a receptionist escalates an emergency or frustrated patient to a human, nothing breaks trust faster than the bot jumping back into the thread while staff is typing.

## Decision

When `handoff_to_human` runs (either from the deterministic emergency keyword guardrail or by LLM tool call), set `conversations.status = "handed_off"` and create an open `handoffs` record with a summary. While `status == "handed_off"`, inbound patient messages are persisted for the Admin Inbox UI, but the LLM is never invoked until staff explicitly clicks Resolve in the Admin Inbox.

## Consequences

- Staff has full control of escalated conversations.
- Every escalation produces a structured handoff record visible in the front-desk queue.
