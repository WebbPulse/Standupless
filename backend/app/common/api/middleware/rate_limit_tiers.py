"""Plan-tier rate limits: who a request counts against, and how much each plan allows.

The shared `webbpulse.ratelimit.TieredRateLimiter` does the counting. This module
supplies the two halves it leaves to the product: the resolver that names a
request's verified token, person and workspace together with the workspace's
plan, and the map from each billing plan to its quotas.

Every number is an abuse ceiling rather than a product cap. A person or a
credential gets the same allowance on every plan, set well above what a browser,
the CLI or an agent does in normal use. Only the workspace aggregate scales with
the plan, because it tracks the plan's seat ceiling: ten members on Free, a
thousand on Standard and Pro, more on Business. While billing is off nobody can upgrade,
so Free gets Standard's aggregate, as `plan_limits` does for its preview limits.

The resolver names only identities that are already verified. A session's `sub`
comes from the gateway authorizer. An API key is checked against its stored hash
and an MCP token against the issuer's keys, both without side effects, and both
name the one workspace they are bound to. A session counts against a workspace
only after a membership read, so nobody can spend another workspace's aggregate by
naming its id in a path. Plans, memberships and verified keys are cached in process
for a minute, so a busy caller costs the counter writes and almost nothing else.

While Pro is on sale, a workspace also has a monthly request quota: one number on Free,
and one per paid seat, pooled, on Pro. Once it is spent, the routes in
`ESSENTIAL_ROUTES` still answer, on a small quota of their own, so an admin can upgrade
the workspace, export it or delete it. Each owner and admin signed in has their own essential
quota. Everyone else shares one, API keys and MCP grants included whoever made them, so
nobody can spend an owner's and making more keys adds nothing.

A signed-in request that counts on no workspace, such as a profile, preferences or the list
of workspaces, counts on a daily quota of the person's own on every plan. A day rather than
a month, so one runaway script costs its owner the rest of a day at most. The routes in
`PROTECTED_ROUTES` never count on it: signing in and out, reading the account, its security
settings and deleting it are held only to an allowance per minute. Refreshing a session and
signing out of it, `SESSION_ROUTES`, do not count on that one either.
"""

from __future__ import annotations

import hashlib
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Callable, Generic, Literal, Optional, TypeVar

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from webbpulse.ratelimit import PlanLimits, Quota, RateLimitSubject, ScopeLimits, TieredLimits

from app.common.core.config import settings
from app.common.db.dynamo.workspaces import DEFAULT_PLAN, Plan, Workspace

AUTH_LIMIT_CLASS = "auth"

INVITE_LINK_LIMIT_CLASS = "invite_link"

MCP_PATH = "/api/mcp"

WORKSPACE_PATH = re.compile(r"^/api/workspaces/([^/]+)")

ESSENTIAL_ROUTES = re.compile(r"^/api/workspaces/[^/]+/(?:(?:billing|exports|deletion)(?:/.*)?|attachments/usage)/?$")
"""What an admin needs to get out of a spent month: billing with its storage reading, exports and deletion."""

ESSENTIAL_LIMITS: dict[str, str] = {Plan.FREE: "free-essential", Plan.PRO: "pro-essential"}
"""The limits `ESSENTIAL_ROUTES` count on for each plan with a month, apart from that month."""

ESSENTIAL_SHARED = "shared"
"""The essential quota of everyone who is not an owner or admin signed in."""

ESSENTIAL_MONTHLY_REQUESTS = 10_000
"""How many `ESSENTIAL_ROUTES` requests one essential quota allows in a month, so they are not free of any cap."""

PERSONAL_LIMITS = "personal"
"""The limits of a signed-in request that counts on no workspace."""

PROTECTED_LIMITS = "personal-protected"
"""The limits of `PROTECTED_ROUTES`, which have no daily quota."""

PROTECTED_ROUTES = re.compile(r"^/api/(?:auth/.*|users/me(?:/deletion|/deletion-plan|/connected-apps(?:/.*)?)?/?)$")
"""What a person can always reach: signing out, their account, its security settings and deleting it."""

