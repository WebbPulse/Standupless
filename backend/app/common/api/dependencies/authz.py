"""The one place a workspace or team authorization decision is made.

Every tenant-scoped route depends on `require(...)` naming the capability it
needs, and gets back an `AuthzContext`. Nothing else in the product reads a role
or compares a membership, so widening access is a one-line diff here rather than
a condition quietly missing from a route.

It fails closed at each step, in the order design section 2 fixes: the workspace
id comes from the path, claims that will not read are a 401, a missing membership
is a 404 on the workspace so a non-member cannot probe for existence, a guest on
a team route needs an explicit team membership, so does anyone on a private
team's content, and only then is the declared capability checked against the
caller's role.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any, Callable, Iterable, Optional

from fastapi import Depends, HTTPException, Path, Request, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from webbpulse.identity import SECOND_FACTOR_METHODS, amr_of, auth_time_of, is_recently_authenticated
from webbpulse.identity.api_keys import ACTOR_CLAIM as API_KEY_ACTOR_CLAIM
from webbpulse.identity.api_keys import TENANT_CLAIM as API_KEY_TENANT_CLAIM
from webbpulse.identity.api_keys import effective_scopes
from webbpulse.identity.claims import email_unverified, require_verified_email

from app.common.api.dependencies.identity_claims import UNAUTHENTICATED_DETAIL, identity_claims
from app.common.api.dependencies.repositories import (
    RepositoryBundle,
    RepositoryNotInBundle,
    get_repositories,
    repositories_for,
)
from app.common.db.dynamo.memberships import (
    SIGN_IN_METHODS,
    TEAM_ROLES,
    WORKSPACE_ROLES,
    AuthPolicy,
    is_read_only_role,
)
from app.common.db.dynamo.teams import Team
from app.common.team_refs import team_not_found
from app.common.team_retirement import refuse_if_retired

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

__all__ = [
    "AuthPolicyRefusal",
    "AuthStrength",
    "amr_of",
    "auth_policy_refusal",
    "credential_issued_at",
    "delegated_policy_refusal",
    "epoch_of",
    "auth_strength_of",
    "has_two_factor",
    "is_stepped_up",
    "policy_refusal",
    "IMPLIED_TEAM_ROLE",
    "ActorKind",
    "AuthzContext",
    "Capability",
    "bearer_claims_of",
    "caller_person",
    "caller_person_with",
    "check_capability",
    "live_scopes_for",
    "missing_scopes",
    "require_person",
    "refuse_api_key_actor",
    "require",
    "require_platform_admin",
    "require_scopes_present",
    "insufficient_scope_detail",
    "key_teams_of",
    "scope_grant_links",
    "resolve_context",
    "sign_in_method_of",
    "source_of",
    "tenant_claim_of",
    "require_workspace",
    "READ_ONLY_ROLE_DETAIL",
    "refuse_read_only_write",
]

NOT_FOUND_DETAIL = {"error_code": "NOT_FOUND", "message": "Resource not found"}

FORBIDDEN_DETAIL = {"error_code": "FORBIDDEN", "message": "Not allowed"}

READ_ONLY_ROLE_DETAIL = {
    "error_code": "READ_ONLY_ROLE",
    "message": (
        "Your role in this workspace is viewer, which can read but not change anything. "
        "Ask a workspace admin for the member role."
    ),
}
"""The refusal every write gets from a caller whose workspace role is read-only."""

TEAM_ADMIN_REQUIRED_DETAIL = {
    "error_code": "FORBIDDEN",
    "message": "This needs the team admin role on this team, or the workspace owner or admin role.",
}
"""The refusal for a team-admin route, naming the role the caller lacks."""


UNVERIFIED_ALLOWED_ROUTES = ("/api/auth", "/api/users/me")
"""The route trees a session whose address is still unconfirmed may reach.

The frontend boots from `GET /api/users/me` and the pending verification screen touches
only the caller's own account and the identity routes, so both stay open. Every other
route answers 403 `EMAIL_NOT_VERIFIED` until the link is opened and the session refreshed.
"""

AUTH_POLICY_REQUIRED_DETAIL = {
    "error_code": "AUTH_POLICY_REQUIRED",
    "reason": "two_factor",
    "message": (
        "This workspace requires two-factor authentication. "
        "Add an authenticator app or a passkey in your account security settings."
    ),
}

SSO_REQUIRED_DETAIL = {
    "error_code": "SSO_REQUIRED",
    "reason": "sso",
    "message": "This workspace requires signing in with single sign-on. Sign out and continue with SSO.",
}

SSO_CONNECTION_CLAIM = "sso_connection"
"""The access token claim naming the single sign-on connection a session came through."""

SIGN_IN_METHOD_LABELS: dict[str, str] = {
    "password": "a password",
    "google": "Google",
    "github": "GitHub",
    "apple": "Apple",
    "passkey": "a passkey",
}
"""How a refusal names each sign-in method in a sentence."""

TWO_FACTOR_CLAIM = "two_factor"
"""The session claim saying the person has an active authenticator app or a passkey second factor."""

SCIM_KEY_KIND = "scim"
"""The stored kind of a SCIM bearer token, which no product route accepts."""

ALERT_INTEGRATION_KEY_KIND = "alert_integration"
"""The stored kind of an alert integration key, which only `POST /v1/alerts` accepts."""

SINGLE_PURPOSE_KEY_KINDS = frozenset({SCIM_KEY_KIND, ALERT_INTEGRATION_KEY_KIND})
"""Key kinds that authenticate one surface of their own and are never a product credential.

No product route accepts them, and the API key list and revoke routes never show them:
each is managed where it is used.
"""

IDENTITY_BEARER = HTTPBearer(
    auto_error=False,
    scheme_name="IdentityBearer",
    description="An identity access token, an MCP token or an API key, presented as a Bearer credential.",
)
"""The security scheme every fail-closed dependency here declares.

It reads nothing and refuses nothing: `_claims` stays the only place a credential is
judged. It exists so the OpenAPI document marks each protected operation with a
security requirement, which is what clients and the e2e coverage group read to tell a
protected operation from a public one.
"""


class ActorKind(str, Enum):
    """How the caller authenticated, so an audit entry can say which path was used.

    An API key and an MCP token both resolve to the same `AuthzContext` as a user,
    which is what keeps a key from ever being broader than its minter.
    """

    USER = "user"
    API_KEY = "api_key"
    SERVICE = "service"


class Capability(str, Enum):
    """What a route needs, named rather than spelled as a role comparison.

    The names come from the capability table in design section 2, so a reviewer can
    read a route's declaration straight against that table.
    """

    WORKSPACE_READ = "workspace:read"
    WORKSPACE_ADMIN = "workspace:admin"
    WORKSPACE_OWNER = "workspace:owner"
    TEAM_CREATE = "team:create"
    INVITE_CREATE = "invite:create"
    INVITE_REVOKE = "invite:revoke"
    TEAM_READ = "team:read"
    TEAM_ADMIN = "team:admin"
    TEAM_DELETE = "team:delete"


WORKSPACE_CAPABILITIES: dict[Capability, tuple[str, ...]] = {
    Capability.WORKSPACE_READ: ("owner", "admin", "member", "guest", "viewer", "app"),
    Capability.WORKSPACE_ADMIN: ("owner", "admin"),
    Capability.WORKSPACE_OWNER: ("owner",),
    Capability.TEAM_CREATE: ("owner", "admin", "member"),
    Capability.INVITE_CREATE: ("owner", "admin", "member"),
    Capability.INVITE_REVOKE: ("owner", "admin", "member"),
    Capability.TEAM_READ: ("owner", "admin", "member", "guest", "viewer", "app"),
    Capability.TEAM_ADMIN: ("owner", "admin", "member", "guest", "app"),
    Capability.TEAM_DELETE: ("owner", "admin"),
}
"""Which workspace roles may even attempt a capability.

`TEAM_ADMIN` admits `member` and `guest` here because a team membership can
promote them; `_check_team` makes that second decision. `TEAM_CREATE` and
`INVITE_CREATE` admit `member` here and then ask the workspace's permission
setting, in `_check_permission_setting`. `INVITE_REVOKE` admits `member` so they
can take back an invite they sent; `workspace_members.revoke_invite` holds them to
their own.

An agent holds `app`: it reads the workspace and reaches teams the way a member
does, and a team membership can make it a team admin, but it never creates teams,
invites people or administers the workspace.

