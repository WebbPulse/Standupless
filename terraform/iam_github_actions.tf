data "aws_kms_alias" "ssm" {
  name = "alias/aws/ssm"
}

locals {
  artifacts_account_id = "432410731887"

  codeartifact_domain = "webbpulse"

  codeartifact_domain_arn = "arn:aws:codeartifact:${var.aws_region}:${local.artifacts_account_id}:domain/${local.codeartifact_domain}"

  codeartifact_repository_arns = [
    for repository in ["npm", "npm-store", "pypi-store", "python", "shared"] :
    "arn:aws:codeartifact:${var.aws_region}:${local.artifacts_account_id}:repository/${local.codeartifact_domain}/${repository}"
  ]

  codeartifact_package_arns = [
    for repository in ["npm", "npm-store", "pypi-store", "python", "shared"] :
    "arn:aws:codeartifact:${var.aws_region}:${local.artifacts_account_id}:package/${local.codeartifact_domain}/${repository}/*"
  ]

  shared_base_image_repository_arn = "arn:aws:ecr:us-west-2:${local.artifacts_account_id}:repository/webbpulse/python-lambda-base"

  lambda_domain_function_arns = [
    for domain in sort(keys(local.lambda_domains)) :
    "arn:aws:lambda:${var.aws_region}:${data.aws_caller_identity.current.account_id}:function:${local.prefix}-${domain}"
  ]

  lambda_artifact_bucket_arn = "arn:aws:s3:::webbpulse-lambda-artifacts-${data.aws_caller_identity.current.account_id}-${var.aws_region}"

  lambda_artifact_policy_statements = [
    {
      sid       = "LambdaArtifactList"
      actions   = ["s3:ListBucket"]
      resources = [local.lambda_artifact_bucket_arn]
    },
    {
      sid       = "LambdaArtifactReadWrite"
      actions   = ["s3:GetObject", "s3:GetObjectVersion", "s3:PutObject"]
      resources = ["${local.lambda_artifact_bucket_arn}/lambda/*"]
    },
  ]

  lambda_probe_policy_statements = [
    {
      sid       = "LambdaProbeDomainFunctions"
      actions   = ["lambda:GetFunctionConfiguration"]
      resources = ["arn:aws:lambda:${var.aws_region}:${data.aws_caller_identity.current.account_id}:function:${local.prefix}-*"]
    },
  ]

  codeartifact_read_policy_statements = [
    {
      sid       = "CodeArtifactToken"
      actions   = ["codeartifact:GetAuthorizationToken"]
      resources = [local.codeartifact_domain_arn]
    },
    {
      sid = "CodeArtifactRead"
      actions = [
        "codeartifact:DescribePackageVersion",
        "codeartifact:DescribeRepository",
        "codeartifact:GetPackageVersionAsset",
        "codeartifact:GetPackageVersionReadme",
        "codeartifact:GetRepositoryEndpoint",
        "codeartifact:ListPackageVersionAssets",
        "codeartifact:ListPackageVersionDependencies",
        "codeartifact:ListPackageVersions",
        "codeartifact:ListPackages",
        "codeartifact:ReadFromRepository",
      ]
      resources = concat(local.codeartifact_repository_arns, local.codeartifact_package_arns)
    },
    {
      sid       = "CodeArtifactBearerToken"
      actions   = ["sts:GetServiceBearerToken"]
      resources = ["*"]
      condition = {
        StringEquals = {
          "sts:AWSServiceName" = ["codeartifact.amazonaws.com"]
        }
      }
    },
  ]

  gate_policy_statements = [
    for statement in [
      {
        sid     = "GateParameterRead"
        actions = ["ssm:GetParameter"]
        resources = [
          one(module.staging_access_gate[*].origin_verify_ssm_parameter_arn),
          one(module.staging_access_gate[*].signing_key_ssm_parameter_arn),
        ]
      },
      {
        sid       = "E2EDecryptGateParameter"
        actions   = ["kms:Decrypt"]
        resources = [data.aws_kms_alias.ssm.target_key_arn]
        condition = {
          StringEquals = {
            "kms:ViaService" = ["ssm.${var.aws_region}.amazonaws.com"]
          }
        }
      },
    ] : statement if local.staging_gate_enabled
  ]

  e2e_signing_policy_statements = [
    for statement in [
      {
        sid       = "E2EMintStagingIdentityToken"
        actions   = ["kms:Sign", "kms:GetPublicKey"]
        resources = local.identity_signing_key_arns
      },
    ] : statement if var.environment == "staging"
  ]

  lambda_zip_deploy_function_arns = local.backend_enabled ? [
    for name in concat([module.backend[0].function_name], [for worker in values(module.backend[0].workers) : worker.function_name]) :
    "arn:aws:lambda:${var.aws_region}:${data.aws_caller_identity.current.account_id}:function:${name}"
  ] : []

  lambda_zip_deploy_policy_statements = [
    for statement in [
      {
        sid = "LambdaZipDeploy"
        actions = [
          "lambda:GetFunction",
          "lambda:GetFunctionConfiguration",
          "lambda:UpdateFunctionCode",
          "lambda:PublishVersion",
          "lambda:GetAlias",
          "lambda:UpdateAlias",
        ]
        resources = flatten([for arn in local.lambda_zip_deploy_function_arns : [arn, "${arn}:*"]])
      },
    ] : statement if local.backend_enabled
  ]

  deploy_artifact_policy_statements = concat(
    local.codeartifact_read_policy_statements,
    local.lambda_artifact_policy_statements,
    local.lambda_zip_deploy_policy_statements,
  )
}

