# ADR 0005: Postgres Sidecar on Azure Container Apps with Least-Privilege Roles

- **Status:** Accepted
- **Date:** 2026-12-16

## Context

Running a managed PostgreSQL instance incurs fixed monthly spend even when traffic is intermittent, while running everything as the database superuser violates least-privilege practice.

## Decision

On Azure Container Apps, run `postgres:16-alpine` as a sidecar container on `EmptyDir` with `min_replicas = 0`. On container startup, run `whatsapp-receptionist bootstrap` (Alembic migrations, least-privilege `whatsapp_app` role creation, and idempotent synthetic seeding) before launching uvicorn.

## Consequences

- Idle Azure cost stays near zero, at the trade-off of single-replica ephemeral storage on scale-to-zero.
- Moving to Azure Database for PostgreSQL Flexible Server later requires only changing `DATABASE_URL_ADMIN` and `DATABASE_URL_APP`.