A `viewer` holds the two read capabilities and nothing else. Every write is
refused for it before any capability is read, by `refuse_read_only_write`, so a
route that declares a read capability on a write method cannot admit it either.
The one exception is a route that sets `allow_read_only_role`, which reporting
content does because it writes nothing to the workspace.
"""

PERMISSION_SETTINGS: dict[Capability, str] = {
    Capability.TEAM_CREATE: "team_creation_permission",
    Capability.INVITE_CREATE: "invite_permission",
}
"""The capabilities a workspace setting can limit to admins, and the field naming who it admits."""

ADMINS_ONLY_DETAIL = {
    Capability.TEAM_CREATE: {
        "error_code": "FORBIDDEN",
        "message": "Only workspace admins can create teams in this workspace.",
    },
    Capability.INVITE_CREATE: {
        "error_code": "FORBIDDEN",
        "message": "Only workspace admins can invite people to this workspace.",
    },
}
"""The refusal a member gets while a permission setting keeps a capability to admins."""

TEAM_SCOPED = frozenset({Capability.TEAM_READ, Capability.TEAM_ADMIN, Capability.TEAM_DELETE})
"""Capabilities that need a team in the path and a guest's membership read."""

IMPLIED_TEAM_ROLE: dict[str, str] = {
    "owner": "admin",
    "admin": "admin",
    "member": "member",
    "viewer": "member",
    "app": "member",
}
"""The team role a workspace role carries without an explicit team membership.

The contract states this mapping for the `role` field on a `Team` response.
"""


@dataclass(frozen=True)
class AuthzContext:
    """Who is asking, where, and what they may do, resolved once per request.

    Routes read this instead of claims or memberships, so the tenant id a handler
    uses is always the one authorization was decided against.
    """

    workspace_id: str
    user_id: str
    role: str
    actor: ActorKind = ActorKind.USER
    team_id: Optional[str] = None
    team_role: Optional[str] = None
    team_ids: tuple[str, ...] = field(default_factory=tuple)
    scopes: tuple[str, ...] = field(default_factory=tuple)
    private_team_ids: tuple[str, ...] = field(default_factory=tuple)
    source: str = "web"
    two_factor: bool = False
    ip: str = ""
    amr: tuple[str, ...] = field(default_factory=tuple)
    sign_in_method: Optional[str] = None
    sso_connection: Optional[str] = None
    auth_time: int = 0
    session_id: str = ""
    key_team_ids: Optional[tuple[str, ...]] = None

    @property
    def is_team_restricted(self) -> bool:
        """Whether the credential was minted for a chosen set of teams rather than all of them."""
        return self.key_team_ids is not None

    def within_key_teams(self, team_id: str) -> bool:
        """Whether a team is inside the credential's team restriction, which an unrestricted one always is."""
        return self.key_team_ids is None or team_id in self.key_team_ids

    @property
    def is_read_only(self) -> bool:
        """Whether the caller's workspace role is refused every write."""
        return is_read_only_role(self.role)

    @property
    def is_guest(self) -> bool:
        """Whether the caller only reaches teams they are a member of."""
        return self.role == "guest"

    @property
    def is_workspace_admin(self) -> bool:
        """Whether the caller manages the workspace itself."""
        return self.role in ("owner", "admin")

    @property
    def acts_as_workspace_admin(self) -> bool:
        """Whether the caller may exercise the admin role here: a person in it, or a credential carrying `admin`.

        The credential half is what an admin-only route's `admin` scope enforces, so
        a decision made in code rather than in the route table holds keys to it too.
        """
        from app.common.db.dynamo.api_keys import ADMIN_SCOPE

        if not self.is_workspace_admin:
            return False
        return self.actor is ActorKind.USER or ADMIN_SCOPE in self.scopes

    @property
    def implied_team_role(self) -> Optional[str]:
        """The team role the caller holds on a team without an explicit membership there.

        A workspace owner or admin implies team admin only while acting as one, so a
        credential without `admin` is held to the team member its holder's role
        would otherwise exceed.
        """
        if self.is_workspace_admin and not self.acts_as_workspace_admin:
            return "member"
        return IMPLIED_TEAM_ROLE.get(self.role)

    @property
    def is_team_admin(self) -> bool:
        """Whether the caller administers the team in the path."""
        if self.acts_as_workspace_admin:
            return True
        return self.team_role == "admin"

    def is_private_team(self, team_id: str) -> bool:
        """Whether one team of this workspace is private."""
        return team_id in self.private_team_ids

    def can_see_team(self, team_id: str) -> bool:
        """Whether this caller may read one team of their workspace and its content.

        A guest sees only the teams they hold a membership in, and a private team
        is seen only by its members, whatever their workspace role. Everyone else
        sees every team in the workspace. An API key restricted to some teams sees
        only those, on top of whatever its holder may see.
        """
        if not self.within_key_teams(team_id):
            return False
        if self.is_guest or team_id in self.private_team_ids:
            return team_id in self.team_ids
        return True

    def can_find_team(self, team_id: str) -> bool:
        """Whether one team appears to this caller at all, content aside.

        A workspace owner or admin finds a private team they are outside, so they
        can administer its settings and members, but its issues stay hidden from
        them until they are added. A team outside a key's restriction is not found
        at all, for administration as much as for content.
        """
        if not self.within_key_teams(team_id):
            return False
        if self.can_see_team(team_id):
            return True
        return self.is_workspace_admin and team_id in self.private_team_ids


def _claims(request: Request, repositories: RepositoryBundle | None = None) -> Any:
    """The verified claims for this request, from whichever credential arrived, or a 401.

    Three credential kinds land here and leave as one claims object.

    A user's access token and an MCP token are both JWTs the gateway already
    verified, and `identity_claims` reads the native authorizer's
    `authorizer.jwt.claims` and the staging gate's `authorizer.lambda` context
    alike. What tells them apart afterwards is only the `scope` claim the MCP token
    carries and the session token does not.

    An API key cannot verify at the gateway, because a JWT authorizer cannot verify
    something that is not a JWT. On a route the gate passed through on its prefix,
    or one declared unauthenticated, no claims arrive and the bearer is verified
    here instead, against the stored hash, and rendered into the same shape through
    the package's `claims_for_key`.

    `None` from every path is a 401 rather than a fallthrough to anonymous, which is
    the order design section 2 fixes.

    `repositories` is the serving bundle when the caller already holds one, so the
    key verification reads through the same narrowed grants as the rest of the
    request rather than resolving the bundle a second time.
    """
    claims = identity_claims(request)
    if claims is not None:
        require_verified_email(request, claims, allowed_routes=UNVERIFIED_ALLOWED_ROUTES)
        return claims

    key_claims = _api_key_claims(request, repositories)
    if key_claims is not None:
        return key_claims

    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=UNAUTHENTICATED_DETAIL)


def _api_key_claims(request: Request, repositories: RepositoryBundle | None = None) -> Any:
    """Claims for a presented API key, or `None` when none was presented.

    Verification is the package's `verify` over the package's own store, so the
    constant-time comparison, the revocation check, the expiry check and the
    storage are all the platform's rather than this product's.

    The scopes on the returned claims are the key's stored set, which is the
    ceiling. They are intersected with live membership in `require`, where the
    membership row has just been read, because that is the only place both halves
    of the intersection exist at once.

    The store is built over the serving bundle rather than constructed directly, so
    a domain without the `api_keys` grant cannot verify a key here. That domain
    answers `None`, which its caller turns into a 401, rather than reaching a table
    its IAM policy does not cover and failing with an AccessDenied in staging.

    `repositories` is passed by callers that already hold the bundle, and resolved
    from the application otherwise. Taking it explicitly is what lets a caller
    outside the dependency graph, such as the MCP endpoint, verify against the same
    narrowed bundle its routes use.

    Only the owning domain stamps `last_used_at`. `verify` stamps it on success
    through the store's `touch`, which the package writes best effort and swallows
    a botocore error from, but a read-only repository refuses with `ReadOnlyTable`
    rather than a client error and that refusal would surface as a 500. Every
    domain but `workspaces` holds `api_keys` read only, matching its IAM grant, so
    the bundle is asked whether it may write and `touch` is switched off where it
    may not. The grant costs the stamp rather than the request, and the stamp a
    key-minting domain writes is the one the settings page renders.

    A SCIM token is an API key too, but it provisions a directory and nothing
    else, so it answers `None` here and only the SCIM router accepts it.
    """
    from webbpulse.identity.api_keys import claims_for_key, is_api_key, verify
    from webbpulse.identity.scopes import bearer_credential

    presented = bearer_credential(request)
    if not presented or not is_api_key(presented):
        return None

    bundle = repositories if repositories is not None else repositories_for(request)
    try:
        keys = bundle.api_keys
    except RepositoryNotInBundle:
        return None

    record = verify(presented, keys, touch=not bundle.is_read_only("api_keys"))
    if record is None or record.kind in SINGLE_PURPOSE_KEY_KINDS:
        return None
    from webbpulse.identity.claims import AuthorizerClaims

    return AuthorizerClaims(
        {
            **claims_for_key(record).raw,
            CREATOR_CLAIM: record.created_by or "",
            ISSUED_AT_CLAIM: epoch_of(record.created_at),
            "exp": api_key_claims_exp(record.expires_at),
            **_key_teams_claim(record.metadata),
        }
    )


