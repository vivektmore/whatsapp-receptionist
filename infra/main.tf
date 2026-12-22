terraform {
  required_version = ">= 1.6"

  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 5.16"
    }
    azuread = {
      source  = "hashicorp/azuread"
      version = "~> 3.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.0"
    }
  }
}

provider "azurerm" {
  subscription_id = var.subscription_id
  features {}
}

provider "azuread" {}

data "azuread_client_config" "current" {}

locals {
  common_tags = {
    project = "whatsapp-receptionist"
    env     = "prod"
    owner   = "vivek"
  }
}

resource "azurerm_resource_group" "main" {
  name     = "rg-whatsapp-receptionist"
  location = var.location
  tags     = merge(local.common_tags, var.tags)
}

resource "azurerm_log_analytics_workspace" "main" {
  name                = "log-whatsapp-receptionist"
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
  sku                 = "PerGB2018"
  retention_in_days   = 30
  daily_quota_gb      = 0.5
  tags                = merge(local.common_tags, var.tags)
}

resource "azurerm_container_app_environment" "main" {
  name                       = "cae-whatsapp-receptionist"
  location                   = azurerm_resource_group.main.location
  resource_group_name        = azurerm_resource_group.main.name
  logs_destination           = "log-analytics"
  log_analytics_workspace_id = azurerm_log_analytics_workspace.main.id
  tags                       = merge(local.common_tags, var.tags)

  workload_profile {
    name                  = "Consumption"
    workload_profile_type = "Consumption"
  }
}

resource "random_password" "db_admin" {
  length  = 32
  special = false
}

resource "random_password" "db_app" {
  length  = 32
  special = false
}

resource "random_password" "admin_api_key" {
  length  = 32
  special = false
}

resource "random_password" "verify_token" {
  length  = 24
  special = false
}

resource "random_password" "app_secret" {
  length  = 32
  special = false
}

# Postgres runs as a sidecar on EmptyDir so idle cost stays near zero.
# On cold start, the app container runs `whatsapp-receptionist bootstrap` before serving traffic.
resource "azurerm_container_app" "app" {
  name                         = "ca-whatsapp-receptionist"
  container_app_environment_id = azurerm_container_app_environment.main.id
  resource_group_name          = azurerm_resource_group.main.name
  revision_mode                = "Single"
  workload_profile_name        = "Consumption"
  tags                         = merge(local.common_tags, var.tags)

  secret {
    name  = "database-url-admin"
    value = "postgresql+psycopg://whatsapp:${random_password.db_admin.result}@localhost:5432/whatsapp"
  }

  secret {
    name  = "database-url-app"
    value = "postgresql+psycopg://whatsapp_app:${random_password.db_app.result}@localhost:5432/whatsapp"
  }

  secret {
    name  = "postgres-admin-password"
    value = random_password.db_admin.result
  }

  secret {
    name  = "postgres-app-password"
    value = random_password.db_app.result
  }

  secret {
    name  = "admin-api-key"
    value = random_password.admin_api_key.result
  }

  secret {
    name  = "whatsapp-verify-token"
    value = random_password.verify_token.result
  }

  secret {
    name  = "whatsapp-app-secret"
    value = random_password.app_secret.result
  }

  secret {
    name  = "azure-openai-api-key"
    value = var.azure_openai_api_key != "" ? var.azure_openai_api_key : "unset"
  }

  secret {
    name  = "whatsapp-access-token"
    value = var.whatsapp_access_token != "" ? var.whatsapp_access_token : "unset"
  }

  ingress {
    external_enabled = true
    target_port      = 8000
    transport        = "http"
    traffic_weight {
      latest_revision = true
      percentage      = 100
    }
  }

  template {
    min_replicas = 0
    max_replicas = 1

    volume {
      name         = "pgdata"
      storage_type = "EmptyDir"
    }

    container {
      name   = "postgres"
      image  = "postgres:16-alpine"
      cpu    = 0.25
      memory = "0.5Gi"

      env {
        name  = "POSTGRES_USER"
        value = "whatsapp"
      }
      env {
        name        = "POSTGRES_PASSWORD"
        secret_name = "postgres-admin-password"
      }
      env {
        name  = "POSTGRES_DB"
        value = "whatsapp"
      }
      env {
        name  = "PGDATA"
        value = "/var/lib/postgresql/data/pgdata"
      }

      volume_mounts {
        name = "pgdata"
        path = "/var/lib/postgresql/data"
      }
    }

    container {
      name    = "app"
      image   = var.image
      cpu     = 0.5
      memory  = "1Gi"
      command = ["sh", "-c", "whatsapp-receptionist bootstrap && exec whatsapp-receptionist serve"]

      env {
        name  = "APP_ENV"
        value = "production"
      }
      env {
        name  = "AUTOMATION_PAUSED"
        value = tostring(var.automation_paused)
      }
      env {
        name  = "PROVIDER"
        value = var.provider_mode
      }
      env {
        name  = "WHATSAPP_TRANSPORT"
        value = var.whatsapp_transport
      }
      env {
        name        = "DATABASE_URL_ADMIN"
        secret_name = "database-url-admin"
      }
      env {
        name        = "DATABASE_URL_APP"
        secret_name = "database-url-app"
      }
      env {
        name        = "POSTGRES_APP_PASSWORD"
        secret_name = "postgres-app-password"
      }
      env {
        name        = "ADMIN_API_KEY"
        secret_name = "admin-api-key"
      }
      env {
        name        = "WHATSAPP_VERIFY_TOKEN"
        secret_name = "whatsapp-verify-token"
      }
      env {
        name        = "WHATSAPP_APP_SECRET"
        secret_name = "whatsapp-app-secret"
      }
      env {
        name        = "WHATSAPP_ACCESS_TOKEN"
        secret_name = "whatsapp-access-token"
      }
      env {
        name  = "WHATSAPP_PHONE_NUMBER_ID"
        value = var.whatsapp_phone_number_id
      }
      env {
        name  = "AZURE_OPENAI_ENDPOINT"
        value = var.azure_openai_endpoint
      }
      env {
        name        = "AZURE_OPENAI_API_KEY"
        secret_name = "azure-openai-api-key"
      }
      env {
        name  = "AZURE_OPENAI_DEPLOYMENT"
        value = var.azure_openai_deployment
      }
      env {
        name  = "AZURE_OPENAI_REASONING_EFFORT"
        value = var.azure_openai_reasoning_effort
      }
      env {
        name  = "INPUT_COST_PER_MILLION"
        value = var.input_cost_per_million
      }
      env {
        name  = "OUTPUT_COST_PER_MILLION"
        value = var.output_cost_per_million
      }

      startup_probe {
        transport               = "HTTP"
        port                    = 8000
        path                    = "/health"
        initial_delay           = 5
        interval_seconds        = 5
        failure_count_threshold = 24
      }
    }
  }

  lifecycle {
    ignore_changes = [template[0].container[1].image]
  }
}

