product                       = "standupless"
environment                   = "staging"
aws_region                    = "us-west-2"
stripe_api_key_parameter_name = "/standupless-staging/stripe/terraform-api-key"
stripe_account_id             = "acct_1UK8fGIxDBVhTx95"
live_mode                     = false

products = {
  standard = { name = "Standupless Standard", metadata = { plan = "standard" } }
  business = { name = "Standupless Business", metadata = { plan = "business" } }
  pro      = { name = "Standupless Pro", metadata = { plan = "pro" } }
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
  pro_monthly = {
    product     = "pro"
    unit_amount = 1000
    lookup_key  = "pro_monthly"
    recurring   = { interval = "month" }
    metadata    = { plan = "pro" }
  }
  pro_annual = {
    product     = "pro"
    unit_amount = 9600
    lookup_key  = "pro_annual"
    recurring   = { interval = "year" }
    metadata    = { plan = "pro" }
  }
}

portal = {
  headline             = "Manage your Standupless subscription"
  privacy_policy_url   = "https://standupless.dev/privacy"
  terms_of_service_url = "https://standupless.dev/terms"
  default_return_url   = "https://staging.standupless.dev/"
  plan_switching = {
    enabled             = true
    products            = ["pro"]
    adjustable_quantity = { enabled = false, minimum = 1 }
  }
}

imported_product_ids = {
  standard = "prod_VVZCatfc2wqJ55"
  business = "prod_VVZC2vlEYP7Atc"
}

imported_price_ids = {
  standard_monthly = "price_1UUY3iIxDBVhTx95tVBP2jAQ"
  standard_annual  = "price_1UUY3jIxDBVhTx95k4U8UqkA"
  business_monthly = "price_1UUY3jIxDBVhTx95qqhSaYL6"
  business_annual  = "price_1UUY3jIxDBVhTx95yW5zryiW"
}

imported_portal_configuration_id = "bpc_1UUY4aIxDBVhTx95a1V5hmgq"
