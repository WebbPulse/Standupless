removed {
  from = module.stripe_billing

  lifecycle {
    destroy = false
  }
}
