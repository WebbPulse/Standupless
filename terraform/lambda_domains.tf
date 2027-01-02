locals {
  lambda_domains_declared = {
    identity = {
      secrets     = true
      ses         = true
      memory      = 512
      tables      = ["users", "api-keys", "audit", "agent_profiles", "rate-limits", "idempotency", "subscriptions", "planning"]
      read_tables = ["memberships", "workspaces"]
    }
    workspaces = {
      secrets     = true
      ses         = true
      memory      = 512
      tables      = ["workspaces", "memberships", "invites", "api-keys", "counters", "idempotency", "audit", "planning", "rate-limits", "users"]
      read_tables = ["teams"]
    }
    teams = {
      secrets     = false
      ses         = false
      memory      = 512
      tables      = ["teams", "team_config", "alerts", "api-keys", "counters", "memberships", "planning", "issues", "activity", "audit", "views", "rate-limits"]
      read_tables = ["workspaces", "users"]
    }
    issues = {
      secrets     = false
      ses         = false
      memory      = 512
      tables      = ["issues", "relations", "activity", "counters", "subscriptions", "planning", "team_config", "comments", "attachments", "idempotency", "rate-limits"]
      read_tables = ["memberships", "workspaces", "users", "teams", "api-keys"]
    }
    views = {
      secrets     = true
      ses         = false
      memory      = 512
      tables      = ["views", "inbox", "search_index", "share-tokens", "audit", "rate-limits"]
      read_tables = ["memberships", "workspaces", "users", "teams", "team_config", "issues", "comments", "subscriptions", "planning", "counters", "api-keys", "activity", "relations"]
    }
    workspaces-agents-consumer = {
      secrets     = true
      ses         = false
      memory      = 512
      tables      = ["users", "audit", "rate-limits"]
      read_tables = ["memberships", "workspaces", "teams", "api-keys"]
    }
    teams-escalation-consumer = {
      secrets     = false
      ses         = false
      memory      = 512
      tables      = ["alerts", "rate-limits"]
      read_tables = ["team_config"]
    }
    views-notify-consumer = {
      secrets     = true
      ses         = true
      memory      = 512
      tables      = ["views", "inbox", "search_index", "rate-limits"]
      read_tables = ["memberships", "workspaces", "users", "teams", "team_config", "issues", "comments", "subscriptions", "planning", "activity", "relations"]
    }
    views-search-consumer = {
      secrets     = false
      ses         = false
      memory      = 512
      tables      = ["views", "inbox", "search_index", "rate-limits"]
      read_tables = ["memberships", "workspaces", "users", "teams", "team_config", "issues", "comments", "subscriptions", "planning"]
    }
    discussion = {
      secrets     = true
      ses         = true
      memory      = 512
      tables      = ["comments", "reactions", "attachments", "subscriptions", "activity", "rate-limits"]
      read_tables = ["memberships", "workspaces", "users", "teams", "issues", "api-keys", "planning"]
    }
    planning = {
      secrets     = false
      ses         = false
      memory      = 512
      tables      = ["planning", "idempotency", "issues", "activity", "subscriptions", "counters", "audit", "rate-limits"]
      read_tables = ["memberships", "workspaces", "users", "teams", "team_config", "api-keys"]
    }
    planning-rollup-consumer = {
      secrets     = false
      ses         = false
      memory      = 512
      tables      = ["planning", "idempotency", "rate-limits"]
      read_tables = ["memberships", "workspaces", "users", "teams", "team_config", "issues"]
    }
    integrations = {
      secrets     = true
      ses         = true
      memory      = 512
      tables      = ["github", "idempotency", "team_config", "issues", "comments", "reactions", "attachments", "counters", "activity", "planning", "relations", "subscriptions", "teams", "memberships", "workspaces", "invites", "views", "inbox", "audit", "agent_profiles", "rate-limits"]
      read_tables = ["users", "api-keys", "oauth-links", "search_index", "realtime_connections", "realtime_presence"]
    }
    integrations-events-consumer = {
      secrets     = true
      ses         = false
      memory      = 512
      tables      = ["github", "idempotency", "issues", "comments", "counters", "activity", "planning", "inbox", "rate-limits"]
      read_tables = ["memberships", "workspaces", "users", "teams", "team_config", "oauth-links"]
    }
    integrations-dispatch-consumer = {
      secrets     = true
      ses         = false
      memory      = 512
      tables      = ["github", "idempotency", "team_config", "inbox", "comments", "counters", "issues", "activity", "subscriptions", "rate-limits"]
      read_tables = ["memberships", "workspaces", "users", "teams", "oauth-links", "planning"]
    }
    integrations-stream-consumer = {
      secrets     = false
      ses         = false
      memory      = 512
      tables      = ["github", "realtime_connections", "rate-limits"]
      read_tables = ["memberships", "workspaces", "users", "teams", "team_config", "issues", "activity", "comments", "planning"]
    }
    integrations-slack-events = {
      secrets     = true
      ses         = false
      memory      = 512
      tables      = ["idempotency"]
      read_tables = []
    }
    integrations-realtime-consumer = {
      secrets     = false
      ses         = false
      memory      = 512
      tables      = ["realtime_connections", "realtime_presence", "rate-limits"]
      read_tables = ["memberships", "issues", "planning"]
    }
    admin = {
      secrets     = true
      ses         = false
      memory      = 512
      tables      = ["idempotency", "rate-limits"]
      read_tables = ["users"]
    }
  }

  lambda_domain_images = {
    views-notify-consumer          = "views"
    views-search-consumer          = "views"
    planning-rollup-consumer       = "planning"
    integrations-events-consumer   = "integrations"
    integrations-dispatch-consumer = "integrations"
    integrations-stream-consumer   = "integrations"
    integrations-realtime-consumer = "integrations"
    integrations-slack-events      = "integrations"
    discussion-purge-consumer      = "discussion"
    integrations-purge-consumer    = "integrations"
    views-purge-consumer           = "views"
    planning-purge-consumer        = "planning"
    issues-purge-consumer          = "issues"
    teams-purge-consumer           = "teams"
    teams-escalation-consumer      = "teams"
    workspaces-purge-consumer      = "workspaces"
    workspaces-export-consumer     = "workspaces"
    workspaces-agents-consumer     = "workspaces"
    integrations-import-consumer   = "integrations"
    integrations-email-consumer    = "integrations"
  }

  lambda_domain_commands = {
    views-notify-consumer          = ["python", "-m", "app.domains.views.consumers.notify_entrypoint"]
    views-search-consumer          = ["python", "-m", "app.domains.views.consumers.search_entrypoint"]
    planning-rollup-consumer       = ["python", "-m", "app.domains.planning.consumers.rollup_entrypoint"]
    integrations-events-consumer   = ["python", "-m", "app.domains.integrations.consumers.events_entrypoint"]
    integrations-dispatch-consumer = ["python", "-m", "app.domains.integrations.consumers.dispatch_entrypoint"]
    integrations-stream-consumer   = ["python", "-m", "app.domains.integrations.consumers.stream_entrypoint"]
    integrations-realtime-consumer = ["python", "-m", "app.domains.integrations.consumers.realtime_entrypoint"]
    integrations-slack-events      = ["python", "-m", "app.domains.integrations.slack_events_entrypoint"]
    discussion-purge-consumer      = ["python", "-m", "app.domains.discussion.consumers.purge_entrypoint"]
    integrations-purge-consumer    = ["python", "-m", "app.domains.integrations.consumers.purge_entrypoint"]
    views-purge-consumer           = ["python", "-m", "app.domains.views.consumers.purge_entrypoint"]
    planning-purge-consumer        = ["python", "-m", "app.domains.planning.consumers.purge_entrypoint"]
    issues-purge-consumer          = ["python", "-m", "app.domains.issues.consumers.purge_entrypoint"]
    teams-purge-consumer           = ["python", "-m", "app.domains.teams.consumers.purge_entrypoint"]
    teams-escalation-consumer      = ["python", "-m", "app.domains.teams.consumers.escalation_entrypoint"]
    workspaces-purge-consumer      = ["python", "-m", "app.domains.workspaces.consumers.purge_entrypoint"]
    workspaces-export-consumer     = ["python", "-m", "app.domains.workspaces.consumers.export_entrypoint"]
    workspaces-agents-consumer     = ["python", "-m", "app.domains.workspaces.agents_entrypoint"]
    integrations-import-consumer   = ["python", "-m", "app.domains.integrations.consumers.import_entrypoint"]
    integrations-email-consumer    = ["python", "-m", "app.domains.integrations.consumers.email_entrypoint"]
  }

  team_purge_functions = var.team_purge_enabled ? merge(
    {
      for stage in ["discussion", "integrations", "views", "planning", "issues", "teams"] :
      "${stage}-purge-consumer" => merge(local.lambda_domains_declared[stage], {
        secrets     = false
        ses         = false
        read_tables = [for table in local.lambda_domains_declared[stage].read_tables : table if table != "api-keys"]
      })
    },
    {
      workspaces-purge-consumer = merge(local.lambda_domains_declared["workspaces"], {
        secrets     = var.billing_enabled
        ses         = false
        tables      = concat(local.lambda_domains_declared["workspaces"].tables, ["users"])
        read_tables = []
      })
    },
  ) : {}

  workspace_export_functions = var.workspace_export_enabled ? {
    workspaces-export-consumer = {
      secrets     = false
      ses         = false
      memory      = 1024
      tables      = ["inbox", "rate-limits"]
      read_tables = ["workspaces", "memberships", "users", "teams", "team_config", "issues", "relations", "comments", "attachments", "planning", "views"]
    }
  } : {}

  issue_import_functions = var.issue_import_enabled ? {
    integrations-import-consumer = {
      secrets     = true
      ses         = false
      memory      = 1024
      tables      = ["issues", "counters", "activity", "team_config", "subscriptions", "inbox", "comments", "relations", "planning", "rate-limits"]
      read_tables = ["workspaces", "memberships", "users", "teams", "github", "oauth-links"]
    }
  } : {}

  email_intake_functions = var.email_intake_enabled ? {
    integrations-email-consumer = {
      secrets     = true
      ses         = true
      memory      = 1024
      tables      = ["issues", "counters", "activity", "team_config", "subscriptions", "planning", "attachments", "idempotency", "inbox", "comments", "relations", "rate-limits"]
      read_tables = ["workspaces", "memberships", "users", "teams", "github"]
    }
  } : {}

  lambda_domain_memory = {
    views        = 1769
    integrations = 1024
  }

  lambda_domain_timeouts = {
    workspaces-export-consumer   = 900
    integrations-import-consumer = 900
    integrations-email-consumer  = 120
  }

  lambda_domain_ephemeral_storage = {
    workspaces-export-consumer = 2048
  }

  workspace_export_object_users = ["workspaces", "integrations", "workspaces-export-consumer"]

  issue_import_object_users = ["integrations", "integrations-import-consumer"]

  email_intake_users = ["integrations", "integrations-email-consumer"]

  image_functions_enabled = var.bootstrap_image_tag != ""

  icon_object_prefixes = {
    identity                  = ["icons/user/"]
    workspaces                = ["icons/workspace/", "icons/emoji/"]
    teams                     = ["icons/team/"]
    teams-purge-consumer      = ["icons/team/"]
    workspaces-purge-consumer = ["icons/workspace/", "icons/user/", "icons/emoji/"]
  }

  lambda_domain_catalog = merge(local.lambda_domains_declared, local.team_purge_functions, local.workspace_export_functions, local.issue_import_functions, local.email_intake_functions)

  lambda_domains = local.image_functions_enabled ? local.lambda_domain_catalog : {}

  dynamodb_domain_write_actions = [
    "dynamodb:BatchGetItem",
    "dynamodb:BatchWriteItem",
    "dynamodb:ConditionCheckItem",
    "dynamodb:DeleteItem",
    "dynamodb:DescribeTable",
    "dynamodb:GetItem",
    "dynamodb:PutItem",
    "dynamodb:Query",
    "dynamodb:Scan",
    "dynamodb:TransactGetItems",
    "dynamodb:TransactWriteItems",
    "dynamodb:UpdateItem",
  ]

  dynamodb_domain_read_actions = [
    "dynamodb:BatchGetItem",
    "dynamodb:DescribeTable",
    "dynamodb:GetItem",
    "dynamodb:Query",
    "dynamodb:Scan",
  ]

  identity_owned_tables = ["api-keys", "share-tokens", "oauth-links"]

  lambda_domain_write_arns = {
    for name, domain in local.lambda_domains : name => flatten([
      for table in setsubtract(domain.tables, local.identity_owned_tables) : [
        module.dynamodb.table_arns[table],
        "${module.dynamodb.table_arns[table]}/index/*",
      ]
    ])
  }

  lambda_domain_read_arns = {
    for name, domain in local.lambda_domains : name => flatten([
      for table in setsubtract(domain.read_tables, local.identity_owned_tables) : [
        module.dynamodb.table_arns[table],
        "${module.dynamodb.table_arns[table]}/index/*",
      ]
    ])
  }

  lambda_domain_hosts_derived = local.custom_domain && var.domain_name == "standupless.dev"

  lambda_domain_environment = {
    for name, domain in local.lambda_domain_catalog : name => merge(
      {
        APP_ENVIRONMENT       = var.environment
        DYNAMODB_TABLE_PREFIX = local.prefix
        RESOURCE_PREFIX       = local.prefix

        RATE_LIMITS_TABLE            = module.dynamodb.table_names["rate-limits"]
        PERSONAL_REQUEST_CAP_ENABLED = tostring(var.personal_request_cap_enabled)
        MONTHLY_REQUEST_CAP_ENABLED  = tostring(var.monthly_request_cap_enabled)

        FRONTEND_URL = local.frontend_url

        OTEL_EXPORTER_OTLP_TRACES_ENDPOINT = "https://xray.${var.aws_region}.amazonaws.com/v1/traces"

        IDENTITY_ISSUER   = local.identity_issuer
        IDENTITY_AUDIENCE = local.identity_audience

        BILLING_ENABLED          = tostring(var.billing_enabled)
        BILLING_PRO_ENABLED      = tostring(var.billing_pro_enabled)
        PLAN_LIMIT_E2E_EXEMPTION = tostring(var.plan_limit_e2e_exemption_enabled)
      },
      local.lambda_domain_hosts_derived ? {} : {
        API_URL         = local.api_url
        ALLOWED_ORIGINS = local.allowed_origins
      },
      domain.secrets ? { APP_SECRETS_ARN = module.app_secrets.arns["app"] } : {},
      local.same_origin_api && contains(["identity", "workspaces", "views", "discussion", "admin", "integrations"], name) ? {
        ORIGIN_VERIFY_HEADER = local.origin_verify_header
      } : {},
      name == "workspaces" ? {
        BILLING_BUSINESS_ENABLED = tostring(var.billing_business_enabled)
        IDENTITY_E2E_USER_IDS    = jsonencode(var.identity_e2e_user_ids)
      } : {},

      contains(concat(["discussion", "discussion-purge-consumer"], keys(local.icon_object_prefixes), local.workspace_export_object_users, local.issue_import_object_users, local.email_intake_users), name) ? { ATTACHMENTS_BUCKET = module.attachments_bucket.bucket_id } : {},

      contains(["workspaces", "integrations"], name) ? {
        WORKSPACE_EXPORT_QUEUE_URL = local.workspace_export_enabled ? module.workspace_export_queue[0].queue_url : ""
      } : {},

      contains(local.email_intake_users, name) ? {
        EMAIL_INTAKE_DOMAIN = local.email_intake_enabled ? local.email_intake_domain : ""
        EMAIL_INTAKE_BUCKET = local.email_intake_enabled ? module.email_intake_bucket[0].bucket_id : ""
      } : {},

      contains(local.issue_import_object_users, name) ? {
        ISSUE_IMPORT_QUEUE_URL = local.issue_import_enabled ? module.issue_import_queue[0].queue_url : ""
      } : {},

      contains(["teams", "integrations"], name) ? {
        TEAM_PURGE_DISCUSSION_QUEUE_URL = local.team_purge_enabled ? module.team_purge_queue["discussion"].queue_url : ""
      } : {},

      contains(local.escalation_schedule_users, name) ? local.escalation_schedule_environment : {},

      name == "identity" ? {
        TEAM_PURGE_WORKSPACES_QUEUE_URL = local.team_purge_enabled ? module.team_purge_queue["workspaces"].queue_url : ""
      } : {},

      contains(keys(local.team_purge_consumer_stages), name) && local.team_purge_enabled ? {
        for stage in lookup(local.team_purge_senders, name, []) :
        "TEAM_PURGE_${upper(stage)}_QUEUE_URL" => module.team_purge_queue[stage].queue_url
      } : {},

      contains(["integrations-stream-consumer", "integrations-realtime-consumer"], name) ? {
        REALTIME_ENDPOINT_URL = local.realtime_enabled ? local.realtime_management_url : ""
      } : {},

      name == "integrations-realtime-consumer" && local.staging_gate_enabled ? {
        REALTIME_GATE_KEY_PAIR_ID   = module.staging_access_gate[0].signing_key_pair_id
        REALTIME_GATE_COOKIE_DOMAIN = module.staging_access_gate[0].cookie_domain
      } : {},

      name == "views-notify-consumer" ? {
        WEBHOOK_DISPATCH_QUEUE_URL = local.github_queues_enabled ? module.webhook_dispatch_queue[0].queue_url : ""
        EMAIL_INTAKE_DOMAIN        = local.email_intake_enabled ? local.email_intake_domain : ""
      } : {},

      contains(["discussion", "issues", "planning"], name) ? {
        WEBHOOK_DISPATCH_QUEUE_URL = local.github_queues_enabled ? module.webhook_dispatch_queue[0].queue_url : ""
      } : {},

      name == "workspaces-agents-consumer" ? {
        IDENTITY_MCP_RESOURCE_URL = local.identity_mcp_resource_url
      } : {},

      startswith(name, "integrations") ? {
        GITHUB_APP_SLUG            = var.github_app_slug
        GITHUB_EVENTS_QUEUE_URL    = local.github_queues_enabled ? module.github_events_queue[0].queue_url : ""
        WEBHOOK_DISPATCH_QUEUE_URL = local.github_queues_enabled ? module.webhook_dispatch_queue[0].queue_url : ""

        # ANY /api/mcp carries authorization_type NONE so the endpoint can answer the
        # discovery challenge itself, so no authorizer runs and this function verifies the
        # OAuth bearer in process. An MCP token's aud is the RFC 8707 resource rather than
        # IDENTITY_AUDIENCE, which is why the resource URL is needed here and not just on
        # the identity function that mints it.
        IDENTITY_MCP_RESOURCE_URL = local.identity_mcp_resource_url
      } : {},

      domain.ses ? {
        EMAIL_FROM            = local.email_from
        EMAIL_ENABLED         = "true"
        SES_CONFIGURATION_SET = module.ses.configuration_set_name

        # The account is in the SES sandbox, so a send to anything but a verified
        # identity is refused at the API. The product skips those before the call,
        # and an empty list means unrestricted, so production access is this
        # list emptying rather than a code change.
        EMAIL_VERIFIED_RECIPIENTS = join(",", local.ses_verified_recipients)
      } : {},

      name == "identity" ? merge({
        IDENTITY_ENVIRONMENT = var.environment

        IDENTITY_EPHEMERAL_USERS_ENABLED = tostring(var.ephemeral_users_enabled)

        IDENTITY_PASSKEYS_ENABLED       = tostring(var.passkeys_enabled)
        IDENTITY_PASSKEYS_PASSWORDLESS  = tostring(var.passkeys_passwordless)
        IDENTITY_PASSKEYS_SECOND_FACTOR = tostring(var.passkeys_second_factor)

        IDENTITY_GOOGLE_CLIENT_ID = var.oauth_google_client_id
        IDENTITY_GITHUB_CLIENT_ID = var.oauth_github_client_id
        IDENTITY_APPLE_CLIENT_ID  = var.oauth_apple_client_id
        IDENTITY_APPLE_TEAM_ID    = var.oauth_apple_team_id
        IDENTITY_APPLE_KEY_ID     = var.oauth_apple_key_id

        IDENTITY_DESKTOP_HANDOFF_SCHEMES = jsonencode(var.desktop_handoff_schemes)

        IDENTITY_E2E_USER_IDS = jsonencode(var.identity_e2e_user_ids)
        },

        local.lambda_domain_hosts_derived ? {} : { IDENTITY_SUPPORT_EMAIL = "support@${local.active_domain}" },

      module.identity.identity_environment) : {},

      module.transaction_search.otel_environment_variables,
    )
  }

  issues_stream_enabled = local.image_functions_enabled && var.issues_stream_enabled

  views_notify_stream_enabled = local.image_functions_enabled && var.views_notify_stream_enabled

  views_search_stream_enabled = local.image_functions_enabled && var.views_search_stream_enabled

  planning_rollup_stream_enabled = local.image_functions_enabled && var.planning_rollup_stream_enabled

  lambda_domain_stream_defaults = {
    starting_position                  = "LATEST"
    batch_size                         = 100
    maximum_batching_window_in_seconds = 5
    bisect_batch_on_function_error     = true
    maximum_retry_attempts             = 3
    maximum_record_age_in_seconds      = 21600
  }

  integrations_stream_enabled = local.image_functions_enabled && var.integrations_stream_enabled

  views_search_planning_kinds = ["project", "initiative", "document"]

  integrations_planning_kinds = [
    "cycle",
    "project",
    "project_update",
    "document",
    "initiative",
    "initiative_update",
    "customer",
    "customer_target",
  ]

  lambda_domain_sqs_sources = {
    for name in keys(local.lambda_domains) : name => (
      name == "integrations-events-consumer" && local.github_queues_enabled ? {
        github-events = {
          queue_arn                          = module.github_events_queue[0].queue_arn
          batch_size                         = 10
          maximum_batching_window_in_seconds = 5
          maximum_concurrency                = 20
        }
        } : name == "integrations-dispatch-consumer" && local.github_queues_enabled ? {
        webhook-dispatch = {
          queue_arn                          = module.webhook_dispatch_queue[0].queue_arn
          batch_size                         = 1
          maximum_batching_window_in_seconds = 0
          maximum_concurrency                = 10
        }
        } : contains(keys(local.team_purge_consumer_stages), name) && local.team_purge_enabled ? {
        team-purge = {
          queue_arn                       = module.team_purge_queue[local.team_purge_consumer_stages[name]].queue_arn
          batch_size                      = 1
          maximum_batching_window_seconds = 0
          maximum_concurrency             = 2
        }
        } : name == "workspaces-export-consumer" && local.workspace_export_enabled ? {
        workspace-export = {
          queue_arn                       = module.workspace_export_queue[0].queue_arn
          batch_size                      = 1
          maximum_batching_window_seconds = 0
          maximum_concurrency             = 2
        }
        } : name == "integrations-import-consumer" && local.issue_import_enabled ? {
        issue-import = {
          queue_arn                       = module.issue_import_queue[0].queue_arn
          batch_size                      = 1
          maximum_batching_window_seconds = 0
          maximum_concurrency             = 2
        }
        } : name == "integrations-email-consumer" && local.email_intake_enabled ? {
        email-intake = {
          queue_arn                       = module.email_intake_queue[0].queue_arn
          batch_size                      = 1
          maximum_batching_window_seconds = 0
          maximum_concurrency             = 5
        }
      } : {}
    )
  }

  lambda_domain_stream_sources = {
    for name in keys(local.lambda_domains) : name => (
      name == "issues" && local.issues_stream_enabled ? {
        rollup = merge(local.lambda_domain_stream_defaults, {
          stream_arn      = module.dynamodb.stream_arns["issues"]
          filter_patterns = [jsonencode({ eventName = ["INSERT", "MODIFY", "REMOVE"] })]
        })
        milestones = merge(local.lambda_domain_stream_defaults, {
          stream_arn = module.dynamodb.stream_arns["planning"]
          filter_patterns = [jsonencode({
            eventName = ["REMOVE"]
            dynamodb  = { Keys = { planning_key = { S = [{ prefix = "milestone#" }] } } }
          })]
        })
        } : name == "views-notify-consumer" && local.views_notify_stream_enabled ? {
        issues = merge(local.lambda_domain_stream_defaults, {
          stream_arn      = module.dynamodb.stream_arns["issues"]
          filter_patterns = [jsonencode({ eventName = ["INSERT", "MODIFY"] })]
        })
        comments = merge(local.lambda_domain_stream_defaults, {
          stream_arn      = module.dynamodb.stream_arns["comments"]
          filter_patterns = [jsonencode({ eventName = ["INSERT", "MODIFY"] })]
        })
        subscriptions = merge(local.lambda_domain_stream_defaults, {
          stream_arn = module.dynamodb.stream_arns["subscriptions"]
          filter_patterns = [jsonencode({
            eventName = ["INSERT"]
            dynamodb  = { NewImage = { added_by = { S = [{ exists = true }] } } }
          })]
        })
        planning = merge(local.lambda_domain_stream_defaults, {
          stream_arn = module.dynamodb.stream_arns["planning"]
          filter_patterns = [
            jsonencode({
              eventName = ["INSERT"]
              dynamodb  = { NewImage = { kind = { S = ["project_update", "initiative_update", "project_update_comment", "initiative_update_comment"] } } }
            }),
            jsonencode({ eventName = ["INSERT", "MODIFY"], dynamodb = { NewImage = { kind = { S = ["project", "initiative"] } } } }),
          ]
        })
        relations = merge(local.lambda_domain_stream_defaults, {
          stream_arn = module.dynamodb.stream_arns["relations"]
          filter_patterns = [
            jsonencode({ eventName = ["INSERT"], dynamodb = { NewImage = { relation_type = { S = ["blocks"] } } } }),
            jsonencode({
              eventName = ["REMOVE"]
              dynamodb  = { OldImage = { relation_type = { S = ["blocks"] }, removed_by = { S = [{ exists = true }] } } }
            }),
          ]
        })
        reactions = merge(local.lambda_domain_stream_defaults, {
          stream_arn = module.dynamodb.stream_arns["reactions"]
          filter_patterns = [jsonencode({
            eventName = ["INSERT"]
            dynamodb  = { NewImage = { target_kind = { S = ["comment"] } } }
          })]
        })
        } : name == "views-search-consumer" && local.views_search_stream_enabled ? {
        issues = merge(local.lambda_domain_stream_defaults, {
          stream_arn      = module.dynamodb.stream_arns["issues"]
          filter_patterns = [jsonencode({ eventName = ["INSERT", "MODIFY", "REMOVE"] })]
        })
        comments = merge(local.lambda_domain_stream_defaults, {
          stream_arn      = module.dynamodb.stream_arns["comments"]
          filter_patterns = [jsonencode({ eventName = ["INSERT", "MODIFY", "REMOVE"] })]
        })
        planning = merge(local.lambda_domain_stream_defaults, {
          stream_arn = module.dynamodb.stream_arns["planning"]
          filter_patterns = [
            jsonencode({ eventName = ["INSERT", "MODIFY"], dynamodb = { NewImage = { kind = { S = local.views_search_planning_kinds } } } }),
            jsonencode({ eventName = ["REMOVE"], dynamodb = { OldImage = { kind = { S = local.views_search_planning_kinds } } } }),
          ]
        })
        } : name == "planning-rollup-consumer" && local.planning_rollup_stream_enabled ? {
        issues = merge(local.lambda_domain_stream_defaults, {
          stream_arn      = module.dynamodb.stream_arns["issues"]
          filter_patterns = [jsonencode({ eventName = ["INSERT", "MODIFY", "REMOVE"] })]
        })
        } : name == "integrations-stream-consumer" && local.integrations_stream_enabled ? {
        issues = merge(local.lambda_domain_stream_defaults, {
          stream_arn                         = module.dynamodb.stream_arns["issues"]
          filter_patterns                    = [jsonencode({ eventName = ["INSERT", "MODIFY", "REMOVE"] })]
          maximum_batching_window_in_seconds = 0
        })
        comments = merge(local.lambda_domain_stream_defaults, {
          stream_arn      = module.dynamodb.stream_arns["comments"]
          filter_patterns = [jsonencode({ eventName = ["INSERT", "MODIFY", "REMOVE"] })]
        })
        planning = merge(local.lambda_domain_stream_defaults, {
          stream_arn = module.dynamodb.stream_arns["planning"]
          filter_patterns = [
            jsonencode({ dynamodb = { NewImage = { kind = { S = local.integrations_planning_kinds } } } }),
            jsonencode({ eventName = ["REMOVE"], dynamodb = { OldImage = { kind = { S = local.integrations_planning_kinds } } } }),
          ]
        })
        team-config = merge(local.lambda_domain_stream_defaults, {
          stream_arn      = module.dynamodb.stream_arns["team_config"]
          filter_patterns = [jsonencode({ eventName = ["INSERT", "MODIFY", "REMOVE"] })]
        })
      } : {}
    )
  }
}

