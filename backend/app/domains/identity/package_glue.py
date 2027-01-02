"""Mounts the `webbpulse.identity` package router onto the identity domain.

The router carries the issuer's own path, so it is mounted with no prefix; a
prefix would double every path to `/api/auth/api/auth/...`.

The signing client follows the package's own `IDENTITY_SIGNER` switch rather than
being a `boto3.client("kms")` this module names, so a local stack signs in process
with no AWS credential at all. The package refuses the local signer in production,
so the switch cannot put a seed derived key in front of real users.

The OAuth 2.1 authorization server mounts behind the package's `mcp_oauth_enabled`
switch. Its stores are built only when that switch is on, because they are the one
thing the package refuses to mount without, and a deployment that does not host an
MCP resource should reach none of their tables.

Single sign-on mounts whenever configuration names a master key source, either the
app secret every deployed environment carries or `IDENTITY_TOTP_MASTER_KEY`. Its
OIDC states and links are the package's own TTL tables, and a SAML assertion id is
claimed in the `idempotency` table, whose rows expire on their TTL, so a replayed
response is refused by every execution environment and no claim outlives the
assertion it guards.

Nothing here reads Secrets Manager while the application is built. The OAuth client
secrets and the single sign-on cipher are both lazy, so the first sign-in that needs
one pays for the read and a cold start that serves anything else never does.
"""

from __future__ import annotations

import os
from functools import partial
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover
    from fastapi import APIRouter
    from webbpulse.identity import IdentityEventSink, LazyCipher

    from app.common.api.dependencies.repositories import Repositories
    from app.common.core.config import Settings

IDENTITY_ROUTER_VERSION = "1.0.0"

SESSION_BOOT_REPOSITORIES = ("memberships", "workspaces")
"""The repositories the token responses' boot data reads, all within the identity function's read grants."""

OAUTH_SECRET_KEYS = {
    "google": "OAUTH_GOOGLE_CLIENT_SECRET",
    "github": "OAUTH_GITHUB_CLIENT_SECRET",
    "apple": "OAUTH_APPLE_CLIENT_SECRET",
}

IDENTITY_ENV_PREFIX = "IDENTITY_"
"""The prefix the package reads each `IdentitySettings` field from the environment under."""


def derived_identity_fields(settings: "Settings") -> dict[str, Any]:
    """The `IdentitySettings` fields a deployed environment derives rather than reads.

    Each follows from a product setting the function already has: the environment, the
    product name, the SPA origin, the issuer, the sender and configuration set the
    product's own mail uses, and the mobile app's id, which Apple's account notifications
    may name as their audience instead of the Services ID the package always accepts. Two
    are product policy rather than configuration: TOTP seeds
    are sealed with the app secret's master key, and a re-authorization keeps the scopes
    a client already holds. A field whose `IDENTITY_*` variable is set, even empty, keeps
    the variable's value. Nothing is derived without `RESOURCE_PREFIX`, which is the state
    of a local run and of the test suite, so those keep the package's defaults.

    Args:
        settings: The product settings.

    Returns:
        Each derived field's value, keyed by its `IdentitySettings` field name, leaving out
        every field the environment names.
    """
    if not settings.RESOURCE_PREFIX.strip():
        return {}
    frontend = settings.frontend_base_url
    derived: dict[str, Any] = {
        "environment": settings.APP_ENVIRONMENT,
        "product_name": settings.PROJECT_NAME,
        "rp_name": settings.PROJECT_NAME,
        "frontend_base_url": frontend,
        "mcp_login_url": f"{frontend}/login",
        "webauthn_origins": [frontend],
        "support_email": settings.support_email,
        "totp_cipher": "secret",
        "mcp_include_granted_scopes": True,
        "apple_notification_audiences": [settings.apns_topic],
    }
    if settings.EMAIL_FROM:
        derived["email_from"] = settings.EMAIL_FROM
    if settings.SES_CONFIGURATION_SET:
        derived["ses_configuration_set"] = settings.SES_CONFIGURATION_SET
    issuer = settings.IDENTITY_ISSUER.strip().rstrip("/")
    if issuer:
        derived["oauth_redirect_uris"] = [f"{issuer}/oauth/callback"]
    named = {key.upper() for key in os.environ}
    return {field: value for field, value in derived.items() if f"{IDENTITY_ENV_PREFIX}{field.upper()}" not in named}


