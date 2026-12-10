"""Escalation policy routes: a team's timed steps for reaching someone about an alert.

Any team member may keep the team's policies. A patch replaces `steps` whole when
it sends them. The position read previews where a run would stand, without
starting one.
"""

from __future__ import annotations

from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Path, Query, Response, status
from pydantic import AwareDatetime

from app.common import escalation_policies
from app.common.api.dependencies.authz import AuthzContext, Capability, require
from app.common.api.dependencies.repositories import Repositories, get_repositories
from app.common.api.schemas.escalation import PolicyCreate, PolicyListRead, PolicyRead, PolicyUpdate, PositionRead
from app.common.escalation import escalation_position
from app.common.issue_rules import unprocessable

router = APIRouter()

POLICIES = "/{workspace_id}/teams/{team_id}/escalation-policies"
ONE_POLICY = f"{POLICIES}/{{policy_id}}"


@router.get(POLICIES, response_model=PolicyListRead)
def list_escalation_policies(
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> PolicyListRead:
    """Every escalation policy of the team, oldest first."""
    rows = escalation_policies.list_policies(repositories, context, str(context.team_id))
    return PolicyListRead(escalation_policies=[PolicyRead.from_row(row) for row in rows])


@router.post(POLICIES, response_model=PolicyRead, status_code=status.HTTP_201_CREATED)
def create_escalation_policy(
    payload: PolicyCreate,
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> PolicyRead:
    """Create an escalation policy with its steps."""
    row = escalation_policies.create_policy(repositories, context, str(context.team_id), payload)
    return PolicyRead.from_row(row)


@router.get(ONE_POLICY, response_model=PolicyRead)
def read_escalation_policy(
    policy_id: Annotated[str, Path(min_length=1)],
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> PolicyRead:
    """One escalation policy of the team."""
    row = escalation_policies.get_policy(repositories, context, str(context.team_id), policy_id)
    return PolicyRead.from_row(row)


@router.patch(ONE_POLICY, response_model=PolicyRead)
def update_escalation_policy(
    payload: PolicyUpdate,
    policy_id: Annotated[str, Path(min_length=1)],
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> PolicyRead:
    """Change a policy's name, steps or repeat."""
    row = escalation_policies.update_policy(repositories, context, str(context.team_id), policy_id, payload)
    return PolicyRead.from_row(row)


@router.delete(ONE_POLICY, status_code=status.HTTP_204_NO_CONTENT)
def delete_escalation_policy(
    policy_id: Annotated[str, Path(min_length=1)],
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> Response:
    """Delete one escalation policy."""
    escalation_policies.delete_policy(repositories, context, str(context.team_id), policy_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(f"{ONE_POLICY}/position", response_model=PositionRead)
def read_escalation_position(
    policy_id: Annotated[str, Path(min_length=1)],
    started_at: Annotated[AwareDatetime, Query()],
    at: Annotated[AwareDatetime, Query()],
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
    acknowledged_at: Annotated[Optional[AwareDatetime], Query()] = None,
) -> PositionRead:
    """Where a run begun at `started_at` would stand at `at`, and whom it would notify."""
    if at < started_at:
        raise unprocessable("at must not be before started_at")
    policy = escalation_policies.get_policy(repositories, context, str(context.team_id), policy_id)
    position = escalation_position(policy, started_at, at, acknowledged_at)
    return PositionRead(
        policy_id=policy.policy_id,
        started_at=started_at,
        at=at,
        acknowledged_at=acknowledged_at,
        step_index=position.step_index,
        cycle=position.cycle,
        step_started_at=position.step_started_at,
        next_escalation_at=position.next_escalation_at,
        exhausted=position.exhausted,
        responders=escalation_policies.step_responders(repositories, policy, position.step_index, at),
    )