variable "views_notify_stream_enabled" {
  description = "Whether the issues and comments table streams are wired to the views notify consumer. Off by default for the same reason issues_stream_enabled is: the tables, the consumer route and this wiring land first, and the mapping is switched on once the views image is deployed and both consumer functions are serving their pass-through path. A literal boolean rather than a test on the stream ARNs, because those are unknown on a fresh account's first plan and Terraform refuses an unknown map key."
  type        = bool
  default     = false
}

variable "views_search_stream_enabled" {
  description = "Whether the issues, comments and planning table streams are wired to the views search consumer, which maintains the search_index term projection. The planning stream is filtered to project, initiative and document rows. Held apart from views_notify_stream_enabled so the search projection can be backfilled and switched on independently of notifications, since turning it on mid-life leaves issues written before it indexed only once they are next edited."
  type        = bool
  default     = false
}

variable "planning_rollup_stream_enabled" {
  description = "Whether the issues table's stream is wired to the planning rollup consumer, which maintains the issue counts on every cycle and project row. Off by default for the same reason the other stream flags are: the table, the consumer route and this wiring land first, and the mapping is switched on once the planning image is deployed and the consumer function is serving its pass-through path. Turning it on mid-life leaves counts that predate it at zero until each issue is next written, so a backfill belongs with the switch. A literal boolean rather than a test on the stream ARN, because that ARN is unknown on a fresh account's first plan and Terraform refuses an unknown map key."
  type        = bool
  default     = false
}

