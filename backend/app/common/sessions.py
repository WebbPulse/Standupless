"""Ending a person's signed in sessions, and reading whether one is still live.

A session is a refresh token family in the identity package's own table. Account
deletion ends them in the identity function, and directory deprovisioning ends
them in the workspaces function, so both build the same store here rather than
each knowing the table's name and index. Push reads a session's state here before
every send, which needs only a read of the same table.
"""

from __future__ import annotations

from enum import Enum
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from app.common.session_audit import Revoker


class SessionState(Enum):
    """Whether one session is still signed in."""

    LIVE = "live"
    ENDED = "ended"
    UNKNOWN = "unknown"


def session_state(user_id: str, session_id: str) -> SessionState:
    """Whether one of a person's sessions is live, from its newest refresh generation.

    `UNKNOWN` is a session with no row to read: one started a moment ago that the
    family index does not show yet, or one whose rows have aged out. A session that
    belongs to anyone else reads as ended. The row itself is read consistently, so a
    revocation counts from the moment it lands.

    Args:
        user_id: The person the session should belong to.
        session_id: The session's id, which is its refresh family.

    Returns:
        The session's state. A read that fails raises rather than answering.
    """
    from boto3.dynamodb.conditions import Key
    from webbpulse.dynamodb import Repository
    from webbpulse.identity import REFRESH_FAMILY_INDEX, REFRESH_TOKENS_TABLE, DynamoRefreshTokenStore, is_expired

    from app.common.core.config import get_settings

    if not user_id or not session_id:
        return SessionState.ENDED
    settings = get_settings()
    repository = Repository(
        REFRESH_TOKENS_TABLE,
        prefix=settings.dynamodb_table_prefix,
        endpoint_url=settings.DYNAMODB_ENDPOINT_URL or None,
    )
    page = repository.query(Key("family_id").eq(session_id), index_name=REFRESH_FAMILY_INDEX, limit=1, ascending=False)
    if not page.items:
        return SessionState.UNKNOWN
    record = DynamoRefreshTokenStore(repository).get(str(page.items[0]["token_hash"]))
    if record is None:
        return SessionState.UNKNOWN
    if record.user_id != user_id or record.revoked or is_expired(record.expires_at):
        return SessionState.ENDED
    return SessionState.LIVE


def revoke_refresh_families(user_id: str, *, revoker: "Revoker | None" = None) -> int:
    """Revoke every refresh family the user holds, or nothing when no issuer is configured.

    Answers how many families were live. Access tokens already issued run out on
    their own short lifetime; nothing can refresh them once this returns. Each live
    session is recorded as revoked by `revoker`, or by the person themselves.
    """
    from contextlib import nullcontext

    from app.common.core.config import get_settings
    from app.common.session_audit import refresh_token_store, revoked_by

    settings = get_settings()
    if not settings.IDENTITY_ISSUER or not user_id:
        return 0
    store = refresh_token_store(settings)
    with revoked_by(revoker) if revoker is not None else nullcontext():
        return store.revoke_all_for_user(user_id)