def build_identity_settings(settings: "Settings") -> Any:
    """`IdentitySettings` for this product, from the environment and the product settings.

    Most fields arrive through an `IDENTITY_*` variable Terraform sets. Those that follow
    from a product setting come from `derived_identity_fields` instead, which keeps the
    function's environment under Lambda's 4 KB limit. Raises `ValidationError` on a bad
    environment.

    `mcp_scopes_supported` is pinned to this product's scope set. The authorization
    server may grant only what a route will honour, and an environment that could set
    the two apart would mint tokens carrying scopes no route has ever heard of.

    `unverified_sessions` is off, so registration answers a new address and a taken one
    with the same 403 `EMAIL_VERIFICATION_REQUIRED` and no session, and the answer never
    says which addresses have accounts (SEC-53). An unconfirmed account may still sign in,
    so the pending verification screen stays reachable after sign up.

    The email logo, accents and theme come from `app.common.email.brand`, so the sign
    in and password emails the package sends share the product emails' brand. The logo URL is
    built from the frontend origin of this environment rather than another variable.
    """
    from webbpulse.identity import IdentitySettings

    from app.common.email.brand import BRAND_ACCENT, BRAND_ACCENT_DARK, EMAIL_THEME, logo_url
    from app.domains.identity.oauth_server_glue import MCP_SCOPES

    return IdentitySettings(  # pyright: ignore[reportCallIssue]
        **derived_identity_fields(settings),
        mcp_scopes_supported=list(MCP_SCOPES),
        unverified_sessions=False,
        registration_attributes=["display_name"],
        logo_url=logo_url(),
        email_accent_color=BRAND_ACCENT,
        email_dark_accent_color=BRAND_ACCENT_DARK,
        email_theme=EMAIL_THEME,
    )


def passkey_second_factor(identity_settings: Any) -> bool:
    """Whether a passkey answers the login MFA challenge, which needs passkeys and TOTP both on."""
    return bool(
        identity_settings.passkeys_enabled
        and identity_settings.passkeys_second_factor
        and identity_settings.totp_enabled
    )


def build_identity_stores(settings: "Settings", *, events: "IdentityEventSink | None" = None) -> Any:
    """Every identity store over this product's tables, the `api-keys` store included.

    The `api-keys` store is what lets the users-table stream purge delete a deleted
    user's API keys. The identity module creates that table and its role policy covers
    it, so opting in cannot fail the purge on a missing grant.

    Args:
        settings: The product settings naming the table prefix and endpoint.
        events: Told of each refresh token written and each session revoked, or `None`
            to audit nothing.

    Returns:
        The package's `IdentityStores`.
    """
    from webbpulse.identity import dynamo_stores

    return dynamo_stores(
        settings.dynamodb_table_prefix,
        endpoint_url=settings.DYNAMODB_ENDPOINT_URL or None,
        api_keys=True,
        events=events,
    )


def build_router(settings: "Settings") -> "APIRouter":
    """The identity router, mounted by the caller with no prefix of its own.

    Which route groups mount depends on what is supplied: credentials mount the
    flow routes, an email sender and token store the email routes, and so on.
    The refresh token and login attempt stores carry `SessionAuditSink` as their
    event sink, and every route captures its request, so sign-ins, revoked
    sessions and failed sign-ins reach the workspace audit log with the address and client that made them. A
    consent post also keeps its authorization parameters, which the consent store's
    third-party app gate needs to send a held member to the request page.
    """
    from fastapi import APIRouter, Depends
    from webbpulse.identity import build_identity_router, dynamo_login_attempts, signing_client
    from webbpulse.security import LazySecrets

    from app.common.session_audit import capture_request, client_names_from, session_audit_sink
    from app.domains.identity.app_approval_gate import capture_consent_request
    from app.domains.identity.consent_theme import build_consent_theme
    from app.domains.identity.identity_hooks import StanduplessIdentityHooks

    identity_settings = build_identity_settings(settings)

    from app.domains.identity.oauth_server_glue import (
        build_oauth_server_stores,
        build_refresh_guard,
        refresh_allowed,
        resolve_tenants,
    )

    oauth_server_stores = build_oauth_server_stores(settings) if identity_settings.mcp_oauth_enabled else None

    client_names = client_names_from(oauth_server_stores.clients) if oauth_server_stores is not None else None
    events = session_audit_sink(settings, client_names=client_names)
    stores = build_identity_stores(settings, events=events)

    hooks = StanduplessIdentityHooks(
        totp_factors=stores.totp_factors if identity_settings.totp_enabled else None,
        passkeys=stores.passkeys if passkey_second_factor(identity_settings) else None,
        boot_repositories=session_boot_repositories,
    )

    router = build_identity_router(
        identity_settings,
        hooks,
        stores,
        kms_client=signing_client(identity_settings),
        service="standupless-identity",
        version=IDENTITY_ROUTER_VERSION,
        attempts=dynamo_login_attempts(
            settings.dynamodb_table_prefix,
            endpoint_url=settings.DYNAMODB_ENDPOINT_URL or None,
            events=events,
        ),
        email_sender=build_email_sender(identity_settings),
        oauth_client_secrets=LazySecrets(partial(build_oauth_client_secrets, settings)),
        oauth_server_stores=oauth_server_stores,
        session_tenant_resolver=partial(resolve_tenants, has_two_factor=hooks.has_two_factor),
        refresh_guard=refresh_allowed if oauth_server_stores is None else build_refresh_guard(oauth_server_stores),
        consent_theme=build_consent_theme(),
        sso=build_sso_service(identity_settings, hooks, stores),
    )
    audited = APIRouter()
    audited.include_router(router, dependencies=[Depends(capture_request), Depends(capture_consent_request)])
    return audited


