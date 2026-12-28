locals {
  stream_consumers = toset([for name, sources in local.lambda_domain_stream_sources : name if length(sources) > 0])
}

resource "aws_sqs_queue" "stream_failures" {
  for_each = local.stream_consumers

  name = "${local.prefix}-${each.key}-stream-dlq"

  message_retention_seconds = 1209600
  sqs_managed_sse_enabled   = true

  tags = { Name = "${local.prefix}-${each.key}-stream-dlq" }
}

data "aws_iam_policy_document" "stream_failures" {
  for_each = local.stream_consumers

  statement {
    sid       = "ParkFailedStreamRecords"
    effect    = "Allow"
    actions   = ["sqs:SendMessage"]
    resources = [aws_sqs_queue.stream_failures[each.key].arn]

    principals {
      type        = "AWS"
      identifiers = [module.lambda_domain[each.key].role_arn]
    }
  }

  statement {
    sid       = "DenyUnencryptedTransport"
    effect    = "Deny"
    actions   = ["sqs:*"]
    resources = [aws_sqs_queue.stream_failures[each.key].arn]

    principals {
      type        = "*"
      identifiers = ["*"]
    }

    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}

resource "aws_sqs_queue_policy" "stream_failures" {
  for_each = local.stream_consumers

  queue_url = aws_sqs_queue.stream_failures[each.key].id
  policy    = data.aws_iam_policy_document.stream_failures[each.key].json
}

resource "aws_cloudwatch_metric_alarm" "stream_failures" {
  for_each = local.production_alarms ? local.stream_consumers : toset([])

  alarm_name          = "${local.prefix}-${each.key}-stream-dlq-depth"
  alarm_description   = "${each.key} gave up on DynamoDB stream records. Each message names the stream, shard and sequence numbers, not the row, and the stream itself keeps a record for 24 hours, so read and replay them the same day."
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [module.alarms.sns_topic_arn]
  ok_actions          = [module.alarms.sns_topic_arn]

  dimensions = {
    QueueName = aws_sqs_queue.stream_failures[each.key].name
  }

  tags = { Name = "${local.prefix}-${each.key}-stream-dlq-depth" }
}