API_KEY_CLAIMS_TTL_SECONDS = 300
"""How long claims rendered for a verified API key may be trusted, in seconds.

The same horizon as the gateway's cached `api_key` authorizer result, so claims for a key
are never trusted longer than a cached admission of that key would be.
"""


def api_key_claims_exp(key_expires_at: int, *, now: float | None = None) -> int:
    """The `exp` to publish on claims for a verified API key.

    Every principal's claims carry a numeric `exp`, because the package refuses claims
    without one. A key's claims expire at the cache horizon, `now` plus
    `API_KEY_CLAIMS_TTL_SECONDS`, or at the key's own expiry when that comes first, so a
    revocation or an expiry is never masked for longer than one cached result.

    Args:
        key_expires_at: The key's stored expiry in epoch seconds, or 0 for a key that
            never expires.
        now: The current epoch seconds. Defaults to `time.time()`.

    Returns:
        The expiry in whole epoch seconds.
    """
    horizon = int(time.time() if now is None else now) + API_KEY_CLAIMS_TTL_SECONDS
    return min(horizon, key_expires_at) if key_expires_at > 0 else horizon


KEY_TEAMS_CLAIM = "api_key_team_ids"
"""The claim listing the teams a restricted API key may reach, space separated.

Stamped from the stored record in `_api_key_claims` only for a restricted key, so an
absent claim is an unrestricted key. It only ever narrows: a credential carrying it
reaches fewer teams, never more.
"""


def _key_teams_claim(metadata: Any) -> dict[str, str]:
    """The team restriction claim for a stored key, or nothing for a key that reaches every team."""
    from app.common.db.dynamo.api_keys import restricted_team_ids

    teams = restricted_team_ids(metadata)
    return {KEY_TEAMS_CLAIM: " ".join(teams)} if teams is not None else {}


def key_teams_of(claims: Any) -> Optional[tuple[str, ...]]:
    """The teams a credential is restricted to, or `None` when it reaches every team its holder can."""
    raw = claims.get(KEY_TEAMS_CLAIM) if claims is not None else None
    if raw is None:
        return None
    parts = raw.split() if isinstance(raw, str) else [str(part) for part in raw]
    teams = tuple(dict.fromkeys(part.strip() for part in parts if part.strip()))
    return teams or None


def epoch_of(iso: str) -> int:
    """The epoch seconds of a stored ISO 8601 time, or 0 when it is missing or unreadable."""
    from datetime import datetime

    try:
        return int(datetime.fromisoformat(iso).timestamp()) if iso else 0
    except ValueError:
        return 0


def _mcp_token_claims(request: Request) -> Any:
    """Claims for a verified MCP access token, or `None` when none was presented.

    The one credential the gateway cannot hand over already verified. `ANY /api/mcp`
    carries `authorization_type = "NONE"` so the endpoint can answer the discovery
    challenge itself, which means no authorizer runs on it and the signature must be
    checked here. Verification is the identity package's JWKS verifier against the RFC
    8707 resource the token is bound to, so this product writes no JWT code.

    Only the MCP endpoint reaches this. Every other route is behind an authorizer, and a
    token verified here still carries a tenant claim and a scope claim, so it narrows the
    same way an API key does rather than reading as an unrestricted session.
    """
    from app.common.api.dependencies.identity_claims import verify_mcp_bearer_claims

    return verify_mcp_bearer_claims(request)


def _bearer_claims(request: Request, repositories: RepositoryBundle | None = None) -> Any:
    """The claims for a caller on a route no authorizer guards, or `None`.

    Three credentials in the order that costs least: the authorizer's own claims when one
    ran, then a presented API key against the stored hash, then an MCP access token
    against the issuer's published keys. The token is last because it is the only one that
    can reach the network, and the first two answer without one. An MCP token whose address
    is unconfirmed resolves to `None`, because every caller here treats that as a refusal.
    Expired authorizer claims read as none at all, so the bearer they came from is tried
    as a key and then as an MCP token, and an expired token fails both.

    Args:
        request: The incoming request.
        repositories: The serving bundle when the caller already holds one.

    Returns:
        The caller's claims, or `None` for any refusal.
    """
    claims = identity_claims(request)
    if claims is not None:
        require_verified_email(request, claims, allowed_routes=UNVERIFIED_ALLOWED_ROUTES)
        return claims
    key_claims = _api_key_claims(request, repositories)
    if key_claims is not None:
        return key_claims
    mcp_claims = _mcp_token_claims(request)
    return None if mcp_claims is None or email_unverified(mcp_claims) else mcp_claims


def _subject(claims: Any) -> str:
    """The caller's user id, or a 401 when the claims carry no subject."""
    subject = str(claims.get("sub", "") or "").strip()
    if not subject:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=UNAUTHENTICATED_DETAIL)
    return subject


def _scopes(claims: Any) -> tuple[str, ...]:
    """The caller's scopes, already split from the `scope` string by `coerce_claims`."""
    raw = claims.get("scopes") or ()
    if isinstance(raw, str):
        return tuple(part for part in raw.split() if part)
    return tuple(str(scope) for scope in raw)


def _actor(claims: Any) -> ActorKind:
    """Which credential the caller presented, defaulting to an ordinary user.

    Reads the product's own `actor` claim and the identity package's `actor_kind`,
    which is what `claims_for_key` stamps on a verified API key. A token carrying
    scopes but neither claim is an MCP token, which is a delegated credential and so
    an `API_KEY` actor: what matters downstream is that it narrows, not how it was
    minted.
    """
    kind = str(claims.get("actor", "") or claims.get(API_KEY_ACTOR_CLAIM, "") or "").strip()
    if kind == ActorKind.API_KEY.value:
        return ActorKind.API_KEY
    if kind == ActorKind.SERVICE.value:
        return ActorKind.SERVICE
    if _scopes(claims):
        return ActorKind.API_KEY
    return ActorKind.USER


def session_id_of(claims: Any) -> str:
    """The sign-in session an access token was minted for, or empty when it names none."""
    return str(claims.get("sid", "") or "").strip()


CLI_USER_AGENT_PREFIX = "standupless-cli/"
"""The User-Agent prefix the Standupless CLI sends with every request."""


def source_of(claims: Any, user_agent: str = "") -> str:
    """Which client the credential belongs to, for attributing the change it makes.

    The credential decides the class: an API key, the workspace's service key
    included, is the `api` source; a token carrying an OAuth `client_id`, or scopes
    with no actor claim, was minted for an MCP client; anything else is a signed in
    browser session. The CLI logs in with a personal API key, so only within the
    `api` class does the CLI's User-Agent narrow it to `cli`. No header or body
    field can move a change into the web or MCP class, or out of the one its
    credential belongs to.
    """
    from app.common.change_source import API, CLI, MCP, WEB

    kind = str(claims.get("actor", "") or claims.get(API_KEY_ACTOR_CLAIM, "") or "").strip()
    if kind in (ActorKind.API_KEY.value, ActorKind.SERVICE.value):
        if kind == ActorKind.API_KEY.value and user_agent.startswith(CLI_USER_AGENT_PREFIX):
            return CLI
        return API
    if str(claims.get("client_id", "") or "").strip() or _scopes(claims):
        return MCP
    return WEB


def live_scopes_for(role: str, user_id: str) -> tuple[str, ...]:
    """Every scope a member of this role could delegate, as the intersection's live half.

    A key is a delegation, so this is the ceiling the stored set is cut down to on
    every request. A workspace key has no membership to read and intersects against
    the fixed service set instead, which keeps both kinds on one code path.

    `admin` is live only for an owner or an admin, so a credential minted by someone
    later demoted loses it on the next request, and no scope ever reaches past the
    role the route itself checks. A viewer's ceiling is the read scopes alone, so a
    key a viewer holds can never carry a write scope.
    """
    from app.common.db.dynamo.api_keys import ADMIN_SCOPE, API_KEY_SCOPES, SERVICE_SCOPES, is_service_subject

    if is_service_subject(user_id):
        return SERVICE_SCOPES
    if role not in WORKSPACE_ROLES:
        return ()
    if is_read_only_role(role):
        return tuple(scope for scope in API_KEY_SCOPES if scope.endswith(":read"))
    if role in WORKSPACE_CAPABILITIES[Capability.WORKSPACE_ADMIN]:
        return API_KEY_SCOPES
    return tuple(scope for scope in API_KEY_SCOPES if scope != ADMIN_SCOPE)


