# ADR 0001: Meta WhatsApp Cloud API Behind a Transport Protocol

- **Status:** Accepted
- **Date:** 2026-12-16

## Context

Most production WhatsApp integrations use Meta's native WhatsApp Cloud API rather than a third-party wrapper, but requiring a live Meta Business app and HTTPS tunnel just to run tests or local development slows onboarding.

## Decision

Define a thin `WhatsAppTransport` protocol with two implementations:
1. `MetaCloudTransport`: posts real Graph API v21+ text and template payloads and verifies `X-Hub-Signature-256` on webhooks.
2. `SimulatorTransport`: stores outbound messages directly in Postgres so the built-in browser simulator works with zero external credentials.

## Consequences

- `docker compose up` works immediately with `WHATSAPP_TRANSPORT=simulator`.
- Switching to a live Meta test number or production WABA requires only environment variables (`WHATSAPP_TRANSPORT=meta`, `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_APP_SECRET`).
