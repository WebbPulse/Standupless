module "stripe_billing" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/stripe-billing"
  version = "2.110.0"

  product           = var.product
  environment       = var.environment
  stripe_account_id = var.stripe_account_id
  live_mode         = var.live_mode
  products          = var.products
  prices            = var.prices
  portal            = var.portal
}

import {
  for_each = var.imported_product_ids

  to = module.stripe_billing.stripe_product.this[each.key]
  id = each.value
}

import {
  for_each = var.imported_price_ids

  to = module.stripe_billing.stripe_price.this[each.key]
  id = each.value
}

import {
  for_each = var.imported_portal_configuration_id == null ? {} : { portal_configuration = var.imported_portal_configuration_id }

  to = module.stripe_billing.stripe_billing_portal_configuration.this[0]
  id = each.value
}
