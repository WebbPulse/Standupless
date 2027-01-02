locals {
  github_queues_enabled = local.backend_enabled && var.github_queues_enabled
}

module "github_events_queue" {
  count = local.github_queues_enabled ? 1 : 0

  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/sqs-queue"
  version = "2.89.0"

  name = "${local.prefix}-github-events"

  visibility_timeout_seconds = 180
  consumer_timeout_seconds   = 29

  message_retention_seconds = 345600

  max_receive_count = 5

  tags = { Name = "${local.prefix}-github-events" }
}

module "webhook_dispatch_queue" {
  count = local.github_queues_enabled ? 1 : 0

  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/sqs-queue"
  version = "2.89.0"

  name = "${local.prefix}-webhook-dispatch"

  visibility_timeout_seconds = 180
  consumer_timeout_seconds   = 29

  message_retention_seconds = 345600

  max_receive_count = 5

  tags = { Name = "${local.prefix}-webhook-dispatch" }
}

resource "aws_iam_role_policy" "integrations_queues" {
  for_each = local.github_queues_enabled && local.image_functions_enabled ? toset([
    "integrations",
    "integrations-events-consumer",
    "integrations-dispatch-consumer",
    "integrations-stream-consumer",
  ]) : toset([])

  name = "${each.key}-queues"
  role = module.lambda_domain[each.key].role_id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "SendToTheIntegrationQueues"
        Effect = "Allow"
        Action = ["sqs:SendMessage", "sqs:GetQueueUrl", "sqs:GetQueueAttributes"]
        Resource = [
          module.github_events_queue[0].queue_arn,
          module.webhook_dispatch_queue[0].queue_arn,
        ]
      },
    ]
  })
}

resource "aws_iam_role_policy" "slack_events_dispatch_queue" {
  count = local.slack_events_routed ? 1 : 0

  name = "integrations-slack-events-dispatch-queue"
  role = module.lambda_domain["integrations-slack-events"].role_id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "SendSlackEventsToTheDispatchQueue"
        Effect   = "Allow"
        Action   = ["sqs:SendMessage", "sqs:GetQueueUrl", "sqs:GetQueueAttributes"]
        Resource = [module.webhook_dispatch_queue[0].queue_arn]
      },
    ]
  })
}

resource "aws_iam_role_policy" "github_events_rate_limit_hold" {
  count = local.github_queues_enabled && local.image_functions_enabled ? 1 : 0

  name = "integrations-events-consumer-rate-limit-hold"
  role = module.lambda_domain["integrations-events-consumer"].role_id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "HoldBackRateLimitedGitHubEvents"
        Effect   = "Allow"
        Action   = ["sqs:ChangeMessageVisibility"]
        Resource = [module.github_events_queue[0].queue_arn]
      },
    ]
  })
}

resource "aws_iam_role_policy" "views_notify_dispatch_queue" {
  count = local.github_queues_enabled && local.image_functions_enabled ? 1 : 0

  name = "views-notify-consumer-dispatch-queue"
  role = module.lambda_domain["views-notify-consumer"].role_id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "SendProjectUpdateDueAnnouncements"
        Effect   = "Allow"
        Action   = ["sqs:SendMessage", "sqs:GetQueueUrl", "sqs:GetQueueAttributes"]
        Resource = [module.webhook_dispatch_queue[0].queue_arn]
      },
    ]
  })
}

resource "aws_iam_role_policy" "cycle_announcement_dispatch_queue" {
  for_each = local.github_queues_enabled && local.image_functions_enabled ? toset(["discussion", "issues", "planning"]) : toset([])

  name = "${each.key}-dispatch-queue"
  role = module.lambda_domain[each.key].role_id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "SendCycleAnnouncements"
        Effect   = "Allow"
        Action   = ["sqs:SendMessage", "sqs:GetQueueUrl", "sqs:GetQueueAttributes"]
        Resource = [module.webhook_dispatch_queue[0].queue_arn]
      },
    ]
  })
}

locals {
  team_purge_enabled = local.backend_enabled && var.team_purge_enabled

  team_purge_stages = ["discussion", "integrations", "views", "planning", "issues", "teams", "workspaces"]

  team_purge_sends_to = {
    discussion   = ["integrations"]
    integrations = ["views"]
    views        = ["planning", "workspaces"]
    planning     = ["issues"]
    issues       = ["teams"]
    teams        = ["workspaces"]
    workspaces   = ["discussion", "views"]
  }

  team_purge_consumer_stages = { for stage in local.team_purge_stages : "${stage}-purge-consumer" => stage }

  team_purge_senders = local.team_purge_enabled ? merge(
    { teams = ["discussion"], integrations = ["discussion"], identity = ["workspaces"] },
    {
      for name, stage in local.team_purge_consumer_stages :
      name => concat([stage], local.team_purge_sends_to[stage])
    },
  ) : {}
}

