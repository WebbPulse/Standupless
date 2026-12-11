locals {
  stripe_accounts = {
    staging = {
      account_id = "acct_1UK8fGIxDBVhTx95"
      live_mode  = false
      products = {
        standard = "prod_VVZCatfc2wqJ55"
        business = "prod_VVZC2vlEYP7Atc"
      }
      prices = {
        standard_monthly = "price_1UUY3iIxDBVhTx95tVBP2jAQ"
        standard_annual  = "price_1UUY3jIxDBVhTx95k4U8UqkA"
        business_monthly = "price_1UUY3jIxDBVhTx95qqhSaYL6"
        business_annual  = "price_1UUY3jIxDBVhTx95yW5zryiW"
      }
      webhook_endpoint     = "we_1UUY4AIxDBVhTx95gFRyH7w1"
      portal_configuration = "bpc_1UUY4aIxDBVhTx95a1V5hmgq"
    }
    production = {
      account_id = "acct_1UK8cDIZ5KchEryA"
      live_mode  = true
      products = {
        standard = "prod_VWrRugmLsFchqM"
        business = "prod_VWrRxlNVndIhOa"
      }
      prices = {
        standard_monthly = "price_1UVnifIZ5KchEryAf3GfAtCb"
        standard_annual  = "price_1UVnigIZ5KchEryAKDE9TBAK"
        business_monthly = "price_1UVnigIZ5KchEryAsaSOygOj"
        business_annual  = "price_1UVnigIZ5KchEryATfwH2RU7"
      }
      webhook_endpoint     = "we_1UVniwIZ5KchEryAg9gxgqww"
      portal_configuration = "bpc_1UVninIZ5KchEryAhKZtURtN"
    }
  }

  stripe_account = local.stripe_accounts[var.environment]

  stripe_imported_products = var.stripe_billing_managed ? tomap(local.stripe_account.products) : tomap({})
  stripe_imported_prices   = var.stripe_billing_managed ? tomap(local.stripe_account.prices) : tomap({})
  stripe_imported_singletons = var.stripe_billing_managed ? tomap({
    webhook_endpoint     = local.stripe_account.webhook_endpoint
    portal_configuration = local.stripe_account.portal_configuration
  }) : tomap({})

  stripe_price_plans = {
    standard_monthly = { product = "standard", unit_amount = 800, interval = "month" }
    standard_annual  = { product = "standard", unit_amount = 7200, interval = "year" }
    business_monthly = { product = "business", unit_amount = 1200, interval = "month" }
    business_annual  = { product = "business", unit_amount = 12000, interval = "year" }
  }
}

ephemeral "aws_ssm_parameter" "stripe_terraform_api_key" {
  count = var.stripe_billing_managed ? 1 : 0

  arn             = "arn:aws:ssm:${var.aws_region}:${data.aws_caller_identity.current.account_id}:parameter/${local.prefix}/stripe/terraform-api-key"
  with_decryption = true
}

module "stripe_billing" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/stripe-billing"
  version = "2.78.0"
  count   = var.stripe_billing_managed ? 1 : 0

  product           = local.project
  environment       = var.environment
  stripe_account_id = local.stripe_account.account_id
  live_mode         = local.stripe_account.live_mode

  stripe_webhook_url                   = "https://${local.identity_api_host}/api/billing/stripe/webhook"
  stripe_webhook_secret_parameter_name = "/${local.prefix}/stripe-webhook-secret"
  write_webhook_secret                 = false

  products = {
    standard = { name = "Standupless Standard", metadata = { plan = "standard" } }
    business = { name = "Standupless Business", metadata = { plan = "business" } }
  }

  prices = {
    for key, price in local.stripe_price_plans : key => {
      product     = price.product
      unit_amount = price.unit_amount
      lookup_key  = key
      recurring   = { interval = price.interval }
      metadata    = { plan = price.product }
    }
  }

  portal = {
    headline             = "Manage your Standupless subscription"
    privacy_policy_url   = "https://${var.domain_name}/privacy"
    terms_of_service_url = "https://${var.domain_name}/terms"
    default_return_url   = "https://${local.domain_name}/"
    plan_switching = {
      enabled  = true
      products = ["standard", "business"]
    }
  }
}

import {
  for_each = local.stripe_imported_products

  to = module.stripe_billing[0].stripe_product.this[each.key]
  id = each.value
}

import {
  for_each = local.stripe_imported_prices

  to = module.stripe_billing[0].stripe_price.this[each.key]
  id = each.value
}

import {
  for_each = { for key, id in local.stripe_imported_singletons : key => id if key == "webhook_endpoint" }

  to = module.stripe_billing[0].stripe_webhook_endpoint.this
  id = each.value
}

import {
  for_each = { for key, id in local.stripe_imported_singletons : key => id if key == "portal_configuration" }

  to = module.stripe_billing[0].stripe_billing_portal_configuration.this[0]
  id = each.value
}