SESSION_ROUTES = re.compile(r"^/api/auth/(?:refresh|logout)/?$")
"""Refreshing a session and signing out of it, which no personal quota may hold up."""

PERSONAL_DAILY_REQUESTS = 20_000
"""How many requests outside any workspace one person may make in a UTC day."""

PERSONAL_PER_MINUTE = 600

PROTECTED_PER_MINUTE = 120
"""The only cap on `PROTECTED_ROUTES`, low because nothing longer holds them."""

UNCAPPED_FREE_LIMITS = "free-uncapped"
"""The free plan's limits without a month, for the e2e workspaces that plan limits exempt."""

CACHE_SECONDS = 60.0

CACHE_SIZE = 4096

USER_LIMITS = ScopeLimits(read=Quota(per_minute=1200), write=Quota(per_minute=300))
"""One person on any plan: 20 reads and 5 writes a second, sustained for a minute."""

TOKEN_LIMITS = ScopeLimits(read=Quota(per_minute=1200), write=Quota(per_minute=600))
"""One API key or MCP grant on any plan. Writes run higher than a person's, for imports."""

FREE_TENANT_PER_MINUTE = 3_000
STANDARD_TENANT_PER_MINUTE = 30_000
PRO_TENANT_PER_MINUTE = STANDARD_TENANT_PER_MINUTE
BUSINESS_TENANT_PER_MINUTE = 60_000

TENANT_PER_MINUTE: dict[str, int] = {
    Plan.FREE: FREE_TENANT_PER_MINUTE,
    Plan.STANDARD: STANDARD_TENANT_PER_MINUTE,
    Plan.PRO: PRO_TENANT_PER_MINUTE,
    Plan.BUSINESS: BUSINESS_TENANT_PER_MINUTE,
}
"""Each plan's workspace aggregate, reads and writes together, scaled to its seat ceiling."""

PREVIEW_FREE_TENANT_PER_MINUTE = STANDARD_TENANT_PER_MINUTE
"""The free plan's aggregate while billing is off and nobody can upgrade."""


@dataclass(frozen=True)
class WorkspaceAllowance:
    """Which limits a workspace counts on, and how many seats its monthly quota pools over.

    Attributes:
        limits: The key into `plan_limits()`.
        seats: What the monthly quota is multiplied by, at least one.
        capped: Whether the workspace has a monthly quota at all.
    """

    limits: str
    seats: int = 1
    capped: bool = False


Standing = Literal["admin", "member", "none"]
"""How a person stands in a workspace: an active owner or admin, anyone else who belongs, or a stranger."""

ADMIN_ROLES: frozenset[str] = frozenset({"owner", "admin"})
"""The workspace roles that have an essential quota of their own."""

K = TypeVar("K")
V = TypeVar("V")


class _TtlCache(Generic[K, V]):
    """A small thread-safe LRU whose entries expire after `CACHE_SECONDS`."""

    def __init__(
        self, *, size: int = CACHE_SIZE, ttl: float = CACHE_SECONDS, clock: Callable[[], float] = time.monotonic
    ) -> None:
        """Hold up to `size` entries for `ttl` seconds each."""
        self._entries: OrderedDict[K, tuple[float, V]] = OrderedDict()
        self._size = size
        self._ttl = ttl
        self._clock = clock
        self._lock = threading.Lock()

    def get(self, key: K) -> tuple[bool, Optional[V]]:
        """Whether `key` holds a live entry, and its value."""
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return False, None
            if entry[0] <= self._clock():
                del self._entries[key]
                return False, None
            self._entries.move_to_end(key)
            return True, entry[1]

    def put(self, key: K, value: V) -> None:
        """Store `value` under `key`, evicting the least recently used past the size."""
        with self._lock:
            self._entries[key] = (self._clock() + self._ttl, value)
            self._entries.move_to_end(key)
            while len(self._entries) > self._size:
                self._entries.popitem(last=False)

    def clear(self) -> None:
        """Forget every entry. For tests."""
        with self._lock:
            self._entries.clear()