variable "issues_stream_enabled" {
  description = "Whether the issues table's stream is wired to the issues function's rollup consumer through the lambda-function module's dynamodb_stream_event_sources input. Off by default so the table, the consumer route and this wiring can land before the mapping is switched on, and so an account applying before the issues image exists is not left with a mapping pointing at no function. It is a literal boolean rather than a test on the stream ARN because the ARN is unknown on a fresh account's first plan and Terraform refuses an unknown map key outright. Turn it on once the issues function is deployed and serving its pass-through path. It also wires the planning table's stream, filtered to removed milestone rows, so the same consumer clears a deleted milestone off its issues."
  type        = bool
  default     = false
}

variable "bootstrap_image_tag" {
  description = "Switch for the domain image functions only. The empty string resolves the image function map to empty, which is how a fresh account applies once with no images in ECR, and removes the image functions and the grants, mappings and triggers that name them; the queues, schedules, realtime API, app secret, routes and the zip backend do not depend on it. Any sha- tag turns the image functions on. The value no longer names the seed image: each new function is created from the newest image in its repository, read by data.aws_ecr_image.domain_seed, so a tag the lifecycle policy has expired cannot fail the apply."
  type        = string
  default     = ""

  validation {
    condition     = var.bootstrap_image_tag == "" || can(regex("^sha-[0-9a-f]{40}$", var.bootstrap_image_tag))
    error_message = "bootstrap_image_tag must be sha- followed by a full 40 character commit sha, or the empty string to bootstrap an account whose ECR repositories hold no images yet."
  }
}