module "github_actions_role" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/github-actions-role"
  version = "~> 2.51"

  role_name = "${local.prefix}-github-actions-deploy"
  subjects  = ["repo:WebbPulse@185014056/Standupless@1375434030:environment:${var.environment}"]

  policy_statements = concat(
    local.lambda_probe_policy_statements,
    [
      {
        actions   = ["logs:FilterLogEvents"]
        resources = ["arn:aws:logs:${data.aws_region.current.region}:${data.aws_caller_identity.current.account_id}:log-group:/aws/apigateway/${local.prefix}-api:*"]
      },
      {
        sid     = "E2EReadGatewayRoutes"
        actions = ["apigateway:GET"]
        resources = [
          "arn:aws:apigateway:${var.aws_region}::/apis/${module.api.api_id}",
          "arn:aws:apigateway:${var.aws_region}::/apis/${module.api.api_id}/*",
        ]
      },
    ],
    local.gate_policy_statements,
    local.e2e_signing_policy_statements,
    local.slack_config_assume_policy_statements,
  )

  lambda_image_deploy = local.domain_functions_enabled ? {
    function_arns = local.lambda_domain_function_arns
  } : null

  ecr_push = {
    repository_arns      = module.registry.repository_arns_list
    pull_repository_arns = [local.shared_base_image_repository_arn]
  }

  spa_deploy = {
    bucket_arns       = [module.frontend.bucket_arn]
    distribution_arns = [module.frontend.distribution_arn]
  }
}

module "github_actions_ci_role" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/github-actions-role"
  version = "~> 2.45"

  role_name        = "${local.prefix}-github-actions-ci"
  role_description = "Read only CodeArtifact access for pull request CI in WebbPulse/Standupless. Deploy permissions live on the separate github-actions-deploy role."

  create_oidc_provider = false
  oidc_provider_arn    = module.github_actions_role.oidc_provider_arn

  subjects = [
    "repo:WebbPulse@185014056/Standupless@1375434030:pull_request",
    "repo:WebbPulse@185014056/Standupless@1375434030:ref:refs/heads/staging",
    "repo:WebbPulse@185014056/Standupless@1375434030:ref:refs/heads/main",
    "repo:WebbPulse@185014056/Standupless@1375434030:ref:refs/tags/desktop-v*",
  ]
  allow_wildcard_subjects = true

  inline_policy_name = "codeartifact-read"

  policy_statements = local.codeartifact_read_policy_statements
}

resource "aws_iam_policy" "github_actions_deploy_artifacts" {
  name        = "${local.prefix}-github-actions-deploy-artifacts"
  description = "Artifact grants of the github-actions-deploy role: CodeArtifact reads, the Lambda artifact bucket and zip Lambda deploys. Attached as a managed policy so the role's inline policy stays under the 10240 byte IAM limit."

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      for statement in local.deploy_artifact_policy_statements : merge(
        {
          Effect   = "Allow"
          Sid      = statement.sid
          Action   = jsondecode(length(statement.actions) == 1 ? jsonencode(statement.actions[0]) : jsonencode(statement.actions))
          Resource = jsondecode(length(statement.resources) == 1 ? jsonencode(statement.resources[0]) : jsonencode(statement.resources))
        },
        try(statement.condition, null) == null ? {} : {
          Condition = {
            for operator, keys in statement.condition : operator => {
              for key, values in keys : key => jsondecode(length(values) == 1 ? jsonencode(values[0]) : jsonencode(values))
            }
          }
        },
      )
    ]
  })
}

resource "aws_iam_role_policy_attachment" "github_actions_deploy_artifacts" {
  role       = module.github_actions_role.role_name
  policy_arn = aws_iam_policy.github_actions_deploy_artifacts.arn
}
