"""Which plans include which features, and the one check a gated route calls.

Numeric ceilings live in `plan_limits`; this module answers yes or no. A feature
a route gates on is a `Feature` member, so a typo fails loudly at import rather
than silently denying everyone. The refusal is a 403 carrying
`PLAN_FEATURE_UNAVAILABLE`, with the feature and the plan in `details`.

Pro includes everything Business does. While Pro is on sale, Standard, which can no
longer be bought, includes it all too, and every refusal names Pro as the upgrade.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Mapping

from fastapi import HTTPException, status

from app.common.api.dependencies.repositories import Repositories
from app.common.core.config import settings
from app.common.db.dynamo.workspaces import Plan, Workspace
from app.common.plan_limits import plan_of

PLAN_FEATURE_UNAVAILABLE = "PLAN_FEATURE_UNAVAILABLE"


class Feature(StrEnum):
    """Every capability a plan can include or leave out."""

    GUESTS = "guests"
    TRIAGE = "triage"
    PUBLIC_ROADMAP = "public_roadmap"
    PRIVATE_TEAMS = "private_teams"
    INSIGHTS = "insights"
    ISSUE_SLAS = "issue_slas"
    AUDIT_LOG = "audit_log"
    AUTH_POLICY = "auth_policy"
    SSO = "sso"


FEATURE_NAMES: Mapping[Feature, str] = {
    Feature.GUESTS: "Guests",
    Feature.TRIAGE: "Triage",
    Feature.PUBLIC_ROADMAP: "Public roadmap",
    Feature.PRIVATE_TEAMS: "Private teams",
    Feature.INSIGHTS: "Insights",
    Feature.ISSUE_SLAS: "Issue SLAs",
    Feature.AUDIT_LOG: "Audit log",
    Feature.AUTH_POLICY: "Authentication policy",
    Feature.SSO: "Single sign-on",
}

STANDARD_FEATURES: frozenset[Feature] = frozenset({Feature.GUESTS, Feature.TRIAGE, Feature.PUBLIC_ROADMAP})

BUSINESS_FEATURES: frozenset[Feature] = STANDARD_FEATURES | {
    Feature.PRIVATE_TEAMS,
    Feature.INSIGHTS,
    Feature.ISSUE_SLAS,
    Feature.AUDIT_LOG,
    Feature.AUTH_POLICY,
    Feature.SSO,
}

PLAN_FEATURES: dict[str, frozenset[Feature]] = {
    Plan.FREE: frozenset(),
    Plan.STANDARD: STANDARD_FEATURES,
    Plan.PRO: BUSINESS_FEATURES,
    Plan.BUSINESS: BUSINESS_FEATURES,
}
"""The features each plan includes. Each tier includes everything below it."""

LEGACY_PLANS: tuple[Plan, ...] = (Plan.STANDARD, Plan.BUSINESS)
"""The paid plans on sale until Pro is, cheapest first."""


def features_of(workspace: Workspace | str | None) -> frozenset[Feature]:
    """Every feature this workspace's plan includes."""
    plan = plan_of(workspace)
    if plan == Plan.STANDARD and settings.pro_on_sale:
        return PLAN_FEATURES[Plan.PRO]
    return PLAN_FEATURES[plan]


def has_feature(workspace: Workspace | str | None, key: Feature | str) -> bool:
    """Whether this workspace's plan includes `key`.

    Raises `ValueError` for a key that names no `Feature`.
    """
    return Feature(key) in features_of(workspace)


def lowest_plan_with(key: Feature | str) -> str | None:
    """The cheapest plan on sale that includes `key`, for an upgrade prompt."""
    feature = Feature(key)
    for plan in (Plan.PRO,) if settings.pro_on_sale else LEGACY_PLANS:
        if feature in PLAN_FEATURES[plan]:
            return plan.value
    return None


def plan_feature_message(feature: Feature, plan: str, required: str | None) -> str:
    """The sentence a plan refusal reads as: the feature, the current plan and the plan to move to."""
    sentence = f"{FEATURE_NAMES[feature]} is not included in the {plan.title()} plan."
    if required is None:
        return sentence
    return f"{sentence} Upgrade the workspace to the {required.title()} plan to use it."


def require_feature(workspace: Workspace | str | None, key: Feature | str) -> None:
    """Refuse with a 403 unless this workspace's plan includes `key`."""
    feature = Feature(key)
    if has_feature(workspace, feature):
        return
    plan = plan_of(workspace)
    required = lowest_plan_with(feature)
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={
            "error_code": PLAN_FEATURE_UNAVAILABLE,
            "message": plan_feature_message(feature, plan, required),
            "details": {"feature": feature.value, "plan": plan, "required_plan": required},
        },
    )


def enforce_feature(repositories: Repositories, workspace_id: str, key: Feature | str) -> None:
    """Read the workspace's plan, then `require_feature` it."""
    require_feature(repositories.workspaces.get(workspace_id), key)
