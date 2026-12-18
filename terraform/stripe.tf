ephemeral "aws_ssm_parameter" "stripe_terraform_api_key" {
  count = var.stripe_billing_managed ? 1 : 0

  arn             = "arn:aws:ssm:${var.aws_region}:${data.aws_caller_identity.current.account_id}:parameter/${local.prefix}/stripe/terraform-api-key"
  with_decryption = true
}

removed {
  from = module.stripe_billing

  lifecycle {
    destroy = false
  }
}
