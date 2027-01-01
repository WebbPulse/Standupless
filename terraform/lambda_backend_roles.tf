locals {
  backend_api_domains = ["identity", "workspaces", "teams", "issues", "views", "discussion", "planning", "admin"]

  backend_integrations_functions = ["integrations", "integrations-slack-events"]

  backend_account_functions = [
    "workspaces-agents-consumer",
    "discussion-purge-consumer",
    "issues-purge-consumer",
    "planning-purge-consumer",
    "teams-purge-consumer",
    "views-purge-consumer",
    "workspaces-purge-consumer",
  ]

  backend_role_functions = {
    api          = [for name in local.backend_api_domains : name if contains(keys(local.lambda_domain_catalog), name)]
    accounts     = [for name in local.backend_account_functions : name if contains(keys(local.lambda_domain_catalog), name)]
    integrations = [for name in local.backend_integrations_functions : name if contains(keys(local.lambda_domain_catalog), name)]
    worker       = [for name in keys(local.lambda_domain_catalog) : name if !contains(local.backend_integrations_functions, name) && !contains(local.backend_account_functions, name) && (!contains(local.backend_api_domains, name) || name == "issues")]
  }

  backend_role_integrations_functions = {
    for role, names in local.backend_role_functions : role => sort([
      for name in names : name if lookup(local.lambda_domain_images, name, name) == "integrations"
    ])
  }

  backend_role_write_tables = {
    for role, names in local.backend_role_functions : role => sort(setsubtract(
      flatten([for name in names : local.lambda_domain_catalog[name].tables]),
      local.identity_owned_tables,
    ))
  }

  backend_integrations_forbidden_write_tables = ["users", "share-tokens", "memberships", "invites", "workspaces"]

  backend_integrations_role_write_tables = ["memberships", "invites", "workspaces"]

  backend_role_forbidden_writes = {
    for role, names in local.backend_role_integrations_functions : role => length(names) == 0 ? [] : sort(setintersection(
      concat(local.backend_role_write_tables[role], local.backend_identity_write_tables[role]),
      setsubtract(local.backend_integrations_forbidden_write_tables, role == "integrations" ? local.backend_integrations_role_write_tables : []),
    ))
  }

  backend_role_read_tables = {
    for role, names in local.backend_role_functions : role => sort(setsubtract(
      flatten([for name in names : local.lambda_domain_catalog[name].read_tables]),
      concat(local.identity_owned_tables, local.backend_role_write_tables[role]),
    ))
  }

  backend_identity_write_tables = {
    for role, names in local.backend_role_functions : role => sort(concat(
      compact([length(setintersection(names, local.identity_api_key_writer_domains)) > 0 ? "api-keys" : ""]),
      compact([contains(names, "workspaces") ? "refresh-tokens" : ""]),
      compact([length(setintersection(names, local.identity_share_token_writer_domains)) > 0 ? "share-tokens" : ""]),
    ))
  }

  backend_identity_table_grants = {
    for role, names in local.backend_role_functions : role => {
      write = local.backend_identity_write_tables[role]
      read = sort(setsubtract(
        concat(
          compact([length(setintersection(names, local.identity_api_key_reader_domains)) > 0 ? "api-keys" : ""]),
          compact([length(setintersection(names, local.identity_oauth_link_reader_domains)) > 0 ? "oauth-links" : ""]),
        ),
        local.backend_identity_write_tables[role],
      ))
    }
  }

  backend_dynamodb_chunk_size = 12

  backend_dynamodb_policies = merge([
    for role in keys(local.backend_role_functions) : merge(
      {
        for index, tables in chunklist(local.backend_role_write_tables[role], local.backend_dynamodb_chunk_size) :
        "${role}-dynamodb-write-${index}" => {
          role    = role
          sid     = "ReadWriteDomainTables"
          actions = local.dynamodb_domain_write_actions
          arns    = flatten([for table in tables : [module.dynamodb.table_arns[table], "${module.dynamodb.table_arns[table]}/index/*"]])
        }
      },
      {
        for index, tables in chunklist(local.backend_role_read_tables[role], local.backend_dynamodb_chunk_size) :
        "${role}-dynamodb-read-${index}" => {
          role    = role
          sid     = "ReadSharedTables"
          actions = local.dynamodb_domain_read_actions
          arns    = flatten([for table in tables : [module.dynamodb.table_arns[table], "${module.dynamodb.table_arns[table]}/index/*"]])
        }
      },
      length(local.backend_identity_table_grants[role].write) > 0 ? {
        "${role}-identity-write" = {
          role    = role
          sid     = "ReadWriteIdentityTables"
          actions = local.dynamodb_domain_write_actions
          arns    = flatten([for table in local.backend_identity_table_grants[role].write : [module.identity.table_arns[table], "${module.identity.table_arns[table]}/index/*"]])
        }
      } : {},
      length(local.backend_identity_table_grants[role].read) > 0 ? {
        "${role}-identity-read" = {
          role    = role
          sid     = "ReadIdentityTables"
          actions = local.dynamodb_domain_read_actions
          arns    = flatten([for table in local.backend_identity_table_grants[role].read : [module.identity.table_arns[table], "${module.identity.table_arns[table]}/index/*"]])
        }
      } : {},
    )
  ]...)

  backend_team_purge_queue_stages = {
    for role, names in local.backend_role_functions : role => sort(distinct(flatten([
      for name in names : lookup(local.team_purge_senders, name, [])
    ])))
  }


  backend_runtime_policies = {
    for role, names in local.backend_role_functions : role => jsonencode({
      Version = "2012-10-17"
      Statement = concat(
        [
          {
            Sid      = "WriteSpansToTheXRayOTLPEndpoint"
            Effect   = "Allow"
            Action   = ["xray:PutSpans", "xray:PutSpansForIndexing"]
            Resource = ["*"]
          },
        ],
        [for item in [
          {
            Sid      = "ReadTheAppSecret"
            Effect   = "Allow"
            Action   = ["secretsmanager:GetSecretValue"]
            Resource = [module.app_secrets.arns["app"]]
          },
        ] : item if anytrue([for name in names : local.lambda_domain_catalog[name].secrets])],
        [for item in [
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
        ] : item if contains(names, "admin")],
        [for item in [
          {
            Sid    = "SendTransactionalMail"
            Effect = "Allow"
            Action = ["ses:SendEmail"]
            Resource = [
              "arn:aws:ses:${var.aws_region}:${data.aws_caller_identity.current.account_id}:identity/*",
              "arn:aws:ses:${var.aws_region}:${data.aws_caller_identity.current.account_id}:configuration-set/${module.ses.configuration_set_name}",
            ]
          },
        ] : item if anytrue([for name in names : local.lambda_domain_catalog[name].ses])],
        [for item in [
          {
            Sid      = "ReadWriteAttachmentObjects"
            Effect   = "Allow"
            Action   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
            Resource = ["${module.attachments_bucket.bucket_arn}/*"]
          },
        ] : item if contains(names, "discussion")],
        [for item in [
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
        ] : item if contains(names, "discussion-purge-consumer")],
        [for item in [
          {
            Sid    = "ReadWriteOwnIconObjects"
            Effect = "Allow"
            Action = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:DeleteObjectVersion"]
            Resource = sort(distinct(flatten([
              for name in setintersection(names, keys(local.icon_object_prefixes)) : [
                for prefix in local.icon_object_prefixes[name] : "${module.attachments_bucket.bucket_arn}/${prefix}*"
              ]
            ])))
          },
          {
            Sid      = "ListOwnIconObjectVersions"
            Effect   = "Allow"
            Action   = ["s3:ListBucketVersions"]
            Resource = [module.attachments_bucket.bucket_arn]
            Condition = {
              StringLike = {
                "s3:prefix" = sort(distinct(flatten([
                  for name in setintersection(names, keys(local.icon_object_prefixes)) : [
                    for prefix in local.icon_object_prefixes[name] : "${prefix}*"
                  ]
                ])))
              }
            }
          },
        ] : item if length(setintersection(names, keys(local.icon_object_prefixes))) > 0],
        [for item in [
          {
            Sid      = "InvokeTheWorkspacesAgentsConsumer"
            Effect   = "Allow"
            Action   = ["lambda:InvokeFunction"]
            Resource = ["arn:aws:lambda:${var.aws_region}:${data.aws_caller_identity.current.account_id}:function:${local.prefix}-accounts:workspaces-agents"]
          },
        ] : item if contains(names, "integrations")],
        [for item in local.escalation_schedule_statements : item if length(setintersection(names, local.escalation_schedule_users)) > 0],
        [for item in [
          {
            Sid      = "ServeEveryIconObject"
            Effect   = "Allow"
            Action   = ["s3:GetObject"]
            Resource = ["${module.attachments_bucket.bucket_arn}/icons/*"]
          },
        ] : item if contains(names, "workspaces")],
        [for item in [
          {
            Sid      = "ReadWriteExportObjects"
            Effect   = "Allow"
            Action   = ["s3:GetObject", "s3:PutObject", "s3:AbortMultipartUpload"]
            Resource = ["${module.attachments_bucket.bucket_arn}/exports/*"]
          },
          {
            Sid      = "ListExportObjects"
            Effect   = "Allow"
            Action   = ["s3:ListBucket"]
            Resource = [module.attachments_bucket.bucket_arn]
            Condition = {
              StringLike = { "s3:prefix" = ["exports/*"] }
            }
          },
        ] : item if length(setintersection(names, local.workspace_export_object_users)) > 0],
        [for item in [
          {
            Sid      = "ReadWriteImportObjects"
            Effect   = "Allow"
            Action   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
            Resource = ["${module.attachments_bucket.bucket_arn}/imports/*"]
          },
          {
            Sid      = "ListImportObjects"
            Effect   = "Allow"
            Action   = ["s3:ListBucket"]
            Resource = [module.attachments_bucket.bucket_arn]
            Condition = {
              StringLike = { "s3:prefix" = ["imports/*"] }
            }
          },
        ] : item if length(setintersection(names, local.issue_import_object_users)) > 0],
        [for item in [
          {
            Sid      = "ReadAndClearInboundMail"
            Effect   = "Allow"
            Action   = ["s3:GetObject", "s3:DeleteObject"]
            Resource = [try("${module.email_intake_bucket[0].bucket_arn}/inbound/*", "")]
          },
        ] : item if contains(names, "integrations-email-consumer") && local.email_intake_enabled],
        [for item in [
          {
            Sid    = "ReadWriteWorkspaceAttachmentObjects"
            Effect = "Allow"
            Action = sort(distinct(concat(
              compact([length(setintersection(names, ["integrations", "workspaces-export-consumer"])) > 0 ? "s3:GetObject" : ""]),
              compact([length(setintersection(names, ["integrations", "integrations-email-consumer"])) > 0 ? "s3:PutObject" : ""]),
            )))
            Resource = ["${module.attachments_bucket.bucket_arn}/workspaces/*"]
          },
        ] : item if length(setintersection(names, ["integrations", "integrations-email-consumer", "workspaces-export-consumer"])) > 0],
        [for item in [
          {
            Sid      = "PostToRealtimeConnections"
            Effect   = "Allow"
            Action   = ["execute-api:ManageConnections"]
            Resource = [try("${aws_apigatewayv2_api.realtime[0].execution_arn}/${local.realtime_stage}/POST/@connections/*", "")]
          },
        ] : item if length(setintersection(names, ["integrations-stream-consumer", "integrations-realtime-consumer"])) > 0 && local.realtime_enabled],
        [for item in [
          {
            Sid      = "ReadTheStagingGatePublicKey"
            Effect   = "Allow"
            Action   = ["cloudfront:GetPublicKey"]
            Resource = ["*"]
          },
        ] : item if contains(names, "integrations-realtime-consumer") && local.staging_gate_enabled],
        [for item in [
          {
            Sid      = "SendToTheApplicationQueues"
            Effect   = "Allow"
            Action   = ["sqs:SendMessage", "sqs:GetQueueUrl", "sqs:GetQueueAttributes"]
            Resource = local.backend_send_queue_arns[role]
          },
        ] : item if length(local.backend_send_queue_arns[role]) > 0],
        [for item in [
          {
            Sid      = "ReceiveFromTheConsumedQueues"
            Effect   = "Allow"
            Action   = ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes"]
            Resource = local.backend_queue_source_arns[role]
          },
        ] : item if length(lookup(local.backend_queue_source_arns, role, [])) > 0],
        [for item in [
          {
            Sid      = "ReadTheConsumedStreams"
            Effect   = "Allow"
            Action   = ["dynamodb:DescribeStream", "dynamodb:GetRecords", "dynamodb:GetShardIterator", "dynamodb:ListStreams"]
            Resource = local.backend_stream_source_arns
          },
        ] : item if role == "worker" && length(local.backend_stream_source_arns) > 0],
        [for item in [
          {
            Sid      = "ParkFailedStreamRecords"
            Effect   = "Allow"
            Action   = ["sqs:SendMessage"]
            Resource = local.backend_stream_failure_arns
          },
        ] : item if role == "worker" && length(local.backend_stream_failure_arns) > 0],
        [for item in [
          {
            Sid      = "HoldBackRateLimitedGitHubEvents"
            Effect   = "Allow"
            Action   = ["sqs:ChangeMessageVisibility"]
            Resource = [one(module.github_events_queue[*].queue_arn)]
          },
        ] : item if local.github_queues_enabled && contains(names, "integrations-events-consumer")],
      )
    })
  }

  backend_send_queue_arns = {
    for role, names in local.backend_role_functions : role => sort(distinct(concat(
      [for item in [
        one(module.github_events_queue[*].queue_arn),
        one(module.webhook_dispatch_queue[*].queue_arn),
      ] : item if local.github_queues_enabled && length(setintersection(names, ["integrations", "integrations-events-consumer", "integrations-dispatch-consumer", "integrations-stream-consumer"])) > 0],
      [for item in [
        one(module.webhook_dispatch_queue[*].queue_arn),
      ] : item if local.github_queues_enabled && length(setintersection(names, ["views-notify-consumer", "discussion", "issues", "planning"])) > 0],
      [for stage in local.backend_team_purge_queue_stages[role] : module.team_purge_queue[stage].queue_arn],
      [for item in [
        one(module.workspace_export_queue[*].queue_arn),
      ] : item if local.workspace_export_enabled && length(setintersection(names, ["workspaces", "integrations"])) > 0],
      [for item in [
        one(module.issue_import_queue[*].queue_arn),
      ] : item if local.issue_import_enabled && length(setintersection(names, ["integrations", "integrations-import-consumer"])) > 0],
    )))
  }

  backend_role_policy_arns = {
    for role in keys(local.backend_role_functions) : role => merge(
      { runtime = aws_iam_policy.backend_runtime[role].arn },
      {
        for key, policy in local.backend_dynamodb_policies :
        trimprefix(key, "${role}-") => aws_iam_policy.backend_dynamodb[key].arn if policy.role == role
      },
    )
  }
}