_plans: _TtlCache[str, WorkspaceAllowance] = _TtlCache()
_members: _TtlCache[tuple[str, str], Standing] = _TtlCache()
_keys: _TtlCache[str, Optional[tuple[str, str]]] = _TtlCache()


def reset_caches() -> None:
    """Drop every cached plan, membership and key. For tests."""
    _plans.clear()
    _members.clear()
    _keys.clear()


def plan_limits() -> dict[str, PlanLimits]:
    """Every plan's limits as they apply right now, the preview aggregate included.

    Returns:
        The limits by plan, plus `UNCAPPED_FREE_LIMITS`, each of `ESSENTIAL_LIMITS` and the two
        personal ones. Free and Pro carry a monthly quota only while
        `Settings.monthly_request_cap_on`, whatever a person's daily quota does.
    """
    from app.common.plan_limits import PRO_ERA_FREE_MONTHLY_REQUESTS, PRO_MONTHLY_REQUESTS_PER_SEAT

    previewing = not settings.BILLING_ENABLED
    free_per_minute = PREVIEW_FREE_TENANT_PER_MINUTE if previewing else FREE_TENANT_PER_MINUTE
    per_month: dict[str, int] = (
        {Plan.FREE: PRO_ERA_FREE_MONTHLY_REQUESTS, Plan.PRO: PRO_MONTHLY_REQUESTS_PER_SEAT}
        if settings.monthly_request_cap_on
        else {}
    )
    limits = {
        plan: _workspace_limits(free_per_minute if plan == DEFAULT_PLAN else per_minute, per_month=per_month.get(plan))
        for plan, per_minute in TENANT_PER_MINUTE.items()
    }
    limits[UNCAPPED_FREE_LIMITS] = _workspace_limits(free_per_minute)
    for essential in ESSENTIAL_LIMITS.values():
        limits[essential] = _workspace_limits(free_per_minute, per_month=ESSENTIAL_MONTHLY_REQUESTS)
    limits[PERSONAL_LIMITS] = _workspace_limits(PERSONAL_PER_MINUTE, per_day=PERSONAL_DAILY_REQUESTS)
    limits[PROTECTED_LIMITS] = _workspace_limits(PROTECTED_PER_MINUTE)
    return limits


def _workspace_limits(per_minute: int, *, per_day: int | None = None, per_month: int | None = None) -> PlanLimits:
    """One plan's limits: the shared per-caller allowances and its own aggregate."""
    return PlanLimits(
        token=TOKEN_LIMITS,
        user=USER_LIMITS,
        tenant=ScopeLimits.combined(Quota(per_minute=per_minute, per_day=per_day, per_month=per_month)),
    )


def build_tiers() -> TieredLimits:
    """The tiered limits the middleware counts signed-in and credentialed callers by.

    The `auth` and `invite_link` classes stay on their own caps for everyone, so a
    signed-in caller cannot spend their generous allowance guessing at credential
    endpoints or invite link tokens.
    """
    return TieredLimits(
        resolver=resolve_subject,
        plans=plan_limits(),
        default_plan=DEFAULT_PLAN,
        ip_classes=(AUTH_LIMIT_CLASS, INVITE_LINK_LIMIT_CLASS),
    )


def path_workspace_id(path: str) -> str:
    """The workspace id a path names under `/api/workspaces/{workspace_id}`, or empty."""
    match = WORKSPACE_PATH.match(path)
    return match.group(1) if match else ""


async def resolve_subject(request: Request) -> RateLimitSubject | None:
    """Name the verified token, person and workspace this request counts against.

    `None` leaves the request on the per-IP classes, which is what an anonymous or
    unverifiable caller gets. Store reads run in the threadpool, so the event loop
    never waits on DynamoDB.
    """
    return await run_in_threadpool(_resolve_subject, request)


