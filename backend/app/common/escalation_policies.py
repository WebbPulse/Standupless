"""Escalation policies: their reads and writes, and whom a step notifies.

Held in `common` because the routes live in the teams domain and alert intake
starts a run of a policy. Any team member may keep the team's policies, as with
its schedules. A schedule target must be a schedule of the same team, and a
user target a member of the workspace.
"""

from __future__ import annotations

from datetime import datetime

from webbpulse.dynamodb import ConditionFailed

from app.common.api.dependencies.authz import AuthzContext
from app.common.api.dependencies.repositories import Repositories
from app.common.api.schemas.escalation import PolicyCreate, PolicyUpdate, StepBody
from app.common.db.dynamo.team_config import new_config_id
from app.common.db.dynamo.team_escalation import EscalationPolicy, EscalationStep, EscalationTarget, policy_key
from app.common.issue_rules import not_found, require_team_member, require_team_reader, unprocessable
from app.common.issue_templates import conflict
from app.common.oncall_schedules import on_call_for

MAX_PER_TEAM = 50
"""The most escalation policies one team may keep."""


def list_policies(repositories: Repositories, context: AuthzContext, team_id: str) -> list[EscalationPolicy]:
    """Every escalation policy of a team the caller may read.

    Args:
        repositories: The request's repository bundle.
        context: The caller.
        team_id: The team.

    Returns:
        The team's policies, oldest first.
    """
    require_team_reader(repositories, context, team_id)
    return repositories.team_config.list_escalation_policies(context.workspace_id, team_id)


def get_policy(repositories: Repositories, context: AuthzContext, team_id: str, policy_id: str) -> EscalationPolicy:
    """One escalation policy of a team the caller may read.

    Args:
        repositories: The request's repository bundle.
        context: The caller.
        team_id: The team.
        policy_id: The policy.

    Returns:
        The policy.

    Raises:
        HTTPException: 404 when the team or policy is invisible or absent.
    """
    require_team_reader(repositories, context, team_id)
    return _policy(repositories, context.workspace_id, team_id, policy_id)


def create_policy(
    repositories: Repositories, context: AuthzContext, team_id: str, payload: PolicyCreate
) -> EscalationPolicy:
    """Create an escalation policy for a team the caller writes in.

    Args:
        repositories: The request's repository bundle.
        context: The caller.
        team_id: The team.
        payload: The policy's fields.

    Returns:
        The stored policy.

    Raises:
        HTTPException: 422 for an unknown target, 409 at the team's limit.
    """
    require_team_member(repositories, context, team_id)
    if len(repositories.team_config.list_escalation_policies(context.workspace_id, team_id)) >= MAX_PER_TEAM:
        raise conflict(f"A team may keep at most {MAX_PER_TEAM} escalation policies")
    policy_id = new_config_id()
    row = EscalationPolicy(
        workspace_id=context.workspace_id,
        config_key=policy_key(team_id, policy_id),
        policy_id=policy_id,
        team_id=team_id,
        name=payload.name.strip(),
        description=payload.description,
        steps=_steps(repositories, context.workspace_id, team_id, payload.steps),
        repeat=payload.repeat,
        created_by=context.user_id,
    )
    try:
        return repositories.team_config.create_escalation_policy(row)
    except ConditionFailed as exc:
        raise conflict("Escalation policy already exists") from exc


def update_policy(
    repositories: Repositories, context: AuthzContext, team_id: str, policy_id: str, payload: PolicyUpdate
) -> EscalationPolicy:
    """Change a policy's fields; `steps` replaces them whole.

    Args:
        repositories: The request's repository bundle.
        context: The caller.
        team_id: The team.
        policy_id: The policy.
        payload: The fields to change.

    Returns:
        The stored policy.

    Raises:
        HTTPException: 404 when absent, 422 for an unknown target.
    """
    require_team_member(repositories, context, team_id)
    row = _policy(repositories, context.workspace_id, team_id, policy_id)
    changes: dict[str, object] = {}
    if payload.name is not None:
        changes["name"] = payload.name.strip()
    if payload.description is not None:
        changes["description"] = payload.description
    if payload.steps is not None:
        changes["steps"] = _steps(repositories, context.workspace_id, team_id, payload.steps)
    if payload.repeat is not None:
        changes["repeat"] = payload.repeat
    stored = repositories.team_config.replace_escalation_policy(row.model_copy(update=changes))
    if stored is None:
        raise not_found()
    return stored


def delete_policy(repositories: Repositories, context: AuthzContext, team_id: str, policy_id: str) -> None:
    """Delete one escalation policy.

    Args:
        repositories: The request's repository bundle.
        context: The caller.
        team_id: The team.
        policy_id: The policy.

    Raises:
        HTTPException: 404 when absent.
    """
    require_team_member(repositories, context, team_id)
    if not repositories.team_config.delete_escalation_policy(context.workspace_id, team_id, policy_id):
        raise not_found()


def step_responders(repositories: Repositories, policy: EscalationPolicy, step_index: int, at: datetime) -> list[str]:
    """The people one step of a policy notifies at `at`, each once, in target order.

    A schedule target contributes whoever it has on call, and nobody when it is
    uncovered or was deleted since the policy named it.

    Args:
        repositories: A bundle carrying `team_config`.
        policy: The policy.
        step_index: The step, counted within one pass.
        at: The instant to resolve schedules at.

    Returns:
        The user ids to notify.
    """
    found: list[str] = []
    for target in policy.steps[step_index].targets:
        user_id: str | None = target.id if target.kind == "user" else None
        if target.kind == "schedule":
            schedule = repositories.team_config.get_oncall_schedule(policy.workspace_id, policy.team_id, target.id)
            resolved = on_call_for(repositories, schedule, at) if schedule is not None else None
            user_id = resolved.user_id if resolved is not None else None
        if user_id is not None and user_id not in found:
            found.append(user_id)
    return found


def _policy(repositories: Repositories, workspace_id: str, team_id: str, policy_id: str) -> EscalationPolicy:
    """One stored policy, or a 404."""
    row = repositories.team_config.get_escalation_policy(workspace_id, team_id, policy_id)
    if row is None:
        raise not_found()
    return row


def _steps(repositories: Repositories, workspace_id: str, team_id: str, bodies: list[StepBody]) -> list[EscalationStep]:
    """Stored steps from their bodies, every target held to the team or workspace."""
    steps: list[EscalationStep] = []
    for body in bodies:
        for target in body.targets:
            if target.kind == "schedule":
                if repositories.team_config.get_oncall_schedule(workspace_id, team_id, target.id) is None:
                    raise unprocessable(f"Schedule {target.id!r} is not one of this team's schedules")
            elif repositories.memberships.get(workspace_id, target.id) is None:
                raise unprocessable(f"User {target.id!r} is not a member of this workspace")
        steps.append(
            EscalationStep(
                targets=[EscalationTarget(kind=target.kind, id=target.id) for target in body.targets],
                delay_minutes=body.delay_minutes,
            )
        )
    return steps
