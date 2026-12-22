variable "subscription_id" {
  type        = string
  description = "Azure subscription ID"
}

variable "location" {
  type        = string
  default     = "eastus2"
  description = "Azure region"
}

variable "image" {
  type        = string
  description = "Image for the first apply, e.g. ghcr.io/<owner>/whatsapp-receptionist:sha-<commit>; later releases come from the Deploy workflow"
}

variable "github_repo" {
  type        = string
  default     = "vivektmore/whatsapp-receptionist"
  description = "Repository part of GitHub's OIDC subject: owner/name, or owner@<owner-id>/name@<repo-id> when the repository uses immutable IDs"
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

variable "azure_openai_reasoning_effort" {
  type        = string
  default     = ""
  description = "Sent with each model call when set; use none for reasoning models that only accept tools with reasoning off"
}

variable "input_cost_per_million" {
  type        = string
  default     = "0.15"
  description = "USD per 1M input tokens, used for the cost shown per reply"
}

variable "output_cost_per_million" {
  type        = string
  default     = "0.60"
  description = "USD per 1M output tokens, used for the cost shown per reply"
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

variable "monthly_budget_amount" {
  description = "Monthly budget for this resource group, in the subscription's billing currency (USD, EUR, INR, ...); alerts fire at 50% and 100%. No default, because the same number means a different amount in each currency."
  type        = number
}

variable "budget_contact_emails" {
  description = "Email addresses that receive budget and failure alerts (set in terraform.tfvars, not committed)."
  type        = list(string)

  validation {
    condition     = length(var.budget_contact_emails) > 0
    error_message = "Provide at least one budget alert email."
  }
}

variable "automation_paused" {
  description = "Kill switch: true pauses automated actions (see docs/operations.md)."
  type        = bool
  default     = false
}
