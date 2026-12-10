"""Alert integrations: a team's alert sources, their keys and their severity routes.

Each integration owns one API key of kind `alert_integration`. Only its SHA-256 is
stored, and the plaintext is shown once, when the key is minted or rotated. The key
authenticates `POST /v1/alerts` and nothing else. Minting counts against the plan's
API key limit, as every stored key does. Any team member may keep the team's
integrations, but a credential may never mint or revoke one.
"""

from __future__ import annotations

from webbpulse.dynamodb import TransactionCanceled
from webbpulse.identity.api_keys import MintedApiKey, mint

from app.common import audit, plan_usage
from app.common.api.dependencies.authz import ALERT_INTEGRATION_KEY_KIND, AuthzContext, refuse_api_key_actor
from app.common.api.dependencies.repositories import Repositories
from app.common.api.schemas.alerts import IntegrationCreate, IntegrationUpdate, RouteBody
from app.common.db.dynamo.team_alert_integrations import AlertIntegration, SeverityRoute, integration_key
from app.common.db.dynamo.team_config import new_config_id
from app.common.issue_rules import not_found, require_team_member, require_team_reader, unprocessable
from app.common.issue_templates import conflict
from app.common.plan_limits import LimitedResource

MAX_PER_TEAM = 20
"""The most alert integrations one team may keep."""

TEAM_ID_METADATA = "alert_team_id"
"""The key metadata naming the team an integration key sends alerts to."""

INTEGRATION_ID_METADATA = "alert_integration_id"
"""The key metadata naming the integration a key belongs to."""


def integration_subject(team_id: str, integration_id: str) -> str:
    """The subject an integration key acts as, which is never a person."""
    return f"alerts#{team_id}#{integration_id}"


def list_integrations(repositories: Repositories, context: AuthzContext, team_id: str) -> list[AlertIntegration]:
    """Every alert integration of a team the caller may read.

    Args:
        repositories: The request's repository bundle.
        context: The caller.
        team_id: The team.

    Returns:
        The team's integrations, oldest first.
    """
    require_team_reader(repositories, context, team_id)
    return repositories.team_config.list_alert_integrations(context.workspace_id, team_id)


def get_integration(
    repositories: Repositories, context: AuthzContext, team_id: str, integration_id: str
) -> AlertIntegration:
    """One alert integration of a team the caller may read.

    Args:
        repositories: The request's repository bundle.
        context: The caller.
        team_id: The team.
        integration_id: The integration.

    Returns:
        The integration.

    Raises:
        HTTPException: 404 when the team has no such integration.
    """
    require_team_reader(repositories, context, team_id)
    return _integration(repositories, context.workspace_id, team_id, integration_id)


def create_integration(
    repositories: Repositories, context: AuthzContext, team_id: str, payload: IntegrationCreate
) -> tuple[AlertIntegration, str]:
    """Create an alert integration and mint its key.

    Args:
        repositories: The request's repository bundle.
        context: The caller, who must be a signed-in person.
        team_id: The team, which the caller must write in.
        payload: The integration's name and routes.

    Returns:
        The stored integration and its key's plaintext, which is never available again.

    Raises:
        HTTPException: 403 for a credential caller or at the plan's key limit, 422 for an
            unknown policy, 409 at the team's integration limit.
    """
    refuse_api_key_actor(context)
    require_team_member(repositories, context, team_id)
    workspace_id = context.workspace_id
    if len(repositories.team_config.list_alert_integrations(workspace_id, team_id)) >= MAX_PER_TEAM:
        raise conflict(f"A team may keep at most {MAX_PER_TEAM} alert integrations")
    _require_policy(repositories, workspace_id, team_id, payload.default_policy_id)
    integration_id = new_config_id()
    minted = _mint(context, team_id, integration_id, payload.name.strip())
    row = AlertIntegration(
        workspace_id=workspace_id,
        config_key=integration_key(team_id, integration_id),
        integration_id=integration_id,
        team_id=team_id,
        name=payload.name.strip(),
        default_policy_id=payload.default_policy_id,
        routes=_routes(repositories, workspace_id, team_id, payload.routes),
        key_id=minted.record.key_id,
        key_prefix=minted.record.prefix,
        created_by=context.user_id,
    )
    try:
        plan_usage.commit(
            repositories,
            workspace_id,
            [
                repositories.api_keys.put_action(minted.record),
                repositories.team_config.create_alert_integration_action(row),
            ],
            [plan_usage.Delta(LimitedResource.API_KEYS, 1)],
        )
    except TransactionCanceled as exc:
        raise conflict("Alert integration already exists") from exc
    audit.record(
        repositories,
        context,
        "alert_integration.created",
        target_type="alert_integration",
        target_id=integration_id,
        target_label=row.name,
        after={"team_id": team_id, "prefix": row.key_prefix},
    )
    return row, minted.plaintext


