locals {
  realtime_enabled = local.backend_enabled

  realtime_stage = var.environment

  realtime_custom_domain = local.realtime_enabled && local.custom_domain

  realtime_host = "realtime.${local.domain_name}"

  realtime_management_url = !local.realtime_enabled ? "" : local.realtime_custom_domain ? "https://${local.realtime_host}" : "https://${aws_apigatewayv2_api.realtime[0].id}.execute-api.${var.aws_region}.amazonaws.com/${local.realtime_stage}"

  realtime_two_way_routes = ["heartbeat", "presence"]

  realtime_routes = local.realtime_enabled ? toset(["$connect", "$disconnect", "heartbeat", "presence", "presence_leave"]) : toset([])

  realtime_worker_alias = "integrations-realtime"

  realtime_target_arn = local.realtime_enabled ? module.backend[0].workers.events.extra_alias_arns[local.realtime_worker_alias] : null

  realtime_target_invoke_arn = local.realtime_enabled ? "arn:aws:apigateway:${var.aws_region}:lambda:path/2015-03-31/functions/${local.realtime_target_arn}/invocations" : null
}

resource "aws_apigatewayv2_api" "realtime" {
  count = local.realtime_enabled ? 1 : 0

  name                       = "${local.prefix}-realtime"
  description                = "Standupless ${var.environment} change notices over WebSocket"
  protocol_type              = "WEBSOCKET"
  route_selection_expression = "$request.body.action"

  disable_execute_api_endpoint = local.realtime_custom_domain
}

resource "aws_apigatewayv2_integration" "realtime" {
  count = local.realtime_enabled ? 1 : 0

  api_id                    = aws_apigatewayv2_api.realtime[0].id
  integration_type          = "AWS_PROXY"
  integration_method        = "POST"
  integration_uri           = local.realtime_target_invoke_arn
  content_handling_strategy = "CONVERT_TO_TEXT"
  passthrough_behavior      = "WHEN_NO_MATCH"
  timeout_milliseconds      = 29000

  depends_on = [aws_lambda_permission.realtime]
}

resource "aws_apigatewayv2_route" "realtime" {
  for_each = local.realtime_routes

  api_id                              = aws_apigatewayv2_api.realtime[0].id
  route_key                           = each.key
  target                              = "integrations/${aws_apigatewayv2_integration.realtime[0].id}"
  route_response_selection_expression = contains(local.realtime_two_way_routes, each.key) ? "$default" : null
}

resource "aws_apigatewayv2_route_response" "realtime_heartbeat" {
  count = local.realtime_enabled ? 1 : 0

  api_id             = aws_apigatewayv2_api.realtime[0].id
  route_id           = aws_apigatewayv2_route.realtime["heartbeat"].id
  route_response_key = "$default"
}

resource "aws_apigatewayv2_route_response" "realtime_presence" {
  count = local.realtime_enabled ? 1 : 0

  api_id             = aws_apigatewayv2_api.realtime[0].id
  route_id           = aws_apigatewayv2_route.realtime["presence"].id
  route_response_key = "$default"
}

resource "aws_apigatewayv2_stage" "realtime" {
  count = local.realtime_enabled ? 1 : 0

  api_id      = aws_apigatewayv2_api.realtime[0].id
  name        = local.realtime_stage
  auto_deploy = true

  default_route_settings {
    throttling_burst_limit = var.realtime_throttle_burst_limit
    throttling_rate_limit  = var.realtime_throttle_rate_limit
  }

  depends_on = [aws_apigatewayv2_route.realtime]
}

resource "aws_lambda_permission" "realtime" {
  count = local.realtime_enabled ? 1 : 0

  statement_id  = "AllowRealtimeWebSocketInvoke"
  action        = "lambda:InvokeFunction"
  function_name = module.backend[0].workers.events.function_name
  qualifier     = local.realtime_worker_alias
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.realtime[0].execution_arn}/*/*"

  lifecycle {
    create_before_destroy = true
  }
}

module "realtime_certificate" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/acm-certificate"
  version = "2.110.0"

  providers = {
    aws         = aws
    aws.records = aws
  }

  enabled     = local.realtime_custom_domain
  domain_name = local.realtime_host
  zone_id     = module.staging_dns.zone_id

  depends_on = [module.staging_dns]
}

resource "aws_apigatewayv2_domain_name" "realtime" {
  count = local.realtime_custom_domain ? 1 : 0

  domain_name = local.realtime_host

  domain_name_configuration {
    certificate_arn = module.realtime_certificate.certificate_arn
    endpoint_type   = "REGIONAL"
    security_policy = "TLS_1_2"
  }

  tags = { Name = "${local.prefix}-realtime-domain" }
}

resource "aws_apigatewayv2_api_mapping" "realtime" {
  count = local.realtime_custom_domain ? 1 : 0

  api_id      = aws_apigatewayv2_api.realtime[0].id
  domain_name = aws_apigatewayv2_domain_name.realtime[0].id
  stage       = aws_apigatewayv2_stage.realtime[0].id
}

resource "aws_route53_record" "realtime" {
  count = local.realtime_custom_domain ? 1 : 0

  zone_id = module.staging_dns.zone_id
  name    = local.realtime_host
  type    = "A"

  alias {
    name                   = aws_apigatewayv2_domain_name.realtime[0].domain_name_configuration[0].target_domain_name
    zone_id                = aws_apigatewayv2_domain_name.realtime[0].domain_name_configuration[0].hosted_zone_id
    evaluate_target_health = false
  }
}
