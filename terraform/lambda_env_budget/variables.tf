variable "environments" {
  description = "Every Lambda function's complete environment, keyed by a short function name, with the variables the platform modules inject included."
  type        = map(map(string))
}

variable "limit_bytes" {
  description = "Size Lambda accepts for one function's environment, measured as compact JSON."
  type        = number
  default     = 4096
}

variable "margin_bytes" {
  description = "Headroom every function must keep below limit_bytes. A plan that leaves any function less than this fails."
  type        = number
  default     = 512

  validation {
    condition     = var.margin_bytes >= 0 && var.margin_bytes < var.limit_bytes
    error_message = "margin_bytes must be at least 0 and below limit_bytes."
  }
}
