locals {
  routed_lambda_domains_declared = ["identity", "workspaces", "teams", "issues", "views", "discussion", "planning", "integrations", "admin"]

  slack_events_routed = local.github_queues_enabled && contains(keys(local.lambda_domains), "integrations-slack-events")

  slack_events_integration = local.slack_events_routed ? "integrations-slack-events" : "integrations"

  routed_lambda_functions = local.image_functions_enabled ? concat(local.routed_lambda_domains, local.slack_events_routed ? ["integrations-slack-events"] : []) : []

  routed_lambda_domains = [
    for name in local.routed_lambda_domains_declared : name
    if contains(keys(local.lambda_domain_catalog), name) && (local.image_functions_enabled || contains(local.backend_routed_domains, name))
  ]

  lambda_domain_path_prefixes = {
    identity   = ["/api/auth", "/api/users", "/api/workspaces/{workspace_id}/connected-apps"]
    workspaces = ["/api/workspaces", "/api/invites"]
    teams = [
      "/api/workspaces/{workspace_id}/teams",
      "/api/workspaces/{workspace_id}/statuses",
      "/api/workspaces/{workspace_id}/labels",
      "/api/workspaces/{workspace_id}/templates",
      "/api/workspaces/{workspace_id}/display-defaults",
    ]
    issues = ["/api/workspaces/{workspace_id}/issues", "/api/workspaces/{workspace_id}/sync"]
    views = [
      "/api/workspaces/{workspace_id}/board",
      "/api/workspaces/{workspace_id}/views",
      "/api/workspaces/{workspace_id}/search",
      "/api/workspaces/{workspace_id}/inbox",
      "/api/workspaces/{workspace_id}/share-links",
      "/api/workspaces/{workspace_id}/favorites",
      "/api/workspaces/{workspace_id}/drafts",
    ]

    # The comment thread sits under the issues prefix's own subtree, so it is
    # reached on specificity rather than on order: an HTTP API picks the most
    # specific match, and ".../issues/{issue_id}/comments" beats
    # ".../issues/{proxy+}" because the literal segments outrank the greedy one.
    # The other three are ordinary siblings of the issues prefix.
    discussion = [
      "/api/workspaces/{workspace_id}/issues/{issue_id}/comments",
      "/api/workspaces/{workspace_id}/issues/{issue_id}/agent-sessions",
      "/api/workspaces/{workspace_id}/comments",
      "/api/workspaces/{workspace_id}/agent-sessions",
      "/api/workspaces/{workspace_id}/reactions",
      "/api/workspaces/{workspace_id}/reports",
      "/api/workspaces/{workspace_id}/attachments",
      "/api/workspaces/{workspace_id}/documents/{document_id}/comments",
      "/api/workspaces/{workspace_id}/documents/{document_id}/subscribers",
    ]

    planning = [
      "/api/workspaces/{workspace_id}/cycles",
      "/api/workspaces/{workspace_id}/projects",
      "/api/workspaces/{workspace_id}/project-labels",
      "/api/workspaces/{workspace_id}/project-statuses",
      "/api/workspaces/{workspace_id}/initiatives",
      "/api/workspaces/{workspace_id}/roadmap",
      "/api/workspaces/{workspace_id}/pulse",
      "/api/workspaces/{workspace_id}/documents",
      "/api/workspaces/{workspace_id}/issues/{issue_id}/documents",
      "/api/workspaces/{workspace_id}/teams/{team_id}/documents",
      "/api/workspaces/{workspace_id}/teams/{team_id}/document-templates",
      "/api/workspaces/{workspace_id}/customers",
      "/api/workspaces/{workspace_id}/issues/{issue_id}/customer-requests",
    ]

    # Several of these sit inside another domain's subtree and are reached on
    # specificity, the same way the comment thread is: the literal segments in
    # ".../issues/{issue_id}/github-links" outrank the greedy "{proxy+}" the
    # issues domain claims, and likewise for the issue sync link, the team
    # settings and webhooks paths and an agent's webhook under the workspaces
    # domain's agents. The workspace webhooks prefix is an ordinary sibling.
    integrations = [
      "/api/workspaces/{workspace_id}/issues/{issue_id}/github-links",
      "/api/workspaces/{workspace_id}/issues/{issue_id}/github-sync",
      "/api/workspaces/{workspace_id}/teams/{team_id}/github-transitions",
      "/api/workspaces/{workspace_id}/teams/{team_id}/github-sync",
      "/api/workspaces/{workspace_id}/teams/{team_id}/webhooks",
      "/api/workspaces/{workspace_id}/teams/{team_id}/standup",
      "/api/workspaces/{workspace_id}/teams/{team_id}/release-backfill",
      "/api/workspaces/{workspace_id}/teams/{team_id}/email-intake",
      "/api/workspaces/{workspace_id}/github",
      "/api/workspaces/{workspace_id}/slack",
      "/api/workspaces/{workspace_id}/discord",
      "/api/workspaces/{workspace_id}/gitlab",
      "/api/workspaces/{workspace_id}/webhooks",
      "/api/workspaces/{workspace_id}/imports",
      "/api/workspaces/{workspace_id}/reviews",
      "/api/workspaces/{workspace_id}/app-approvals",
      "/api/workspaces/{workspace_id}/agents/{agent_id}/webhook",
    ]

    admin = ["/api/admin"]
  }

  unauthenticated_route_prefixes = ["/api/auth"]

  lambda_domain_generated_route_keys = merge(flatten([
    for name in local.routed_lambda_domains : [
      for prefix in local.lambda_domain_path_prefixes[name] : {
        for key in ["ANY ${prefix}", "ANY ${prefix}/{proxy+}"] : key => merge(
          { integration = name },
          contains(local.unauthenticated_route_prefixes, prefix) ? {} : { require_identity_jwt = var.domain_jwt_enforced },
        )
      }
    ]
  ])...)

  ephemeral_users_route_keys = var.ephemeral_users_enabled && contains(local.routed_lambda_domains, "identity") ? {
    "POST /api/auth/e2e/users"             = { integration = "identity", require_identity_jwt = true }
    "DELETE /api/auth/e2e/users/{user_id}" = { integration = "identity", require_identity_jwt = true }
  } : {}

  identity_jwt_route_keys = contains(local.routed_lambda_domains, "identity") ? {
    "POST /api/auth/password"   = { integration = "identity", require_identity_jwt = true }
    "POST /api/auth/logout-all" = { integration = "identity", require_identity_jwt = true }

    "GET /api/auth/sessions"                = { integration = "identity", require_identity_jwt = true }
    "DELETE /api/auth/sessions/{family_id}" = { integration = "identity", require_identity_jwt = true }
    "POST /api/auth/email/change"           = { integration = "identity", require_identity_jwt = true }

    "POST /api/auth/totp/enrol"     = { integration = "identity", require_identity_jwt = true }
    "POST /api/auth/totp/activate"  = { integration = "identity", require_identity_jwt = true }
    "POST /api/auth/totp/disable"   = { integration = "identity", require_identity_jwt = true }
    "POST /api/auth/recovery-codes" = { integration = "identity", require_identity_jwt = true }
    "POST /api/auth/step-up"        = { integration = "identity", require_identity_jwt = true }

    "POST /api/auth/desktop-handoff" = { integration = "identity", require_identity_jwt = true }

    "POST /api/auth/passkeys/register/options"  = { integration = "identity", require_identity_jwt = true }
    "POST /api/auth/passkeys/register/verify"   = { integration = "identity", require_identity_jwt = true }
    "GET /api/auth/passkeys"                    = { integration = "identity", require_identity_jwt = true }
    "PATCH /api/auth/passkeys/{credential_id}"  = { integration = "identity", require_identity_jwt = true }
    "DELETE /api/auth/passkeys/{credential_id}" = { integration = "identity", require_identity_jwt = true }

    "POST /api/auth/oauth/{provider}/link"   = { integration = "identity", require_identity_jwt = true }
    "GET /api/auth/oauth/links"              = { integration = "identity", require_identity_jwt = true }
    "DELETE /api/auth/oauth/{provider}/link" = { integration = "identity", require_identity_jwt = true }
  } : {}

  domain_identity_jwt_route_paths = {
    workspaces = [
      "POST /api/workspaces",
      "GET /api/workspaces",
      "GET /api/workspaces/{workspace_id}",
      "PATCH /api/workspaces/{workspace_id}",
      "DELETE /api/workspaces/{workspace_id}",
    ]
  }

  domain_identity_jwt_route_keys = merge([
    for domain, keys in local.domain_identity_jwt_route_paths : {
      for key in keys : key => {
        integration          = domain
        require_identity_jwt = var.domain_jwt_enforced
      }
    } if contains(local.routed_lambda_domains, domain)
  ]...)

  # GitHub reaches these two directly, so neither can carry the workspace
  # authorizer: the callback arrives as a browser redirect with only the signed
  # state to prove it, and the webhook arrives with only its HMAC. Both are
  # merged last so their "NONE" wins over any generated entry, and both verify
  # their own credential before doing anything with the payload.
  github_webhook_route_keys = contains(local.routed_lambda_domains, "integrations") ? {
    "POST /api/github/webhooks" = { integration = "integrations", authorization_type = "NONE" }
    "GET /api/github/callback"  = { integration = "integrations", authorization_type = "NONE" }
  } : {}

  slack_route_keys = contains(local.routed_lambda_domains, "integrations") ? {
    "GET /api/slack/oauth/callback" = { integration = "integrations", authorization_type = "NONE" }
    "POST /api/slack/events"        = { integration = local.slack_events_integration, authorization_type = "NONE" }
    "POST /api/slack/commands"      = { integration = "integrations", authorization_type = "NONE" }
    "POST /api/slack/interactions"  = { integration = "integrations", authorization_type = "NONE" }
  } : {}

  discord_route_keys = contains(local.routed_lambda_domains, "integrations") ? {
    "GET /api/discord/oauth/callback" = { integration = "integrations", authorization_type = "NONE" }
    "POST /api/discord/interactions"  = { integration = "integrations", authorization_type = "NONE" }
  } : {}

  # GitLab posts merge request events here with only the webhook secret it
  # echoes in X-Gitlab-Token, so the route carries no authorizer and the
  # receiver compares that secret against the one connection the path names.
  gitlab_webhook_route_keys = contains(local.routed_lambda_domains, "integrations") ? {
    "POST /api/gitlab/webhooks/{workspace_id}/{connection_id}" = { integration = "integrations", authorization_type = "NONE" }
  } : {}

  # An anonymous reader following a share link has no workspace to name and no
  # membership that would let them name one: the share token is the whole
  # credential, and it resolves the one row it grants before anything else is
  # read. Named on its own key rather than swept into the views prefix, so the
  # public surface is a list a person can count.
  share_link_public_route_keys = contains(local.routed_lambda_domains, "views") ? {
    "ANY /api/shared/{proxy+}" = { integration = "views", authorization_type = "NONE" }
  } : {}

  attachment_content_route_keys = contains(local.routed_lambda_domains, "discussion") ? {
    "GET /api/workspaces/{workspace_id}/attachments/{attachment_id}/content" = { integration = "discussion", authorization_type = "NONE" }
  } : {}

  # A calendar app subscribing to a team's cycles sends no identity token. The
  # feed token in the query is the credential, and the planning function answers
  # the same 404 for any token that is unknown, revoked or no longer entitled.
  cycle_calendar_route_keys = contains(local.routed_lambda_domains, "planning") ? {
    "GET /api/workspaces/{workspace_id}/teams/{team_id}/cycles.ics" = { integration = "planning", authorization_type = "NONE" }
  } : {}

  # Workspace, team and person icons load through plain <img> elements, which
  # send no identity token. The workspaces function redirects only exact icon
  # keys, whose random last segment is the credential, and 404s any other path.
  icon_content_route_keys = contains(local.routed_lambda_domains, "workspaces") ? {
    "GET /api/icons/{proxy+}" = { integration = "workspaces", authorization_type = "NONE" }
  } : {}

  billing_webhook_route_keys = contains(local.routed_lambda_domains, "workspaces") ? {
    "POST /api/billing/stripe/webhook" = { integration = "workspaces", authorization_type = "NONE" }
  } : {}

  alert_intake_route_keys = contains(local.routed_lambda_domains, "teams") ? {
    "POST /v1/alerts" = { integration = "teams", authorization_type = "NONE" }
  } : {}

  # An identity provider provisions with a workspace SCIM token, not an identity
  # token, so the gateway leaves the route to the function, which refuses any
  # request without a live SCIM token before it reads a directory row.
  scim_route_keys = contains(local.routed_lambda_domains, "workspaces") ? {
    "ANY /api/scim/v2/{proxy+}" = { integration = "workspaces", authorization_type = "NONE" }
  } : {}

  # The MCP endpoint is unauthenticated at the gateway so an unknown client can
  # reach it and receive the WWW-Authenticate challenge naming the authorization
  # server, which is how the discovery handshake starts. The route is not public:
  # every request carrying a body is refused in process without a verified bearer,
  # before anything reads a table.
  mcp_route_keys = contains(local.routed_lambda_domains, "integrations") ? {
    "ANY /api/mcp" = { integration = "integrations", authorization_type = "NONE" }
  } : {}

  # There are deliberately no root level "/.well-known" route keys. The identity
  # package serves both discovery documents under the issuer, at
  # "/api/auth/.well-known/...", and that is what the MCP endpoint's
  # WWW-Authenticate header names as resource_metadata, so a client is sent to the
  # path that answers. Root level keys forwarded to the same function, which serves
  # nothing there, so they only ever answered 404.

  # The three OAuth server endpoints an MCP client drives before it holds any
  # product credential. They sit under "/api/auth", whose prefix only drops the
  # identity JWT requirement and leaves authorization_type unset, which resolves
  # to CUSTOM wherever the staging access gate is attached. A client arriving from
  # outside a browser carries no gate cookie, so without these three the discovery
  # handshake would complete and the flow would then fail in staging only.
  #
  # Named individually rather than by opening the prefix: "/api/auth" also carries
  # login, registration and password reset, and putting those outside the gate
  # would expose the staging product itself. Each of these three is safe alone,
  # because the authorization server refuses an unregistered client, requires PKCE
  # S256, and binds every code to one workspace at consent.
  oauth_server_route_keys = contains(local.routed_lambda_domains, "identity") ? {
    "GET /api/auth/authorize"        = { integration = "identity", authorization_type = "NONE" }
    "POST /api/auth/token"           = { integration = "identity", authorization_type = "NONE" }
    "POST /api/auth/register-client" = { integration = "identity", authorization_type = "NONE" }
  } : {}

  sso_route_keys = contains(local.routed_lambda_domains, "identity") ? {
    "POST /api/auth/sso/saml/{connection_id}/acs"     = { integration = "identity", authorization_type = "NONE" }
    "GET /api/auth/sso/saml/{connection_id}/metadata" = { integration = "identity", authorization_type = "NONE" }
  } : {}

  apple_oauth_route_keys = contains(local.routed_lambda_domains, "identity") ? {
    "POST /api/auth/oauth/callback"            = { integration = "identity", authorization_type = "NONE" }
    "POST /api/auth/oauth/apple/notifications" = { integration = "identity", authorization_type = "NONE" }
  } : {}

  email_unsubscribe_route_keys = contains(local.routed_lambda_domains, "identity") ? {
    "GET /api/email/unsubscribe"  = { integration = "identity", authorization_type = "NONE" }
    "POST /api/email/unsubscribe" = { integration = "identity", authorization_type = "NONE" }
  } : {}

  lambda_domain_route_keys = merge(
    local.lambda_domain_generated_route_keys,
    local.identity_jwt_route_keys,
    local.ephemeral_users_route_keys,
    local.domain_identity_jwt_route_keys,
    local.github_webhook_route_keys,
    local.slack_route_keys,
    local.discord_route_keys,
    local.gitlab_webhook_route_keys,
    local.share_link_public_route_keys,
    local.attachment_content_route_keys,
    local.cycle_calendar_route_keys,
    local.icon_content_route_keys,
    local.billing_webhook_route_keys,
    local.scim_route_keys,
    local.alert_intake_route_keys,
    local.oauth_server_route_keys,
    local.sso_route_keys,
    local.apple_oauth_route_keys,
    local.mcp_route_keys,
    local.email_unsubscribe_route_keys,
  )

  backend_integration_names = local.backend_enabled ? ["backend"] : []

  backend_routed_domains = local.backend_enabled ? ["planning", "admin", "discussion", "views", "teams", "issues", "workspaces"] : []

  api_route_keys = {
    for key, route in local.lambda_domain_route_keys : key => merge(route, {
      integration = contains(local.backend_routed_domains, route.integration) ? "backend" : route.integration
    })
  }
}

