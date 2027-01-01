output "headroom_bytes" {
  description = "Bytes each function's environment has left under limit_bytes, keyed by function name."
  value       = local.headroom_bytes

  precondition {
    condition     = length(local.short_functions) == 0
    error_message = "These Lambda functions keep less than ${var.margin_bytes} bytes of the ${var.limit_bytes} byte environment limit, headroom in brackets: ${join(", ", local.short_functions)}. Derive a setting in code or give it only to the functions that read it (STUP-1337)."
  }
}
