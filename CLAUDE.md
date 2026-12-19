# whatsapp-receptionist

Swanvik WhatsApp Receptionist: AI WhatsApp booking, lead-capture, and handoff service for
Swanvik Dental Studio built with FastAPI, Postgres, Meta WhatsApp Cloud API, and Azure OpenAI.

Swanvik Dental Studio is a fictional dental clinic used as the reference business; all data is synthetic.

## Commands

- Setup: `uv sync --locked`
- Test (unit + API + eval): `uv run pytest`
- Test (Postgres Testcontainers): `uv run pytest -m postgres --no-cov`
- Test (live Compose E2E): `uv run pytest -m e2e tests/e2e -v --no-cov`
- Lint & format: `uv run ruff check .` and `uv run ruff format --check .`
- Type-check: `uv run mypy`
- Scripted evals: `uv run whatsapp-receptionist eval --offline` (or `--live` with Azure/Ollama env)
- Run locally: `cp .env.example .env && docker compose up --build`
- Send due reminders: `uv run whatsapp-receptionist reminders run`
- Infrastructure checks: `terraform -chdir=infra fmt -check -recursive && terraform -chdir=infra init -backend=false && terraform -chdir=infra validate`

## Layout

- `src/whatsapp_receptionist/`: flat service modules (`config`, `models`, `db`, `scheduling`, `security`, `transport`, `providers`, `tools`, `service`, `bootstrap`, `api`, `eval_runner`, `cli`)
- `src/whatsapp_receptionist/clinic.yaml`: single source of truth for clinic hours, services, insurance plans, and holidays
- `src/whatsapp_receptionist/prompts/system.md`: system prompt hydrated only from `clinic.yaml` and current date
- `src/whatsapp_receptionist/static/index.html`: single-page WhatsApp Simulator + Admin Front-Desk Inbox UI
- `migrations/`: Alembic schema migrations
- `evals/`: 21 scripted multi-turn scenarios (`scenarios.yaml`) and measured results (`latest_results.json`)
- `infra/`: Terraform for Azure Container Apps (local state, git-ignored)
- `docs/`: design spec and ADRs

## Conventions

- Clinic facts live only in `clinic.yaml`; never interpolate untrusted message text into the system prompt.
- Inbound WhatsApp messages are deduplicated by `wamid` and serialized per phone number with a Postgres advisory lock.
- Destructive appointment changes (cancel or reschedule) require an explicit two-step confirmation token stored in Postgres.
- Once a conversation is marked `handed_off`, automated replies stay silent until staff resolves the thread in the Admin Inbox.
- Outbound messages outside the 24-hour customer-service window must use an approved Meta template payload; free-form text is rejected.
- Never commit `.env` or secrets. Do not use words like "demo", "portfolio", "sample project", or "freelance" in committed files.
- Secrets are `SecretStr`; `APP_ENV=production` and `WHATSAPP_TRANSPORT=meta` refuse the public local defaults, the simulator route needs the admin key in production and is off with the Meta transport.
- A cancel or reschedule token can't be used in the turn that created it; calendar writes take `acquire_schedule_lock`.
- Text from patients or the model is escaped with `esc()` before it goes into the page.