data "aws_ecr_image" "domain_seed" {
  for_each = toset(distinct([for name in keys(local.lambda_domains) : lookup(local.lambda_domain_images, name, name)]))

  repository_name = module.registry.repository_names[each.key]
  most_recent     = true
}

module "lambda_domain" {
  for_each = local.lambda_domains

  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/lambda-function"
  version = "2.110.0"

  function_name = "${local.prefix}-${each.key}"
  role_name     = "${local.prefix}-lambda-${each.key}"

  package_type = "Image"

  architectures = ["arm64"]
  memory_size   = lookup(local.lambda_domain_memory, each.key, each.value.memory)

  timeout = lookup(local.lambda_domain_timeouts, each.key, 29)

  ephemeral_storage_size = lookup(local.lambda_domain_ephemeral_storage, each.key, null)

  code = {
    image_uri = "${module.registry.repository_urls[lookup(local.lambda_domain_images, each.key, each.key)]}@${data.aws_ecr_image.domain_seed[lookup(local.lambda_domain_images, each.key, each.key)].image_digest}"
  }

  image_config = contains(keys(local.lambda_domain_commands), each.key) ? {
    command = local.lambda_domain_commands[each.key]
  } : null

  environment_variables = local.lambda_domain_environment[each.key]

  dynamodb_stream_event_sources = {
    for key, source in local.lambda_domain_stream_sources[each.key] : key => merge(source, {
      on_failure_destination_arn = aws_sqs_queue.stream_failures[each.key].arn
      function_name              = lookup(local.backend_event_source_targets, each.key, null)
    })
  }

