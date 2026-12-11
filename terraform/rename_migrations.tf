moved {
  from = module.api.aws_apigatewayv2_integration.this["projects"]
  to   = module.api.aws_apigatewayv2_integration.this["teams"]
}

removed {
  from = aws_s3_object.backend_bootstrap

  lifecycle {
    destroy = false
  }
}
