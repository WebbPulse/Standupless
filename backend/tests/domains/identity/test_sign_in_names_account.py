"""Every way to sign in ends in an access token that names the person's own account.

The web client ties its session to the account a token names and refuses a token that
names none, so a sign-in method that left it out would lock its people out. The flows
here are the deployed ones, over this product's settings, hooks and stores. What an
outside provider or a passkey proves is taken as proven, and everything after it, up to
the signed token, runs.
"""

from __future__ import annotations

import base64
import hashlib
import json
import time
from collections.abc import Callable, Iterator
from typing import Any, Final

import pytest
from webbpulse.identity import signing_client
from webbpulse.identity.flows import AuthResult, IdentityFlows, LoginRejected, MfaChallengeRequired
from webbpulse.identity.passkeys import AssertionResult, PasskeyService
from webbpulse.identity.service import TokenService
from webbpulse.identity.totp import current_step, generate_code

from app.domains.identity.identity_hooks import StanduplessIdentityHooks
from app.domains.identity.package_glue import build_identity_settings, build_identity_stores

EMAIL: Final = "member@example.com"
PASSWORD: Final = "a long first password"
SCHEME: Final = "standupless"
VERIFIER: Final = "v" * 64

IDENTITY_ENVIRONMENT: Final = {
    "IDENTITY_ISSUER": "http://identity.test/api/auth",
    "IDENTITY_AUDIENCE": "standupless",
    "IDENTITY_ENVIRONMENT": "test",
    "IDENTITY_SIGNER": "local",
    "IDENTITY_SIGNING_KEY_ARNS": '["arn:aws:kms:us-west-2:000000000000:key/test-signing-key"]',
    "IDENTITY_REGISTRATION_ENABLED": "true",
    "IDENTITY_PASSKEYS_ENABLED": "true",
    "IDENTITY_PASSKEYS_SECOND_FACTOR": "true",
    "IDENTITY_RP_ID": "localhost",
    "IDENTITY_WEBAUTHN_ORIGINS": '["http://localhost:5173"]',
    "IDENTITY_TOTP_CIPHER": "secret",
    "IDENTITY_TOTP_MASTER_KEY": base64.b64encode(b"m" * 32).decode(),
    "IDENTITY_DESKTOP_HANDOFF_SCHEMES": json.dumps([SCHEME]),
}


@pytest.fixture
def identity_tables(dynamo_tables: None, rate_limits_table: None) -> None:
    """The identity package's own tables, beside the product tables the domain carries."""
    from webbpulse.identity.api_keys import API_KEYS_TABLE
    from webbpulse.identity.oauth import OAUTH_LINKS_TABLE
    from webbpulse.identity.share_tokens import SHARE_TOKENS_TABLE
    from webbpulse.identity.storage import TABLES

    from app.common.core.config import settings
    from app.common.db.dynamo.client import get_client

    already = {API_KEYS_TABLE, SHARE_TOKENS_TABLE, OAUTH_LINKS_TABLE}
    client = get_client()
    for spec in TABLES:
        if spec.logical_name not in already:
            client.create_table(**spec.create_table_request(settings.dynamodb_table_prefix))


@pytest.fixture
def flows(identity_tables: None, repositories: Any, monkeypatch: pytest.MonkeyPatch) -> Iterator[IdentityFlows]:
    """The sign-in flows over this product's settings, hooks and stores, with one registered person."""
    from app.common.core.config import settings

    for key, value in IDENTITY_ENVIRONMENT.items():
        monkeypatch.setenv(key, value)
    identity_settings = build_identity_settings(settings)
    stores = build_identity_stores(settings)
    client = signing_client(identity_settings)
    built = IdentityFlows(
        identity_settings,
        StanduplessIdentityHooks(
            users=repositories.users, totp_factors=stores.totp_factors, boot_repositories=lambda: repositories
        ),
        stores,
        TokenService(identity_settings, client),
        kms_client=client,
    )
    with pytest.raises(LoginRejected):
        built.register(email=EMAIL, password=PASSWORD, attributes={"display_name": "Member"})
    yield built