resource "azuread_application" "deploy" {
  display_name = "sp-whatsapp-receptionist-deploy"
  owners       = [data.azuread_client_config.current.object_id]
}

resource "azuread_service_principal" "deploy" {
  client_id = azuread_application.deploy.client_id
  owners    = [data.azuread_client_config.current.object_id]
}

resource "azuread_application_federated_identity_credential" "github_production" {
  application_id = azuread_application.deploy.id
  display_name   = "github-production"
  audiences      = ["api://AzureADTokenExchange"]
  issuer         = "https://token.actions.githubusercontent.com"
  subject        = "repo:${var.github_repo}:environment:production"
}

resource "azurerm_role_assignment" "deploy_contributor" {
  scope                = azurerm_resource_group.main.id
  role_definition_name = "Contributor"
  principal_id         = azuread_service_principal.deploy.object_id
}

# Failure alert: an email when the app logs a failure.
resource "azurerm_monitor_action_group" "owner" {
  name                = "ag-whatsapp-receptionist"
  resource_group_name = azurerm_resource_group.main.name
  short_name          = "whatsapp"
  tags                = var.tags

  dynamic "email_receiver" {
    for_each = var.budget_contact_emails
    content {
      name                    = "owner-${email_receiver.key}"
      email_address           = email_receiver.value
      use_common_alert_schema = true
    }
  }
}

resource "azurerm_monitor_scheduled_query_rules_alert_v2" "failures" {
  name                = "alert-whatsapp-receptionist-failures"
  display_name        = "whatsapp-receptionist: the app logged a failure"
  description         = "What to do: docs/operations.md, When something is wrong."
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
  scopes              = [azurerm_log_analytics_workspace.main.id]
  severity            = 1
  tags                = var.tags

  # The window is longer than the interval, so a line that arrives late is still counted.
  evaluation_frequency = "PT15M"
  window_duration      = "PT30M"

  # One email when failures start and one when they stop, not one per check.
  auto_mitigation_enabled = true

  # The log table exists only once a container has written to it, so on the first apply Azure
  # would refuse the query.
  skip_query_validation = true

  criteria {
    # A crash is the web server's own line, in plain text, so the query matches text, not fields.
    # Tests check these texts against the app's real log lines.
    query                   = <<-KQL
      ContainerAppConsoleLogs_CL
      | where ContainerAppName_s == "ca-whatsapp-receptionist"
      | where Log_s contains '"event": "provider_error_fallback"'
          or Log_s contains 'Exception in ASGI application'
    KQL
    time_aggregation_method = "Count"
    operator                = "GreaterThan"
    threshold               = 0
  }

  action {
    action_groups = [azurerm_monitor_action_group.owner.id]
  }
}

# Budget alerts on this project's resource group, set before the first deploy.
resource "azurerm_consumption_budget_resource_group" "monthly" {
  name              = "budget-${azurerm_resource_group.main.name}"
  resource_group_id = azurerm_resource_group.main.id
  amount            = var.monthly_budget_amount
  time_grain        = "Monthly"

  time_period {
    start_date = formatdate("YYYY-MM-01'T'00:00:00Z", timestamp())
  }

  notification {
    enabled        = true
    operator       = "GreaterThanOrEqualTo"
    threshold      = 50
    threshold_type = "Actual"
    contact_emails = var.budget_contact_emails
  }

  notification {
    enabled        = true
    operator       = "GreaterThanOrEqualTo"
    threshold      = 100
    threshold_type = "Actual"
    contact_emails = var.budget_contact_emails
  }

  lifecycle {
    ignore_changes = [time_period]
  }
}
