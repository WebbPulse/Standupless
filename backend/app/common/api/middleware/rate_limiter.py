"""Rate limiting middleware, backed by the shared DynamoDB counter.

Counting in the table rather than in a process is what makes the limit real on
Lambda, where every execution environment would otherwise hold its own count.
Every backend failure fails open, so an outage costs availability nothing.

Requests are classified first, so a page's read fanout counts against a generous
GET allowance instead of the cap that guards credential endpoints. CORS
preflights carry no data and are never counted at all.

A signed-in person, an API key and an MCP grant are counted on the plan-tier
limits `rate_limit_tiers` defines, by token, person and workspace, instead of the
GET and default classes. Anonymous callers and the `auth` class stay per IP. The
`invite_link` class holds the invite link routes to the `auth` cap per caller, so
nobody can spend a generous tier allowance guessing at link tokens. A spent monthly
quota answers `MONTHLY_REQUEST_LIMIT_REACHED` and a person's spent daily quota answers
`DAILY_REQUEST_LIMIT_REACHED`, so a client can tell either from a burst that clears within
the minute. The API Gateway
stage throttle stays as the backstop above both.

Staging is never rate limited, by the shared `webbpulse` convention that
`settings.rate_limiting_enabled` carries.

A consumer's queue or stream batch is never counted either. The Lambda Web Adapter
posts it to the events path with no caller behind it, so every consumer shared one
anonymous default bucket, and a refused batch answered 429 inside a successful
invocation, which the event source mapping reads as handled and deletes (STUP-327).

A GitHub delivery whose signature `SignedDeliveryMiddleware` verified is not counted
either. One that fails the signature is, per IP, like any anonymous request.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Tuple

from fastapi import Request
from fastapi.responses import JSONResponse, Response
from webbpulse.http import client_ip
from webbpulse.ratelimit import LimitClass, principal_identity, rate_limit_headers

from app.common.api.middleware.signed_deliveries import is_signed_delivery
from app.common.core.config import settings

if TYPE_CHECKING:  # pragma: no cover
    from webbpulse.ratelimit import RateLimitDecision, RateLimitSubject

MONTHLY_REQUEST_LIMIT_REACHED = "MONTHLY_REQUEST_LIMIT_REACHED"
"""The `error_code` of a 429 for a workspace that has spent its month of API requests."""

DAILY_REQUEST_LIMIT_REACHED = "DAILY_REQUEST_LIMIT_REACHED"
"""The `error_code` of a 429 for a person who has spent their day of requests outside any workspace."""

RATE_LIMIT_EXEMPT_EXACT: Tuple[str, ...] = ("/", "/health", "/ready", "/openapi.json")

RATE_LIMIT_EXEMPT_PREFIXES: Tuple[str, ...] = ("/docs", "/redoc")

RATE_LIMIT_EXEMPT_METHODS: Tuple[str, ...] = ("OPTIONS",)

WINDOW_SECONDS = 60

GET_CLASS = "get"

AUTH_CLASS = "auth"

DEFAULT_CLASS = "default"

INVITE_LINK_CLASS = "invite_link"

INVITE_LINK_PATH_PREFIX = "/api/invites/link"

AUTH_PATH_PREFIX = "/api/auth"

AUTH_CLASS_EXEMPT_PATHS: frozenset[str] = frozenset(
    {
        f"{AUTH_PATH_PREFIX}/refresh",
        f"{AUTH_PATH_PREFIX}/logout",
    }
)


def limit_classes() -> list[LimitClass]:
    """The classes, narrowest first, since `classify` takes the first match.

    Each name doubles as the counter namespace and as the policy name on the
    `RateLimit` headers, so it stays a plain word rather than a storage key.
    """
    return [
        LimitClass(
            name=INVITE_LINK_CLASS,
            limit=settings.RATE_LIMIT_AUTH_REQUESTS_PER_MINUTE,
            window_seconds=WINDOW_SECONDS,
            path_prefixes=(INVITE_LINK_PATH_PREFIX,),
        ),
        LimitClass(
            name=GET_CLASS,
            limit=settings.RATE_LIMIT_GET_REQUESTS_PER_MINUTE,
            window_seconds=WINDOW_SECONDS,
            methods=("GET",),
        ),
        LimitClass(
            name=AUTH_CLASS,
            limit=settings.RATE_LIMIT_AUTH_REQUESTS_PER_MINUTE,
            window_seconds=WINDOW_SECONDS,
            path_prefixes=(AUTH_PATH_PREFIX,),
            exempt_paths=tuple(sorted(AUTH_CLASS_EXEMPT_PATHS)),
        ),
        LimitClass(
            name=DEFAULT_CLASS,
            limit=settings.RATE_LIMIT_REQUESTS_PER_MINUTE,
            window_seconds=WINDOW_SECONDS,
        ),
    ]


def is_rate_limit_exempt(path: str) -> bool:
    """Return True when `path` is exempt from rate limiting.

    Exemption is deliberately split into two kinds. Entries in
    `RATE_LIMIT_EXEMPT_EXACT` are matched exactly, so the root path "/" exempts
    only itself rather than the whole API.
    """
    if path in RATE_LIMIT_EXEMPT_EXACT:
        return True
    return any(path == prefix or path.startswith(f"{prefix}/") for prefix in RATE_LIMIT_EXEMPT_PREFIXES)


def is_rate_limit_exempt_method(method: str) -> bool:
    """Return True when `method` is never counted.

    CORS preflights carry no payload and the CORS middleware answers them, so
    counting them spends a real caller's allowance on browser bookkeeping.
    """
    return method.upper() in RATE_LIMIT_EXEMPT_METHODS


def rate_limiting_enabled() -> bool:
    """Whether the middleware should count this process's requests at all.

    Staging is never rate limited: `settings.rate_limiting_enabled` carries the
    shared `webbpulse` convention, so every deployment named staging turns the
    limiter off without a per-product variable.
    """
    if not settings.rate_limiting_enabled:
        return False
    if not settings.ENABLE_RATE_LIMITING:
        return False
    if os.getenv("ENABLE_RATE_LIMITING", "true").lower() == "false":
        return False
    return settings.ENABLE_SHARED_RATE_LIMITING


def client_identity(request: Request) -> str:
    """The caller's IP as API Gateway observed it, the key for anonymous requests.

    `webbpulse.http.client_ip` reads the forwarded request context, a context nested under
    `requestContext` and the Mangum `aws.event` scope, and never trusts `X-Forwarded-For`.
    """
    return client_ip(request)


def rate_limit_identity(request: Request) -> str:
    """The bucket this request counts in: the signed-in principal, else the source IP.

    A verified user keys by `sub` through `webbpulse.ratelimit.principal_identity`, so a
    browser, the CLI and agents behind one address each get their own allowance. Anonymous
    callers and unverified credentials, API keys included, stay on `client_identity`.
    """
    return _principal_identity(request)


_principal_identity = principal_identity(client_identity)


def is_event_source_batch(request: Request) -> bool:
    """Whether this request is a queue or stream batch the adapter passed through, not a caller.

    Both halves must hold: the path is the one `webbpulse.events.events_path` names, and
    the request did not arrive through API Gateway, so a gateway request to that path is
    still counted like any other.
    """
    from webbpulse.events import arrived_through_api_gateway, events_path

    if request.method.upper() != "POST" or request.url.path != events_path():
        return False
    return not arrived_through_api_gateway(request)


def render_spent_month(decision: RateLimitDecision, subject: RateLimitSubject) -> Response:
    """The 429 for a spent monthly quota, in the product's flat error envelope.

    Args:
        decision: The refusal, whose `window` is the month.
        subject: Who the request counted against, which names the plan.

    Returns:
        The refusal, with the plan, the limit and the moment the count starts again in `details`.
    """
    from app.common.api.middleware.rate_limit_tiers import spent_plan

    plan, essential = spent_plan(subject)
    resets_at = _month_start_near(datetime.now(UTC) + timedelta(seconds=decision.reset_after))
    restart = f"The count starts again on {resets_at.day} {resets_at:%B} at 00:00 UTC."
    message = (
        f"The {decision.limit:,} requests set aside this month for billing, exports and deletion are used up. "
        f"{restart} Each owner and admin has their own when signed in, and everyone else shares one, "
        "API keys included."
        if essential
        else f"This workspace has used its {decision.limit:,} API requests for this month. {restart} "
        "Upgrading or adding seats in billing raises the limit, and workspace exports still work."
    )
    resource = "essential_requests" if essential else "requests"
    return _spent_quota(
        decision,
        MONTHLY_REQUEST_LIMIT_REACHED,
        message,
        {"resource": resource, "limit": decision.limit, "plan": plan, "resets_at": _iso(resets_at)},
    )


def render_spent_day(decision: RateLimitDecision) -> Response:
    """The 429 for a person's spent daily quota, in the product's flat error envelope.

    Args:
        decision: The refusal, whose `window` is the day.

    Returns:
        The refusal, with the limit and the moment the count starts again in `details`.
    """
    near = datetime.now(UTC) + timedelta(seconds=decision.reset_after, hours=1)
    resets_at = near.replace(hour=0, minute=0, second=0, microsecond=0)
    message = (
        f"You have made {decision.limit:,} requests to your own account today, such as your profile, "
        f"preferences and list of workspaces, which is the daily limit. The count starts again on "
        f"{resets_at.day} {resets_at:%B} at 00:00 UTC. You are still signed in, and your security "
        "settings and account deletion still work."
    )
    return _spent_quota(
        decision,
        DAILY_REQUEST_LIMIT_REACHED,
        message,
        {"resource": "personal_requests", "limit": decision.limit, "resets_at": _iso(resets_at)},
    )


def _spent_quota(decision: RateLimitDecision, code: str, message: str, details: dict[str, str | int]) -> Response:
    """A 429 in the product's flat error envelope, with the headers every refusal carries."""
    return JSONResponse(
        status_code=429,
        content={"success": False, "status": 429, "error_code": code, "message": message, "details": details},
        headers={**rate_limit_headers(decision), "Retry-After": str(decision.reset_after)},
    )


