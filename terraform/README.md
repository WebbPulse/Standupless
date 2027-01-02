# Terraform: Standupless AWS Infrastructure

One root module, applied by two workspaces on the WebbPulse control plane at `terraform.webbpulse.com`:

| Workspace | VCS branch | `environment` | `staging_profile` |
| --- | --- | --- | --- |
| `Standupless` | `main` | `production` | n/a |
| `Standupless-staging` | `staging` | `staging` | `full` or `reduced` |

There is no backend block: the control plane's runner writes an S3 backend for each run, keyed by
workspace id. AWS credentials come from the workspace's run role, so the local checkout needs none.
`required_version` is a range that admits the workspaces' exact engine versions.

**The speculative plan on the pull request is the real gate on production.** Every workspace
auto-applies, so a merge to `main` is an apply. Deploy Backend holds its function deploys until
the environment's run on the same commit finishes successfully, so a deploy never publishes a
Lambda version while an apply is moving the aliases. A push that does not touch `terraform/` gets
no run, and the deploy goes ahead once the plane reports that.

## Stripe billing: `terraform/stripe`

The Stripe products, prices and customer portal configuration live in their own root,
`terraform/stripe`, applied by the `Standupless-Stripe` and `Standupless-Stripe-staging`
workspaces with `env/production.tfvars` and `env/staging.tfvars`. Those workspaces run no
speculative plans on pull requests, so the restricted Stripe key is never read by a run a pull
request can trigger. The cost is that a merge touching `terraform/stripe/**` applies to live
Stripe with no plan to read first: review of the `.tf` and `.tfvars` diff is the gate, and every
pull request that touches it must say exactly what changes in Stripe.

The root holds nothing Standupless specific: product name, environment, the key's SSM parameter
name, the Stripe account, products, prices, portal settings and the ids of objects to import all
arrive as variables, so another product can reuse it with its own tfvars.

## What this builds

Single region, `us-west-2`. Route 53 and ACM for the served domain, CloudFront and S3 for the SPA,
an HTTP API and a realtime WebSocket API in front of the Lambda functions, DynamoDB tables, SQS
queues, EventBridge schedules, S3 buckets for attachments and email intake, SES, Secrets Manager,
CloudWatch alarms and X-Ray Transaction Search. The CloudFront certificate is issued in
`us-east-1` through the `aws.us_east_1` alias; the API certificate is regional. There is no VPC and
no NAT Gateway.

The backend is moving from container images to zip packages, and both are deployed:

- **Image functions** (`lambda_domains.tf`): one Lambda per domain plus its consumers, each from its
  own ECR repository.
- **The zip backend** (`lambda_backend.tf`, `module.backend`): one API function holding every domain,
  an `events` worker for streams, queues and schedules, and a `jobs` worker for exports and imports.

`local.backend_routed_domains` in `apigateway.tf` lists the domains whose routes go to the zip
backend. Every other domain's routes still go to its image function.

Most of it comes from `terraform.webbpulse.com/WebbPulse/platform-modules/aws` submodules, each
pinned to an exact version in its `module` block. Hand written is what no module covers, such as the
realtime API, the schedules, the stream failure queues and the `standupless.com` redirect.

## Domains

`lambda_domains.tf` declares one entry per backend domain in `local.lambda_domains_declared`, and
`ecr.tf` lists the same names in `local.lambda_domain_names`. Today that is `identity`,
`workspaces`, `teams`, `issues`, `discussion`, `views`, `planning`, `integrations` and `admin`. Adding a
domain is one entry in each of those, one path prefix in `local.lambda_domain_path_prefixes` and its
name in
`local.routed_lambda_domains_declared`.

Adding a domain to a live environment takes two runs, because the function's image must exist
before the function can be created and the image build cannot push until the repository exists.
Discard the VCS run the push queued, queue a run targeted at `module.registry` and
`module.github_actions_role` and apply it so the new repositories and the deploy role's push grant
land, re-run Deploy Backend so every new repository holds an image, then queue and apply a full run.
The new function is seeded from the newest image in its repository, so no variable changes.

The team rename preserves the existing API integration with the move in
`rename_migrations.tf`. Deleting that integration first fails because the retained
`/projects` routes still reference it until Terraform retargets them to planning.
The old staging `projects` ECR repository remains managed during recovery so its
images survive until the new `teams` function is deployed and verified. Retire that
repository in a separate cleanup after cutover. Provision the new `teams` repository
and deploy-role grant before building its first image; keep the existing nonempty
`bootstrap_image_tag` throughout recovery. Never repeat the fresh-account bootstrap
with an empty tag on a running environment.

