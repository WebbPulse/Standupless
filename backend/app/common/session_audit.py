"""Sign-ins, session revocations and failed sign-ins in the workspace audit log.

The identity package's refresh token and login attempt stores tell an
`IdentityEventSink` of each write after it lands, and `SessionAuditSink` is the one
this product hands them. A session is a refresh family: the first generation is
the sign-in, and rotation writes later generations, which record nothing, so a
refresh never adds a row.

A session belongs to a person rather than a workspace, so its events land in
every workspace the person is a member of, or in the one workspace an MCP client
was authorized for.

Who ended a session is read from `revoked_by` when the product revokes on
someone's behalf, and otherwise from the package route the request reached.
Failed sign-ins are recorded only for an account that exists, and at most a few
times per account in a window, so a password spray cannot flood the log and the
log never says whether an address has an account.

The sink also takes a session's phones off push as it ends, which is the one place
every route that ends a session reaches. Push checks the session again before each
send, so a phone this misses still hears nothing.

Every write is best effort: a failed audit row is logged and never fails the
sign-in or the revocation it describes.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, AsyncIterator, Mapping

from fastapi import Request
from webbpulse.identity import DynamoRefreshTokenStore, IgnoreIdentityEvents

if TYPE_CHECKING:  # pragma: no cover
    from webbpulse.identity import LoginAttempt, LoginAttemptStore, RefreshTokenRecord

_log = logging.getLogger(__name__)

MCP_DEVICE_PREFIX = "mcp:"

FAILURE_WINDOW = timedelta(minutes=15)

FAILURES_PER_WINDOW = 3
"""How many failed sign-ins one account records per window before the rest go unrecorded."""

USER_AGENT_LIMIT = 256

ClientNames = Callable[[str], str]


@dataclass(frozen=True)
class Revoker:
    """Who ended a session and why, when the product revokes on someone's behalf.

    `workspace_ids` are workspaces the event lands in beside the person's current
    memberships, for a revocation that runs after the membership is gone.
    """

    id: str
    kind: str = "user"
    source: str = "web"
    ip: str = ""
    reason: str = "revoked"
    workspace_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class CapturedRequest:
    """The parts of an identity request the audit rows need."""

    path: str
    ip: str
    user_agent: str


_revoker: ContextVar[Revoker | None] = ContextVar("session_audit_revoker", default=None)

_request: ContextVar[CapturedRequest | None] = ContextVar("session_audit_request", default=None)


@contextmanager
def revoked_by(revoker: Revoker) -> Iterator[None]:
    """Attribute every session revoked inside this block to `revoker`."""
    token = _revoker.set(revoker)
    try:
        yield
    finally:
        _revoker.reset(token)


async def capture_request(request: Request) -> AsyncIterator[None]:
    """A route dependency that keeps the request's path, address and user agent for the stores."""
    from app.common.api.dependencies.authz import client_ip_of

    token = _request.set(
        CapturedRequest(
            path=request.url.path,
            ip=client_ip_of(request),
            user_agent=request.headers.get("user-agent", "")[:USER_AGENT_LIMIT],
        )
    )
    try:
        yield
    finally:
        try:
            _request.reset(token)
        except ValueError:
            _request.set(None)


def _route_revoker(owner_id: str) -> Revoker:
    """Who ended a session, read from the revoker in force or the package route that ran."""
    explicit = _revoker.get()
    if explicit is not None:
        return explicit
    captured = _request.get()
    if captured is None:
        return Revoker(id=owner_id)
    path = captured.path.rstrip("/")
    if path.endswith("/refresh") or path.endswith("/token"):
        return Revoker(id="system", kind="system", source="system", ip=captured.ip, reason="refresh_refused")
    if path.endswith("/revoke"):
        return Revoker(id=owner_id, source="mcp", ip=captured.ip, reason="client_revoked")
    reasons = (
        ("/sessions/revoke-others", "sign_out_others"),
        ("/logout-all", "signed_out_everywhere"),
        ("/logout", "signed_out"),
        ("/password", "password_changed"),
        ("/reset/confirm", "password_reset"),
    )
    reason = next((label for suffix, label in reasons if path.endswith(suffix)), "revoked")
    return Revoker(id=owner_id, ip=captured.ip, reason=reason)


def _client_id(device: str) -> str:
    """The OAuth client a family was started for, or empty for a browser or app session."""
    if not device.startswith(MCP_DEVICE_PREFIX):
        return ""
    return device[len(MCP_DEVICE_PREFIX) :].split(":", 1)[0]


