locals {
  identity_issuer = "https://${local.identity_api_host}/api/auth"

  identity_audience = "standupless-${var.environment}-api"

  identity_registrable_domain = local.domain_name

  identity_api_host = local.custom_domain ? "api.${local.domain_name}" : replace(local.api_url, "https://", "")

  identity_mcp_resource_url = "https://${local.identity_api_host}/api/mcp"

  identity_signing_key_arns = module.identity.signing_key_arns

  identity_api_key_writer_domains = concat(["workspaces", "teams"], local.team_purge_enabled ? ["workspaces-purge-consumer"] : [])

  identity_api_key_revoker_domains = local.team_purge_enabled ? ["teams-purge-consumer"] : []

  identity_api_key_reader_domains = [
    "issues",
    "views",
    "discussion",
    "planning",
    "integrations",
    "workspaces-agents-consumer",
  ]

  identity_oauth_link_reader_domains = concat(
    ["integrations", "integrations-events-consumer", "integrations-dispatch-consumer"],
    var.issue_import_enabled ? ["integrations-import-consumer"] : [],
  )

  identity_share_token_writer_domains = concat(["views"], local.team_purge_enabled ? ["views-purge-consumer"] : [])

  identity_session_ender_domains = ["identity", "workspaces"]

  identity_session_reader_domains = ["views", "views-notify-consumer", "integrations-events-consumer"]

  identity_additional_table_grants = local.image_functions_enabled ? merge(
    {
      for name in local.identity_api_key_writer_domains :
      "api-keys-write-${name}" => {
        role_name = module.lambda_domain[name].role_id
        tables    = ["api-keys"]
        actions   = local.dynamodb_domain_write_actions
      }
    },
    {
      for name in local.identity_api_key_revoker_domains :
      "api-keys-revoke-${name}" => {
        role_name = module.lambda_domain[name].role_id
        tables    = ["api-keys"]
        actions   = ["dynamodb:Query", "dynamodb:UpdateItem"]
      }
    },
    {
      for name in local.identity_api_key_reader_domains :
      "api-keys-read-${name}" => {
        role_name = module.lambda_domain[name].role_id
        tables    = ["api-keys"]
        actions   = local.dynamodb_domain_read_actions
      }
    },
    {
      for name in local.identity_oauth_link_reader_domains :
      "oauth-links-read-${name}" => {
        role_name = module.lambda_domain[name].role_id
        tables    = ["oauth-links"]
        actions   = local.dynamodb_domain_read_actions
      }
    },
    {
      "refresh-tokens-write-workspaces" = {
        role_name = module.lambda_domain["workspaces"].role_id
        tables    = ["refresh-tokens"]
        actions   = local.dynamodb_domain_write_actions
      }
    },
    {
      for name in local.identity_session_reader_domains :
      "refresh-tokens-read-${name}" => {
        role_name = module.lambda_domain[name].role_id
        tables    = ["refresh-tokens"]
        actions   = ["dynamodb:GetItem", "dynamodb:Query"]
      }
    },
    {
      for name in local.identity_share_token_writer_domains :
      "share-tokens-write-${name}" => {
        role_name = module.lambda_domain[name].role_id
        tables    = ["share-tokens"]
        actions   = local.dynamodb_domain_write_actions
      }
    },
  ) : {}
}

module "identity" {
  source = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/identity"

  version = "2.110.0"

  name_prefix        = local.prefix
  issuer             = local.identity_issuer
  audience           = local.identity_audience
  registrable_domain = local.identity_registrable_domain

  identity_role_name = local.image_functions_enabled ? module.lambda_domain["identity"].role_id : null
  identity_role_arn  = local.image_functions_enabled ? module.lambda_domain["identity"].role_arn : null

  enable_mfa_encryption_key = false

  attach_role_policies = local.image_functions_enabled

  users_stream_enabled   = local.image_functions_enabled
  users_table_stream_arn = local.image_functions_enabled ? module.dynamodb.stream_arns["users"] : null
  identity_function_name = local.image_functions_enabled ? module.lambda_domain["identity"].function_name : null
  users_key_attribute    = "id"

  point_in_time_recovery = true

  deletion_protection = var.environment == "production"

  table_policy_actions = local.dynamodb_domain_write_actions

  api_keys_table_enabled     = true
  share_tokens_table_enabled = true

  oauth_server_enabled          = true
  oauth_server_mcp_resource_url = local.identity_mcp_resource_url

  additional_table_grants = local.identity_additional_table_grants

  name_tag = true
}
