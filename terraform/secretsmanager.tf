resource "random_password" "origin_verify" {
  count = local.same_origin_api ? 1 : 0

  length  = 48
  special = false
}

module "app_secrets" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/app-secrets"
  version = "2.110.0"

  name_prefix = local.prefix

  json_generate_carry_enabled = local.backend_enabled

  secrets = {
    "app" = {
      description             = "JSON map of runtime secrets read by the Lambda API at cold start"
      version                 = local.same_origin_api ? 4 : 3
      json_preserve_unmanaged = true
      json = local.same_origin_api ? {
        ORIGIN_VERIFY_SECRET = random_password.origin_verify[0].result
      } : {}
      json_generate = {
        mfa_master_key = {
          format = "bytes32-base64"
          keep   = true
        }
        WEBHOOK_SIGNING_KEY = {
          format = "bytes32-base64"
          keep   = true
        }
      }
    }
  }
}