resource "aws_iam_policy" "backend_runtime" {
  for_each = local.backend_runtime_policies

  name        = "${local.prefix}-backend-${each.key}-runtime"
  description = "Runtime grants of the ${each.key} role of the lambda-api backend, other than DynamoDB: secrets, mail, objects, queues and realtime posts, the union of the per-domain functions it replaces."
  policy      = each.value

  lifecycle {
    precondition {
      condition     = length(local.backend_role_forbidden_writes[each.key]) == 0
      error_message = "The ${each.key} role of the lambda-api backend runs integrations code (${join(", ", local.backend_role_integrations_functions[each.key])}) and would be granted write on ${join(", ", local.backend_role_forbidden_writes[each.key])}. Code that talks to outside services must not write accounts, membership or share links; route the write through a function whose role runs no integrations code instead (STUP-993, STUP-1208)."
    }
  }
}

resource "aws_iam_policy" "backend_dynamodb" {
  for_each = local.backend_dynamodb_policies

  name        = "${local.prefix}-backend-${each.key}"
  description = "DynamoDB grants of the ${each.value.role} role of the lambda-api backend, one chunk of tables so each policy stays under the managed policy size limit."

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = each.value.sid
        Effect   = "Allow"
        Action   = each.value.actions
        Resource = each.value.arns
      },
    ]
  })
}