  sqs_event_sources = {
    for key, source in local.lambda_domain_sqs_sources[each.key] : key => merge(source, {
      function_name = lookup(local.backend_event_source_targets, each.key, null)
    })
  }

  log_retention_days           = 7
  log_format                   = "JSON"
  application_log_level        = "INFO"
  system_log_level             = "INFO"
  set_logging_config_log_group = true

  tracing_mode             = "Active"
  attach_xray_write_policy = true

  enable_log_write = true
  enable_xray      = true
  app_secret_arns  = each.value.secrets ? [module.app_secrets.arns["app"]] : []

  tags = { Name = "${local.prefix}-${each.key}" }
}

resource "aws_iam_role_policy" "lambda_domain" {
  for_each = local.lambda_domains

  name = "${each.key}-runtime"
  role = module.lambda_domain[each.key].role_id

  depends_on = [module.lambda_domain]

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat(
      length(local.lambda_domain_write_arns[each.key]) > 0 ? [
        {
          Sid      = "ReadWriteOwnTables"
          Effect   = "Allow"
          Action   = local.dynamodb_domain_write_actions
          Resource = local.lambda_domain_write_arns[each.key]
        },
      ] : [],
      length(local.lambda_domain_read_arns[each.key]) > 0 ? [
        {
          Sid      = "ReadSharedTables"
          Effect   = "Allow"
          Action   = local.dynamodb_domain_read_actions
          Resource = local.lambda_domain_read_arns[each.key]
        },
      ] : [],
      contains(local.identity_session_reader_domains, each.key) ? [
        {
          Sid      = "ReadSessionsBeforeAPush"
          Effect   = "Allow"
          Action   = local.identity_session_read_actions
          Resource = local.identity_session_read_arns
        },
      ] : [],
      contains(local.identity_session_ender_domains, each.key) ? [
        {
          Sid      = "RemovePhonesOfEndedSessions"
          Effect   = "Allow"
          Action   = ["dynamodb:DeleteItem", "dynamodb:Query"]
          Resource = [module.dynamodb.table_arns["inbox"]]
          Condition = {
            "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["pushdevice#*"] }
            Null                      = { "dynamodb:LeadingKeys" = "false" }
          }
        },
      ] : [],
      each.key == "admin" ? [
        {
          Sid    = "WriteTheGitHubAppCredentials"
          Effect = "Allow"
          Action = [
            "secretsmanager:DescribeSecret",
            "secretsmanager:GetSecretValue",
            "secretsmanager:PutSecretValue",
            "secretsmanager:UpdateSecretVersionStage",
          ]
          Resource = [module.app_secrets.arns["app"]]
        },
      ] : [],
      each.key == "discussion" ? [
        {
          Sid      = "ReadWriteAttachmentObjects"
          Effect   = "Allow"
          Action   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
          Resource = ["${module.attachments_bucket.bucket_arn}/*"]
        },
      ] : [],
      each.key == "discussion-purge-consumer" ? [
        {
          Sid      = "DeleteEveryAttachmentObjectVersion"
          Effect   = "Allow"
          Action   = ["s3:DeleteObject", "s3:DeleteObjectVersion"]
          Resource = ["${module.attachments_bucket.bucket_arn}/*"]
        },
        {
          Sid      = "ListAttachmentObjectVersions"
          Effect   = "Allow"
          Action   = ["s3:ListBucketVersions"]
          Resource = [module.attachments_bucket.bucket_arn]
        },
      ] : [],
      contains(keys(local.icon_object_prefixes), each.key) ? [
        {
          Sid      = "ReadWriteOwnIconObjects"
          Effect   = "Allow"
          Action   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:DeleteObjectVersion"]
          Resource = [for prefix in local.icon_object_prefixes[each.key] : "${module.attachments_bucket.bucket_arn}/${prefix}*"]
        },
      ] : [],
      contains(keys(local.icon_object_prefixes), each.key) ? [
        {
          Sid      = "ListOwnIconObjectVersions"
          Effect   = "Allow"
          Action   = ["s3:ListBucketVersions"]
          Resource = [module.attachments_bucket.bucket_arn]
          Condition = {
            StringLike = { "s3:prefix" = [for prefix in local.icon_object_prefixes[each.key] : "${prefix}*"] }
          }
        },
      ] : [],
      each.key == "workspaces" ? [
        {
          Sid      = "ServeEveryIconObject"
          Effect   = "Allow"
          Action   = ["s3:GetObject"]
          Resource = ["${module.attachments_bucket.bucket_arn}/icons/*"]
        },
      ] : [],
      contains(local.workspace_export_object_users, each.key) ? [
        {
          Sid      = "ReadWriteExportObjects"
          Effect   = "Allow"
          Action   = ["s3:GetObject", "s3:PutObject", "s3:AbortMultipartUpload"]
          Resource = ["${module.attachments_bucket.bucket_arn}/exports/*"]
        },
      ] : [],
      contains(local.workspace_export_object_users, each.key) ? [
        {
          Sid      = "ListExportObjects"
          Effect   = "Allow"
          Action   = ["s3:ListBucket"]
          Resource = [module.attachments_bucket.bucket_arn]
          Condition = {
            StringLike = { "s3:prefix" = ["exports/*"] }
          }
        },
      ] : [],
      contains(local.issue_import_object_users, each.key) ? [
        {
          Sid      = "ReadWriteImportObjects"
          Effect   = "Allow"
          Action   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
          Resource = ["${module.attachments_bucket.bucket_arn}/imports/*"]
        },
      ] : [],
      contains(local.issue_import_object_users, each.key) ? [
        {
          Sid      = "ListImportObjects"
          Effect   = "Allow"
          Action   = ["s3:ListBucket"]
          Resource = [module.attachments_bucket.bucket_arn]
          Condition = {
            StringLike = { "s3:prefix" = ["imports/*"] }
          }
        },
      ] : [],
      each.key == "integrations-email-consumer" && local.email_intake_enabled ? [
        {
          Sid      = "ReadAndClearInboundMail"
          Effect   = "Allow"
          Action   = ["s3:GetObject", "s3:DeleteObject"]
          Resource = ["${module.email_intake_bucket[0].bucket_arn}/inbound/*"]
        },
        {
          Sid      = "WriteEmailAttachmentObjects"
          Effect   = "Allow"
          Action   = ["s3:PutObject"]
          Resource = ["${module.attachments_bucket.bucket_arn}/workspaces/*"]
        },
      ] : [],
      contains(["integrations-stream-consumer", "integrations-realtime-consumer"], each.key) && local.realtime_enabled ? [
        {
          Sid      = "PostToRealtimeConnections"
          Effect   = "Allow"
          Action   = ["execute-api:ManageConnections"]
          Resource = ["${aws_apigatewayv2_api.realtime[0].execution_arn}/${local.realtime_stage}/POST/@connections/*"]
        },
      ] : [],
      each.key == "integrations-realtime-consumer" && local.staging_gate_enabled ? [
        {
          Sid      = "ReadTheStagingGatePublicKey"
          Effect   = "Allow"
          Action   = ["cloudfront:GetPublicKey"]
          Resource = ["*"]
        },
      ] : [],
      each.key == "integrations" ? [
        {
          Sid      = "ReadWriteAttachmentObjectsForMcp"
          Effect   = "Allow"
          Action   = ["s3:GetObject", "s3:PutObject"]
          Resource = ["${module.attachments_bucket.bucket_arn}/workspaces/*"]
        },
        {
          Sid      = "InvokeTheWorkspacesAgentsConsumer"
          Effect   = "Allow"
          Action   = ["lambda:InvokeFunction"]
          Resource = [module.lambda_domain["workspaces-agents-consumer"].function_arn]
        },
      ] : [],
      each.key == "workspaces-export-consumer" ? [
        {
          Sid      = "PresignAttachmentObjects"
          Effect   = "Allow"
          Action   = ["s3:GetObject"]
          Resource = ["${module.attachments_bucket.bucket_arn}/workspaces/*"]
        },
      ] : [],
      each.value.ses ? [
        {
          Sid    = "SendTransactionalMail"
          Effect = "Allow"
          Action = ["ses:SendEmail"]
          Resource = [
            "arn:aws:ses:${var.aws_region}:${data.aws_caller_identity.current.account_id}:identity/*",
            "arn:aws:ses:${var.aws_region}:${data.aws_caller_identity.current.account_id}:configuration-set/${module.ses.configuration_set_name}",
          ]
        },
      ] : [],
    )
  })
}

resource "aws_lambda_permission" "workspaces_agents_consumer" {
  count = local.image_functions_enabled ? 1 : 0

  statement_id  = "AllowTheIntegrationsFunction"
  action        = "lambda:InvokeFunction"
  function_name = module.lambda_domain["workspaces-agents-consumer"].function_name
  principal     = module.lambda_domain["integrations"].role_arn
}