`var.bootstrap_image_tag` gates every image function through `local.image_functions_enabled`: the
empty string resolves `local.lambda_domains` to empty, so a fresh account applies once and builds
the registry, the tables, the identity tables and signing key, the gateway, the DNS and the zip
backend with no image function and no route to one. The zip backend does not depend on the switch. The same boolean holds back everything that needs the identity function to
exist: the identity module's `attach_role_policies` and `users_stream_enabled`, and both
`identity_jwt_mode` enforcement paths. It also feeds the app-secrets module's
`json_generate_carry_enabled`, so the kept `mfa_master_key` is minted fresh on the first apply
instead of read back from a secret version that does not exist yet, and carried forward on every
apply after it.

## Bootstrapping a fresh account

Three runs. Nothing here is optional and the order matters, because each run creates what the next
one reads.

| Run | Variables | What it creates |
| --- | --- | --- |
| 1 | `bootstrap_image_tag = ""`, `identity_jwt_mode = "gate"`, `adopt_spans_log_group = false` | Everything except the image functions: registry, zip backend, tables, identity tables and signing key, secrets, gateway, gate, CloudFront, DNS, SES |
| 2 | `bootstrap_image_tag = "sha-<head sha>"`, others unchanged | The image functions, their routes and runtime policies, the identity role policies and the users stream purge mapping |
| 3 | `adopt_spans_log_group = true`, others unchanged | Imports the `aws/spans` log group to hold 7 day retention |

Run 1 is preceded by a run targeted at `module.api`, because the api-alarms module counts its 5xx alarm off the API id, which is unknown on a fresh account's first plan and refused as an invalid count.

Between run 1 and run 2, push the images: the container image build has to have pushed a `sha-`
tagged image to every per-domain repository the registry created in run 1, because
`data.aws_ecr_image.domain_seed` reads the newest image in each and fails the plan on an empty
repository. That push stays green because the deploy role's
`lambda:GetFunctionConfiguration` on `function:<prefix>-*` is granted from run 1, so the
`existing-functions` probe reads `ResourceNotFoundException` and skips the functions run 2 creates. Between run 2 and run 3, generate one span by
calling the API, because X-Ray creates `aws/spans` on the first export and an import block whose
target does not exist is a plan time error.

`identity_jwt_mode` stays `"gate"` throughout. The gate enforces tokens in its own Lambda, which
reads JWKS at request time, so it never needs the issuer live at apply time. Only
`identity_jwt_mode = "native"` does, and flipping to it is a fourth run that must wait until the
identity function is deployed and serving both `.well-known` routes at the API host. Run 1 holds
both modes back anyway, since `local.image_functions_enabled` is false.

## Domains and hostnames

Production serves `standupless.dev` with the API on `api.standupless.dev`. Staging serves
`staging.standupless.dev` with the API on `api.staging.standupless.dev`.

The apex zone is external to the staging account, so `staging-dns` runs in the external-apex shape:
production adopts the hand-made `standupless.dev` zone (`Z0959274HZA1YYG39XL2`, which the registrar already points at) with an import block and `delegate = false` and the registrar is pointed
at `route53_zone_name_servers` by hand, and staging creates the `staging.standupless.dev` child zone
with `delegate = true`, writing its NS delegation into `parent_route53_zone_id` through the
`aws.parent_dns` alias, which assumes `route53_write_role_arn` in the production account (`route53_read_role_arn` during control plane plans).

`com_redirect.tf` sends `standupless.com` and `www.standupless.com` to `https://standupless.dev`
with a 301 that keeps the path and query string, production only. The `.com` zone was created by
the Route 53 registrar when the domain was registered, so it is adopted with an `import` block
rather than created, keeping the registrar's nameservers valid. A CloudFront Function answers every
request at the edge; the distribution's origin is a placeholder that is never contacted.

## Tables

`dynamodb_tables.json` mirrors `backend/app/common/db/dynamo/tables.py` plus the `rate-limits`
table, which no repository declares because the rate limiter owns it. The identity tables are not
here: the `identity` module provisions them with the key schemas the `webbpulse.identity` package
requires. The `users` table carries a `KEYS_ONLY` stream, which is what the identity module's purge
mapping reads when a user row is deleted.

## Streams

Some tables are read by consumers rather than only by a repository. The `users` table's `KEYS_ONLY`
stream feeds the identity module's purge mapping, wired by that module's `users_stream_enabled`. The
`issues` table's `NEW_AND_OLD_IMAGES` stream feeds the issues function's own rollup consumer, wired
by `var.issues_stream_enabled` through the `lambda-function` module's `dynamodb_stream_event_sources`
input, which creates the mapping and the stream read grant together and points the Web Adapter's
pass-through path at the route the consumer mounts.

