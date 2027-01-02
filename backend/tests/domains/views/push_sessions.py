"""Sign-in sessions for the push tests, over the identity package's own refresh token store."""

from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

import pytest
from webbpulse.dynamodb import Repository
from webbpulse.identity import (
    REFRESH_TOKENS_TABLE,
    DynamoRefreshTokenStore,
    IdentitySettings,
    IdentityStores,
    RefreshTokenRecord,
    TokenService,
    signing_client,
)
from webbpulse.identity.flows import IdentityFlows

from app.common.core.config import settings
from app.common.db.dynamo.base import utc_now
from app.common.session_audit import refresh_token_store
from app.domains.identity.identity_hooks import StanduplessIdentityHooks

IDENTITY_ENVIRONMENT = {
    "IDENTITY_ISSUER": "http://identity.test/api/auth",
    "IDENTITY_AUDIENCE": "standupless",
    "IDENTITY_ENVIRONMENT": "test",
    "IDENTITY_SIGNER": "local",
    "IDENTITY_SIGNING_KEY_ARNS": '["arn:aws:kms:us-west-2:000000000000:key/test-signing-key"]',
}


def identity_flows(monkeypatch: pytest.MonkeyPatch) -> IdentityFlows:
    """The identity package's own sign-out code over the store the product gives it."""
    for key, value in IDENTITY_ENVIRONMENT.items():
        monkeypatch.setenv(key, value)
    identity_settings = IdentitySettings()  # pyright: ignore[reportCallIssue]
    return IdentityFlows(
        identity_settings,
        StanduplessIdentityHooks(),
        IdentityStores(refresh_tokens=refresh_token_store(settings)),
        TokenService(identity_settings, signing_client(identity_settings)),
    )


def refresh_token_rows() -> DynamoRefreshTokenStore:
    """The refresh token store with no event sink, so a test sees only what it asks for."""
    return DynamoRefreshTokenStore(Repository(REFRESH_TOKENS_TABLE, prefix=settings.dynamodb_table_prefix))


def start_session(user_id: str, *, lifetime: timedelta = timedelta(days=30)) -> str:
    """Sign someone in, answering the session id. A negative `lifetime` is one already expired."""
    now = utc_now()
    session_id = uuid4().hex
    refresh_token_rows().put(
        RefreshTokenRecord(
            token_hash=uuid4().hex,
            family_id=session_id,
            user_id=user_id,
            generation=1,
            created_at=now.isoformat(),
            expires_at=int((now + lifetime).timestamp()),
            family_started_at=now.isoformat(),
        )
    )
    return session_id


def end_session(session_id: str) -> None:
    """Revoke a session without telling anything else, as a lost event would leave it."""
    refresh_token_rows().revoke_family(session_id)