def _resolve_subject(request: Request) -> RateLimitSubject | None:
    """The synchronous resolver body, reading through the request's bundle.

    Expired authorizer claims leave the request on the per-IP classes, the same as an
    anonymous caller, rather than counting against the person they named.

    Args:
        request: The incoming request.

    Returns:
        The subject to count against, or `None` for the per-IP classes.
    """
    from webbpulse.identity.api_keys import TENANT_CLAIM

    from app.common.api.dependencies.identity_claims import identity_claims
    from app.common.api.dependencies.repositories import repositories_for

    repositories = repositories_for(request)
    claims = identity_claims(request)
    if claims is not None:
        subject = _str(claims.get("sub"))
        if not subject:
            return None
        bound = _str(claims.get(TENANT_CLAIM))
        if bound:
            return _bound_subject(
                repositories, f"grant:{_str(claims.get('client_id'))}:{subject}", bound, request.url.path
            )
        return _session_subject(repositories, subject, request.url.path)

    key = _verified_key(repositories, request)
    if key is not None:
        handle, tenant_id = key
        return _bound_subject(repositories, f"key:{handle}", tenant_id, request.url.path)

    if request.url.path.rstrip("/") == MCP_PATH:
        from app.common.api.dependencies.identity_claims import verify_mcp_bearer_claims

        mcp = verify_mcp_bearer_claims(request)
        if mcp is not None:
            subject = _str(mcp.get("sub"))
            bound = _str(mcp.get(TENANT_CLAIM))
            if subject and bound:
                return _bound_subject(
                    repositories, f"mcp:{_str(mcp.get('client_id'))}:{subject}", bound, request.url.path
                )
    return None


def _session_subject(repositories: Any, user_id: str, path: str) -> RateLimitSubject:
    """A signed-in person, counted against the path's workspace when they belong to it, else their own day.

    A function without the membership or workspace grant cannot tell whose traffic a
    workspace path is, so it counts the person by the minute and leaves their day alone.
    """
    from app.common.api.dependencies.repositories import RepositoryNotInBundle

    workspace_id = path_workspace_id(path)
    try:
        standing = _standing(repositories, workspace_id, user_id) if workspace_id else "none"
        if standing != "none":
            return _workspace_subject(
                _allowance(repositories, workspace_id), workspace_id, path, user=user_id, admin=standing == "admin"
            )
    except RepositoryNotInBundle:
        return RateLimitSubject(plan=DEFAULT_PLAN, user=user_id)
    return _personal_subject(user_id, path)


def _personal_subject(user_id: str, path: str) -> RateLimitSubject:
    """Count a request outside any workspace on the person's day, or apart from it for `PROTECTED_ROUTES`.

    With `PERSONAL_REQUEST_CAP_ENABLED` off, or on `SESSION_ROUTES`, only the person's allowance
    per minute counts.
    """
    if not settings.PERSONAL_REQUEST_CAP_ENABLED or SESSION_ROUTES.match(path):
        return RateLimitSubject(plan=DEFAULT_PLAN, user=user_id)
    if PROTECTED_ROUTES.match(path):
        return RateLimitSubject(plan=PROTECTED_LIMITS, tenant=f"person:{user_id}:protected", user=user_id)
    return RateLimitSubject(plan=PERSONAL_LIMITS, tenant=f"person:{user_id}", user=user_id)


def _bound_subject(repositories: Any, token: str, tenant_id: str, path: str) -> RateLimitSubject:
    """A credential bound to one workspace, counted against that workspace whatever the path says.

    The binding is the credential's own and already verified, so no membership read is
    needed to trust it. The person behind the key keeps their own allowance for their
    browser, so a busy integration never locks its owner out.
    """
    return _workspace_subject(_allowance(repositories, tenant_id), tenant_id, path, token=token)


def _workspace_subject(
    allowance: WorkspaceAllowance,
    workspace_id: str,
    path: str,
    *,
    user: str | None = None,
    token: str | None = None,
    admin: bool = False,
) -> RateLimitSubject:
    """Count a request against the workspace's own month, or the essential one for `ESSENTIAL_ROUTES`.

    Args:
        allowance: The workspace's limits and seats.
        workspace_id: The workspace to count against.
        path: The request's path.
        user: The signed-in person, when there is one.
        token: The credential, when there is one.
        admin: Whether `user` is an owner or admin here, who has an essential quota of their own.

    Returns:
        The subject the limiter counts.
    """
    if allowance.capped and ESSENTIAL_ROUTES.match(path):
        holder = f"admin:{user}" if admin and user else ESSENTIAL_SHARED
        return RateLimitSubject(
            plan=ESSENTIAL_LIMITS[allowance.limits],
            tenant=f"{workspace_id}:essential:{holder}",
            user=user,
            token=token,
        )
    return RateLimitSubject(
        plan=allowance.limits, tenant=workspace_id, user=user, token=token, multiplier=allowance.seats
    )