Both switches are literal booleans the root writes, never a test on the stream ARN, because the ARN
is unknown on a fresh account's first plan and an unknown count or map key is refused outright.
`issues_stream_enabled` defaults to off, is on in both tfvars files, and is additionally held back by
`local.image_functions_enabled`, so the table, the consumer route and the wiring can land before the
mapping is switched on and no account is left with a mapping pointing at a function that does not
exist. In a new environment, turn it on once the issues function is deployed and serving its
pass-through path.
`planning_rollup_stream_enabled` works the same way for the planning rollup consumer, which reads
the same issues stream and maintains the counts on every cycle and project row. Switching it on
mid-life leaves counts that predate it at zero until each issue is next written, so plan a backfill
alongside the switch. `views_notify_stream_enabled`, `views_search_stream_enabled` and
`integrations_stream_enabled` switch the notification, search and integration consumers the same way.

## Alarms

Alarms exist in production only: HTTP API 5xx, account wide Lambda errors, account wide Lambda
throttles, and one per stream consumer that fires when its dead-letter queue holds a message
(`stream_failures.tf`). Replay those the same day, because the stream keeps a record for 24 hours.
The GitHub events and webhook dispatch queues each have the same alarm on their dead-letter queue
(`sqs.tf`), which keeps a message for 14 days from when it was first queued. The SNS topic and its subscriptions exist in both environments.

## Configuration

Each value lives in exactly one of five places.

| Where | What |
| --- | --- |
| `env/<environment>.tfvars`, committed | Non-secret config: `identity_jwt_mode`, `domain_jwt_enforced`, the passkey flags, `ephemeral_users_enabled`, `adopt_spans_log_group`, `github_app_slug`, `github_queues_enabled`, the stream flags, `team_purge_enabled`, the billing, export, import and email intake switches, the OAuth client ids and `desktop_handoff_schemes`. WebbPulse-Platform loads the file on every plan through the workspace's `TF_CLI_ARGS_plan` env var, and a `-var-file` value beats a workspace variable of the same name. Production starts with `adopt_spans_log_group = false` and `github_app_slug = ""` until the bootstrap below reaches run 3 and its App exists. |
| Workspace variables pushed by WebbPulse-Platform | `environment`, `staging_profile`, and on staging `parent_route53_zone_id`, `route53_write_role_arn`, `route53_read_role_arn` (assumed instead of the writer when the control plane exports `webbpulse_run_phase=plan`), `staging_access_gate`, `staging_access_users`. Never repeat these in a tfvars file. |
| `bootstrap_image_tag`, a hand-set workspace variable | The switch for the image functions: empty is the fresh account state, any `sha-<40 hex>` turns them on. The value is not read as an image tag, so it never needs refreshing; see the bootstrap sequence above. |
| `<prefix>/app` Secrets Manager JSON secret | `SECRET_KEY`, `OAUTH_GOOGLE_CLIENT_SECRET`, `OAUTH_GITHUB_CLIENT_SECRET`, `OAUTH_APPLE_CLIENT_SECRET`, the `GITHUB_*` App credentials and the `apns_key`, `apns_key_id` and `apns_team_id` push credentials, set by an operator with `webbpulse-config --prefix <prefix> secret set <KEY>`. Terraform declares only the generated `mfa_master_key` and `WEBHOOK_SIGNING_KEY` and keeps every other live key (`json_preserve_unmanaged`). |
| `/<prefix>/config` SSM String parameter | Private non-secret config as a JSON object, owned by an operator and read through `operator-config`: `ses_verified_recipients`, the SES sandbox recipient identities, also passed to the functions as `EMAIL_VERIFIED_RECIPIENTS`. Change it with `webbpulse-config --prefix <prefix> config set` or `aws ssm put-parameter --overwrite` carrying the whole object; the next plan follows it. |

## GitHub Environment variables and their outputs

| Variable | Output |
| --- | --- |
| `AWS_DEPLOY_ROLE_ARN` | `github_actions_role_arn` |
| `FRONTEND_S3_BUCKET` | `frontend_bucket` |
| `CLOUDFRONT_DISTRIBUTION_ID` | `cloudfront_distribution_id` |
| `VITE_API_URL` | `frontend_api_base_url` |
| `VITE_REALTIME_URL` | `realtime_url`; read only when `VITE_API_URL` does not start with `https://api.` |
| `E2E_API_ID` | `api_id` |
| `E2E_ACCESS_LOG_GROUP` | `api_access_log_group` |
| `SLACK_CONFIG_ROLE_ARN`, production only | `slack_config_role_arn`; staging has no Slack config role and reports null |
| `LAMBDA_DEPLOY_TARGETS_API` | none; WebbPulse-Platform writes `backend_deploy_targets.api` on its next apply after this workspace's |
| `LAMBDA_DEPLOY_TARGETS_WORKER` | none; WebbPulse-Platform writes `backend_deploy_targets.worker` the same way, and the e2e live-alias check reads it |
| `LAMBDA_ARTIFACT_BUCKET` | none; WebbPulse-Platform writes it for the account's `webbpulse-lambda-artifacts-<account>-us-west-2` bucket |

