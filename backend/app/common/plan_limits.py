"""The workspace plan's limits, the one source every cap reads, and the refusal each answers.

The refusal is a 403 carrying `PLAN_LIMIT_REACHED` on every resource, so the
frontend has one code to render and the message carries the resource and number.

The limits are enforced by conditional counters in `app.common.plan_usage`, which
moves a usage row in the same transaction as the row it creates or frees. This
module holds the numbers and the checks those counters are judged against.

Storage and guests are checked here too but are not `LimitedResource`s: storage
is a byte total the discussion domain keeps as a counter, and the guest ceiling
scales with the paid seats, so each has its own check with the same refusal.

Issues are an `IssueResource` of their own because most plans have no issue cap at
all: `issue_limit_of` answers `None` for them, and only a capped workspace keeps
an issue count. `app.common.issue_usage` is the one place that adds or frees one.

Until `BILLING_ENABLED` is on there is no way to upgrade, so the free plan keeps
the generous `PREVIEW_FREE_LIMITS` and the launch numbers wait in `PLAN_LIMITS`.

A free workspace an e2e user created keeps the preview limits with billing on too,
where `PLAN_LIMIT_E2E_EXEMPTION` allows it, so the staging e2e suite runs against
the launch limits without a comp grant changing the plan it reads.

While Pro is on sale (`Settings.pro_on_sale`) Free reads the smaller
`PRO_ERA_FREE_LIMITS`. Pro's storage and monthly requests are pooled per paid seat.
"""

from __future__ import annotations

from enum import StrEnum
from typing import TYPE_CHECKING, Mapping

from fastapi import HTTPException, status

from app.common.core.config import settings
from app.common.db.dynamo.workspaces import DEFAULT_PLAN, Plan, Workspace

if TYPE_CHECKING:  # pragma: no cover
    from app.common.db.dynamo.users import User

PLAN_LIMIT_REACHED = "PLAN_LIMIT_REACHED"


class LimitedResource(StrEnum):
    """Every resource a workspace plan caps."""

    TEAMS = "teams"
    MEMBERS = "members"
    INVITES = "invites"
    WEBHOOKS = "webhooks"
    API_KEYS = "api_keys"
    AGENTS = "agents"


class IssueResource(StrEnum):
    """The unarchived issue count, capped only where `issue_limit_of` answers a number."""

    ISSUES = "issues"


RESOURCE_NOUNS: Mapping[LimitedResource, str] = {
    LimitedResource.TEAMS: "teams",
    LimitedResource.MEMBERS: "members",
    LimitedResource.INVITES: "pending invites",
    LimitedResource.WEBHOOKS: "webhooks",
    LimitedResource.API_KEYS: "live API keys",
    LimitedResource.AGENTS: "agents",
}

STORAGE_RESOURCE = "storage"

GUESTS_RESOURCE = "guests"

FREE_WORKSPACES_RESOURCE = "free_workspaces"

FREE_WORKSPACES_PER_PERSON = 1

MIB = 1024**2

GIB = 1024**3

FREE_TEAMS = 2
FREE_MEMBERS = 10
FREE_INVITES = 10
FREE_WEBHOOKS = 2
FREE_API_KEYS = 5
FREE_AGENTS = 2
FREE_STORAGE_BYTES = 2 * GIB
FREE_GUESTS_PER_SEAT = 0

STANDARD_TEAMS = 10
STANDARD_MEMBERS = 1000
STANDARD_INVITES = 100
STANDARD_WEBHOOKS = 20
STANDARD_API_KEYS = 25
STANDARD_AGENTS = 25
STANDARD_STORAGE_BYTES = 100 * GIB
STANDARD_GUESTS_PER_SEAT = 5

PRO_TEAMS = 250
PRO_MEMBERS = 1000
PRO_INVITES = 100
PRO_WEBHOOKS = 20
PRO_API_KEYS = 25
PRO_AGENTS = 25
PRO_STORAGE_BYTES_PER_SEAT = 25 * GIB
PRO_GUESTS_PER_SEAT = 5
PRO_MONTHLY_REQUESTS_PER_SEAT = 100_000

BUSINESS_TEAMS = 250
BUSINESS_MEMBERS = 2500
BUSINESS_INVITES = 250
BUSINESS_WEBHOOKS = 50
BUSINESS_API_KEYS = 100
BUSINESS_AGENTS = 100
BUSINESS_STORAGE_BYTES = 250 * GIB
BUSINESS_GUESTS_PER_SEAT = 5