module "team_purge_queue" {
  for_each = local.team_purge_enabled ? toset(local.team_purge_stages) : toset([])

  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/sqs-queue"
  version = "2.89.0"

  name = "${local.prefix}-team-purge-${each.key}"

  visibility_timeout_seconds = 180
  consumer_timeout_seconds   = 29

  message_retention_seconds = 345600

  max_receive_count = 5

  tags = { Name = "${local.prefix}-team-purge-${each.key}" }
}

resource "aws_iam_role_policy" "team_purge_queues" {
  for_each = local.image_functions_enabled ? local.team_purge_senders : {}

  name = "${each.key}-team-purge-queues"
  role = module.lambda_domain[each.key].role_id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "SendToTheTeamPurgeQueues"
        Effect   = "Allow"
        Action   = ["sqs:SendMessage", "sqs:GetQueueUrl", "sqs:GetQueueAttributes"]
        Resource = [for stage in each.value : module.team_purge_queue[stage].queue_arn]
      },
    ]
  })
}

resource "aws_iam_role" "team_purge_sweep_schedule" {
  count = local.team_purge_enabled ? 1 : 0

  name = "${local.prefix}-team-purge-sweep-schedule"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect    = "Allow"
        Principal = { Service = "scheduler.amazonaws.com" }
        Action    = "sts:AssumeRole"
        Condition = { StringEquals = { "aws:SourceAccount" = data.aws_caller_identity.current.account_id } }
      },
    ]
  })
}

resource "aws_iam_role_policy" "team_purge_sweep_schedule" {
  count = local.team_purge_enabled ? 1 : 0

  name = "${local.prefix}-team-purge-sweep-schedule"
  role = aws_iam_role.team_purge_sweep_schedule[0].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "SendTheSweepToTheWorkspacesStage"
        Effect   = "Allow"
        Action   = ["sqs:SendMessage"]
        Resource = [module.team_purge_queue["workspaces"].queue_arn]
      },
    ]
  })
}

resource "aws_scheduler_schedule" "team_purge_sweep" {
  count = local.team_purge_enabled ? 1 : 0

  name        = "${local.prefix}-team-purge-sweep"
  description = "Hourly sweep that starts every due workspace purge and every deleted account purge not yet finished."

  schedule_expression = "rate(1 hour)"

  flexible_time_window {
    mode = "OFF"
  }

  target {
    arn      = module.team_purge_queue["workspaces"].queue_arn
    role_arn = aws_iam_role.team_purge_sweep_schedule[0].arn
    input = jsonencode({
      name    = "team.purge"
      payload = { kind = "sweep", stage = "workspaces" }
    })
  }
}

locals {
  workspace_export_enabled = local.backend_enabled && var.workspace_export_enabled
}

module "workspace_export_queue" {
  count = local.workspace_export_enabled ? 1 : 0

  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/sqs-queue"
  version = "2.89.0"

  name = "${local.prefix}-workspace-export"

  visibility_timeout_seconds = 5400
  consumer_timeout_seconds   = 900

  message_retention_seconds = 345600

  max_receive_count = 3

  tags = { Name = "${local.prefix}-workspace-export" }
}

resource "aws_iam_role_policy" "workspace_export_queue" {
  for_each = local.workspace_export_enabled && local.image_functions_enabled ? toset(["workspaces", "integrations"]) : toset([])

  name = "${each.key}-workspace-export-queue"
  role = module.lambda_domain[each.key].role_id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "SendToTheWorkspaceExportQueue"
        Effect   = "Allow"
        Action   = ["sqs:SendMessage", "sqs:GetQueueUrl", "sqs:GetQueueAttributes"]
        Resource = [module.workspace_export_queue[0].queue_arn]
      },
    ]
  })
}

locals {
  issue_import_enabled = local.backend_enabled && var.issue_import_enabled
}

module "issue_import_queue" {
  count = local.issue_import_enabled ? 1 : 0

  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/sqs-queue"
  version = "2.89.0"

  name = "${local.prefix}-issue-import"

  visibility_timeout_seconds = 1800
  consumer_timeout_seconds   = 300

  message_retention_seconds = 345600

  max_receive_count = 5

