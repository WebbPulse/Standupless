variable "product" {
  description = "Short product key written into the description of the portal configuration and the managed_by metadata of every Stripe object, for example \"standupless\". Lowercase letters and digits only, as the stripe-billing module requires."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9]{1,23}$", var.product))
    error_message = "product must be 2 to 24 lowercase letters and digits, starting with a letter, with no hyphen."
  }
}

variable "environment" {
  description = "Which environment this workspace manages: staging (a test-mode Stripe account) or production (a live-mode one). It labels every Stripe object; the key the provider reads decides which account Terraform writes to."
  type        = string

  validation {
    condition     = contains(["staging", "production"], var.environment)
    error_message = "environment must be staging or production."
  }
}

variable "aws_region" {
  description = "AWS region of the SSM parameter that holds the Stripe Terraform key, in the workspace's own account. The AWS provider is used for nothing but that one read."
  type        = string
  default     = "us-west-2"

  validation {
    condition     = can(regex("^[a-z]{2}(-[a-z]+)+-[0-9]$", var.aws_region))
    error_message = "aws_region must be an AWS region name such as us-west-2."
  }
}

variable "stripe_api_key_parameter_name" {
  description = "Full name of the SecureString SSM parameter, in the workspace's AWS account, holding the restricted Stripe key Terraform uses, for example /standupless-staging/stripe/terraform-api-key. An operator creates it out of band; the provider reads it through an ephemeral resource, so the key never reaches state or a plan."
  type        = string

  validation {
    condition     = can(regex("^/[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)*$", var.stripe_api_key_parameter_name))
    error_message = "stripe_api_key_parameter_name must be a full SSM parameter name starting with a slash, such as /product-staging/stripe/terraform-api-key."
  }
}

variable "stripe_account_id" {
  description = "The product's Stripe account for this environment, for example acct_1UK8fGIxDBVhTx95. It labels every object's metadata; the provider's key decides which account is written to."
  type        = string

  validation {
    condition     = can(regex("^acct_[A-Za-z0-9]{8,32}$", var.stripe_account_id))
    error_message = "stripe_account_id must be a Stripe account id such as acct_1UK8fGIxDBVhTx95."
  }
}

variable "live_mode" {
  description = "Whether the provider's key is a live-mode key. It must be true for production and false for staging; every Stripe object the module manages fails its postcondition when the mode Stripe reports differs."
  type        = bool

  validation {
    condition     = var.live_mode == (var.environment == "production")
    error_message = "live_mode must be true for production and false for staging."
  }
}

variable "products" {
  description = "Stripe products, keyed by a stable key such as \"standard\" that prices and plan switching refer to. Passed to the stripe-billing module unchanged; its products input documents each attribute."
  type = map(object({
    name                 = string
    description          = optional(string)
    active               = optional(bool, true)
    tax_code             = optional(string)
    unit_label           = optional(string)
    statement_descriptor = optional(string)
    url                  = optional(string)
    marketing_features   = optional(list(string), [])
    metadata             = optional(map(string), {})
  }))

  validation {
    condition     = length(var.products) > 0
    error_message = "products must declare at least one product."
  }

  validation {
    condition     = alltrue([for key in keys(var.products) : can(regex("^[a-z][a-z0-9_-]{0,62}$", key))])
    error_message = "products keys must be 1 to 63 lowercase letters, digits, hyphens and underscores, starting with a letter."
  }
}

variable "prices" {
  description = "Stripe prices, keyed by a stable key that is usually also the price's lookup_key. Each price's product is a key of products. Passed to the stripe-billing module unchanged; its prices input documents each attribute. Stripe prices are immutable, so changing an amount, the currency or recurring replaces the price."
  type = map(object({
    product             = string
    currency            = optional(string, "usd")
    nickname            = optional(string)
    lookup_key          = optional(string)
    active              = optional(bool, true)
    tax_behavior        = optional(string)
    unit_amount         = optional(number)
    unit_amount_decimal = optional(string)
    tiers_mode          = optional(string)
    tiers = optional(list(object({
      up_to               = string
      unit_amount         = optional(number)
      unit_amount_decimal = optional(string)
      flat_amount         = optional(number)
    })), [])
    recurring = optional(object({
      interval          = string
      interval_count    = optional(number, 1)
      trial_period_days = optional(number)
    }))
    transform_quantity = optional(object({
      divide_by = number
      round     = string
    }))
    metadata = optional(map(string), {})
  }))

  validation {
    condition     = alltrue([for price in values(var.prices) : contains(keys(var.products), price.product)])
    error_message = "Every price's product must be a key of products."
  }
}