PLAN_LIMITS: dict[str, dict[LimitedResource, int]] = {
    Plan.FREE: {
        LimitedResource.TEAMS: FREE_TEAMS,
        LimitedResource.MEMBERS: FREE_MEMBERS,
        LimitedResource.INVITES: FREE_INVITES,
        LimitedResource.WEBHOOKS: FREE_WEBHOOKS,
        LimitedResource.API_KEYS: FREE_API_KEYS,
        LimitedResource.AGENTS: FREE_AGENTS,
    },
    Plan.STANDARD: {
        LimitedResource.TEAMS: STANDARD_TEAMS,
        LimitedResource.MEMBERS: STANDARD_MEMBERS,
        LimitedResource.INVITES: STANDARD_INVITES,
        LimitedResource.WEBHOOKS: STANDARD_WEBHOOKS,
        LimitedResource.API_KEYS: STANDARD_API_KEYS,
        LimitedResource.AGENTS: STANDARD_AGENTS,
    },
    Plan.PRO: {
        LimitedResource.TEAMS: PRO_TEAMS,
        LimitedResource.MEMBERS: PRO_MEMBERS,
        LimitedResource.INVITES: PRO_INVITES,
        LimitedResource.WEBHOOKS: PRO_WEBHOOKS,
        LimitedResource.API_KEYS: PRO_API_KEYS,
        LimitedResource.AGENTS: PRO_AGENTS,
    },
    Plan.BUSINESS: {
        LimitedResource.TEAMS: BUSINESS_TEAMS,
        LimitedResource.MEMBERS: BUSINESS_MEMBERS,
        LimitedResource.INVITES: BUSINESS_INVITES,
        LimitedResource.WEBHOOKS: BUSINESS_WEBHOOKS,
        LimitedResource.API_KEYS: BUSINESS_API_KEYS,
        LimitedResource.AGENTS: BUSINESS_AGENTS,
    },
}
"""Each plan's ceiling per resource at launch, from the approved pricing.

"Unlimited" in the pricing is a high safety ceiling here. An unknown plan reads as
the default one, so a typo in a plan name narrows rather than lifts the limits.
"""

PREVIEW_FREE_LIMITS: dict[LimitedResource, int] = {
    LimitedResource.TEAMS: 50,
    LimitedResource.MEMBERS: 250,
    LimitedResource.INVITES: 100,
    LimitedResource.WEBHOOKS: 20,
    LimitedResource.API_KEYS: 25,
    LimitedResource.AGENTS: 25,
}
"""The free plan's ceilings while billing is off and nobody can upgrade."""

PRO_ERA_FREE_LIMITS: dict[LimitedResource, int] = {
    LimitedResource.TEAMS: 1,
    LimitedResource.MEMBERS: 3,
    LimitedResource.INVITES: FREE_INVITES,
    LimitedResource.WEBHOOKS: FREE_WEBHOOKS,
    LimitedResource.API_KEYS: FREE_API_KEYS,
    LimitedResource.AGENTS: 1,
}
"""The free plan's ceilings while Pro is on sale."""

PRO_ERA_FREE_STORAGE_BYTES = 500 * MIB
"""The free plan's pooled storage while Pro is on sale."""

PRO_ERA_FREE_ISSUES = 500
"""How many unarchived issues a free workspace may hold while Pro is on sale."""

PRO_ERA_FREE_MONTHLY_REQUESTS = 50_000
"""How many API requests a free workspace may make in a UTC calendar month while Pro is on sale."""

PLAN_STORAGE_BYTES: dict[str, int] = {
    Plan.FREE: FREE_STORAGE_BYTES,
    Plan.STANDARD: STANDARD_STORAGE_BYTES,
    Plan.PRO: PRO_STORAGE_BYTES_PER_SEAT,
    Plan.BUSINESS: BUSINESS_STORAGE_BYTES,
}
"""Each plan's pooled attachment storage: per paid seat on Pro, per workspace on every other plan."""

PLAN_GUESTS_PER_SEAT: dict[str, int] = {
    Plan.FREE: FREE_GUESTS_PER_SEAT,
    Plan.STANDARD: STANDARD_GUESTS_PER_SEAT,
    Plan.PRO: PRO_GUESTS_PER_SEAT,
    Plan.BUSINESS: BUSINESS_GUESTS_PER_SEAT,
}
"""How many guests each paid seat admits. Placeholders the owner will tune."""

PREVIEW_FREE_STORAGE_BYTES = STANDARD_STORAGE_BYTES
"""The free plan's pooled storage while billing is off and nobody can upgrade."""

PREVIEW_FREE_GUESTS_PER_SEAT = STANDARD_GUESTS_PER_SEAT
"""The free plan's guests per seat while billing is off and nobody can upgrade."""


def plan_of(workspace: Workspace | str | None) -> str:
    """The plan name a workspace, or a bare plan name, resolves to.

    A workspace resolves through `Workspace.effective_plan`, so a live comp grant
    counts as an active subscription of its plan at every gate.
    """
    plan = workspace.effective_plan() if isinstance(workspace, Workspace) else workspace
    return plan if plan in PLAN_LIMITS else DEFAULT_PLAN