@pytest.fixture
def person(flows: IdentityFlows, repositories: Any) -> dict[str, Any]:
    """The registered person's row, as the flows hand it on."""
    user = repositories.users.get_by_email(EMAIL)
    assert user is not None
    return user.model_dump(mode="json")


def _account_of(token: str) -> str | None:
    """The account a token names, read as the web client reads it.

    Args:
        token: An access token.

    Returns:
        The `sub` claim, or None when there is none.
    """
    payload = token.split(".")[1]
    claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    return claims.get("sub")


def _with_password(flows: IdentityFlows, person: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> AuthResult:
    """Sign in with the email and password."""
    return flows.login(email=EMAIL, password=PASSWORD)


def _with_password_and_code(
    flows: IdentityFlows, person: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> AuthResult:
    """Sign in with the password and then a recovery code of an activated authenticator app."""
    enrolment = flows.begin_totp_enrolment(user_id=person["id"], account_name=EMAIL)
    codes = flows.activate_totp(user_id=person["id"], code=generate_code(enrolment.secret, step=current_step()))
    with pytest.raises(MfaChallengeRequired) as challenged:
        flows.login(email=EMAIL, password=PASSWORD)
    return flows.complete_mfa(ticket=challenged.value.challenge.ticket, code=codes.codes[0])


def _with_passkey(flows: IdentityFlows, person: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> AuthResult:
    """Sign in with a passkey whose assertion is taken as verified."""
    verified = AssertionResult(user_id=person["id"], credential_id="passkey", user_verified=True, amr=["swk"])
    monkeypatch.setattr(PasskeyService, "finish_login", lambda *_args, **_kwargs: verified)
    return flows.login_with_passkey(challenge_id="challenge", credential={})


def _with_google(flows: IdentityFlows, person: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> AuthResult:
    """Sign in through a completed Google callback."""
    return flows.issue_for_oauth(person, provider="google")


def _with_github(flows: IdentityFlows, person: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> AuthResult:
    """Sign in through a completed GitHub callback."""
    return flows.issue_for_oauth(person, provider="github")


def _with_apple(flows: IdentityFlows, person: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> AuthResult:
    """Sign in through a completed Apple callback."""
    return flows.issue_for_oauth(person, provider="apple")


def _with_oidc(flows: IdentityFlows, person: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> AuthResult:
    """Sign in through a workspace's OpenID Connect provider."""
    return flows.issue_for_sso(person, connection_id="connection", protocol="oidc")


def _with_saml(flows: IdentityFlows, person: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> AuthResult:
    """Sign in through a workspace's SAML provider."""
    return flows.issue_for_sso(person, connection_id="connection", protocol="saml")


def _with_desktop_handoff(flows: IdentityFlows, person: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> AuthResult:
    """Sign the desktop app in from a signed-in browser."""
    browser = flows.login(email=EMAIL, password=PASSWORD)
    digest = hashlib.sha256(VERIFIER.encode()).digest()
    minted = flows.mint_desktop_handoff(
        user_id=person["id"],
        session_id=browser.family_id,
        token_amr=["pwd"],
        auth_time=int(time.time()),
        code_challenge=base64.urlsafe_b64encode(digest).rstrip(b"=").decode(),
        code_challenge_method="S256",
        scheme=SCHEME,
    )
    return flows.exchange_desktop_handoff(code=minted.code, code_verifier=VERIFIER, scheme=SCHEME)


@pytest.mark.parametrize(
    "sign_in",
    [
        _with_password,
        _with_password_and_code,
        _with_passkey,
        _with_google,
        _with_github,
        _with_apple,
        _with_oidc,
        _with_saml,
        _with_desktop_handoff,
    ],
)
def test_a_sign_in_and_its_refresh_name_the_account(
    sign_in: Callable[[IdentityFlows, dict[str, Any], pytest.MonkeyPatch], AuthResult],
    flows: IdentityFlows,
    person: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The first token names the person, and so does the one a page load refreshes it for."""
    signed_in = sign_in(flows, person, monkeypatch)
    assert _account_of(signed_in.access_token) == person["id"]

    refreshed = flows.refresh(signed_in.refresh_token)
    assert _account_of(refreshed.access_token) == person["id"]
