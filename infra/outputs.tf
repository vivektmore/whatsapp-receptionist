output "app_url" {
  value       = "https://${azurerm_container_app.app.ingress[0].fqdn}"
  description = "Public HTTPS URL of the WhatsApp Receptionist container app"
}

output "deploy_client_id" {
  value       = azuread_application.deploy.client_id
  description = "Azure AD client ID for GitHub Actions OIDC deploy"
}

output "admin_api_key" {
  value       = random_password.admin_api_key.result
  sensitive   = true
  description = "Generated admin API key for the Front-Desk Inbox"
}