def update_integration(
    repositories: Repositories,
    context: AuthzContext,
    team_id: str,
    integration_id: str,
    payload: IntegrationUpdate,
) -> AlertIntegration:
    """Edit an integration's name, default policy or routes. Its key is untouched.

    Args:
        repositories: The request's repository bundle.
        context: The caller.
        team_id: The team, which the caller must write in.
        integration_id: The integration.
        payload: The fields to change.

    Returns:
        The stored integration.

    Raises:
        HTTPException: 404 when there is no such integration, 422 for an unknown policy.
    """
    require_team_member(repositories, context, team_id)
    workspace_id = context.workspace_id
    row = _integration(repositories, workspace_id, team_id, integration_id)
    changes: dict[str, object] = {}
    if payload.name is not None:
        changes["name"] = payload.name.strip()
    if payload.default_policy_id is not None:
        _require_policy(repositories, workspace_id, team_id, payload.default_policy_id)
        changes["default_policy_id"] = payload.default_policy_id
    if payload.routes is not None:
        changes["routes"] = _routes(repositories, workspace_id, team_id, payload.routes)
    stored = repositories.team_config.replace_alert_integration(row.model_copy(update=changes))
    if stored is None:
        raise not_found()
    return stored


def rotate_key(
    repositories: Repositories, context: AuthzContext, team_id: str, integration_id: str
) -> tuple[AlertIntegration, str]:
    """Mint a new key for an integration and revoke the old one.

    The new key is stored before the old one is revoked, so a sender switching over
    never meets a moment with no working key of this integration's.

    Args:
        repositories: The request's repository bundle.
        context: The caller, who must be a signed-in person.
        team_id: The team, which the caller must write in.
        integration_id: The integration.

    Returns:
        The stored integration and the new key's plaintext.

    Raises:
        HTTPException: 403 for a credential caller or at the plan's key limit, 404 when
            there is no such integration.
    """
    refuse_api_key_actor(context)
    require_team_member(repositories, context, team_id)
    workspace_id = context.workspace_id
    row = _integration(repositories, workspace_id, team_id, integration_id)
    minted = _mint(context, team_id, integration_id, row.name)
    plan_usage.commit(
        repositories,
        workspace_id,
        [repositories.api_keys.put_action(minted.record)],
        [plan_usage.Delta(LimitedResource.API_KEYS, 1)],
    )
    stored = repositories.team_config.replace_alert_integration(
        row.model_copy(update={"key_id": minted.record.key_id, "key_prefix": minted.record.prefix})
    )
    if stored is None:
        plan_usage.revoke_api_key(repositories, workspace_id, minted.record.key_hash)
        raise not_found()
    _revoke(repositories, workspace_id, row.key_id)
    audit.record(
        repositories,
        context,
        "alert_integration.key_rotated",
        target_type="alert_integration",
        target_id=integration_id,
        target_label=row.name,
        before={"prefix": row.key_prefix},
        after={"prefix": stored.key_prefix},
    )
    return stored, minted.plaintext


