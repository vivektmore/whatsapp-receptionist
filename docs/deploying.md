# Deploying to Azure

Terraform in `infra/` creates the infrastructure; the **Deploy** workflow ships releases. Keep
real values in `infra/terraform.tfvars`, Terraform state and GitHub secrets. None is committed.

## What it creates

One resource group, `rg-whatsapp-receptionist`, with budget and failure alerts, a Log Analytics workspace,
a Container Apps environment and one container app (0 to 1 replicas, Postgres 16 alongside the
app), plus an Entra app registration that lets GitHub deploy without a stored password. Terraform
generates the database passwords, the admin API key and the webhook secrets. Bring your own Azure
OpenAI resource, or keep `provider_mode = "fake"` for the offline rules.

**The database resets when the app goes idle or is redeployed**, because Postgres stores its files
on the replica. Sample patients are added again at each start. For data that must survive, point
the two database URLs in `infra/main.tf` at Azure Database for PostgreSQL.

## Steps

1. **Publish the first image.** Run the **Deploy** workflow by hand with **deploy** unticked, then
   set the package to public in its GitHub settings.
2. **Create the infrastructure.**
   ```sh
   cp infra/terraform.tfvars.example infra/terraform.tfvars   # then replace every value with your own
   terraform -chdir=infra init
   terraform -chdir=infra plan -out=main.tfplan
   terraform -chdir=infra apply main.tfplan
   ```
3. **Let GitHub deploy.** In **Settings > Environments > production**, add the secrets
   `AZURE_CLIENT_ID` (`terraform -chdir=infra output deploy_client_id`), `AZURE_TENANT_ID` and
   `AZURE_SUBSCRIPTION_ID`. Allow only `main` and `v*` tags, and add yourself as a reviewer if every
   release should wait for approval. If the sign-in reports a subject mismatch, set `github_repo` to
   the form shown in the error and apply again.
4. **Release.** `git tag v1.0.0 && git push origin v1.0.0` runs CI, publishes the image, updates the
   app and checks `/health`.
5. **Open it.** `terraform -chdir=infra output app_url`, then paste the key from
   `terraform -chdir=infra output -raw admin_api_key` into the page. The hosted simulator needs it too.

`terraform -chdir=infra destroy` removes everything except your Azure OpenAI resource.

## Going live on WhatsApp

Set `whatsapp_transport = "meta"` with your phone number ID and access token. The generated app
secret has to be replaced by the one from your Meta app, because Meta signs each webhook with it.