  tags = { Name = "${local.prefix}-issue-import" }
}

resource "aws_iam_role_policy" "issue_import_queue" {
  for_each = local.issue_import_enabled && local.image_functions_enabled ? toset(["integrations", "integrations-import-consumer"]) : toset([])

  name = "${each.key}-issue-import-queue"
  role = module.lambda_domain[each.key].role_id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "SendToTheIssueImportQueue"
        Effect   = "Allow"
        Action   = ["sqs:SendMessage", "sqs:GetQueueUrl", "sqs:GetQueueAttributes"]
        Resource = [module.issue_import_queue[0].queue_arn]
      },
    ]
  })
}

locals {
  email_intake_enabled = local.backend_enabled && local.custom_domain && var.email_intake_enabled
}

# The queue S3 notifies when SES stores an inbound message.
#
# One message per stored object. The consumer is idempotent on the Message-ID, so
# a redelivery after a timeout files nothing twice, and a message that keeps
# failing parks in the dead-letter queue while its raw object ages out of the
# bucket on the bucket's own expiry.
module "email_intake_queue" {
  count = local.email_intake_enabled ? 1 : 0

  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/sqs-queue"
  version = "2.89.0"

  name = "${local.prefix}-email-intake"

  visibility_timeout_seconds = 720
  consumer_timeout_seconds   = 120

  message_retention_seconds = 259200

  max_receive_count = 5

  tags = { Name = "${local.prefix}-email-intake" }
}

resource "aws_sqs_queue_policy" "email_intake" {
  count = local.email_intake_enabled ? 1 : 0

  queue_url = module.email_intake_queue[0].queue_url

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "ReceiveInboundMailNotifications"
        Effect    = "Allow"
        Principal = { Service = "s3.amazonaws.com" }
        Action    = ["sqs:SendMessage"]
        Resource  = module.email_intake_queue[0].queue_arn
        Condition = {
          ArnEquals    = { "aws:SourceArn" = module.email_intake_bucket[0].bucket_arn }
          StringEquals = { "aws:SourceAccount" = data.aws_caller_identity.current.account_id }
        }
      },
    ]
  })
}

module "upload_sweep_queue" {
  count = local.backend_enabled ? 1 : 0

  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/sqs-queue"
  version = "2.89.0"

  name = "${local.prefix}-upload-sweep"

  visibility_timeout_seconds = 5400
  consumer_timeout_seconds   = 900

  message_retention_seconds = 345600

  max_receive_count = 3

  tags = { Name = "${local.prefix}-upload-sweep" }
}

resource "aws_iam_role_policy" "upload_sweep_queue" {
  count = local.backend_enabled && local.image_functions_enabled ? 1 : 0

  name = "discussion-sweep-consumer-upload-sweep-queue"
  role = module.lambda_domain["discussion-sweep-consumer"].role_id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "SendTheNextSweepPass"
        Effect   = "Allow"
        Action   = ["sqs:SendMessage"]
        Resource = [module.upload_sweep_queue[0].queue_arn]
      },
    ]
  })
}

resource "aws_iam_role" "upload_sweep_schedule" {
  count = local.backend_enabled ? 1 : 0

  name = "${local.prefix}-upload-sweep-schedule"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect    = "Allow"
        Principal = { Service = "scheduler.amazonaws.com" }
        Action    = "sts:AssumeRole"
        Condition = { StringEquals = { "aws:SourceAccount" = data.aws_caller_identity.current.account_id } }
      },
    ]
  })
}

resource "aws_iam_role_policy" "upload_sweep_schedule" {
  count = local.backend_enabled ? 1 : 0

  name = "${local.prefix}-upload-sweep-schedule"
  role = aws_iam_role.upload_sweep_schedule[0].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "StartTheUploadSweep"
        Effect   = "Allow"
        Action   = ["sqs:SendMessage"]
        Resource = [module.upload_sweep_queue[0].queue_arn]
      },
    ]
  })
}

resource "aws_scheduler_schedule" "upload_sweep" {
  count = local.backend_enabled ? 1 : 0

  name        = "${local.prefix}-upload-sweep"
  description = "Daily report of attachment objects no row names. It deletes nothing."

  schedule_expression = "cron(20 9 * * ? *)"

  flexible_time_window {
    mode = "OFF"
  }

  target {
    arn      = module.upload_sweep_queue[0].queue_arn
    role_arn = aws_iam_role.upload_sweep_schedule[0].arn
    input = jsonencode({
      name    = "attachments.sweep"
      payload = {}
    })
  }
}