def _check_tenant_binding(claims: Any, workspace_id: str) -> None:
    """Hold that a tenant-bound credential was bound to the workspace in the path.

    An API key and an MCP token each name one workspace and may never act in
    another. Without this check a key minted in workspace A would reach workspace B
    whenever its minter happened to be a member of both, which is precisely the
    cross-tenant reach a scoped credential exists to prevent.

    A session token carries no tenant claim and is unaffected: a person's authority
    is their membership, read fresh, in whichever workspace the path names.

    The refusal is the workspace's own 404 rather than a 403, so a key cannot be
    walked across workspace ids to learn which ones exist.
    """
    bound = str(claims.get(API_KEY_TENANT_CLAIM, "") or "").strip()
    if bound and bound != workspace_id:
        raise _not_found()


def _not_found() -> HTTPException:
    """The 404 a non-member and a guest outside a team both get.

    One helper because the two cases must be indistinguishable to the caller; a
    403 on either would confirm the resource exists.
    """
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=NOT_FOUND_DETAIL)


ISSUED_AT_CLAIM = "credential_issued_at"
"""The claim carrying when a verified API key was minted, in epoch seconds.

Stamped from the stored record in `_api_key_claims`, so the authentication policy can
tell a key minted before the policy tightened from one minted under it.
"""

CREATOR_CLAIM = "api_key_created_by"
"""The claim naming the person who minted a verified API key.

Stamped from the stored record in `_api_key_claims` and read by `_role_for`, so a
workspace key, whose subject is the service principal rather than a person, is still
held to its creator's live membership on every request.
"""

MINT_WORKSPACE_KEY_ROLES = ("owner", "admin")
"""The workspace roles a creator must still hold for their workspace key to act."""


SERVICE_ROLE = "member"
"""The role a per-workspace key acts with, having no membership row to read.

Fixed at `member` rather than derived, because a workspace key acts as the
workspace instead of as a person. It is deliberately not an admin: a key that could
administer would be able to mint further keys, and the credential system would
become self-extending.
"""


def _creator_of(claims: Any) -> str:
    """The person who minted the presented API key, or empty for any other credential."""
    return str(claims.get(CREATOR_CLAIM, "") or "").strip()


def _role_for(
    repositories: RepositoryBundle,
    workspace_id: str,
    user_id: str,
    creator: str = "",
    *,
    record_activity: bool = False,
) -> Optional[str]:
    """The role this subject holds in the workspace, or `None` if they hold none.

    A service principal has no membership row of its own, so it resolves to the fixed
    service role, but only while `creator`, the person who minted the workspace key,
    is still a live owner or admin here. A key's access is its scopes and its
    creator's current role together, so demoting, suspending or removing that person
    closes the key on the next request. A workspace key with no recorded creator
    fails closed. A suspended member holds no role, so every credential they carry,
    session, personal key or OAuth token, stops working here while other workspaces
    are untouched.

    Both callers go through here so the path a key authenticates on cannot drift from
    the path a session does. `record_activity` stamps the person's last active time
    from the row just read, so a request pays a write at most once per interval and
    never a read; a workspace key's creator is not stamped, because the key acts as
    the workspace rather than as them.
    """
    from app.common.db.dynamo.api_keys import is_service_subject

    if is_service_subject(user_id):
        if not creator or is_service_subject(creator):
            return None
        creator_role = _role_for(repositories, workspace_id, creator)
        if creator_role not in MINT_WORKSPACE_KEY_ROLES:
            return None
        return SERVICE_ROLE

    membership = repositories.memberships.get(workspace_id, user_id)
    if membership is None or membership.role not in WORKSPACE_ROLES or membership.is_suspended:
        return None
    if record_activity:
        from app.common.last_active import record_activity as stamp

        stamp(repositories, membership)
    return membership.role


def _membership_role(repositories: RepositoryBundle, workspace_id: str, user_id: str, creator: str = "") -> str:
    """The caller's role, or a 404 on the workspace itself."""
    role = _role_for(repositories, workspace_id, user_id, creator, record_activity=True)
    if role is None:
        raise _not_found()
    return role


def _team_access(
    repositories: RepositoryBundle, workspace_id: str, user_id: str, role: str
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The caller's explicit team memberships and the workspace's private teams.

    The memberships are read only when they decide something: always for a guest,
    and for anyone else only when the workspace has a private team, so a workspace
    with none pays one short query and nothing more.
    """
    private = repositories.memberships.list_private_team_ids(workspace_id)
    if role != "guest" and not private:
        return (), private
    memberships = repositories.memberships.list_team_memberships_for_user(workspace_id, user_id)
    return tuple(membership.team_id for membership in memberships if membership.team_id is not None), private


def has_two_factor(claims: Any) -> bool:
    """Whether the credential says its person has a second factor.

    The `two_factor` claim says one is enrolled. The gateway's lambda gate forwards
    claims as strings, so `"true"` counts as well as `True`. A session whose `amr`
    shows it answered a second factor counts too: `mfa` beside one of
    `SECOND_FACTOR_METHODS`, such as a passkey answering the sign-in challenge. `mfa`
    alone proves nothing, because an OAuth sign-in can carry it with no second factor.
    """
    value = claims.get(TWO_FACTOR_CLAIM) if claims is not None else None
    if value is True or str(value or "").strip().lower() == "true":
        return True
    amr = set(amr_of(claims))
    return "mfa" in amr and bool(SECOND_FACTOR_METHODS & amr)


def sso_connection_of(claims: Any) -> Optional[str]:
    """The single sign-on connection a session came through, or `None` for any other sign-in.

    Read from the `sso_connection` claim, which the identity package mints only on a
    session that finished at a connection's callback. The `sso` amr value must sit
    beside it, so a claim alone never passes for a single sign-on session.
    """
    if claims is None:
        return None
    value = str(claims.get(SSO_CONNECTION_CLAIM, "") or "").strip()
    if not value or "sso" not in amr_of(claims):
        return None
    return value


def sign_in_method_of(claims: Any) -> Optional[str]:
    """How the session's person signed in, read from the first factor in `amr`.

    `oauth` is followed by the provider, a passkey sign-in starts with `swk`, and a
    password sign-in carries `pwd`. A passkey after `pwd` is a second factor, so it
    leaves the sign-in a password one. Anything else is `None`, which a workspace
    restricting its methods refuses.
    """
    amr = amr_of(claims)
    if "oauth" in amr:
        index = amr.index("oauth")
        provider = amr[index + 1] if index + 1 < len(amr) else ""
        return provider if provider in SIGN_IN_METHODS else None
    if amr and amr[0] == "swk":
        return "passkey"
    if "pwd" in amr:
        return "password"
    return None


@dataclass(frozen=True)
class AuthPolicyRefusal:
    """Why the workspace's authentication policy refuses a session."""

    reason: str
    allowed_methods: tuple[str, ...] = ()

    def detail(self) -> dict[str, Any]:
        """The 403 body this refusal answers with."""
        if self.reason == "sso":
            return dict(SSO_REQUIRED_DETAIL)
        if self.reason != "sign_in_method":
            return dict(AUTH_POLICY_REQUIRED_DETAIL)
        names = [SIGN_IN_METHOD_LABELS.get(method, method) for method in self.allowed_methods]
        listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " or " + names[-1]
        return {
            "error_code": "AUTH_POLICY_REQUIRED",
            "reason": "sign_in_method",
            "allowed_methods": list(self.allowed_methods),
            "message": f"This workspace only allows signing in with {listed}. Sign out and sign in that way.",
        }


def auth_policy_refusal(
    repositories: RepositoryBundle,
    workspace_id: str,
    claims: Any,
    *,
    role: Optional[str] = None,
) -> Optional[AuthPolicyRefusal]:
    """Why the workspace's authentication policy refuses this credential, or `None`.

    A person's own session is held to the policy through its claims. An API key or an
    MCP token is a delegated credential minted from a session, so it carries no session
    claims; one issued since the policy last tightened was minted by a session the
    policy admitted and passes, and one issued before is held to the policy with no
    sign-in to show, see `delegated_policy_refusal`. A workspace key decides the
    owner's way past single sign-on by its creator's role. `role` is the caller's
    workspace role.
    """
    actor = _actor(claims)
    if actor is ActorKind.SERVICE:
        return None
    policy = repositories.memberships.get_auth_policy(workspace_id)
    if actor is ActorKind.USER:
        return policy_refusal(policy, claims, workspace_id=workspace_id, role=role)
    issued_at = credential_issued_at(claims)
    if not _issued_before(policy, issued_at):
        return None
    from app.common.db.dynamo.api_keys import is_service_subject

    creator = _creator_of(claims)
    if creator and is_service_subject(str(claims.get("sub", "") or "")):
        role = _role_for(repositories, workspace_id, creator)
    return delegated_policy_refusal(policy, issued_at, workspace_id=workspace_id, role=role)


def credential_issued_at(claims: Any) -> int:
    """When a delegated credential was issued, in epoch seconds, or 0 when it does not say.

    An API key carries `ISSUED_AT_CLAIM` from its stored record and an MCP access
    token carries its signed `iat`.
    """
    for name in (ISSUED_AT_CLAIM, "iat"):
        try:
            value = int(claims.get(name) or 0)
        except (TypeError, ValueError):
            value = 0
        if value:
            return value
    return 0


def _issued_before(policy: AuthPolicy, issued_at: float) -> bool:
    """Whether a credential issued at `issued_at` predates the policy's last tightening."""
    cutoff = policy.delegated_cutoff()
    return cutoff is not None and int(issued_at) < int(cutoff.timestamp())


def delegated_policy_refusal(
    policy: AuthPolicy,
    issued_at: float,
    *,
    workspace_id: str = "",
    role: Optional[str] = None,
) -> Optional[AuthPolicyRefusal]:
    """Why this policy refuses a delegated credential issued at `issued_at`, or `None`.

    A credential issued since the policy last tightened passes, because only a session
    the policy admitted could mint it. One issued before is checked as a sign-in with no
    method, connection or second factor, so it is refused for whatever the policy now
    requires, while an owner keeps the single sign-on way past. Turning the requirement
    off again admits it, and nothing is revoked.
    """
    if not _issued_before(policy, issued_at):
        return None
    return policy_refusal(policy, {}, workspace_id=workspace_id, role=role)


def policy_refusal(
    policy: AuthPolicy,
    claims: Any,
    *,
    workspace_id: str = "",
    role: Optional[str] = None,
) -> Optional[AuthPolicyRefusal]:
    """Why this policy refuses a session with these claims, or `None`.

    A session through this workspace's own single sign-on connection passes every
    check, because the identity provider owns how its people sign in and their second
    factor. With single sign-on required, any other session is refused unless the
    caller is an owner: an owner keeps a way in when the provider is down or
    misconfigured, and is then held to the remaining checks as usual.

    Otherwise a session is refused first for the way it signed in, then for a
    missing second factor. MCP consent asks the same question of each workspace it
    might offer.
    """
    if workspace_id and sso_connection_of(claims) == workspace_id:
        return None
    if policy.require_sso and role != "owner":
        return AuthPolicyRefusal(reason="sso")
    allowed = tuple(policy.allowed_methods)
    if policy.limits_methods and sign_in_method_of(claims) not in allowed:
        return AuthPolicyRefusal(reason="sign_in_method", allowed_methods=allowed)
    if policy.require_two_factor and not has_two_factor(claims):
        return AuthPolicyRefusal(reason="two_factor")
    return None


def blocked_by_auth_policy(
    repositories: RepositoryBundle,
    workspace_id: str,
    claims: Any,
    *,
    role: Optional[str] = None,
) -> bool:
    """Whether the workspace's authentication policy refuses this credential."""
    return auth_policy_refusal(repositories, workspace_id, claims, role=role) is not None


def _check_auth_policy(
    repositories: RepositoryBundle,
    workspace_id: str,
    claims: Any,
    *,
    role: Optional[str] = None,
) -> None:
    """Refuse with a 403 a session the workspace's authentication policy does not admit."""
    refusal = auth_policy_refusal(repositories, workspace_id, claims, role=role)
    if refusal is not None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=refusal.detail())


