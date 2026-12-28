# Sources the frontend's Content-Security-Policy adds to the spa-frontend baseline.
#
# The script hashes cover the inline scripts in frontend/index.html (theme, accent
# and text size, boot splash phase) and the ones src/prerender/document.ts writes (the
# signed in resume redirect, and the stale guard of each of the seven
# prerendered pages, whose hash embeds the page path). A change to any of them
# changes its hash, and the frontend CI build fails until this list matches:
# frontend/cspHashes.ts hashes every inline script in the built documents.
#
# frame-src allows only the player origins of the four video providers and
# the Figma embed origin the editor embeds, matching VIDEO_EMBED_ORIGINS in
# frontend/src/lib/videoEmbeds.ts.
#
# form-action allows GitHub because the GitHub App manifest flow posts the
# signed manifest to github.com.
#
# The API origin is spelled from the domain rather than read from module.api,
# whose CORS origins already depend on this distribution. It is in img-src and
# media-src too, because attachment previews and icons load from API routes that
# redirect to presigned bucket URLs.
#
# Link attachment favicons come from Google's favicon service, which redirects to
# gstatic. Slack requester avatars come from slack-edge, or from Gravatar, which
# redirects a default avatar through the wp.com image proxy.
#
# The attachments bucket is listed in both host forms because presigned URLs
# use the global s3.amazonaws.com host while regional ones may appear in time.
locals {
  frontend_signed_path_patterns = ["/assets/*", "*.png", "*.svg", "*.ico", "*.webmanifest", "/openapi.json"]
  frontend_prerendered_paths    = ["/contact", "/download", "/pricing", "/privacy", "/refunds", "/terms"]

  api_origin       = local.custom_domain ? "https://api.${local.domain_name}" : "https://*.execute-api.${var.aws_region}.amazonaws.com"
  realtime_origins = local.realtime_custom_domain ? ["wss://${local.realtime_host}"] : ["wss://*.execute-api.${var.aws_region}.amazonaws.com"]

  attachments_bucket_origins = [
    "https://${module.attachments_bucket.bucket_id}.s3.amazonaws.com",
    "https://${module.attachments_bucket.bucket_id}.s3.${var.aws_region}.amazonaws.com",
  ]

  link_favicon_origins = [
    "https://www.google.com",
    "https://*.gstatic.com",
  ]

  slack_avatar_origins = [
    "https://avatars.slack-edge.com",
    "https://a.slack-edge.com",
    "https://secure.gravatar.com",
    "https://i0.wp.com",
    "https://i1.wp.com",
    "https://i2.wp.com",
  ]

  video_embed_origins = [
    "https://www.youtube-nocookie.com",
    "https://www.loom.com",
    "https://player.vimeo.com",
    "https://share.descript.com",
    "https://www.figma.com",
  ]

  frontend_inline_script_hashes = [
    "'sha256-4MQNBc6RSFN2mGB+NaKKjSSSdL16z9fLsAV5oB+LLwo='",
    "'sha256-OJ51BiuphfP+CCkdfbfEQjk0YXcMl7sov6F3sFWxcno='",
    "'sha256-7/80D4r4ucpgYeiI1HmNzb88iy+cYVm1gu3nv2axxH8='",
    "'sha256-aHeq0umUK6AtDNMDQ0RY0YvqRFR3YYji35k2ABaI/6M='",
    "'sha256-ChWfZNYpq0mUC+g91dI4j8XZsRTpPGYsqvn2r2hsON0='",
    "'sha256-ouafaCW7NY8n2lKq3jeiBh14cdz7gT2veexCzPtntMY='",
    "'sha256-PTuDwv46i7kmEzDGtfY2T+JFwNHS9Wxcpb2pOeAUMdY='",
    "'sha256-sPzfPNHQfqNsP+Y1/h5pToifvmVhLmykN+PjzZoRGls='",
    "'sha256-WzFm13Km/xTT5Nnqv/eZvRg5zFDyHXiRlwyFEtb6joo='",
    "'sha256-hJDdZrhYO/Sz0zRsk7PDpi1eKISqDF3mDuMaO05uz8Q='",
    "'sha256-7y11iL3EEXHE6qKG6oIk8Cs56YDSzVCdjtiF9H6SwkQ='",
  ]
}

module "frontend" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/spa-frontend"
  version = "2.98.0"

  name                       = "${local.prefix}-frontend"
  origin_access_control_name = "${local.prefix}-frontend-oac"
  origin_id                  = "${local.prefix}-frontend-s3"
  bucket_policy_sid          = "AllowCloudFrontOAC"

  aliases             = local.custom_domain ? [local.domain_name, "www.${local.domain_name}"] : []
  acm_certificate_arn = module.certificate.certificate_arn

  viewer_request_function = {
    domain            = local.active_domain
    canonical_host    = "apex"
    prerendered_paths = local.same_origin_api ? local.frontend_prerendered_paths : null
  }

  api_origin = local.same_origin_api ? {
    domain_name = "api.${local.domain_name}"
  } : null

  origin_request_policy_id = "88a5eaf4-2fd4-4709-b370-b4c650ea3fcf"

  security_headers = {
    content_security_policy = {
      mode        = "enforce"
      script_src  = local.frontend_inline_script_hashes
      connect_src = concat([local.api_origin], local.realtime_origins, local.attachments_bucket_origins)
      img_src     = concat(["blob:", local.api_origin, "https://avatars.githubusercontent.com"], local.attachments_bucket_origins, local.link_favicon_origins, local.slack_avatar_origins)
      media_src   = concat(["blob:", local.api_origin], local.attachments_bucket_origins)
      frame_src   = local.video_embed_origins
      form_action = ["https://github.com"]
    }
  }

  distribution_tags = { Name = "${local.prefix}-frontend" }

  access_gate = local.staging_gate_enabled ? {
    key_group_id                                           = module.staging_access_gate[0].key_group_id
    viewer_request_function_arn                            = module.staging_access_gate[0].viewer_request_function_arn
    login_origin_domain_name                               = module.staging_access_gate[0].login_origin_domain_name
    login_origin_access_control_id                         = module.staging_access_gate[0].login_origin_access_control_id
    auth_path_pattern                                      = module.staging_access_gate[0].auth_path_pattern
    cache_policy_id_caching_disabled                       = module.staging_access_gate[0].cache_policy_id_caching_disabled
    origin_request_policy_id_all_viewer_except_host_header = module.staging_access_gate[0].origin_request_policy_id_all_viewer_except_host_header

    login_origin_id = "${local.prefix}-access-gate-login"

    unsigned_document_routes = module.staging_access_gate[0].spa_frontend_access_gate.unsigned_document_routes
    signed_path_patterns     = local.same_origin_api ? local.frontend_signed_path_patterns : []
  } : null

  public_paths = [
    "/robots.txt",
    "/sitemap.xml",
    "/email-logo.png",
    "/.well-known/*",
  ]

  create_dns_records = local.custom_domain
  zone_id            = module.staging_dns.zone_id
  dns_records = {
    apex = local.domain_name
    www  = "www.${local.domain_name}"
  }
}

moved {
  from = aws_cloudfront_function.frontend_uri_rewrite
  to   = module.frontend.aws_cloudfront_function.viewer_request[0]
}
