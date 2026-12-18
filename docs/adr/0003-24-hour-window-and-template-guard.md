# ADR 0003: Enforce Meta's 24-Hour Customer-Service Window in Code

- **Status:** Accepted
- **Date:** 2026-12-16

## Context

Meta rejects free-form WhatsApp text messages sent more than 24 hours after a customer's last inbound message. Relying on prompts or callers to remember this rule leads to silent reminder failures.

## Decision

Track `conversations.last_inbound_at` on every inbound patient message and enforce the 24-hour rule inside `WhatsAppService` before calling the transport. Free-form text outside the window raises `WindowClosedError`; scheduled appointment reminders always dispatch an approved template payload (`appointment_reminder_v1`).

## Consequences

- Template compliance is deterministic and unit-tested.
- Reminder templates can be audited and versioned in one place.