def _check_team(
    repositories: RepositoryBundle,
    capability: Capability,
    context: AuthzContext,
    team_id: str,
    *,
    scope_stands_in_for_team_admin: bool = False,
) -> Optional[str]:
    """Decide a team-scoped capability, answering the role the caller acts as on the team.

    A guest with no membership in this team gets the same 404 an absent team
    gets, so a guest cannot enumerate the teams they are outside. A private team
    answers a workspace member outside it the same way; a workspace owner or
    admin still reaches its settings and members to administer it. An API key
    restricted to other teams gets that 404 whatever its holder's role.

    Without an explicit membership the caller holds `context.implied_team_role`,
    and team administration is allowed only while `context.acts_as_workspace_admin`
    or as a team admin, so an owner's key without the `admin` scope is held to the
    team member it would otherwise exceed, exactly as the domain rules hold it.
    The one exception is a workspace key on a route whose plain write scope stands
    in for team admin, which `require` decides; it passes this gate without its
    team role being raised.

    Args:
        repositories: The bundle the team membership is read from.
        capability: The team-scoped capability the route declares.
        context: The resolved caller, before the team is filled in.
        team_id: The team the route acts on.
        scope_stands_in_for_team_admin: Whether the route's own write scope satisfies
            `TEAM_ADMIN`, which `require` decides for a workspace key alone.

    Returns:
        The role the caller acts as on the team, or `None` when they hold none.

    Raises:
        HTTPException: A 404 for a team the caller may not see, or a 403 naming the
            team admin role when the capability needs it and the caller lacks it.
    """
    if not context.within_key_teams(team_id):
        raise team_not_found(team_id)
    if context.is_guest and team_id not in context.team_ids:
        raise team_not_found(team_id)
    if team_id in context.private_team_ids and team_id not in context.team_ids and not context.is_workspace_admin:
        raise team_not_found(team_id)

    membership = repositories.memberships.get_team_membership(context.workspace_id, team_id, context.user_id)
    team_role = membership.role if membership is not None else None
    if team_role is not None and team_role not in TEAM_ROLES:
        team_role = None
    if team_role is None:
        team_role = context.implied_team_role

    if (
        capability is Capability.TEAM_ADMIN
        and not context.acts_as_workspace_admin
        and not scope_stands_in_for_team_admin
        and team_role != "admin"
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=TEAM_ADMIN_REQUIRED_DETAIL)

    return team_role


STAND_IN_REFUSED_SCOPES = frozenset({"members:write"})
"""Write scopes that never stand in for team admin, because they hand out team roles.

A key that may set team roles could make anyone a team admin, so it would grant
the admin power a credential without `admin` may not hold.
"""


def _is_plain_write_requirement(required: Optional[tuple[str, ...]]) -> bool:
    """Whether a route's scope requirement is one or more `*:write` scopes and nothing else.

    `NO_KEY_ACCESS`, a missing entry and any pair carrying `admin` are not, so a
    route an admin decided no key or only an admin key may reach keeps that rule.
    Nor is a requirement naming a scope in `STAND_IN_REFUSED_SCOPES`.

    Args:
        required: The route's entry in `ROUTE_SCOPES`, or `None` when it has none.

    Returns:
        True when every required scope is a write scope and there is at least one.
    """
    if not required:
        return False
    return all(scope.endswith(":write") and scope not in STAND_IN_REFUSED_SCOPES for scope in required)


def _team_admin_stand_in_scopes(request: Request, capability: Capability, user_id: str) -> Optional[tuple[str, ...]]:
    """The route scopes that stand in for `TEAM_ADMIN` for a workspace key, or `None`.

    A workspace key acts as the service principal with the fixed `member` role and
    no team membership, so the team-admin role check alone would refuse it on every
    team-admin route whatever scopes it carries. Only a workspace owner or admin can
    mint one, so its write scope is already an admin's deliberate grant, and for a
    route whose `ROUTE_SCOPES` entry is a plain write scope that scope stands in for
    team admin. `require` then holds the key to carrying those scopes literally,
    not through a legacy alias, and a key restricted to other teams is still
    refused by `_check_team`. Personal keys, tokens and sessions keep the
    team-admin rule.

    Args:
        request: The request, whose matched route names its scope requirement.
        capability: The capability the route declares.
        user_id: The caller's subject.

    Returns:
        The route's required scopes for a workspace key on a `TEAM_ADMIN` route with a
        plain write scope, otherwise `None`.
    """
    from app.common.api.dependencies.scopes import scopes_for_route
    from app.common.db.dynamo.api_keys import is_service_subject

    if capability is not Capability.TEAM_ADMIN or not is_service_subject(user_id):
        return None
    route = request.scope.get("route")
    required = scopes_for_route(request.method, getattr(route, "path", None))
    if required is None or not _is_plain_write_requirement(required):
        return None
    return required


def _require_literal_stand_in_scopes(
    context: AuthzContext, required: tuple[str, ...], repositories: RepositoryBundle
) -> None:
    """Hold a workspace key to carrying the stand-in scopes themselves.

    A legacy alias lets `issues:write` satisfy `labels:write` for an old key's
    ordinary scope check. Standing in for team admin is a wider grant than that
    alias was made for, so only a key minted with the route's own scope gets it.

    Args:
        context: The resolved workspace key context.
        required: The route's plain write scopes.
        repositories: The bundle the refusal's grant links are read from.

    Raises:
        HTTPException: A 403 `INSUFFICIENT_SCOPE` naming the scopes the key lacks.
    """
    held = set(context.scopes)
    missing = sorted({scope for scope in required if scope not in held})
    if missing:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=_as_http_detail(insufficient_scope_detail(context, missing, repositories)),
        )


