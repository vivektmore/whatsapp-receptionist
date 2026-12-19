variable "subscription_id" {
  type        = string
  description = "Azure subscription ID"
}

variable "location" {
  type        = string
  default     = "eastus2"
  description = "Azure region"
}

variable "image_tag" {
  type        = string
  default     = "latest"
  description = "GHCR container image tag"
}

variable "github_repo" {
  type        = string
  default     = "vivektmore/whatsapp-receptionist"
  description = "GitHub repository in owner/name format for OIDC deploy"
}

variable "provider_mode" {
  type        = string
  default     = "fake"
  description = "LLM provider mode (fake or azure)"
}

variable "whatsapp_transport" {
  type        = string
  default     = "simulator"
  description = "WhatsApp transport mode (simulator or meta)"
}

variable "azure_openai_endpoint" {
  type        = string
  default     = ""
  description = "Azure OpenAI endpoint URL"
}

variable "azure_openai_api_key" {
  type        = string
  default     = ""
  sensitive   = true
  description = "Azure OpenAI API key"
}

variable "azure_openai_deployment" {
  type        = string
  default     = "gpt-4o-mini"
  description = "Azure OpenAI chat deployment name"
}

variable "whatsapp_access_token" {
  type        = string
  default     = ""
  sensitive   = true
  description = "Meta WhatsApp Cloud API access token"
}

variable "whatsapp_phone_number_id" {
  type        = string
  default     = ""
  description = "Meta WhatsApp phone number ID"
}

variable "tags" {
  type = map(string)
  default = {
    project = "whatsapp-receptionist"
    managed = "terraform"
  }
}

variable "monthly_budget_usd" {
  description = "Monthly budget for this resource group; alerts fire at 50% and 100%."
  type        = number
  default     = 40
}

variable "budget_contact_emails" {
  description = "Email addresses that receive budget alerts (set in terraform.tfvars, not committed)."
  type        = list(string)

  validation {
    condition     = length(var.budget_contact_emails) > 0
    error_message = "Provide at least one budget alert email."
  }
}