def _tenant(device: str) -> str:
    """The workspace an MCP family was bound to, or empty when it names none."""
    if not device.startswith(MCP_DEVICE_PREFIX):
        return ""
    parts = device[len(MCP_DEVICE_PREFIX) :].split(":", 1)
    return parts[1] if len(parts) > 1 else ""


def _workspaces(user_id: str, device: str, extra: Iterable[str] = ()) -> list[str]:
    """The workspaces a session event lands in, in a stable order."""
    from app.common.db.dynamo.memberships import MembershipRepository

    member_of = [membership.workspace_id for membership in MembershipRepository().list_workspaces_for_user(user_id)]
    candidates = dict.fromkeys([*member_of, *extra])
    tenant = _tenant(device)
    if tenant:
        return [tenant] if tenant in candidates else []
    return [workspace_id for workspace_id in candidates if workspace_id]


def _method(amr: Iterable[str]) -> list[str]:
    """The sign-in methods a stored `amr` names, without its single sign-on connection marker."""
    from webbpulse.identity.sso import strip_sso_markers

    return list(strip_sso_markers(tuple(amr)))


def _label(record: "RefreshTokenRecord", client_name: str) -> str:
    """How the audit page names a session: the client app, or the browser and platform."""
    if client_name:
        return client_name
    product = record.client or record.browser
    described = " on ".join(part for part in (product, record.platform) if part)
    return described or record.device or "Session"


def _write(
    workspace_ids: Iterable[str],
    event: str,
    *,
    actor_id: str,
    actor_kind: str,
    source: str,
    ip: str,
    amr: tuple[str, ...] = (),
    target_type: str,
    target_id: str,
    target_label: str,
    after: Mapping[str, Any] | None = None,
) -> None:
    """Record one event in each workspace, never raising."""
    from app.common import audit
    from app.common.api.dependencies.repositories import build_bundle

    repositories = build_bundle(("audit",), name="identity-sessions")
    for workspace_id in workspace_ids:
        try:
            audit.record_system(
                repositories,
                workspace_id,
                event,
                actor_id=actor_id,
                actor_kind=actor_kind,
                source=source,
                ip=ip,
                amr=amr,
                target_type=target_type,
                target_id=target_id,
                target_label=target_label,
                after=after,
            )
        except Exception:
            _log.warning("session_audit_failed", extra={"event": event, "workspace_id": workspace_id}, exc_info=True)


def _forget_push_devices(record: "RefreshTokenRecord") -> None:
    """Remove the phones a session registered, never raising."""
    from app.common.api.dependencies.repositories import build_bundle

    try:
        devices = build_bundle(("inbox",), name="identity-push-devices").inbox.push_devices
        devices.remove_for_session(record.user_id, record.family_id)
    except Exception as exc:
        _log.warning("session_push_removal_failed", extra={"error_type": type(exc).__name__})


def _lookup_name(client_names: ClientNames | None, client_id: str) -> str:
    """The registered name of an OAuth client, or empty when it cannot be read."""
    if not client_id or client_names is None:
        return ""
    try:
        return client_names(client_id)
    except Exception:
        return ""