def require(
    capability: Capability,
    *,
    allow_retired: bool = False,
    allow_read_only_role: bool = False,
) -> Callable[..., AuthzContext]:
    """The dependency a tenant-scoped route declares, naming what it needs.

    Returns a FastAPI dependency resolving to an `AuthzContext`. A team-scoped
    capability additionally declares the path's `team_id`, which puts it in the
    OpenAPI document of every route naming one, and answers an absent team with
    the team's own not-found. Any text is accepted there, so an id no team could
    have gets the same not-found rather than a validation error. Deleting a team
    skips that check, because a repeat delete of a purged team is a 204 by
    contract. A write to a retired team is a 409 unless the route sets
    `allow_retired`, as un-retiring does.
    `allow_read_only_role` admits a viewer to a route that is a POST but changes
    nothing in the workspace, as reporting content to support is.
    """
    needs_team = capability in TEAM_SCOPED
    checks_team_exists = capability is not Capability.TEAM_DELETE

    def resolve(
        request: Request, workspace_id: str, repositories: RepositoryBundle, path_team_id: Optional[str]
    ) -> AuthzContext:
        """Resolve the caller, their membership and the declared capability, on the path's team when it needs one."""
        claims = _claims(request, repositories)
        user_id = _subject(claims)
        _check_tenant_binding(claims, workspace_id)

        role = _membership_role(repositories, workspace_id, user_id, _creator_of(claims))
        _check_auth_policy(repositories, workspace_id, claims, role=role)
        if request.method not in SAFE_METHODS and not allow_read_only_role:
            refuse_read_only_write(role)

        allowed = WORKSPACE_CAPABILITIES[capability]
        if role not in allowed:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=FORBIDDEN_DETAIL)

        team_ids, private_team_ids = _team_access(repositories, workspace_id, user_id, role)

        actor = _actor(claims)
        scopes = _scopes(claims)
        key_team_ids: Optional[tuple[str, ...]] = None
        if actor is not ActorKind.USER:
            scopes = effective_scopes(scopes, live_scopes_for(role, user_id))
            key_team_ids = key_teams_of(claims)

        stand_in_scopes = _team_admin_stand_in_scopes(request, capability, user_id) if needs_team else None
        context = AuthzContext(
            workspace_id=workspace_id,
            user_id=user_id,
            role=role,
            actor=actor,
            team_ids=team_ids,
            scopes=scopes,
            private_team_ids=private_team_ids,
            source=source_of(claims, request.headers.get("user-agent", "")),
            two_factor=has_two_factor(claims),
            ip=client_ip_of(request),
            amr=amr_of(claims),
            sign_in_method=sign_in_method_of(claims) if actor is ActorKind.USER else None,
            sso_connection=sso_connection_of(claims) if actor is ActorKind.USER else None,
            auth_time=auth_time_of(claims) if actor is ActorKind.USER else 0,
            session_id=session_id_of(claims) if actor is ActorKind.USER else "",
            key_team_ids=key_team_ids,
        )
        if needs_team:
            team_id = (path_team_id or "").strip()
            if not team_id:
                raise _not_found()
            team: Optional[Team] = None
            if checks_team_exists and "teams" in repositories.repository_names:
                team = repositories.teams.get(workspace_id, team_id)
                if team is None:
                    raise team_not_found(team_id)
            team_role = _check_team(
                repositories,
                capability,
                context,
                team_id,
                scope_stands_in_for_team_admin=stand_in_scopes is not None,
            )
            if not allow_retired and request.method not in SAFE_METHODS:
                refuse_if_retired(team)
            context = replace(context, team_id=team_id, team_role=team_role)
        _enforce_route_scopes(request, context, repositories)
        if stand_in_scopes is not None:
            _require_literal_stand_in_scopes(context, stand_in_scopes, repositories)
        _check_permission_setting(repositories, context, capability)
        _check_workspace_features(request, repositories, workspace_id)
        return context

    def workspace_dependency(
        request: Request,
        workspace_id: str = Path(..., min_length=1),
        repositories: RepositoryBundle = Depends(get_repositories),
        credentials: Optional[HTTPAuthorizationCredentials] = Security(IDENTITY_BEARER),
    ) -> AuthzContext:
        """Resolve the caller on the workspace the path names."""
        del credentials
        return resolve(request, workspace_id, repositories, None)

    def team_dependency(
        request: Request,
        workspace_id: str = Path(..., min_length=1),
        team_id: str = Path(..., json_schema_extra={"minLength": 1}),
        repositories: RepositoryBundle = Depends(get_repositories),
        credentials: Optional[HTTPAuthorizationCredentials] = Security(IDENTITY_BEARER),
    ) -> AuthzContext:
        """Resolve the caller on the workspace and the team the path names."""
        del credentials
        return resolve(request, workspace_id, repositories, team_id)

    dependency = team_dependency if needs_team else workspace_dependency
    dependency.__wrapped_capability__ = capability  # type: ignore[attr-defined]
    return dependency


def _check_workspace_features(request: Request, repositories: RepositoryBundle, workspace_id: str) -> None:
    """Refuse a write to an area of the product the workspace has turned off.

    Runs after membership, so a stranger still gets the 404 and never learns
    which areas are on. A read never reaches the workspace row here.
    """
    from app.common.workspace_features import features_for_route, refuse_if_disabled

    route = request.scope.get("route")
    features = features_for_route(request.method, getattr(route, "path", None))
    if features:
        refuse_if_disabled(repositories, workspace_id, *features)


def _check_permission_setting(repositories: RepositoryBundle, context: AuthzContext, capability: Capability) -> None:
    """Refuse a capability the workspace's permission setting keeps to admins, for anyone acting as less.

    Read only for a setting-limited capability and a caller who does not act as an
    admin, so every other request reads no extra row. A workspace key acts as the
    workspace rather than as a person, so it never invites anyone.
    """
    from app.common.db.dynamo.api_keys import is_service_subject
    from app.common.db.dynamo.workspaces import PermissionLevel

    setting = PERMISSION_SETTINGS.get(capability)
    if setting is None:
        return
    if capability is Capability.INVITE_CREATE and is_service_subject(context.user_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=FORBIDDEN_DETAIL)
    if context.acts_as_workspace_admin:
        return
    workspace = repositories.workspaces.get(context.workspace_id)
    if workspace is not None and getattr(workspace, setting) == PermissionLevel.MEMBERS.value:
        return
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=ADMINS_ONLY_DETAIL[capability])


def refuse_read_only_write(role: str) -> None:
    """Refuse a write from a caller whose workspace role may only read.

    The one gate every write path shares: `require` calls it for each request whose
    method is not a safe one, before the declared capability is read, and the MCP
    endpoint, the chat apps and the GitHub sync call it for their own writes. A
    viewer's team role, scopes and the route's capability never come into it, so a
    new write route cannot admit a viewer by declaring a read capability.

    Args:
        role: The caller's workspace role.

    Raises:
        HTTPException: A 403 `READ_ONLY_ROLE` for a viewer.
    """
    if is_read_only_role(role):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=READ_ONLY_ROLE_DETAIL)


def check_capability(
    repositories: RepositoryBundle,
    context: AuthzContext,
    capability: Capability,
    team_id: Optional[str] = None,
) -> Optional[str]:
    """Decide one capability for an already resolved context, as `require` does.

    For a caller with no route to declare a dependency on, such as an MCP tool,
    which resolves its context from the token's tenant and then acts on a team or
    the workspace named in its arguments. The role table and the team check are
    the ones `require` runs, so a tool refuses exactly where the route would, with
    the route's 403 or 404. Answers the caller's team role for a team capability.
    """
    if context.role not in WORKSPACE_CAPABILITIES[capability]:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=FORBIDDEN_DETAIL)
    _check_permission_setting(repositories, context, capability)
    if capability not in TEAM_SCOPED:
        return None
    if not team_id:
        raise _not_found()
    if repositories.teams.get(context.workspace_id, team_id) is None:
        raise team_not_found(team_id)
    return _check_team(repositories, capability, context, team_id)


