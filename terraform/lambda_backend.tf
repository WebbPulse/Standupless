locals {
  backend_enabled = local.domain_functions_enabled

  backend_artifact_bucket = "webbpulse-lambda-artifacts-${data.aws_caller_identity.current.account_id}-${var.aws_region}"

  backend_artifact_prefix = "lambda/standupless-api"

  backend_worker_artifact_prefix = "lambda/standupless-worker"

  backend_worker_handler = "app.lambda_worker.handler"

  backend_worker_alias_overrides = {
    issues = "issues-rollup"
  }

  backend_job_functions = ["workspaces-export-consumer", "integrations-import-consumer"]

  backend_deferred_functions = sort(keys(local.team_purge_functions))

  backend_worker_functions = {
    events = [for name in local.backend_role_functions.worker : name if !contains(concat(local.backend_job_functions, local.backend_deferred_functions), name)]
    jobs   = [for name in local.backend_role_functions.worker : name if contains(local.backend_job_functions, name)]
  }

  backend_environment = {
    api    = merge([for name in local.backend_role_functions.api : local.lambda_domain_environment[name]]...)
    events = merge([for name in local.backend_worker_functions.events : local.lambda_domain_environment[name]]...)
    jobs   = merge([for name in local.backend_worker_functions.jobs : local.lambda_domain_environment[name]]...)
  }

  backend_worker_aliases = {
    for worker, names in local.backend_worker_functions : worker => sort([
      for name in names : lookup(local.backend_worker_alias_overrides, name, trimsuffix(name, "-consumer"))
    ])
  }
}

data "archive_file" "backend_bootstrap" {
  count = local.backend_enabled ? 1 : 0

  type             = "zip"
  output_path      = "${path.module}/.terraform/standupless-backend-bootstrap.zip"
  output_file_mode = "0755"

  source {
    filename = "run.sh"
    content  = "#!/bin/sh\nexec python3 -m http.server \"$${AWS_LWA_PORT:-8080}\" --bind 127.0.0.1\n"
  }
}

resource "aws_s3_object" "backend_bootstrap" {
  count = local.backend_enabled ? 1 : 0

  bucket      = local.backend_artifact_bucket
  key         = "${local.backend_artifact_prefix}/bootstrap.zip"
  source      = data.archive_file.backend_bootstrap[0].output_path
  source_hash = data.archive_file.backend_bootstrap[0].output_base64sha256

  lifecycle {
    ignore_changes = [source, source_hash]
  }
}

module "backend" {
  count = local.backend_enabled ? 1 : 0

  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/lambda-api"
  version = "~> 2.46"

  name        = local.prefix
  description = "Standupless ${var.environment} API, every HTTP domain in one function behind the Lambda Web Adapter"

  artifact = {
    s3_bucket         = aws_s3_object.backend_bootstrap[0].bucket
    s3_key            = aws_s3_object.backend_bootstrap[0].key
    s3_object_version = aws_s3_object.backend_bootstrap[0].version_id
    source_code_hash  = data.archive_file.backend_bootstrap[0].output_base64sha256
  }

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

resource "aws_iam_role_policy" "backend_deploy" {
  count = local.backend_enabled ? 1 : 0

  name = "lambda-api-backend-deploy"
  role = module.github_actions_role.role_name
  policy = jsonencode(merge(jsondecode(module.backend[0].deploy_policy_json), {
    Statement = concat(jsondecode(module.backend[0].deploy_policy_json).Statement, [
      {
        Sid      = "ReadWorkerArtifacts"
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:GetObjectVersion"]
        Resource = "arn:aws:s3:::${local.backend_artifact_bucket}/${local.backend_worker_artifact_prefix}/*"
      },
    ])
  }))
}