variable "portal" {
  description = "The customer portal configuration, or null to manage none: business profile (headline, privacy_policy_url, terms_of_service_url), default_return_url, what customers may update, cancellation and plan switching between the listed products. Passed to the stripe-billing module unchanged; its portal input documents each attribute and its defaults."
  type = object({
    headline               = optional(string)
    privacy_policy_url     = optional(string)
    terms_of_service_url   = optional(string)
    default_return_url     = optional(string)
    customer_update_fields = optional(list(string), ["email", "address", "tax_id"])
    invoice_history        = optional(bool, true)
    payment_method_update  = optional(bool, true)
    cancel = optional(object({
      enabled              = optional(bool, true)
      mode                 = optional(string, "at_period_end")
      proration_behavior   = optional(string, "none")
      cancellation_reasons = optional(list(string), [])
    }), {})
    plan_switching = optional(object({
      enabled            = optional(bool, false)
      products           = optional(list(string), [])
      allowed_updates    = optional(list(string), ["price"])
      proration_behavior = optional(string, "create_prorations")
      adjustable_quantity = optional(object({
        enabled = bool
        minimum = optional(number)
        maximum = optional(number)
      }), { enabled = false })
    }), {})
    login_page = optional(bool, false)
  })
  default = null

  validation {
    condition     = var.portal == null || alltrue([for url in compact([try(var.portal.privacy_policy_url, null), try(var.portal.terms_of_service_url, null), try(var.portal.default_return_url, null)]) : can(regex("^https://[^\\s]+$", url))])
    error_message = "The portal URLs must be https URLs."
  }

  validation {
    condition     = var.portal == null || alltrue([for key in try(var.portal.plan_switching.products, []) : contains(keys(var.products), key)])
    error_message = "portal.plan_switching.products must be keys of products."
  }
}

variable "imported_product_ids" {
  description = "Existing Stripe product ids to adopt into state, keyed by the products key each one becomes, for example { standard = \"prod_VVZCatfc2wqJ55\" }. Empty imports none. An import of an object already in state is a no-op, so the ids stay after the first apply."
  type        = map(string)
  default     = {}

  validation {
    condition     = alltrue([for key, id in var.imported_product_ids : contains(keys(var.products), key) && can(regex("^prod_[A-Za-z0-9]+$", id))])
    error_message = "imported_product_ids keys must be keys of products and its values Stripe product ids such as prod_VVZCatfc2wqJ55."
  }
}

variable "imported_price_ids" {
  description = "Existing Stripe price ids to adopt into state, keyed by the prices key each one becomes, for example { standard_monthly = \"price_1UUY3iIxDBVhTx95tVBP2jAQ\" }. Empty imports none."
  type        = map(string)
  default     = {}

  validation {
    condition     = alltrue([for key, id in var.imported_price_ids : contains(keys(var.prices), key) && can(regex("^price_[A-Za-z0-9]+$", id))])
    error_message = "imported_price_ids keys must be keys of prices and its values Stripe price ids such as price_1UUY3iIxDBVhTx95tVBP2jAQ."
  }
}

variable "imported_portal_configuration_id" {
  description = "Existing Stripe customer portal configuration id to adopt into state, for example bpc_1UUY4aIxDBVhTx95a1V5hmgq, or null to import none. Needs portal to be set."
  type        = string
  default     = null

  validation {
    condition     = var.imported_portal_configuration_id == null || (var.portal != null && can(regex("^bpc_[A-Za-z0-9]+$", coalesce(var.imported_portal_configuration_id, "bpc_x"))))
    error_message = "imported_portal_configuration_id must be a Stripe portal configuration id such as bpc_1UUY4aIxDBVhTx95a1V5hmgq, and portal must be set to import it."
  }
}
