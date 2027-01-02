locals {
  headroom_bytes = { for name, environment in var.environments : name => var.limit_bytes - length(jsonencode(environment)) }

  short_functions = [for name, headroom in local.headroom_bytes : "${name} (${headroom})" if headroom < var.margin_bytes]
}
