product                       = "standupless"
environment                   = "production"
aws_region                    = "us-west-2"
stripe_api_key_parameter_name = "/standupless-production/stripe/terraform-api-key"
stripe_account_id             = "acct_1UK8cDIZ5KchEryA"
live_mode                     = true

products = {
  standard = { name = "Standupless Standard", metadata = { plan = "standard" } }
  business = { name = "Standupless Business", metadata = { plan = "business" } }
}

prices = {
  standard_monthly = {
    product     = "standard"
    unit_amount = 800
    lookup_key  = "standard_monthly"
    recurring   = { interval = "month" }
    metadata    = { plan = "standard" }
  }
  standard_annual = {
    product     = "standard"
    unit_amount = 7200
    lookup_key  = "standard_annual"
    recurring   = { interval = "year" }
    metadata    = { plan = "standard" }
  }
  business_monthly = {
    product     = "business"
    unit_amount = 1200
    lookup_key  = "business_monthly"
    recurring   = { interval = "month" }
    metadata    = { plan = "business" }
  }
  business_annual = {
    product     = "business"
    unit_amount = 12000
    lookup_key  = "business_annual"
    recurring   = { interval = "year" }
    metadata    = { plan = "business" }
  }
}

portal = {
  headline             = "Manage your Standupless subscription"
  privacy_policy_url   = "https://standupless.dev/privacy"
  terms_of_service_url = "https://standupless.dev/terms"
  default_return_url   = "https://standupless.dev/"
  plan_switching = {
    enabled             = true
    products            = ["standard", "business"]
    adjustable_quantity = { enabled = false, minimum = 1 }
  }
}

imported_product_ids = {
  standard = "prod_VWrRugmLsFchqM"
  business = "prod_VWrRxlNVndIhOa"
}

imported_price_ids = {
  standard_monthly = "price_1UVnifIZ5KchEryAf3GfAtCb"
  standard_annual  = "price_1UVnigIZ5KchEryAKDE9TBAK"
  business_monthly = "price_1UVnigIZ5KchEryAsaSOygOj"
  business_annual  = "price_1UVnigIZ5KchEryATfwH2RU7"
}

imported_portal_configuration_id = "bpc_1UVninIZ5KchEryAhKZtURtN"
