# CLAUDE.md

## Project Overview

A workspace is the tenant, teams are the isolation unit inside it, and every key
carries the workspace id, so authorization fails closed rather than relying on a
filter being remembered. Backend Lambdas are container images behind an HTTP API.

## Commands

### Backend (`backend/`)

The private `webbpulse` package is published only to org CodeArtifact. uv
authenticates through the `keyrings.codeartifact` keyring backend: with
`UV_KEYRING_PROVIDER=subprocess` set and the machine's keyringrc pointing at the
`WebbPulse-Artifacts/AgentToolkit` profile, a plain `uv sync` works. The `aws@`
username is in the index URL in `pyproject.toml`.

Never call `aws codeartifact get-authorization-token` in a shell, and never
read `~/.npmrc`: any token on a command line can leak into a transcript.

```bash
docker compose up -d
DYNAMODB_ENDPOINT_URL=http://localhost:8001 uv run python scripts/create_local_tables.py
uv run uvicorn app.common.composition.app:app --reload

systemd-run --user --scope -p MemoryMax=8G -p MemorySwapMax=0 uv run pytest
uv run ruff format . && uv run ruff check .
uv run pyright
uv run bandit -r app -ll
```

Tests use moto in memory, so no service has to be running. On Linux, run pytest
inside the `systemd-run` scope above so a runaway worker kills pytest rather than
the desktop.

Per-domain images: one `backend/Dockerfile`, one image per domain, selected by the
`DOMAIN` build argument. The base image lives in the Artifacts account, so log in
to that ECR first.

```bash
aws ecr get-login-password --region us-west-2 \
  | docker login --username AWS --password-stdin \
    432410731887.dkr.ecr.us-west-2.amazonaws.com
```

### Frontend (`frontend/`)

`@webbpulse/*` packages resolve from CodeArtifact. Log npm in first; it writes
only the `@webbpulse` scope to your user npmrc:

```bash
aws codeartifact login --tool npm --domain webbpulse --domain-owner 432410731887 \
  --repository npm --namespace webbpulse --region us-west-2 \
  --profile WebbPulse-Artifacts/AgentToolkit >/dev/null 2>&1
npm ci
npm run dev
npm run lint && npm run type-check && npm run test:run && npm run build
```

## Architecture

### Two composition roots

- **Root A**, `app/common/composition/app.py`, builds every domain into one
  process. It is what local development and the merged OpenAPI document use.
- **Root B**, `app/domains/<name>/entrypoint.py`, builds one application per
  deployed function.

Both go through `build_domain_app`, so a route cannot be reachable in development
and missing in production. `tests/common/test_composition.py` holds that the union
of the Root B applications is exactly Root A.

Composition is `include_router`, never `mount`.

### The domain registry

`app/common/composition/domains.py` is the only place a domain is declared.
Adding one is a new package under `app/domains/` plus one entry in `DOMAINS`, and
the matching Terraform entry. Loaders are lazy, so importing the registry imports
no endpoint module and each image carries only its own code.

Two tests defend this. `test_entrypoint_isolation` fails if one domain's image
imports another's, and `test_declared_tables_match_the_terraform_grants` fails if
the registry and `terraform/lambda_domains.tf` disagree about a function's tables.

### Repository bundles

Each domain declares the repositories it carries. Asking a bundle for one outside
that set raises `RepositoryNotInBundle` rather than reaching a table the function
has no IAM grant on, so the code and the Terraform policy describe the same
surface. Repositories in a domain's `read_repositories` refuse writes with
`ReadOnlyTable`, and `bind_repositories` narrows any bundle to the application's
declared scope, so a route test against the all-carrying fixture fails the same
way the deployed function's IAM policy would.

### Identity

All of `/api/auth` is served by `webbpulse.identity`, mounted with no prefix.
Product policy lives behind the `IdentityHooks` protocol in
`app/domains/identity/identity_hooks.py`, which owns the `users` row. Credentials,
passkeys and OAuth links are the package's own tables.

## Conventions

- Fill gaps in the shared packages upstream, in `webbpulse-python`,
  `webbpulse-typescript` or `terraform-aws-platform-modules`, never with a
  product-local workaround.
- Shared packages float to the newest release at build time. An exact pin is the
  explicit exception, justified in the PR body.
- User-facing copy says "software engineer", never "developer". No em dashes and
  no tagline language.
- Route guards: a spinner while `isLoading`, a redirect on `!isAuthenticated`, and
  guest guards also wait on `!isBusy`.

## Deploys and e2e

`staging` serves `staging.standupless.dev`, `main` serves `standupless.dev`. Only
the domains a commit affects are rebuilt. Staging e2e runs against
`WebbPulse/standupless-staging-e2e` (repo id 1388609227): the `standupless-staging`
App is installed there (installation 165046598), not on this repo, and team `GHS`
in staging workspace `test` syncs with it. The repo is public, so that sync is
GitHub to Standupless only: two-way sync is refused for public repos, and an
existing two-way link drops to one-way when the App sees the repo public.

## Standards

- Tests: `uv run pytest tests/domains/<domain>/test_x.py -k name` in `backend/`;
  `npx vitest run src/path/to.test.tsx` in `frontend/`. CI runs only the affected
  domains' suites.
- Docstrings: Google style on every Python module, class and function; TSDoc on
  every TS function and component; a `description` on every Terraform variable and
  output.
- Typing: pyright `standard` is the intended Python level; don't raise it, write
  precisely typed code per the global typing standard. TS target is `strict` +
  `noUncheckedIndexedAccess`.
  Actual: `backend/pyrightconfig.json` and `cli/pyproject.toml` are
  `typeCheckingMode = "standard"`; `desktop/` and `mobile/` tsconfigs are strict
  with `noUncheckedIndexedAccess`; `frontend/` inherits
  `@webbpulse/tsconfig/vite-app.json`.
- Lint and format: `uv run ruff check . && uv run ruff format --check .` and
  `uv run bandit -r app -ll` (backend ruff selects only `E`, `F`, `I`; cli adds
  `B`, `UP`); `npm run lint` and `npm run format:check` (eslint + prettier) in
  `frontend/`, `desktop/`, `mobile/`. Target: ruff `ALL` with deliberate excludes,
  typescript-eslint `recommendedTypeChecked` (the expected level), plus
  `tflint`, `shellcheck`, `actionlint`.
