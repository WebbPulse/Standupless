module "app_secrets" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/app-secrets"
  version = "2.56.0"

  name_prefix = local.prefix

  json_generate_carry_enabled = local.domain_functions_enabled

  secrets = {
    "app" = {
      description             = "JSON map of runtime secrets read by the Lambda API at cold start"
      version                 = 3
      json_preserve_unmanaged = true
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
    "stripe-terraform" = {
      description = "Restricted Stripe key the Terraform run uses for the stripe provider: write access to Products, Prices, Billing meters, Webhook endpoints, Customer portal and Tax rates only. Set out of band by an operator; never read by the app."
    }
  }
}
