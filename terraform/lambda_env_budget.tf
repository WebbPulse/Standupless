locals {
  lambda_api_adapter_environment = {
    AWS_LAMBDA_EXEC_WRAPPER      = "/opt/bootstrap"
    AWS_LWA_PORT                 = "8080"
    AWS_LWA_READINESS_CHECK_PATH = "/health"
  }

  lambda_consumer_adapter_environment = {
    AWS_LWA_PASS_THROUGH_PATH = "/events"
    APP_EVENTS_PATH           = "/events"
  }
}

module "lambda_env_budget" {
  source = "./lambda_env_budget"

  environments = merge(
    { for name in keys(local.lambda_domains) : name => merge(local.lambda_domain_environment[name], local.lambda_consumer_adapter_environment) },
    local.backend_enabled ? {
      "backend-api"          = merge(local.lambda_api_adapter_environment, local.backend_environment.api)
      "backend-events"       = merge(local.backend_environment.api, local.backend_environment.events)
      "backend-jobs"         = merge(local.backend_environment.api, local.backend_environment.jobs)
      "backend-accounts"     = local.backend_environment.accounts
      "backend-integrations" = merge(local.lambda_api_adapter_environment, local.backend_environment.integrations)
    } : {},
  )
}