def creates_e2e_workspaces(user: User) -> bool:
    """Whether a workspace this person creates is stamped `e2e_owned`.

    Decided by the identity package's `is_e2e_user`: the marker its admin-only
    ephemeral e2e route sets, or a durable id in `IDENTITY_E2E_USER_IDS`. Neither is
    something the person can write, and it is always false in production.
    """
    from webbpulse.identity import is_e2e_user

    return is_e2e_user(user, settings.e2e_identity_settings)


def limits_free_workspaces(creator: User) -> bool:
    """Whether the one Free workspace limit applies to a workspace this person creates.

    Only while Pro is on sale, and never to an e2e user where the e2e exemption applies.
    """
    if not settings.pro_on_sale:
        return False
    return not (settings.plan_limit_e2e_exemption_active and creates_e2e_workspaces(creator))


def takes_free_slot(workspace: Workspace) -> bool:
    """Whether this workspace uses up its owner's one Free workspace.

    A paid or comped workspace does not, and neither does one whose purge has started.
    One only scheduled for deletion still does, because cancelling the deletion brings
    it back. Were it free, creating and scheduling in turn would leave a person with any
    number of Free workspaces.
    """
    return plan_of(workspace) == DEFAULT_PLAN and not workspace.is_purging


def e2e_exempt(workspace: Workspace | str | None) -> bool:
    """Whether this workspace is e2e owned and the e2e exemption applies in this environment.

    A bare plan name is never exempt, so only a caller holding the workspace itself
    can lift a limit.
    """
    return isinstance(workspace, Workspace) and workspace.e2e_owned and settings.plan_limit_e2e_exemption_active


def limits_of(workspace: Workspace | str | None) -> Mapping[LimitedResource, int]:
    """Every ceiling this workspace's plan enforces right now."""
    if _previewing(workspace):
        return PREVIEW_FREE_LIMITS
    if _pro_era_free(workspace):
        return PRO_ERA_FREE_LIMITS
    return PLAN_LIMITS[plan_of(workspace)]


def limit_for(workspace: Workspace | str | None, resource: LimitedResource) -> int:
    """How many of `resource` this workspace's plan allows."""
    return limits_of(workspace)[resource]


def _previewing(workspace: Workspace | str | None) -> bool:
    """Whether the free plan's preview ceilings apply: nobody can upgrade yet, or the workspace is e2e exempt."""
    if plan_of(workspace) != DEFAULT_PLAN:
        return False
    return not settings.BILLING_ENABLED or e2e_exempt(workspace)


def _pro_era_free(workspace: Workspace | str | None) -> bool:
    """Whether the free plan's Pro-era ceilings apply: Pro is on sale and the workspace is not e2e exempt."""
    return settings.pro_on_sale and plan_of(workspace) == DEFAULT_PLAN and not e2e_exempt(workspace)


def paid_seats(workspace: Workspace | str | None) -> int:
    """The seats a per-seat allowance pools over: what Stripe bills, and at least one.

    Read from the stored subscription rather than counted, so an allowance grows when
    the seat is paid for. Billing stores the free plan as soon as a subscription stops
    being paid but keeps its seat count, so a comped workspace whose subscription ended
    counts as one seat, as a bare plan name does.
    """
    if not isinstance(workspace, Workspace) or workspace.plan == DEFAULT_PLAN:
        return 1
    return max(1, workspace.billed_seats or 1)


def storage_limit_of(workspace: Workspace | str | None) -> int:
    """The pooled attachment storage, in bytes, this workspace's plan allows right now."""
    if _previewing(workspace):
        return PREVIEW_FREE_STORAGE_BYTES
    if _pro_era_free(workspace):
        return PRO_ERA_FREE_STORAGE_BYTES
    plan = plan_of(workspace)
    return PLAN_STORAGE_BYTES[plan] * (paid_seats(workspace) if plan == Plan.PRO else 1)


def issue_limit_of(workspace: Workspace | str | None) -> int | None:
    """How many unarchived issues this workspace's plan allows right now, or `None` for no cap."""
    return PRO_ERA_FREE_ISSUES if _pro_era_free(workspace) else None


def monthly_requests_of(workspace: Workspace | str | None) -> int | None:
    """How many API requests this workspace may make in a UTC calendar month, or `None` for no cap.

    Nobody is capped unless Pro is on sale and the cap is switched on.
    """
    if not settings.monthly_request_cap_on:
        return None
    if _pro_era_free(workspace):
        return PRO_ERA_FREE_MONTHLY_REQUESTS
    if plan_of(workspace) == Plan.PRO:
        return PRO_MONTHLY_REQUESTS_PER_SEAT * paid_seats(workspace)
    return None


