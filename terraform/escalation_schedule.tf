locals {
  escalation_schedule_enabled = local.backend_enabled

  escalation_schedule_group = "${local.prefix}-escalation"

  escalation_schedule_consumer = "teams-escalation-consumer"

  escalation_schedule_users = ["teams", local.escalation_schedule_consumer]

  escalation_schedule_target_alias = trimsuffix(local.escalation_schedule_consumer, "-consumer")

  escalation_schedule_target_arns = concat(
    local.backend_enabled ? [module.backend[0].workers["events"].extra_alias_arns[local.escalation_schedule_target_alias]] : [],
    local.image_functions_enabled ? [module.lambda_domain[local.escalation_schedule_consumer].function_arn] : [],
  )

  escalation_schedule_arn_pattern = "arn:aws:scheduler:${var.aws_region}:${data.aws_caller_identity.current.account_id}:schedule/${local.escalation_schedule_group}/*"

  escalation_schedule_role_arn = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/${local.prefix}-escalation-scheduler"

  escalation_schedule_environment = {
    ESCALATION_SCHEDULE_ROLE_ARN = local.escalation_schedule_role_arn
  }

  escalation_schedule_statements = [
    {
      Sid      = "ManageEscalationSchedules"
      Effect   = "Allow"
      Action   = ["scheduler:CreateSchedule", "scheduler:DeleteSchedule"]
      Resource = [local.escalation_schedule_arn_pattern]
    },
    {
      Sid      = "PassTheEscalationSchedulerRole"
      Effect   = "Allow"
      Action   = ["iam:PassRole"]
      Resource = [local.escalation_schedule_role_arn]
      Condition = {
        StringEquals = { "iam:PassedToService" = "scheduler.amazonaws.com" }
      }
    },
  ]
}

resource "aws_scheduler_schedule_group" "escalation" {
  count = local.escalation_schedule_enabled ? 1 : 0

  name = local.escalation_schedule_group

  tags = { Name = local.escalation_schedule_group }
}

resource "aws_iam_role" "escalation_scheduler" {
  count = local.escalation_schedule_enabled ? 1 : 0

  name = "${local.prefix}-escalation-scheduler"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect    = "Allow"
        Principal = { Service = "scheduler.amazonaws.com" }
        Action    = "sts:AssumeRole"
        Condition = {
          StringEquals = { "aws:SourceAccount" = data.aws_caller_identity.current.account_id }
        }
      },
    ]
  })

  tags = { Name = "${local.prefix}-escalation-scheduler" }
}

resource "aws_iam_role_policy" "escalation_scheduler" {
  count = local.escalation_schedule_enabled ? 1 : 0

  name = "invoke-teams-escalation-consumer"
  role = aws_iam_role.escalation_scheduler[0].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "InvokeTheTeamsEscalationConsumer"
        Effect   = "Allow"
        Action   = "lambda:InvokeFunction"
        Resource = local.escalation_schedule_target_arns
      },
    ]
  })
}

resource "aws_iam_role_policy" "escalation_schedules" {
  for_each = local.escalation_schedule_enabled && local.image_functions_enabled ? toset(local.escalation_schedule_users) : toset([])

  name = "${each.key}-escalation-schedules"
  role = module.lambda_domain[each.key].role_id

  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = local.escalation_schedule_statements
  })
}