def session_boot_repositories() -> Repositories:
    """The read-only bundle the token responses' boot data reads through.

    It carries only `memberships` and `workspaces`, the identity function's read
    grants, and refuses writes, so the boot payload cannot reach a table the
    function's IAM policy does not allow or change anything it reads.

    Returns:
        A new bundle, which builds its repositories only when first read.
    """
    from app.common.api.dependencies.repositories import build_bundle

    return build_bundle(SESSION_BOOT_REPOSITORIES, name="identity-session-boot", read_only=SESSION_BOOT_REPOSITORIES)


def build_sso_service(identity_settings: Any, hooks: Any, stores: Any) -> Any:
    """The single sign-on service, or `None` when configuration names no master key source.

    `None` mounts no single sign-on route at all, which is what a test application
    without an app secret wants. The decision reads configuration only; the cipher
    itself is built on the first seal or open, so building the service reads no
    secret. The URL guard trusts provider hosts only on the local stack, where the
    test provider runs over HTTP on loopback.

    Args:
        identity_settings: The package's `IdentitySettings`.
        hooks: The product's identity hooks.
        stores: The identity stores, which must carry the OAuth state and link stores.

    Returns:
        The `SsoService`, or `None` when single sign-on is not configured.
    """
    import logging

    from webbpulse.identity import PublicUrlGuard, SsoService

    from app.common.db.dynamo.idempotency import IdempotencyRepository
    from app.common.sso import sso_master_key_configured, trusted_provider_hosts
    from app.domains.identity.sso_hooks import StanduplessSsoHooks

    if not sso_master_key_configured():
        logging.getLogger(__name__).info(
            "Single sign-on is not mounted: no master key is configured.",
            extra={"event": "sso.unavailable"},
        )
        return None

    return SsoService(
        identity_settings,
        hooks,
        StanduplessSsoHooks(),
        states=stores.require_oauth_states(),
        links=stores.require_oauth_links(),
        cipher=build_sso_cipher(),
        url_guard=PublicUrlGuard(trusted_hosts=trusted_provider_hosts()),
        saml_replay=IdempotencyRepository().event_store,
    )


def build_sso_cipher() -> "LazyCipher":
    """The cipher single sign-on opens a connection's client secret with, built on first use.

    Returns:
        A `LazyCipher` whose first seal or open resolves the master key through
        `app.common.sso.sso_cipher`, and which keeps that cipher afterwards.
    """
    from webbpulse.identity import LazyCipher

    from app.common.sso import sso_cipher

    return LazyCipher(sso_cipher)


def build_oauth_client_secrets(settings: "Settings") -> dict[str, str]:
    """The OAuth client secrets from the single app secret, possibly empty.

    An empty result is correct: with no client id the package declares no OAuth
    route. The environment is consulted ahead of the secret, as elsewhere.
    """
    import os

    from webbpulse.security import app_secrets

    arn = os.environ.get("APP_SECRETS_ARN", "") or settings.APP_SECRETS_ARN

    from_env = {provider: os.environ[key] for provider, key in OAUTH_SECRET_KEYS.items() if os.environ.get(key)}
    if len(from_env) == len(OAUTH_SECRET_KEYS) or not arn:
        return from_env

    loaded = app_secrets(arn)
    return {
        provider: from_env.get(provider) or loaded[key]
        for provider, key in OAUTH_SECRET_KEYS.items()
        if from_env.get(provider) or loaded.get(key)
    }


def build_email_sender(identity_settings: Any) -> Any:
    """The `EmailSender` for the email routes, or `None` when SES is absent.

    `None` is a supported state: the package then declares no email route rather
    than several that answer 503. The client is built here, never at import. The
    sender sits behind the same per-recipient cap as product mail, with
    verification and reset counted as transactional so notifications cannot use up
    their allowance, and uses the package's client, which gives up on SES before a
    request runs out of time.
    """
    if not identity_settings.email_from:
        return None

    from webbpulse.identity.email import SesV2EmailSender, build_ses_client

    from app.common.email.cap import capped

    return capped(SesV2EmailSender.from_settings(identity_settings, build_ses_client()))