def spent_plan(subject: RateLimitSubject) -> tuple[str, bool]:
    """The billing plan behind a subject's limits, and whether those are the essential ones.

    Args:
        subject: The subject a request was counted against.

    Returns:
        The plan, and true when the request counted on `ESSENTIAL_LIMITS`.
    """
    for plan, essential in ESSENTIAL_LIMITS.items():
        if subject.plan == essential:
            return str(plan), True
    return str(subject.plan), False


def allowance_of(workspace: Workspace | None) -> WorkspaceAllowance:
    """Which limits a workspace counts on right now, with the default plan's for a missing one."""
    from app.common.plan_limits import monthly_requests_of, paid_seats, plan_of

    plan = plan_of(workspace)
    capped = monthly_requests_of(workspace) is not None
    if plan == DEFAULT_PLAN and settings.monthly_request_cap_on and not capped:
        return WorkspaceAllowance(limits=UNCAPPED_FREE_LIMITS)
    seats = paid_seats(workspace) if plan == Plan.PRO else 1
    return WorkspaceAllowance(limits=plan, seats=seats, capped=capped)


def _allowance(repositories: Any, workspace_id: str) -> WorkspaceAllowance:
    """The workspace's allowance, cached, so a plan or seat change applies within `CACHE_SECONDS`."""
    hit, cached = _plans.get(workspace_id)
    if hit and cached is not None:
        return cached
    allowance = allowance_of(repositories.workspaces.get(workspace_id))
    _plans.put(workspace_id, allowance)
    return allowance


def _standing(repositories: Any, workspace_id: str, user_id: str) -> Standing:
    """How the person stands here, guests counting as members, cached.

    A suspended owner or admin counts as a member, so suspending people never adds an
    essential quota.
    """
    from app.common.db.dynamo.memberships import WORKSPACE_ROLES

    hit, cached = _members.get((workspace_id, user_id))
    if hit and cached is not None:
        return cached
    membership = repositories.memberships.get(workspace_id, user_id)
    standing: Standing = "none"
    if membership is not None and membership.role in WORKSPACE_ROLES:
        standing = "admin" if membership.role in ADMIN_ROLES and not membership.is_suspended else "member"
    _members.put((workspace_id, user_id), standing)
    return standing


def _verified_key(repositories: Any, request: Request) -> tuple[str, str] | None:
    """The presented API key's revoke handle and workspace, or `None`.

    Verified without stamping `last_used_at`, since the route verifies it again and
    owns that write. Cached by a hash of the presented value, never the value itself.
    """
    from webbpulse.identity.api_keys import is_api_key, verify
    from webbpulse.identity.scopes import bearer_credential

    from app.common.api.dependencies.repositories import RepositoryNotInBundle

    presented = bearer_credential(request)
    if not presented or not is_api_key(presented):
        return None
    digest = hashlib.sha256(presented.encode()).hexdigest()
    hit, cached = _keys.get(digest)
    if hit:
        return cached
    try:
        store = repositories.api_keys
    except RepositoryNotInBundle:
        return None
    record = verify(presented, store, touch=False)
    resolved = (record.revoke_handle, record.tenant_id) if record is not None else None
    _keys.put(digest, resolved)
    return resolved


def _str(value: Any) -> str:
    """A claim value as a stripped string, empty for a missing one."""
    return str(value or "").strip()


__all__: list[str] = [
    "PREVIEW_FREE_TENANT_PER_MINUTE",
    "TENANT_PER_MINUTE",
    "TOKEN_LIMITS",
    "USER_LIMITS",
    "build_tiers",
    "path_workspace_id",
    "plan_limits",
    "reset_caches",
    "resolve_subject",
    "spent_plan",
]