module "api" {
  source = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/http-api"

  version = "2.89.0"

  name        = "${local.prefix}-api"
  description = "Standupless ${var.environment} API (Lambda proxy)"

  integrations = merge(
    {
      for name in local.routed_lambda_functions : name => {
        lambda_function_name = module.lambda_domain[name].function_name
        lambda_invoke_arn    = module.lambda_domain[name].invoke_arn
        timeout_milliseconds = 29000
      }
    },
    {
      for name in local.backend_integration_names : name => merge(
        module.backend[0].http_api_integration,
        { timeout_milliseconds = 29000 },
      )
    },
  )

  default_integration = null

  routes = local.api_route_keys

  throttling_burst_limit    = var.api_throttle_burst_limit
  throttling_rate_limit     = var.api_throttle_rate_limit
  access_log_retention_days = 7

  cors_configuration = {
    allow_origins = local.cors_allow_origins
    allow_methods = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
    allow_headers = [
      "Accept",
      "Authorization",
      "Content-Type",
      "If-None-Match",
      "Origin",
      "X-Request-Id",
      "X-Requested-With",
      "X-Retry-Attempt",
    ]
    expose_headers = [
      "ETag",
      "Retry-After",
      "X-RateLimit-Limit-Hour",
      "X-RateLimit-Limit-Minute",
      "X-Request-ID",
    ]
    allow_credentials = true
    max_age           = 86400
  }

  disable_execute_api_endpoint = local.staging_gate_enabled
  authorizer_id                = local.staging_gate_enabled ? module.staging_access_gate[0].http_api_authorizer_id : null

  identity_jwt = local.identity_jwt_native_enforced ? {
    issuer   = local.identity_issuer
    audience = local.identity_audience

    mode                = "lambda"
    api_key_prefixes    = local.identity_api_key_prefixes
    signing_public_keys = module.identity.signing_public_keys_pem
  } : null

  identity_jwt_depends_on = local.identity_jwt_native_enforced && local.image_functions_enabled ? [module.lambda_domain["identity"].function_arn, module.lambda_domain["identity"].version] : []

  domain_name        = local.custom_domain ? "api.${local.domain_name}" : null
  certificate_arn    = module.api_certificate.certificate_arn
  zone_id            = local.custom_domain ? module.staging_dns.zone_id : null
  dns_record_enabled = local.custom_domain
  domain_name_tags   = { Name = "${local.prefix}-api-domain" }
}
