# Standupless

Standupless is an issue tracker for software teams that replaces the daily standup
meeting. Status comes from the work itself: issues, cycles, projects and pull
requests feed a standup digest that each team reads when it suits them.

It runs in production at [standupless.dev](https://standupless.dev). Plans are on
the [pricing page](https://standupless.dev/pricing).

**Stack:** FastAPI (Python 3.13) · React 19 (TypeScript) · DynamoDB · AWS Lambda
behind an HTTP API, with Terraform for infrastructure.

---

## What it does

- **Issues:** sub-issues, relations, labels, estimates, templates, recurring issues
  and a triage inbox per team.
- **Planning:** cycles, projects, milestones, initiatives, documents, customers and
  releases.
- **Status without a meeting:** standup digests, project updates, an inbox,
  dashboards and insights.
- **Integrations:** a GitHub App, GitLab, Slack, Discord, email intake, outgoing
  webhooks, and imports from Linear, Jira, Asana, Shortcut, GitHub or a file.
- **Agents:** a remote MCP server at `https://api.standupless.dev/api/mcp` that signs
  in with OAuth, agent accounts and agent sessions on issues.
- **Administration:** SSO, SCIM, an audit log and a whole-workspace export.

A workspace holds teams, and a team holds issues. Projects and initiatives group
work across teams. Every database key carries the workspace id, so no read can
cross a tenant boundary.

## Clients

| Client | State |
| --- | --- |
| Web app | Live at [standupless.dev](https://standupless.dev) |
| Desktop (Electron) | Released for macOS, Windows and Linux, on the [download page](https://standupless.dev/download) |
| Command line | Published on PyPI as [`standupless-cli`](https://pypi.org/project/standupless-cli/), documented in [cli/README.md](cli/README.md) |
| Mobile (Capacitor) | Not in the App Store or Google Play. Builds go to TestFlight, and Android bundles are attached to the `mobile-v*` releases |
| REST API | Uses API keys created under Settings, API keys |

---

## Structure

```
backend/      FastAPI app, split into domains, with its DynamoDB table definitions
frontend/     React + Vite web app, on the shared @webbpulse packages
cli/          The standupless command line client
desktop/      Electron app around the web app
mobile/       Capacitor iOS and Android shells around the web app
ios/          Native iOS app in SwiftUI, not released yet
android/      Native Android app in Kotlin and Compose, not released yet
slack/        Slack App manifests
discord/      Discord application and command definitions
scripts/      Helpers the workflows run
terraform/    AWS infrastructure, applied by the WebbPulse control plane
```

Signing, the GitHub, Slack and Discord Apps, and the import and export formats are
documented as Standupless documents under the STUP team. Conventions and the full
command list are in [CLAUDE.md](CLAUDE.md), and infrastructure is in
[terraform/README.md](terraform/README.md).

---

## Quickstart

**Prerequisites:** Python 3.13, uv, Node 22+, Docker for DynamoDB Local, and an AWS
login that can mint a CodeArtifact token. The backend and frontend depend on
private `webbpulse` packages, so they cannot be installed without access to
WebbPulse's package registry. Read the CodeArtifact steps in [CLAUDE.md](CLAUDE.md)
before installing.

### Shared package versions

The shared `webbpulse` and `@webbpulse/*` packages float to the newest release at
build time rather than sitting on an exact pin. The version recorded here is a
floor, the minimum the code needs, and the range admits every later release below
the next major. An exact pin is the explicit exception, used when a specific
release has to be held, and it should say why.

### Backend

The private `webbpulse` package comes from org CodeArtifact. uv authenticates
through the `keyrings.codeartifact` keyring backend: set
`UV_KEYRING_PROVIDER=subprocess` and point your keyringrc at the
`WebbPulse-Artifacts/AgentToolkit` profile. Never put a CodeArtifact token on a
command line.

```bash
cd backend
uv sync
docker compose up -d
export DYNAMODB_ENDPOINT_URL=http://localhost:8001
export AWS_ACCESS_KEY_ID=local AWS_SECRET_ACCESS_KEY=local AWS_DEFAULT_REGION=us-west-2
uv run python scripts/create_local_tables.py
uv run uvicorn app.common.composition.app:app --reload
```

Keep `DYNAMODB_ENDPOINT_URL` set for the server as well as the table script, or the
API uses real AWS. Signing in locally also needs the `IDENTITY_*` settings. The
`e2e-local` job in `.github/workflows/ci.yml` lists a complete set of local values
under `backend-env-json`, and the scripts it runs to create a user and the local
AWS resources.

Checks:

```bash
uv run ruff format --check . && uv run ruff check .
uv run pyright
uv run bandit -r app -ll
uv run pytest
```

The tests use an in-memory AWS mock, so no service has to be running. On Linux, run
pytest inside the `systemd-run` scope shown in [CLAUDE.md](CLAUDE.md), which caps
its memory.

### Operator scripts

Run from `backend/` with credentials for the environment's account. `--stage` is
`staging` or `production`.

- `scripts/grant_admin.py` sets or clears the platform admin flag
  (`users.is_admin`) for one person, named by `--user-id` or `--email`. It is a
  dry run unless `--apply` is passed, `--revoke` clears the flag, and it refuses
  an unknown person, a disabled account and the last admin who can sign in. Each
  write is recorded in the audit log of every workspace the person belongs to.
  It prints the user id and outcome, never an email.
- `scripts/grant_comp_plan.py` grants or revokes an internal comp plan on one
  workspace, named by `--workspace`. Unlike `grant_admin.py` it writes unless
  `--dry-run` is passed.

```bash
uv run python scripts/grant_admin.py --stage production --user-id <id>
uv run python scripts/grant_admin.py --stage production --user-id <id> --apply
```

### Frontend

```bash
aws codeartifact login --tool npm --domain webbpulse --domain-owner 432410731887 \
  --repository npm --namespace webbpulse --region us-west-2 \
  --profile WebbPulse-Artifacts/AgentToolkit >/dev/null 2>&1
cd frontend
npm ci
npm run dev
```

`npm run dev` proxies `/api` to the local backend on port 8000.
`npm run dev:staging` and `npm run dev:production` proxy it to the deployed API
instead, rewriting the Origin, Referer and cookie domain so the API sees the
deployed site and its CORS list never has to admit localhost. Set
`VITE_STAGING_API_URL` or `VITE_PROD_API_URL` to point either at another host.
If the dev server dies with `ENOSPC` because the inotify watch limit is low, run
it with `DEV_WATCH_POLLING=1` to poll for changes instead.

Against a deployed API, sign in on localhost with email and password, plus TOTP
when the account has it. Passkeys do not work there, because they are bound to
the `standupless.dev` relying party id.

Checks: `npm run format:check`, `npm run lint`, `npm run type-check`,
`npm run test:run`, `npm run build`.

### Desktop and mobile

Both wrap the hosted web app, so most product changes need no change here.

```bash
cd desktop && npm ci && npm start
cd mobile && npm ci && npm run sync:staging
```

`npm run sync` and `npm run sync:staging` copy the Capacitor configuration into the
native projects, which then build in Xcode or Android Studio.

The native iOS app in `ios/` will replace the Capacitor one. Its Xcode project is
generated, so create it with [XcodeGen](https://github.com/yonaskolb/XcodeGen) first:

```bash
cd ios && xcodegen generate && open Standupless.xcodeproj
```

The `Standupless` scheme builds for production and `Standupless Staging` for staging.

To see the app's screens on iPhone and iPad without a simulator, add the
`ios-screenshots` label to a pull request. The Native iOS screenshots workflow then
runs the screens on sample data and keeps the pictures as an artifact for a week.
Remove the label and add it again for new pictures. Merges to `staging` that touch
`ios/` take them too. The sample data is a separate app, in `ios/Screenshots/` and
`ios/screenshots.yml`.

The native Android app in `android/` will replace the Capacitor one in the same way.
Open that directory in Android Studio, or build both environments from it with
`./gradlew assembleProductionDebug assembleStagingDebug`. Every dependency is checked
against `gradle/verification-metadata.xml`, so a version change needs new checksums:
`./gradlew --write-verification-metadata sha256 build`.

---

## Adding a backend domain

A domain is one slice of the API with its own package. Adding one takes:

1. A new package under `backend/app/domains/<name>/` with an `entrypoint.py`.
2. One entry in `DOMAINS` in `backend/app/common/composition/domains.py`.
3. In `terraform/`, one entry in `local.lambda_domains_declared`
   (`lambda_domains.tf`), its name in `local.lambda_domain_names` (`ecr.tf`), and
   its path prefix and its name in `local.routed_lambda_domains_declared`
   (`apigateway.tf`).

The Dockerfile, both composition roots and the CI test sharding read the registry,
and a test holds the registry against the Terraform grants so the two cannot drift
apart. Adding a domain to a running environment takes two applies, described in
[terraform/README.md](terraform/README.md#domains).

---

## Testing and deploys

Pull requests into `staging` run the checks above for each part they touch, plus an
end-to-end suite against a local stack. `all-checks-passed` is the required check.

Every commit to `staging` or `main` deploys. `staging` serves
`staging.standupless.dev`, behind an access gate, and `main` serves
`standupless.dev`. The APIs are at `api.staging.standupless.dev` and
`api.standupless.dev`. The end-to-end suite runs again after each deploy, and a
release is a pull request from `staging` into `main`.

The backend is moving from one container image per domain to a single zip-packaged
API function with two workers. Both are deployed today, and `terraform/apigateway.tf`
decides which one serves each route.

Desktop, mobile and CLI releases are tagged from `main` by
`.github/workflows/tag-client-release.yml`, and each tag runs its own release
workflow.

---

**License:** PolyForm Strict License 1.0.0, see `LICENSE`. This is not open source.
The clients in `android/`, `cli/`, `desktop/`, `ios/` and `mobile/` are under the
PolyForm Internal Use License 1.0.0, see the `LICENSE` in each directory.