def resolve_context(
    request: Request,
    repositories: RepositoryBundle,
    workspace_id: str,
    claims: Any = None,
) -> Optional[AuthzContext]:
    """The same `AuthzContext` `require` builds, for a caller with no workspace path.

    The MCP endpoint takes its workspace from the token's own tenant claim rather
    than from a path, because there is no path to put one in: consent bound the
    token to exactly one workspace. That is the only difference, so this shares
    every other step with `require` rather than reimplementing it, which is what
    keeps the project's claim of one authorization path true.

    Answers `None` rather than raising for every refusal, because the caller must
    turn a refusal into a challenge response rather than an exception, and it must
    not be able to tell an unknown credential from a valid one whose membership has
    gone.

    `claims` is the already-resolved credential when the caller read one to learn the
    workspace id, which is what keeps an MCP token from being verified against the
    issuer's key set twice for one request.
    """
    if claims is None:
        claims = _bearer_claims(request, repositories)
    if claims is None:
        return None

    try:
        user_id = _subject(claims)
    except HTTPException:
        return None

    bound = str(claims.get(API_KEY_TENANT_CLAIM, "") or "").strip()
    if bound and bound != workspace_id:
        return None

    role = _role_for(repositories, workspace_id, user_id, _creator_of(claims), record_activity=True)
    if role is None:
        return None
    if blocked_by_auth_policy(repositories, workspace_id, claims, role=role):
        return None

    team_ids, private_team_ids = _team_access(repositories, workspace_id, user_id, role)

    actor = _actor(claims)
    scopes = _scopes(claims)
    key_team_ids: Optional[tuple[str, ...]] = None
    if actor is not ActorKind.USER:
        scopes = effective_scopes(scopes, live_scopes_for(role, user_id))
        key_team_ids = key_teams_of(claims)

    return AuthzContext(
        workspace_id=workspace_id,
        user_id=user_id,
        role=role,
        actor=actor,
        team_ids=team_ids,
        scopes=scopes,
        private_team_ids=private_team_ids,
        source=source_of(claims, request.headers.get("user-agent", "")),
        two_factor=has_two_factor(claims),
        ip=client_ip_of(request),
        amr=amr_of(claims),
        sign_in_method=sign_in_method_of(claims) if actor is ActorKind.USER else None,
        sso_connection=sso_connection_of(claims) if actor is ActorKind.USER else None,
        auth_time=auth_time_of(claims) if actor is ActorKind.USER else 0,
        session_id=session_id_of(claims) if actor is ActorKind.USER else "",
        key_team_ids=key_team_ids,
    )


def bearer_claims_of(request: Request, repositories: RepositoryBundle | None = None) -> Any:
    """The resolved claims for a caller on an unguarded route, or `None`.

    Exported for the MCP endpoint, which reads the workspace out of the claims and then
    authorizes against it. Resolving once and passing the result on is what keeps the
    token's signature check to one per request.
    """
    return _bearer_claims(request, repositories)


def bound_workspace_of(claims: Any) -> str:
    """The workspace a tenant-bound credential was minted in, read from its verified claims.

    Args:
        claims: The verified claims of the request, from any credential kind.

    Returns:
        The bound workspace id for an API key or MCP token, or an empty string for a
        session token, which carries no tenant claim.
    """
    return str(claims.get(API_KEY_TENANT_CLAIM, "") or "").strip()


def tenant_claim_of(request: Request, repositories: RepositoryBundle | None = None) -> str:
    """The workspace a tenant-bound credential names, or empty for a session token.

    The MCP endpoint reads this to learn which workspace to authorize in, because
    its route has no workspace in the path. A session token carries no tenant claim
    and answers empty, which that endpoint then refuses: a browser session has no
    business calling tools.
    """
    claims = _bearer_claims(request, repositories)
    if claims is None:
        return ""
    return str(claims.get(API_KEY_TENANT_CLAIM, "") or "").strip()


def require_workspace(capability: Capability = Capability.WORKSPACE_READ) -> Callable[..., AuthzContext]:
    """A workspace-scoped dependency, the common case spelled shorter."""
    return require(capability)


def caller_subject(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Security(IDENTITY_BEARER),
) -> str:
    """The signed in caller's user id for a route with no workspace in its path.

    The account routes under `/api/users/me` authenticate without a tenant, so
    they cannot go through `require`, but they still must fail closed on claims
    that will not read. None of them checks the credential kind, so each pairs it
    with `require_person`.
    """
    del credentials
    return _subject(_claims(request))


def caller_claims(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Security(IDENTITY_BEARER),
) -> Any:
    """The signed in caller's verified claims for a route with no workspace in its path.

    `GET /api/workspaces` reads them to flag each workspace whose authentication
    policy the caller's session does not meet and to narrow a tenant-bound
    credential to its own workspace. The routes that create or join a workspace
    read them to refuse any credential but a person's own session, through
    `refuse_delegated_claims`.
    """
    del credentials
    claims = _claims(request)
    _subject(claims)
    return claims


NO_USER_FOR_KEY_DETAIL = {
    "error_code": "WORKSPACE_KEY_HAS_NO_USER",
    "message": "A workspace key acts as the workspace, not as a person, so it has no user to return.",
}


def caller_person(
    request: Request,
    repositories: RepositoryBundle = Depends(get_repositories),
    credentials: Optional[HTTPAuthorizationCredentials] = Security(IDENTITY_BEARER),
) -> str:
    """The person behind a signed in session or a personal API key, for `GET /api/users/me`.

    A session answers its subject. A personal key answers the user who minted it,
    but only while that user still holds a role in the key's workspace, which is
    the same liveness `require` holds every workspace route to: a key whose person
    was removed stops naming them on the next request, as a 401.

    A workspace key acts as the workspace rather than as a person, so it is refused
    with a 403 carrying `WORKSPACE_KEY_HAS_NO_USER`, the way Linear refuses an app
    actor anything that needs a person. Any other delegated credential, such as an
    MCP token, is refused with the same 403 `require_person` answers.
    """
    del credentials
    return _person_of(_claims(request, repositories), repositories)


def _person_of(claims: Any, repositories: RepositoryBundle) -> str:
    """The person the verified claims act for, refusing a workspace key and any other delegated token."""
    from app.common.db.dynamo.api_keys import is_service_subject

    subject = _subject(claims)
    actor = _actor(claims)
    if actor is ActorKind.USER:
        return subject

    tenant = str(claims.get(API_KEY_TENANT_CLAIM, "") or "").strip()
    is_key = str(claims.get(API_KEY_ACTOR_CLAIM, "") or "").strip() == ActorKind.API_KEY.value
    if not is_key or not tenant:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error_code": "API_KEY_ACTOR_REFUSED",
                "message": "This route needs a signed in person, not an API key or a token.",
            },
        )
    if is_service_subject(subject):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=NO_USER_FOR_KEY_DETAIL)
    if _role_for(repositories, tenant, subject) is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=UNAUTHENTICATED_DETAIL)
    return subject


def caller_person_with(*required: str) -> Callable[..., str]:
    """A `caller_person` dependency that also holds a personal key to the scopes a route needs.

    For account routes with no workspace in their path, which `ROUTE_SCOPES` does not
    cover: a session passes unrestricted, and a personal API key must carry every
    scope named here, refused with the same 403 `INSUFFICIENT_SCOPE` a workspace
    route answers.
    """

    def dependency(
        request: Request,
        repositories: RepositoryBundle = Depends(get_repositories),
        credentials: Optional[HTTPAuthorizationCredentials] = Security(IDENTITY_BEARER),
    ) -> str:
        """The person behind the request, once their credential's scopes cover the route."""
        del credentials
        claims = _claims(request, repositories)
        subject = _person_of(claims, repositories)
        if _actor(claims) is not ActorKind.USER:
            missing = missing_scopes(_scopes(claims), required)
            if missing:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={"error_code": "INSUFFICIENT_SCOPE", "message": f"Missing scope: {', '.join(missing)}"},
                )
        return subject

    dependency.__name__ = "caller_person_with"
    return dependency


def require_platform_admin(
    request: Request,
    repositories: RepositoryBundle = Depends(get_repositories),
    credentials: Optional[HTTPAuthorizationCredentials] = Security(IDENTITY_BEARER),
) -> str:
    """The caller's user id when they are a platform admin of this deployment, else a 404.

    A platform admin is a person whose own `users` row carries `is_admin`, which is
    set out of band on the table and never from a request: the registration hook
    allowlists what a new account may set. The row is read here rather than the
    `roles` claim trusted, because an access token outlives a revoked flag and the
    staging e2e workflow can mint tokens carrying any role it likes.

    Only a person's own session passes. An API key or an MCP token is a delegated
    credential and a service token acts for no person, so each is refused however
    it was scoped, as is a disabled account. Every refusal is the same 404, so the
    surface is not confirmed to anyone who cannot use it.
    """
    del credentials
    claims = _claims(request, repositories)
    if _actor(claims) is not ActorKind.USER:
        raise _not_found()
    subject = _subject(claims)
    user = repositories.users.get(subject)
    if user is None or not user.is_admin or user.disabled:
        raise _not_found()
    return subject