The deploy workflow's backend jobs fail while a `LAMBDA_DEPLOY_TARGETS_*` variable is unset on the
Environment, so the first deploy waits for the WebbPulse-Platform apply that follows the one creating
`module.backend`. A change to the backend's aliases reaches the deploy only after that Platform
apply; then run Deploy Backend by `workflow_dispatch` to publish it.

`CI_AWS_ROLE_ARN` is repository-scoped rather than environment-scoped, because a `pull_request` job
cannot read an Environment whose deployment branch policy admits only `main` and `staging`. Take the
staging workspace's `github_actions_ci_role_arn`.

## Slack App configuration token

Production owns `standupless-production/slack-config`, the only copy of the Slack App configuration
refresh token for both environments, and the `standupless-production-slack-config` role, limited to
reading and writing that one secret. Only production's own deploy role may assume it. A Slack
configuration token can rewrite every App its owner manages, so no staging principal may hold it:
the production deploy (push to `main`) applies `slack/manifest.staging.json` and
`slack/manifest.production.json`, each when it changed since the last production deploy, and a push
to `staging` applies no manifest. A staging manifest change therefore reaches the staging Slack App
with the release that carries it. The secret's resource policy denies the value to every other
principal except AdministratorAccess. It uses the AWS managed key, so no KMS grant is needed.

## Gotchas

- **An API Gateway route key cannot end in a slash**, and a path part is either a whole variable or
  a literal. Both plan green and fail the apply with a `BadRequestException`.
- **A new image function is seeded from the newest image in its repository.**
  `data.aws_ecr_image.domain_seed` resolves it by digest at plan time, because the lifecycle policy
  keeps only three tagged images and a pinned tag expires out from under a later create. The seed
  can predate the commit being applied: the plane plans on the merge, before Deploy Backend has
  pushed that commit's images. So every image function, consumers included, must be in the deploy
  workflow's function image map. A mapped function that does not exist yet makes the deploy's
  `new-functions` job wait for the `webbpulse-terraform/<workspace>` check on the commit (20 minutes
  on staging, 45 on production), then move whatever the apply created onto
  the commit's image. The e2e suite runs after Deploy Backend completes, so it sees the new image.
- **`aws/spans` is a reserved log group name.** `CreateLogGroup` rejects names beginning with
  `aws/`, so X-Ray creates it on the first span export and `transaction_search.tf` imports it. An
  import block whose target does not exist is a plan time error, so a brand new account applies with
  `adopt_spans_log_group = false` until a span has been generated.
- **A DynamoDB stream view type cannot be edited once a stream exists.** Changing one mints a new
  stream ARN and silently detaches the identity purge mapping or the issues rollup mapping.
- **The identity JWT authorizer fetches the discovery document at create time**, so
  `identity_jwt_mode = "native"` fails the apply until the identity function is deployed and serving
  both `.well-known` routes at the production API host. The `"gate"` mode has no such ordering: the
  gate Lambda reads JWKS per request.
- **A count cannot be derived from a value created by the same apply.** The hosted zone id and the
  HTTP API id are both unknown on a fresh account's first plan, and Terraform refuses such a count
  outright with `Invalid count argument` rather than deferring it. That is why `module "api"` passes
  `dns_record_enabled`, `module "staging_access_gate"` passes `http_api_attached`, and the issues
  stream source map is keyed off `var.issues_stream_enabled`, all literal booleans this root already
  knows, instead of letting the modules test those ids for null.

## Conventions

- **Naming**: every resource name starts with `local.prefix`, `standupless-<environment>`.
- **Tags**: `Team`, `Environment`, `ManagedBy=terraform`, applied globally via `default_tags`.
- **Secrets**: values live only in the `<prefix>/app` secret, set out of band, never in Terraform
  variables, state or plan output. No secret values live in outputs or version control.
- **Lambda code is not Terraform's**: Terraform creates each function, from a seed image or a
  placeholder zip, and the deploy workflows publish the code.

## Local validation

```bash
terraform fmt -check -recursive terraform/
cd terraform && terraform init -backend=false && terraform validate
```