def guests_per_seat_of(workspace: Workspace | str | None) -> int:
    """How many guests each seat of this workspace's plan admits right now."""
    return PREVIEW_FREE_GUESTS_PER_SEAT if _previewing(workspace) else PLAN_GUESTS_PER_SEAT[plan_of(workspace)]


def plan_limit_reached(plan: str, resource: str, limit: int, message: str) -> HTTPException:
    """The 403 every plan ceiling answers, with the resource, limit and plan in `details`."""
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={
            "error_code": PLAN_LIMIT_REACHED,
            "message": message,
            "details": {"resource": resource, "limit": limit, "plan": plan},
        },
    )


def check_limit(workspace: Workspace | str | None, resource: LimitedResource, current_count: int) -> None:
    """Refuse one more `resource` when the workspace already holds its plan's limit.

    Raises a 403 carrying `PLAN_LIMIT_REACHED`, with the resource, limit and plan in
    the envelope's `details`, so a client can render it without parsing the sentence.
    """
    plan = plan_of(workspace)
    limit = limit_for(workspace, resource)
    if current_count < limit:
        return
    raise plan_limit_reached(
        plan,
        resource.value,
        limit,
        f"This workspace has reached its {plan} plan limit of {_counted(limit, resource)}. Remove one to make room.",
    )


def issue_limit_message(limit: int, used: int, adding: int = 1) -> str:
    """The sentence a refused issue carries, which every client shows as it is.

    A write adding several issues at once can be refused with some room left, so
    it names how many were asked for and how many fit.
    """
    left = limit - used
    if left <= 0:
        return f"This workspace has reached its limit of {limit} issues. Archive or delete issues to make room."
    return (
        f"This needs room for {adding} issues and this workspace has room for {left}. "
        f"Its limit is {limit} issues. Archive or delete issues to make room."
    )


def issue_limit_reached(workspace: Workspace | str | None, limit: int, used: int, adding: int = 1) -> HTTPException:
    """The 403 for `adding` issues to a workspace holding `used` of its plan's limit."""
    message = issue_limit_message(limit, used, adding)
    return plan_limit_reached(plan_of(workspace), IssueResource.ISSUES.value, limit, message)


def is_plan_limit(exc: HTTPException) -> bool:
    """Whether an error is a plan ceiling's refusal rather than a permission or validation one."""
    detail: object = exc.detail
    return isinstance(detail, dict) and detail.get("error_code") == PLAN_LIMIT_REACHED


def refusal_text(exc: HTTPException, otherwise: str) -> str:
    """A plan ceiling's own sentence for a reply that is not HTTP, or `otherwise` for any other error."""
    detail: object = exc.detail
    message = detail.get("message") if isinstance(detail, dict) and is_plan_limit(exc) else None
    return message if isinstance(message, str) else otherwise


def check_storage(workspace: Workspace | str | None, used_bytes: int, adding_bytes: int) -> None:
    """Refuse an upload that would take the workspace past its plan's pooled storage."""
    plan = plan_of(workspace)
    limit = storage_limit_of(workspace)
    if used_bytes + adding_bytes <= limit:
        return
    raise plan_limit_reached(
        plan,
        STORAGE_RESOURCE,
        limit,
        f"This upload would take the workspace past its {plan} plan limit of {_size(limit)} of storage. "
        "Delete attachments or upgrade to make room.",
    )


def guest_allowance(workspace: Workspace | str | None, seats: int) -> int:
    """How many guests a workspace with `seats` paid seats may hold, counting at least one seat."""
    return guests_per_seat_of(workspace) * max(1, seats)


def check_guests(workspace: Workspace | str | None, guests: int, seats: int) -> None:
    """Refuse one more guest when `guests` already fill the allowance `seats` earn."""
    plan = plan_of(workspace)
    allowance = guest_allowance(workspace, seats)
    if guests < allowance:
        return
    if allowance == 0:
        message = f"The {plan} plan does not include guests. Upgrade to invite guests."
    else:
        message = (
            f"This workspace has reached its {plan} plan limit of {allowance} guests, "
            f"{guests_per_seat_of(workspace)} for each member. Add a member or upgrade to make room."
        )
    raise plan_limit_reached(plan, GUESTS_RESOURCE, allowance, message)


def _counted(limit: int, resource: LimitedResource) -> str:
    """A limit with its noun for a refusal message, singular at one, such as `1 team` or `3 members`."""
    noun = RESOURCE_NOUNS[resource]
    return f"{limit} {noun.removesuffix('s') if limit == 1 else noun}"


def _size(size: int) -> str:
    """A byte count for a refusal message, in whole GiB, or whole MiB below one GiB."""
    return f"{size // GIB} GiB" if size >= GIB else f"{size // MIB} MiB"
