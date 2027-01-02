locals {
  staging_identity_api_count = local.identity_jwt_gate_enforced && local.image_functions_enabled ? 1 : 0

  staging_identity_api_route_key = "GET /api/auth/health"

  staging_identity_api_e2e_policy_statements = [
    for statement in [
      {
        sid       = "E2EReadIdentityApiEndpoint"
        actions   = ["ssm:GetParameter"]
        resources = aws_ssm_parameter.staging_identity_api_endpoint[*].arn
      },
      {
        sid       = "E2EReadIdentityAuthorizerLog"
        actions   = ["logs:FilterLogEvents"]
        resources = [for name in module.staging_identity_api[*].identity_authorizer_log_group_name : "arn:aws:logs:${var.aws_region}:${data.aws_caller_identity.current.account_id}:log-group:${name}:*"]
      },
    ] : statement if local.staging_identity_api_count == 1
  ]
}

module "staging_identity_api" {
  count = local.staging_identity_api_count

  source = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/http-api"

  version = "2.89.0"

  name        = "${local.prefix}-identity-probe"
  description = "Standupless staging test API for the identity authorizer production runs (STUP-1287)"

  integrations = {
    identity = {
      lambda_function_name           = module.lambda_domain["identity"].function_name
      lambda_invoke_arn              = module.lambda_domain["identity"].invoke_arn
      lambda_permission_statement_id = "AllowIdentityProbeInvoke"
    }
  }

  default_integration = null

  routes = {
    (local.staging_identity_api_route_key) = { integration = "identity", require_identity_jwt = true }
  }

  throttling_burst_limit    = 5
  throttling_rate_limit     = 5
  access_log_retention_days = 7

  identity_jwt = {
    issuer   = local.identity_issuer
    audience = local.identity_audience

    mode                      = "lambda"
    api_key_prefixes          = local.identity_api_key_prefixes
    signing_public_keys       = module.identity.signing_public_keys_pem
    lambda_log_retention_days = 7
  }
}

resource "aws_ssm_parameter" "staging_identity_api_endpoint" {
  count = local.staging_identity_api_count

  name        = "/${local.prefix}/e2e/identity-api-endpoint"
  description = "Address of the staging identity authorizer test API, read by the e2e suite. Not a secret."
  type        = "String"
  value       = module.staging_identity_api[0].api_endpoint

  lifecycle {
    precondition {
      condition     = jsonencode(module.staging_identity_api[0].route_authorizers) == jsonencode({ (local.staging_identity_api_route_key) = "identity_jwt" })
      error_message = "The staging identity test API is public and sits outside the access gate, so it must serve exactly ${local.staging_identity_api_route_key}, behind the identity authorizer."
    }
  }
}
