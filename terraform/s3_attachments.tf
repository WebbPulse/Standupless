# The bucket issue attachments are uploaded to and downloaded from.
#
# Private with every public access block on, which the module does by default.
# Nothing is ever served from this origin: the browser reaches an object only
# through a presigned URL the discussion function mints per request, so a bucket
# that is readable by nobody is the whole access model rather than a hardening
# step on top of one.
#
# SSE-S3 rather than a customer managed key. A KMS key bills every GET and PUT,
# and an attachment bucket is read far more often than state is; the objects are
# already reachable only through a short-lived signature.
module "attachments_bucket" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/s3-bucket"
  version = "2.89.0"

  bucket = "${local.prefix}-attachments-${data.aws_caller_identity.current.account_id}"

  force_destroy = var.environment != "production"

  # CORS is what makes the browser PUT legal. The upload goes straight from the
  # page to S3, so the bucket rather than the API is what has to answer the
  # preflight, and ETag is exposed because that is what the client reads back to
  # confirm the object it just wrote.
  cors_rules = [
    {
      id              = "browser-upload"
      allowed_methods = ["PUT", "GET", "HEAD"]
      allowed_origins = local.browser_origins
      allowed_headers = ["*"]
      expose_headers  = ["ETag"]
      max_age_seconds = 3600
    },
  ]

  # An upload's key is fixed before it is committed, so no prefix distinguishes a
  # committed object from an abandoned one and no expiry here could collect the
  # second without eventually deleting the first. Deleting an attachment does
  # delete its object, but the bucket is versioned and expire-superseded-objects
  # keeps the newest superseded version, so those bytes stay too. Only the
  # `attachments` table tells them apart: the daily upload sweep in
  # sqs.tf reads it and reports both kinds, and deletes nothing.
  lifecycle_rules = {
    abort-stalled-uploads = {
      abort_incomplete_multipart_upload_days = 1
    }

    expire-superseded-objects = {
      noncurrent_version_expiration_days = 7
      newer_noncurrent_versions          = 1
    }

    expire-exports = {
      prefix                             = "exports/"
      expiration_days                    = 7
      noncurrent_version_expiration_days = 1
    }

    expire-imports = {
      prefix                             = "imports/"
      expiration_days                    = 7
      noncurrent_version_expiration_days = 1
    }
  }
}