def _iso(moment: datetime) -> str:
    """A UTC moment as ISO 8601 with a `Z`."""
    return moment.isoformat().replace("+00:00", "Z")


def _month_start_near(moment: datetime) -> datetime:
    """The first midnight of the month closest to `moment`, which rounding can put just either side."""
    return (moment + timedelta(hours=1)).replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def build_rate_limit_middleware(**kwargs: Any) -> Any:
    """The configured shared middleware: plan tiers first, then the per-IP classes.

    `tiers` defaults to the product's plan-tier limits; pass `tiers=None` to count only
    the classes. An event source batch and a signed GitHub delivery skip the limiter entirely.
    """
    from webbpulse.ratelimit import rate_limit_middleware as shared_middleware

    from app.common.api.middleware.rate_limit_tiers import build_tiers

    kwargs.setdefault("tiers", build_tiers())
    limited = shared_middleware(
        limit_classes(),
        identity_fn=rate_limit_identity,
        exempt_paths=RATE_LIMIT_EXEMPT_EXACT,
        exempt_prefixes=RATE_LIMIT_EXEMPT_PREFIXES,
        exempt_methods=RATE_LIMIT_EXEMPT_METHODS,
        anchor="first_request",
        count_attribute="requests",
        enabled=rate_limiting_enabled,
        **kwargs,
    )

    async def middleware(request: Request, call_next: Any) -> Response:
        """Pass batches and signed deliveries straight through, count the rest and explain a spent quota."""
        if is_event_source_batch(request) or is_signed_delivery(request.scope):
            return await call_next(request)
        response = await limited(request, call_next)
        decision: RateLimitDecision | None = getattr(request.state, "rate_limit_decision", None)
        subject: RateLimitSubject | None = getattr(request.state, "rate_limit_subject", None)
        if decision is None or subject is None or decision.allowed:
            return response
        if decision.window == "month":
            return render_spent_month(decision, subject)
        if decision.window == "day":
            return render_spent_day(decision)
        return response

    return middleware


_middleware: Any = None


async def rate_limit_middleware(request: Request, call_next: Any) -> Response:
    """Count one request against the shared window and reject it once spent.

    Built on first call rather than at import, so the caps come from settings as
    they are at request time and no table resource is created during an import.

    Nothing is caught here. `webbpulse.http.create_app` installs
    `ExceptionGroupMiddleware` beneath `ServerErrorMiddleware` on every application it
    builds, so an `ExceptionGroup` escaping a `BaseHTTPMiddleware` task group is
    unwrapped to its leaf and answered above this layer rather than reaching the server
    and ending the uvicorn worker.
    """
    global _middleware
    if _middleware is None:
        _middleware = build_rate_limit_middleware()
    return await _middleware(request, call_next)


def reset_rate_limit_middleware() -> None:
    """Drop the built middleware and the tier caches so the next request rebuilds them. For tests."""
    from app.common.api.middleware.rate_limit_tiers import reset_caches

    global _middleware
    _middleware = None
    reset_caches()
