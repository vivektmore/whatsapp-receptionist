# Operating the service

What the owner of a running deployment checks and does. Setting it up is in
[deploying.md](deploying.md). Commands use the names fixed in
`infra/main.tf`.

## Who does what

The owner approves each release, holds `infra/terraform.tfvars` and the
Terraform state, and receives the budget emails. The front
desk answers the chats handed to it and marks them resolved; until then the assistant stays silent.

## Health

`GET /health` answers 200 when the app is up and its database responds, and 503 when the database
doesn't. The startup probe, Docker and the deploy workflow use it.

## What to look at

- **The staff page:** conversations, handoffs, leads and appointments, behind the admin key.
- **Logs:** each event is one JSON object, such as `assistant_turn_completed`. Phone numbers and
  message text are left out or masked.
- **The `audit_log` table:** each step with its latency, tokens and estimated cost.

Follow the app's logs live:

```sh
az containerapp logs show --name ca-whatsapp-receptionist --resource-group rg-whatsapp-receptionist \
  --container app --follow
```

Or list the last day's model failures and handoffs, in the Log Analytics workspace `log-whatsapp-receptionist` (30 days are
kept):

```kusto
ContainerAppConsoleLogs_CL
| where TimeGenerated > ago(1d) and ContainerAppName_s == "ca-whatsapp-receptionist"
| extend entry = parse_json(Log_s)
| where tostring(entry.event) in ("provider_error_fallback", "emergency_handoff_triggered")
| project TimeGenerated, event = tostring(entry.event), conversation = tostring(entry.conversation_id)
```

## Alerts

Both go to `budget_contact_emails`:

- **Failures:** every 15 minutes, Azure searches the last 30 minutes of logs for a model failure or a crashed request.
  It sends one email when it finds any, then another when they stop. Failures in between send no
  further emails.
- **Budget:** at 50% and 100% of the monthly amount.

To see what set off the failure alert, run its search:

```kusto
ContainerAppConsoleLogs_CL
| where TimeGenerated > ago(1d) and ContainerAppName_s == "ca-whatsapp-receptionist"
| where Log_s contains '"event": "provider_error_fallback"'
    or Log_s contains 'Exception in ASGI application'
| project TimeGenerated, Log_s
```

The alert reads the app's own log. It can't see an app that doesn't start, or requests that never
reach it.

## When something is wrong

| Sign | Likely cause | What to do |
|---|---|---|
| `/health` answers 503 | The database container is down or still starting | Read its log: the command above with `--container postgres` |
| The first request takes long | The app was asleep and is starting | Wait; it sleeps when idle to save cost |
| Data has disappeared | The app restarted or went to sleep | Expected, see "Limits to know" |
| Meta reports failed webhook deliveries (401) | The app secret doesn't match the Meta app | [deploying.md](deploying.md), "Going live on WhatsApp" |
| `provider_error_fallback` in the log | The model is down, over its limit, or the key is wrong | Those chats are with the front desk; check the key (below) |
| The assistant has gone quiet in one chat | It was handed to the front desk | Answer it, then mark it resolved |

## Rolling back

Every release has an image tagged with its commit. Point the app at the last good one:

```sh
az containerapp update --name ca-whatsapp-receptionist --resource-group rg-whatsapp-receptionist \
  --container-name app --image ghcr.io/<github-owner>/whatsapp-receptionist:sha-<first 7 characters of the commit>
```

This starts a new replica with an empty database, which the older image sets up itself, so there
are no migrations to undo. Save any data you need first.

## Changing keys

A running app keeps its old secrets until it is restarted. After any change below:

```sh
az containerapp revision list --name ca-whatsapp-receptionist --resource-group rg-whatsapp-receptionist \
  --query "[].name" --output tsv
az containerapp revision restart --name ca-whatsapp-receptionist --resource-group rg-whatsapp-receptionist \
  --revision <name>
```

A restart also empties the database.

| Key | How |
|---|---|
| Admin key | Run `terraform -chdir=infra apply -replace=random_password.admin_api_key`, then restart. Read the new key with `terraform -chdir=infra output -raw admin_api_key`. |
| WhatsApp access token | Make a new one in the Meta app, set `whatsapp_access_token`, apply, restart. |
| Azure OpenAI | Regenerate the key on the Azure OpenAI resource, set `azure_openai_api_key` in `terraform.tfvars`, apply, restart. |
| Database passwords | `terraform -chdir=infra apply -replace=random_password.db_admin` `-replace=random_password.db_app`, then restart: the new, empty database is created with the new password. |

GitHub signs in to Azure without a stored password, so there is no deployment key to change.

## Limits to know

- **The database is temporary.** Postgres runs beside the app, and its data is lost at every
  restart, release and idle spell. Move to Azure Database for PostgreSQL before keeping data that
  matters: it also brings automatic backups, which this setup doesn't have.
- **One replica.** A second one would have its own, separate database. How much load one replica
  takes has not been tested.
- **Conversations hold personal data.** Decide how long to keep them before moving to a lasting
  database.