def delete_integration(repositories: Repositories, context: AuthzContext, team_id: str, integration_id: str) -> None:
    """Delete an integration and revoke its key. Its alerts stay.

    Args:
        repositories: The request's repository bundle.
        context: The caller, who must be a signed-in person.
        team_id: The team, which the caller must write in.
        integration_id: The integration.

    Raises:
        HTTPException: 403 for a credential caller, 404 when there is no such integration.
    """
    refuse_api_key_actor(context)
    require_team_member(repositories, context, team_id)
    row = _integration(repositories, context.workspace_id, team_id, integration_id)
    _revoke(repositories, context.workspace_id, row.key_id)
    if not repositories.team_config.delete_alert_integration(context.workspace_id, team_id, integration_id):
        raise not_found()
    audit.record(
        repositories,
        context,
        "alert_integration.deleted",
        target_type="alert_integration",
        target_id=integration_id,
        target_label=row.name,
        before={"team_id": team_id, "prefix": row.key_prefix},
    )


def revoke_team_integration_keys(repositories: Repositories, workspace_id: str, team_id: str) -> int:
    """Revoke the key of every integration of a team, for the team purge.

    Args:
        repositories: The purge's repository bundle.
        workspace_id: The workspace.
        team_id: The team being purged.

    Returns:
        How many keys this call revoked.
    """
    revoked = 0
    for row in repositories.team_config.list_alert_integrations(workspace_id, team_id):
        revoked += int(_revoke(repositories, workspace_id, row.key_id))
    return revoked


def _mint(context: AuthzContext, team_id: str, integration_id: str, name: str) -> MintedApiKey:
    """Mint, without storing, a key for one integration."""
    return mint(
        user_id=integration_subject(team_id, integration_id),
        tenant_id=context.workspace_id,
        scopes=(),
        name=name,
        kind=ALERT_INTEGRATION_KEY_KIND,
        created_by=context.user_id,
        metadata={TEAM_ID_METADATA: team_id, INTEGRATION_ID_METADATA: integration_id},
    )


def _revoke(repositories: Repositories, workspace_id: str, key_id: str) -> bool:
    """Revoke one integration key by its id, answering whether this call revoked it."""
    if not key_id:
        return False
    existing = repositories.api_keys.get_by_id(workspace_id, key_id)
    if existing is None or existing.is_revoked or existing.kind != ALERT_INTEGRATION_KEY_KIND:
        return False
    return plan_usage.revoke_api_key(repositories, workspace_id, existing.key_hash)


def _integration(repositories: Repositories, workspace_id: str, team_id: str, integration_id: str) -> AlertIntegration:
    """One integration, or a 404."""
    row = repositories.team_config.get_alert_integration(workspace_id, team_id, integration_id)
    if row is None:
        raise not_found()
    return row


def _require_policy(repositories: Repositories, workspace_id: str, team_id: str, policy_id: str) -> None:
    """Refuse a policy the team does not have."""
    if repositories.team_config.get_escalation_policy(workspace_id, team_id, policy_id) is None:
        raise unprocessable(f"Unknown escalation policy {policy_id}")


def _routes(
    repositories: Repositories, workspace_id: str, team_id: str, bodies: list[RouteBody]
) -> list[SeverityRoute]:
    """Validate routes: each policy belongs to the team, and no severity is routed twice."""
    seen: set[str] = set()
    routes: list[SeverityRoute] = []
    for body in bodies:
        _require_policy(repositories, workspace_id, team_id, body.policy_id)
        repeated = seen.intersection(body.severities)
        if repeated:
            raise unprocessable(f"Severity {sorted(repeated)[0]} is routed twice")
        seen.update(body.severities)
        routes.append(SeverityRoute(severities=list(dict.fromkeys(body.severities)), policy_id=body.policy_id))
    return routes
