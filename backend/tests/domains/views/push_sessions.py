"""Sign-in sessions for the push tests, over the identity package's own refresh token store."""

from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

from webbpulse.dynamodb import Repository
from webbpulse.identity import REFRESH_TOKENS_TABLE, DynamoRefreshTokenStore, RefreshTokenRecord

from app.common.core.config import settings
from app.common.db.dynamo.base import utc_now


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