class SessionAuditSink(IgnoreIdentityEvents):
    """The identity event sink recording sign-ins, revoked sessions and failed sign-ins.

    The package's refresh token and login attempt stores call it after each write
    lands, and log any failure it raises rather than failing the write.
    """

    def __init__(self, *, client_names: ClientNames | None = None, attempts: LoginAttemptStore | None = None) -> None:
        """Bind the sink.

        Args:
            client_names: Resolves an OAuth client id to its registered name.
            attempts: Reads recent login attempts, which throttles failed sign-ins; with
                none, no failed sign-in is recorded.
        """
        self._client_names = client_names
        self._attempts = attempts

    def on_refresh_token_issued(self, record: RefreshTokenRecord) -> None:
        """Record `session.created` when the generation starts a family.

        Args:
            record: The generation as it was written.
        """
        if record.generation != 1:
            return
        client_id = _client_id(record.device)
        client_name = _lookup_name(self._client_names, client_id)
        captured = _request.get()
        after: dict[str, Any] = {
            "method": _method(record.amr),
            "device": record.device,
            "client": record.client,
            "platform": record.platform,
            "browser": record.browser,
        }
        if client_id:
            after["client_id"] = client_id
            after["client_name"] = client_name or client_id
        if captured is not None and captured.user_agent:
            after["user_agent"] = captured.user_agent
        _write(
            _workspaces(record.user_id, record.device),
            "session.created",
            actor_id=record.user_id,
            actor_kind="user",
            source="mcp" if client_id else "web",
            ip=record.ip_first_seen or (captured.ip if captured is not None else ""),
            amr=tuple(record.amr),
            target_type="session",
            target_id=record.family_id,
            target_label=_label(record, client_name),
            after=after,
        )

    def on_refresh_token_revoked(self, record: RefreshTokenRecord) -> None:
        """Take the ended session's phones off push, then record `session.revoked`.

        Args:
            record: The family's newest generation as it was before the revocation.
        """
        _forget_push_devices(record)
        revoker = _route_revoker(record.user_id)
        client_id = _client_id(record.device)
        client_name = _lookup_name(self._client_names, client_id)
        after: dict[str, Any] = {"reason": revoker.reason, "user_id": record.user_id, "device": record.device}
        if client_id:
            after["client_id"] = client_id
        _write(
            _workspaces(record.user_id, record.device, revoker.workspace_ids),
            "session.revoked",
            actor_id=revoker.id,
            actor_kind=revoker.kind,
            source=revoker.source,
            ip=revoker.ip,
            target_type="session",
            target_id=record.family_id,
            target_label=_label(record, client_name),
            after=after,
        )

    def on_login_attempt_failed(self, attempt: LoginAttempt) -> None:
        """Record `auth.sign_in_failed` against a known account, a few per window.

        Args:
            attempt: The attempt as it was passed to the store, already written.
        """
        method = _failure_method(attempt)
        if not method or self._recent_failures(attempt.identity_key) > FAILURES_PER_WINDOW:
            return
        _write(
            _workspaces(attempt.user_id, ""),
            "auth.sign_in_failed",
            actor_id=attempt.user_id,
            actor_kind="user",
            source="web",
            ip=attempt.ip,
            target_type="member",
            target_id=attempt.user_id,
            target_label="",
            after={"method": method, "device": attempt.user_agent},
        )

    def _recent_failures(self, identity_key: str) -> int:
        """How many failures this key holds inside the window, this one included.

        Answers past the cap when there is no reader or the rows cannot be read, so an
        unreadable window records nothing.
        """
        if self._attempts is None:
            return FAILURES_PER_WINDOW + 1
        cutoff = datetime.now(UTC) - FAILURE_WINDOW
        try:
            rows = self._attempts.recent(identity_key, limit=FAILURES_PER_WINDOW * 4)
        except Exception:
            return FAILURES_PER_WINDOW + 1
        return sum(1 for row in rows if row.outcome == "failure" and _after(row.attempted_at, cutoff))


def _failure_method(attempt: "LoginAttempt") -> str:
    """`password` or `second_factor` for an auditable failure, empty for anything else.

    An attempt with no account, or one written under the address key, records nothing.
    """
    if attempt.outcome != "failure" or not attempt.user_id:
        return ""
    if attempt.identity_key.startswith("email#"):
        return "password"
    if attempt.identity_key.startswith("mfa#"):
        return "second_factor"
    return ""


def _after(stamp: str, cutoff: datetime) -> bool:
    """Whether an ISO timestamp falls after `cutoff`, treating an unreadable one as recent."""
    try:
        moment = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return True
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment > cutoff


def refresh_token_store(settings: Any, *, client_names: ClientNames | None = None) -> DynamoRefreshTokenStore:
    """The package's refresh token store over this environment's table, auditing through `SessionAuditSink`."""
    from webbpulse.dynamodb import Repository
    from webbpulse.identity import REFRESH_TOKENS_TABLE

    return DynamoRefreshTokenStore(
        Repository(
            REFRESH_TOKENS_TABLE,
            prefix=settings.dynamodb_table_prefix,
            endpoint_url=settings.DYNAMODB_ENDPOINT_URL or None,
        ),
        events=SessionAuditSink(client_names=client_names),
    )


def login_attempt_store(settings: Any) -> LoginAttemptStore:
    """The package's login attempt store over this environment's table, auditing through `SessionAuditSink`."""
    from webbpulse.identity import dynamo_login_attempts

    return dynamo_login_attempts(
        settings.dynamodb_table_prefix,
        endpoint_url=settings.DYNAMODB_ENDPOINT_URL or None,
        events=session_audit_sink(settings),
    )


def session_audit_sink(settings: Any, *, client_names: ClientNames | None = None) -> SessionAuditSink:
    """The session audit sink, reading recent attempts from this environment's `login-attempts` table."""
    from webbpulse.identity import dynamo_login_attempts

    reader = dynamo_login_attempts(settings.dynamodb_table_prefix, endpoint_url=settings.DYNAMODB_ENDPOINT_URL or None)
    return SessionAuditSink(client_names=client_names, attempts=reader)


def client_names_from(clients: Any) -> ClientNames:
    """A client name lookup over an OAuth client store, falling back to the id."""

    def name(client_id: str) -> str:
        client = clients.get(client_id)
        return client.client_name if client is not None and client.client_name else client_id

    return name