def require_person(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Security(IDENTITY_BEARER),
) -> None:
    """Refuse a delegated credential on a route only a signed in person may call.

    The account-level counterpart of `refuse_api_key_actor`, for routes with no
    workspace in their path: an API key or MCP token is refused with the same 403,
    because scheduling an account's deletion is never something a delegated
    credential does. Paired with `caller_subject`, which reads the subject.
    """
    del credentials
    if _actor(_claims(request)) is not ActorKind.USER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error_code": "API_KEY_ACTOR_REFUSED",
                "message": "This route needs a signed in person, not an API key or a token.",
            },
        )


def missing_scopes(scopes: Iterable[str], required: Iterable[str]) -> list[str]:
    """Which of the required scopes a credential does not carry, sorted.

    The one comparison both enforcement paths run. The REST path calls it through
    `require_scopes_present`, which exempts a session first; the MCP endpoint calls
    it directly, because a session reaching that endpoint must carry scopes too.
    A scope split out of an older one is satisfied by that older one, so a
    credential minted before the split keeps what it reached.
    """
    from app.common.db.dynamo.api_keys import satisfies

    held = tuple(scopes)
    return sorted({scope for scope in required if not satisfies(held, scope)})


def require_scopes_present(
    context: AuthzContext, required: Iterable[str], repositories: Optional[RepositoryBundle] = None
) -> None:
    """Hold that an API key context carries every scope a route needs.

    A user context is unrestricted, so only a key or a token narrows further; this
    keeps the intersection rule in one place. With `repositories` the refusal also
    links to where the scope can be granted, read from the workspace's slug, under
    the error envelope's `details`.
    """
    if context.actor is ActorKind.USER:
        return
    missing = missing_scopes(context.scopes, required)
    if missing:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=_as_http_detail(insufficient_scope_detail(context, missing, repositories)),
        )


def _as_http_detail(detail: dict[str, Any]) -> dict[str, Any]:
    """Move a refusal's hint fields under `details`, the only extra key the REST envelope keeps."""
    hint = {key: value for key, value in detail.items() if key not in ("error_code", "message")}
    return {"error_code": detail["error_code"], "message": detail["message"], "details": hint}


def scope_grant_links(repositories: Optional[RepositoryBundle], workspace_id: str) -> tuple[str, str]:
    """The connected apps and API keys settings URLs for a workspace, or empty strings.

    Empty when there is no bundle to read the workspace from, the bundle carries no
    workspaces table, or the workspace is gone, so a refusal never fails over its hint.
    """
    from app.common.core.config import settings

    if repositories is None or "workspaces" not in repositories.repository_names:
        return "", ""
    workspace = repositories.workspaces.get(workspace_id)
    if workspace is None:
        return "", ""
    settings_url = f"{settings.frontend_base_url}/w/{workspace.slug}/settings"
    return f"{settings_url}/connected-apps", f"{settings_url}/api-keys"


def insufficient_scope_detail(
    context: AuthzContext, missing: list[str], repositories: Optional[RepositoryBundle] = None
) -> dict[str, Any]:
    """The 403 body for a credential missing scopes, saying how to get them, as the MCP error does.

    A scope the caller's role cannot hold is named as that, because no grant would
    help. Otherwise the body tells an OAuth client to authorize again for the scope,
    which adds it to the existing grant and keeps the scopes already held, and carries
    `grant_url`, the connected apps page listing that grant, and `api_keys_url`, since
    a key's scopes are fixed when it is created.
    """
    names = ", ".join(missing)
    detail: dict[str, Any] = {
        "error_code": "INSUFFICIENT_SCOPE",
        "message": f"Missing scope: {names}",
        "missing": missing,
    }
    if missing_scopes(live_scopes_for(context.role, context.user_id), missing):
        detail["message"] = f"Missing scope: {names}. Your role in this workspace does not allow it."
        return detail
    grant_url, api_keys_url = scope_grant_links(repositories, context.workspace_id)
    detail["grant_url"] = grant_url
    detail["api_keys_url"] = api_keys_url
    detail["message"] = (
        f"Missing scope: {names}. For an OAuth client, authorize it again asking for it: one approval "
        "adds it and keeps the scopes the client already holds. Its grants are listed "
        f"{f'at {grant_url}' if grant_url else 'under Settings, Connected apps'}. For an API key, "
        f"create a key that carries it {f'at {api_keys_url}' if api_keys_url else 'under Settings, API keys'}."
    )
    return detail


def _enforce_route_scopes(
    request: Request, context: AuthzContext, repositories: Optional[RepositoryBundle] = None
) -> None:
    """Refuse a narrowed credential that the matched route's scopes do not cover.

    Runs for an API key and an MCP token alone: a session is unrestricted, which is
    what keeps a browser login unaffected by the scope system.

    The route is read from the request rather than declared at each call site, so
    the scope a route needs is recorded once in `ROUTE_SCOPES` instead of in forty
    hand-written checks that could each be forgotten. A route the table does not
    name refuses every key, so forgetting one denies access rather than granting
    it.
    """
    if context.actor is ActorKind.USER:
        return

    from app.common.api.dependencies.scopes import scopes_for_route

    route = request.scope.get("route")
    required = scopes_for_route(request.method, getattr(route, "path", None))
    if not required:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error_code": "INSUFFICIENT_SCOPE",
                "message": "This route is not reachable with an API key or a token.",
            },
        )
    require_scopes_present(context, required, repositories)


def refuse_api_key_actor(context: AuthzContext) -> None:
    """Refuse a route to anything but a signed-in person.

    Minting and revoking a credential is the one thing a credential may never do.
    A key that could mint its successor would make revoking the first one
    meaningless, and one that could revoke another would let a leaked key lock out
    the workspace it leaked from.

    The refusal is a 403 rather than a 401: the caller authenticated, and it is the
    verb that is refused, so a client that retries with a better token is doing the
    right thing.
    """
    if context.actor is ActorKind.USER:
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={
            "error_code": "API_KEY_ACTOR_REFUSED",
            "message": "This route needs a signed in person, not an API key or a token.",
        },
    )


def refuse_delegated_claims(claims: Any) -> None:
    """Refuse a route with no workspace in its path to anything but a person's own session.

    The claims counterpart of `refuse_api_key_actor`, for routes such as joining a
    workspace by email domain, which a credential bound to one workspace must never
    use to reach another.
    """
    if _actor(claims) is ActorKind.USER:
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={
            "error_code": "API_KEY_ACTOR_REFUSED",
            "message": "This route needs a signed in person, not an API key or a token.",
        },
    )


STEP_UP_WINDOW_SECONDS = 600
"""How recent a second factor has to be for a destructive request to count as stepped up."""


def client_ip_of(request: Request) -> str:
    """The caller's IP as API Gateway observed it, or empty when it cannot be read."""
    from app.common.api.middleware.rate_limiter import client_identity

    try:
        return str(client_identity(request) or "")
    except Exception:
        return ""


def request_context(request: Request, workspace_id: str, user_id: str, role: str) -> AuthzContext:
    """A context for a caller on a route with no workspace in its path, for the audit log.

    Accepting an invite or creating a workspace decides access by other means; this
    only carries who acted, through which client and from where, so their audit
    entries read like every other.
    """
    claims = identity_claims(request) or {}
    return AuthzContext(
        workspace_id=workspace_id,
        user_id=user_id,
        role=role,
        actor=_actor(claims),
        source=source_of(claims, request.headers.get("user-agent", "")),
        two_factor=has_two_factor(claims),
        ip=client_ip_of(request),
        amr=amr_of(claims),
    )


@dataclass(frozen=True)
class AuthStrength:
    """How the caller last proved who they are, as the audit trail records it."""

    amr: tuple[str, ...]
    auth_time: int
    stepped_up: bool

    def as_log(self) -> dict[str, Any]:
        """The fields an audit log line carries."""
        return {"amr": list(self.amr), "auth_time": self.auth_time, "stepped_up": self.stepped_up}


def auth_strength_of(request: Request, *, now: float | None = None) -> AuthStrength:
    """Read `amr` and `auth_time` off the caller's token for the audit trail.

    `stepped_up` is whether a second factor or passkey was proved within
    `STEP_UP_WINDOW_SECONDS`. It is recorded rather than enforced: a person with a
    password alone has no step-up to take, and the identity package has no password
    re-authentication step-up and no reusable recent-auth dependency yet. Both are
    reported upstream, and enforcement belongs there.
    """
    claims = identity_claims(request)
    amr = amr_of(claims)
    auth_time = auth_time_of(claims)
    return AuthStrength(amr=amr, auth_time=auth_time, stepped_up=is_stepped_up(amr, auth_time, now=now))


def is_stepped_up(amr: Iterable[str], auth_time: int, *, now: float | None = None) -> bool:
    """Whether `amr` shows a second factor or passkey proved within `STEP_UP_WINDOW_SECONDS`."""
    return is_recently_authenticated(amr, auth_time, max_age=STEP_UP_WINDOW_SECONDS, now=now)
