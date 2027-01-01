locals {
  backend_enabled = true

  backend_artifact_bucket = "webbpulse-lambda-artifacts-${data.aws_caller_identity.current.account_id}-${var.aws_region}"

  backend_artifact_prefix = "lambda/standupless-api"

  backend_worker_artifact_prefix = "lambda/standupless-worker"

  backend_worker_handler = "app.lambda_worker.handler"

  backend_worker_alias_overrides = {
    issues = "issues-rollup"
  }

  backend_job_functions = ["workspaces-export-consumer", "integrations-import-consumer"]

  backend_worker_functions = {
    events   = [for name in local.backend_role_functions.worker : name if !contains(local.backend_job_functions, name)]
    jobs     = [for name in local.backend_role_functions.worker : name if contains(local.backend_job_functions, name)]
    accounts = local.backend_role_functions.accounts
  }

  backend_environment = {
    api          = merge([for name in local.backend_role_functions.api : local.lambda_domain_environment[name]]...)
    events       = merge([for name in local.backend_worker_functions.events : local.lambda_domain_environment[name]]...)
    jobs         = merge([for name in local.backend_worker_functions.jobs : local.lambda_domain_environment[name]]...)
    accounts     = merge([for name in local.backend_worker_functions.accounts : local.lambda_domain_environment[name]]...)
    integrations = merge([for name in local.backend_role_functions.integrations : local.lambda_domain_environment[name]]...)
  }

  backend_worker_aliases = {
    for worker, names in local.backend_worker_functions : worker => sort([
      for name in names : lookup(local.backend_worker_alias_overrides, name, trimsuffix(name, "-consumer"))
    ])
  }

  backend_queue_consumers = [
    "integrations-events-consumer",
    "integrations-dispatch-consumer",
    "integrations-email-consumer",
    "integrations-import-consumer",
    "workspaces-export-consumer",
  ]

  backend_queue_source_arns = {
    for role in ["worker", "accounts"] : role => local.backend_enabled ? sort(distinct(flatten([
      for name in local.backend_queue_consumers : [for source in values(lookup(local.lambda_domain_sqs_sources, name, {})) : source.queue_arn]
      if contains(local.backend_role_functions[role], name)
    ]))) : []
  }

  backend_stream_consumers = [
    "issues",
    "planning-rollup-consumer",
    "views-notify-consumer",
    "views-search-consumer",
    "integrations-stream-consumer",
  ]

  backend_stream_source_arns = local.backend_enabled ? sort(distinct(flatten([
    for name in local.backend_stream_consumers : [for source in values(lookup(local.lambda_domain_stream_sources, name, {})) : source.stream_arn]
  ]))) : []

  backend_stream_failure_arns = local.backend_enabled ? [
    for name in sort(local.backend_stream_consumers) : aws_sqs_queue.stream_failures[name].arn if contains(local.stream_consumers, name)
  ] : []

  backend_event_source_targets = local.backend_enabled ? merge([
    for worker, names in local.backend_worker_functions : {
      for name in names : name => module.backend[0].workers[worker].extra_alias_arns[lookup(local.backend_worker_alias_overrides, name, trimsuffix(name, "-consumer"))]
      if contains(concat(local.backend_queue_consumers, local.backend_stream_consumers), name)
    }
  ]...) : {}
}

module "backend" {
  count = local.backend_enabled ? 1 : 0

  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/lambda-api"
  version = "2.112.0"

  name        = local.prefix
  description = "Standupless ${var.environment} API, every HTTP domain in one function behind the Lambda Web Adapter"

  artifact = {
    s3_bucket = local.backend_artifact_bucket
    s3_key    = "${local.backend_artifact_prefix}/bootstrap.zip"
  }

  code_delivery     = "ci"
  bootstrap_package = "placeholder"

  deploy_artifact_s3_prefix = local.backend_artifact_prefix

  memory_size = 1024
  timeout     = 29

  environment_variables = local.backend_environment.api

  lambda_permission_statement_id = "AllowHttpApiInvokeBackendLive"

  workers = {
    events = {
      handler               = local.backend_worker_handler
      timeout               = 150
      description           = "Standupless ${var.environment} stream, queue and scheduled consumers"
      environment_variables = local.backend_environment.events
      extra_aliases         = local.backend_worker_aliases.events
    }
    jobs = {
      handler                = local.backend_worker_handler
      timeout                = 900
      ephemeral_storage_size = 2048
      description            = "Standupless ${var.environment} workspace export and issue import"
      environment_variables  = local.backend_environment.jobs
      extra_aliases          = local.backend_worker_aliases.jobs
    }
    accounts = {
      handler                 = local.backend_worker_handler
      timeout                 = 150
      description             = "Standupless ${var.environment} consumers that write accounts, memberships and share tokens: MCP agent changes and the team purge stages"
      inherit_api_environment = false
      environment_variables   = local.backend_environment.accounts
      extra_aliases           = local.backend_worker_aliases.accounts
      role = {
        additional_policy_arns = local.backend_role_policy_arns.accounts
      }
    }
    integrations = {
      function_name           = "${local.prefix}-integrations-http"
      handler                 = "run_integrations.sh"
      web_adapter             = true
      timeout                 = 29
      description             = "Standupless ${var.environment} integrations HTTP routes, Slack events included"
      inherit_api_environment = false
      environment_variables   = local.backend_environment.integrations
      role = {
        additional_policy_arns = local.backend_role_policy_arns.integrations
      }
    }
  }

  api_role = {
    additional_policy_arns = local.backend_role_policy_arns.api
  }

  worker_role = {
    additional_policy_arns = local.backend_role_policy_arns.worker
  }

  tracing_mode          = "Active"
  log_format            = "JSON"
  application_log_level = "INFO"
  system_log_level      = "INFO"
  log_retention_days    = 14

  tags = { Name = "${local.prefix}-backend" }
}
