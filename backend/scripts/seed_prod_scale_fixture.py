"""Seed the production-scale load fixture workspace in one stage, through the app's own write paths.

The fixture is the workspace `e2e-prod-scale`, shaped like the largest production
workspace by counts only: fifteen teams of the sizes in `TEAM_SIZES` (1,980 issues
in all) in the status mix of `STATUS_MIX`, thirty labels, sixty projects of four
issues each spread over the teams in turn, and automatic two-week cycles on every
team. Triage stays off, as it is in staging. Every name and title is synthetic.

The workspace has no human owner. Its one principal is an agent, `prod-scale-seed`,
an `app` member created the way the agents route creates one, and every team,
label, issue and project is written as that agent through the same service
functions the routes call. A comp grant of the business plan lifts the plan limits
where billing is on. Idempotent and resumable: the workspace is found by slug, the
agent by name, teams by key prefix, labels and projects by name and issues by
title, and only what is missing is created.

`--add-viewer` instead adds one existing person to the fixture as a `viewer`, and
only a person who belongs to no other workspace.

Dry run by default: it reads, prints what exists and what would be created with
the tables each step writes, and writes nothing until `--apply` is passed. Before
any read it checks that the AWS credentials belong to the stage's account, and it
refuses production unless `--allow-production` is passed.

Usage, from backend/:
    python scripts/seed_prod_scale_fixture.py --stage staging --seed
    python scripts/seed_prod_scale_fixture.py --stage staging --seed --apply
    python scripts/seed_prod_scale_fixture.py --stage production --allow-production --seed --apply
    python scripts/seed_prod_scale_fixture.py --stage production --allow-production \\
        --add-viewer person@example.com --apply

It prints ids, counts and outcomes only, never an email or a secret.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final, Literal, get_args

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if TYPE_CHECKING:
    from app.common.api.dependencies.authz import AuthzContext
    from app.common.api.dependencies.repositories import Repositories
    from app.common.api.schemas.issues import PriorityField
    from app.common.db.dynamo.teams import Team
    from app.common.db.dynamo.users import User
    from app.common.db.dynamo.workspaces import Workspace

Stage = Literal["staging", "production"]

STAGE_ACCOUNTS: Final[Mapping[Stage, str]] = {"staging": "212598081999", "production": "147741822161"}
"""The AWS account each stage's tables live in."""

WORKSPACE_SLUG: Final = "e2e-prod-scale"
WORKSPACE_NAME: Final = "Production-scale load fixture"
ACTOR_ID: Final = "prod-scale-seed"
AGENT_NAME: Final = "prod-scale-seed"
COMP_PLAN: Final = "business"
COMP_REASON: Final = "STUP-1114 e2e prod-scale fixture"
CYCLE_WEEKS: Final = 2

TEAM_SIZES: Final[tuple[int, ...]] = (360, 328, 326, 306, 127, 91, 83, 70, 63, 57, 54, 40, 37, 32, 6)
STATUS_MIX: Final[tuple[tuple[str, int], ...]] = (
    ("Done", 47),
    ("Backlog", 26),
    ("In Progress", 20),
    ("Cancelled", 5),
    ("Todo", 2),
)
STARTED_STATUS: Final = "In Progress"
LABEL_COUNT: Final = 30
PROJECT_COUNT: Final = 60
ISSUES_PER_PROJECT: Final = 4
PRIORITIES: Final[tuple[PriorityField, ...]] = ("urgent", "high", "medium", "low", "none")
ISSUE_PAGE: Final = 200

GUARD_REFUSED: Final = 2
OUTCOME_REFUSED: Final = 1

ADDED = "added"
UNCHANGED = "unchanged"
USER_NOT_FOUND = "user_not_found"
USER_INACTIVE = "user_inactive"
USER_IS_AGENT = "user_is_agent"
WORKSPACE_NOT_FOUND = "workspace_not_found"
MEMBER_ELSEWHERE = "member_of_another_workspace"
OTHER_ROLE = "member_with_another_role"
FOREIGN_WORKSPACE = "workspace_not_the_fixture"

VIEWER_REFUSALS: Final = frozenset(
    {USER_NOT_FOUND, USER_INACTIVE, USER_IS_AGENT, WORKSPACE_NOT_FOUND, MEMBER_ELSEWHERE, OTHER_ROLE}
)
"""The `--add-viewer` outcomes that changed nothing because the request was refused, which exit non-zero."""


class ForeignWorkspace(RuntimeError):
    """The fixture's slug is held by a workspace this script cannot prove it created, so nothing is touched."""


@dataclass(frozen=True)
class Shape:
    """The counts the fixture is seeded to, so tests can seed a small one.

    Attributes:
        team_sizes: How many issues each team holds, largest first.
        label_count: How many distinct labels the issues draw on.
        project_count: How many projects to create.
        issues_per_project: How many issues each project holds.
    """

    team_sizes: tuple[int, ...]
    label_count: int
    project_count: int
    issues_per_project: int

    @property
    def team_issue_count(self) -> int:
        """How many issues the teams hold outside projects."""
        return sum(self.team_sizes)

    @property
    def project_issue_count(self) -> int:
        """How many issues the projects hold."""
        return self.project_count * self.issues_per_project

    @property
    def total_issue_count(self) -> int:
        """How many issues the whole fixture holds."""
        return self.team_issue_count + self.project_issue_count


PRODUCTION_SHAPE: Final = Shape(TEAM_SIZES, LABEL_COUNT, PROJECT_COUNT, ISSUES_PER_PROJECT)
"""The shape of the largest production workspace, taken on 2026-12-11."""


@dataclass(frozen=True)
class StepOutcome:
    """What one step found and created, or would create on a dry run.

    Attributes:
        step: The step's name.
        existing: How many of the step's rows were already there.
        created: How many it created, or would create.
        tables: The logical names of the tables the step writes.
        team: The team key the step covered, or empty for a workspace-wide step.
    """

    step: str
    existing: int
    created: int
    tables: tuple[str, ...]
    team: str = ""


def team_key(index: int) -> str:
    """The key prefix of the team at `index`: SA, SB and on.

    Args:
        index: The team's position in the shape.

    Returns:
        The key prefix.
    """
    return f"S{chr(ord('A') + index)}"


def status_for(index: int) -> str:
    """The status of the issue at `index`, spreading `STATUS_MIX` evenly over every hundred rows.

    Args:
        index: The issue's row number within its team.

    Returns:
        The status name.
    """
    slot = (index * 37) % 100
    for name, weight in STATUS_MIX:
        if slot < weight:
            return name
        slot -= weight
    return STATUS_MIX[-1][0]


def issue_title(key: str, index: int) -> str:
    """The synthetic title of one team issue.

    Args:
        key: The team's key prefix.
        index: The issue's row number within its team.

    Returns:
        The title.
    """
    return f"Scale {key} issue {index:04d}"


def label_names(shape: Shape) -> list[str]:
    """The synthetic label names spread across issues.

    Args:
        shape: The fixture's shape.

    Returns:
        `shape.label_count` names.
    """
    return [f"scale-label-{index:02d}" for index in range(shape.label_count)]


def issue_labels(shape: Shape, index: int) -> list[str]:
    """The labels the issue at `index` carries, once each.

    Args:
        shape: The fixture's shape.
        index: The issue's row number within its team.

    Returns:
        One or two label names.
    """
    labels = label_names(shape)
    return list(dict.fromkeys((labels[index % len(labels)], labels[(index * 7 + 3) % len(labels)])))


def team_label_names(shape: Shape, size: int) -> list[str]:
    """The labels a team's issues name, which are the ones an import into the team creates.

    Args:
        shape: The fixture's shape.
        size: How many issues the team holds.

    Returns:
        The names in first-use order.
    """
    return list(dict.fromkeys(name for index in range(size) for name in issue_labels(shape, index)))


def project_name(index: int) -> str:
    """The synthetic name of the project at `index`.

    Args:
        index: The project's position.

    Returns:
        The name.
    """
    return f"Scale project {index:02d}"


def project_issue_title(name: str, index: int) -> str:
    """The synthetic title of one project issue.

    Args:
        name: The project's name.
        index: The issue's position in the project.

    Returns:
        The title.
    """
    return f"{name} issue {index}"


def caller_account() -> str:
    """The AWS account the ambient credentials belong to.

    Returns:
        The twelve-digit account id.
    """
    import boto3

    return str(boto3.client("sts").get_caller_identity()["Account"])


def account_refusal(stage: Stage, account: str) -> str | None:
    """Why the credentials may not touch the stage, or `None` when they may.

    Args:
        stage: The stage whose tables would be read and written.
        account: The account the credentials belong to.

    Returns:
        The refusal message, or `None`.
    """
    expected = STAGE_ACCOUNTS[stage]
    if account == expected:
        return None
    return f"refused: the credentials belong to account {account}, not the {stage} account {expected}"


def _tables(*names: str) -> tuple[str, ...]:
    """Check that each name is a table's logical name, answering them in order.

    Args:
        *names: Table suffixes from `app.common.db.dynamo.tables`.

    Returns:
        The names.

    Raises:
        ValueError: When a name is no table's.
    """
    from app.common.db.dynamo.tables import TABLES_BY_SUFFIX

    unknown = [name for name in names if name not in TABLES_BY_SUFFIX]
    if unknown:
        msg = f"unknown tables: {unknown}"
        raise ValueError(msg)
    return names


def _workspace_step(repositories: Repositories, *, apply: bool) -> tuple[Workspace | None, StepOutcome]:
    """Find the fixture workspace by slug, creating it with no member when applying.

    Args:
        repositories: The stage's repositories.
        apply: Whether to write.

    Returns:
        The workspace, `None` on a dry run that would create it, and the step's outcome.
    """
    from app.common import audit
    from app.common.db.dynamo.workspaces import Workspace, new_workspace_id

    tables = _tables("workspaces", "audit")
    workspace = repositories.workspaces.get_by_slug(WORKSPACE_SLUG)
    if workspace is not None:
        return workspace, StepOutcome("workspace", 1, 0, tables)
    if not apply:
        return None, StepOutcome("workspace", 0, 1, tables)
    created = repositories.workspaces.create(Workspace(id=new_workspace_id(), name=WORKSPACE_NAME, slug=WORKSPACE_SLUG))
    audit.record_system(
        repositories,
        created.id,
        "workspace.created",
        actor_id=ACTOR_ID,
        target_type="workspace",
        target_id=created.id,
        target_label=created.name,
        after={"name": created.name, "slug": created.slug},
    )
    return created, StepOutcome("workspace", 0, 1, tables)


def fixture_refusal(repositories: Repositories, workspace: Workspace) -> str | None:
    """Why the workspace on the fixture's slug is not provably the fixture, or `None` when it is.

    It is the fixture only when its members are the seeding agent and viewers alone, and
    either that agent is its one app member or its `workspace.created` audit row names
    this script as the actor. Anything else may be a real tenant that took the slug.

    Args:
        repositories: The stage's repositories.
        workspace: The workspace holding the fixture's slug.

    Returns:
        `FOREIGN_WORKSPACE` when it may belong to someone else, `None` when it is the fixture.
    """
    from webbpulse.audit import AuditQuery

    from app.common.db.dynamo.memberships import APP_ROLE, VIEWER_ROLE

    members = repositories.memberships.list_members(workspace.id)
    agent_id = find_agent_id(repositories, workspace.id)
    if any(row.user_id != agent_id and row.role != VIEWER_ROLE for row in members):
        return FOREIGN_WORKSPACE
    app_members = {row.user_id for row in members if row.role == APP_ROLE}
    if agent_id is not None and app_members == {agent_id}:
        return None
    created = repositories.audit.list_events(
        workspace.id, AuditQuery(action="workspace.created", actor_id=ACTOR_ID), limit=1
    )
    return None if created.events else FOREIGN_WORKSPACE


def _comp_step(repositories: Repositories, workspace: Workspace | None, *, apply: bool) -> StepOutcome:
    """Hold the fixture on the business plan through a comp grant.

    Args:
        repositories: The stage's repositories.
        workspace: The fixture, `None` when a dry run would create it.
        apply: Whether to write.

    Returns:
        The step's outcome.
    """
    from scripts.grant_comp_plan import UNCHANGED as GRANT_UNCHANGED
    from scripts.grant_comp_plan import grant

    tables = _tables("workspaces", "audit")
    if workspace is None:
        return StepOutcome("comp_grant", 0, 1, tables)
    outcome = grant(
        repositories, WORKSPACE_SLUG, plan=COMP_PLAN, reason=COMP_REASON, expires_at=None, dry_run=not apply
    )
    if outcome == GRANT_UNCHANGED:
        return StepOutcome("comp_grant", 1, 0, tables)
    return StepOutcome("comp_grant", 0, 1, tables)


def find_agent_id(repositories: Repositories, workspace_id: str) -> str | None:
    """The id of the fixture's seeding agent, or `None` when it has none yet.

    Args:
        repositories: The stage's repositories.
        workspace_id: The fixture's id.

    Returns:
        The agent's user id, or `None`.
    """
    from app.common.agents import list_agents

    for agent in list_agents(repositories, workspace_id).agents:
        if agent.name == AGENT_NAME:
            return agent.id
    return None


def _agent_step(
    repositories: Repositories, workspace: Workspace | None, *, apply: bool
) -> tuple[str | None, StepOutcome]:
    """Find the seeding agent, creating it the way the agents route does when applying.

    Args:
        repositories: The stage's repositories.
        workspace: The fixture, `None` when a dry run would create it.
        apply: Whether to write.

    Returns:
        The agent's user id, `None` on a dry run that would create it, and the step's outcome.
    """
    from app.common import agents, audit, plan_usage
    from app.common.db.dynamo.memberships import APP_ROLE, Membership, workspace_member_key
    from app.common.db.dynamo.users import APP_KIND, User, new_user_id
    from app.common.plan_limits import LimitedResource
    from app.domains.workspaces.endpoints.agents import agent_email

    tables = _tables("users", "memberships", "counters", "audit")
    if workspace is None:
        return None, StepOutcome("agent", 0, 1, tables)
    existing = find_agent_id(repositories, workspace.id)
    if existing is not None:
        return existing, StepOutcome("agent", 1, 0, tables)
    if not apply:
        return None, StepOutcome("agent", 0, 1, tables)
    agents.refuse_taken_handles(repositories, workspace.id, [AGENT_NAME], None)
    agent_id = new_user_id()
    user = User(
        id=agent_id,
        email=agent_email(agent_id),
        kind=APP_KIND,
        display_name=AGENT_NAME,
        email_notifications=False,
    )
    membership = Membership(
        workspace_id=workspace.id,
        member_key=workspace_member_key(agent_id),
        user_id=agent_id,
        role=APP_ROLE,
    )
    plan_usage.commit(
        repositories,
        workspace.id,
        [repositories.users.create_action(user), repositories.memberships.create_action(membership)],
        [plan_usage.Delta(LimitedResource.AGENTS, 1)],
    )
    audit.record_system(
        repositories,
        workspace.id,
        "agent.created",
        actor_id=ACTOR_ID,
        target_type="agent",
        target_id=agent_id,
        target_label=AGENT_NAME,
        after={"name": AGENT_NAME},
    )
    return agent_id, StepOutcome("agent", 0, 1, tables)


def agent_context(workspace_id: str, agent_id: str) -> AuthzContext:
    """The authorization the seed writes under: the agent, at its own `app` role.

    Args:
        workspace_id: The fixture's id.
        agent_id: The agent's user id.

    Returns:
        The context.
    """
    from app.common.api.dependencies.authz import AuthzContext
    from app.common.change_source import SYSTEM
    from app.common.db.dynamo.memberships import APP_ROLE

    return AuthzContext(workspace_id=workspace_id, user_id=agent_id, role=APP_ROLE, source=SYSTEM)


def _teams_step(
    repositories: Repositories, shape: Shape, context: AuthzContext | None, workspace_id: str | None, *, apply: bool
) -> tuple[list[Team | None], StepOutcome]:
    """Find each shape team by key prefix, creating the missing ones as the agent when applying.

    Args:
        repositories: The stage's repositories.
        shape: The fixture's shape.
        context: The agent's context, `None` on a dry run without an agent.
        workspace_id: The fixture's id, `None` when a dry run would create it.
        apply: Whether to write.

    Returns:
        Each team in shape order, `None` for one a dry run would create, and the step's outcome.
    """
    from app.common import audit, team_writes
    from app.common.api.schemas.teams import TeamCreate

    tables = _tables("teams", "memberships", "team_config", "counters", "audit")
    teams: list[Team | None] = []
    existing = 0
    for index in range(len(shape.team_sizes)):
        key = team_key(index)
        team = repositories.teams.get_by_key_prefix(workspace_id, key) if workspace_id is not None else None
        if team is not None:
            existing += 1
        elif apply and context is not None:
            team = team_writes.create_team(
                repositories,
                context.workspace_id,
                context.user_id,
                TeamCreate(name=f"Scale team {key}", key_prefix=key),
                can_see=context.can_find_team,
                can_read=context.can_see_team,
            )
            audit.record_team_created(repositories, context, team)
        teams.append(team)
    return teams, StepOutcome("teams", existing, len(shape.team_sizes) - existing, tables)


def _cycles_step(repositories: Repositories, teams: Sequence[Team | None], *, apply: bool) -> StepOutcome:
    """Turn automatic two-week cycles on in every team that lacks them.

    Args:
        repositories: The stage's repositories.
        teams: The teams in shape order, `None` for one a dry run would create.
        apply: Whether to write.

    Returns:
        The step's outcome.
    """
    from app.common import team_writes
    from app.common.api.schemas.teams import CycleSettingsUpdate

    tables = _tables("team_config", "planning")
    existing = 0
    for team in teams:
        if team is not None:
            current = team_writes.cycle_settings(repositories, team.workspace_id, team.team_id)
            if current.enabled and current.duration_weeks == CYCLE_WEEKS:
                existing += 1
                continue
            if apply:
                team_writes.update_cycle_settings(
                    repositories,
                    team.workspace_id,
                    team.team_id,
                    CycleSettingsUpdate(enabled=True, duration_weeks=CYCLE_WEEKS),
                )
    return StepOutcome("cycles", existing, len(teams) - existing, tables)


def _label_ids(repositories: Repositories, team: Team) -> dict[str, str]:
    """A team's label ids by lowercased name.

    Args:
        repositories: The stage's repositories.
        team: The team.

    Returns:
        The ids.
    """
    return {
        label.name.lower(): label.label_id
        for label in repositories.team_config.list_labels(team.workspace_id, team.team_id)
    }


def _labels_step(
    repositories: Repositories, shape: Shape, teams: Sequence[Team | None], *, apply: bool
) -> tuple[list[dict[str, str]], StepOutcome]:
    """Create in each team the labels its issues name, as the CSV import does.

    Args:
        repositories: The stage's repositories.
        shape: The fixture's shape.
        teams: The teams in shape order, `None` for one a dry run would create.
        apply: Whether to write.

    Returns:
        Each team's label ids by lowercased name, and the step's outcome.
    """
    from app.common.api.schemas.teams import LabelCreate
    from app.common.issue_import import label_color
    from app.common.labels import create_label

    tables = _tables("team_config")
    by_team: list[dict[str, str]] = []
    existing = 0
    wanted = 0
    for team, size in zip(teams, shape.team_sizes, strict=True):
        names = team_label_names(shape, size)
        wanted += len(names)
        ids = _label_ids(repositories, team) if team is not None else {}
        for name in names:
            if name.lower() in ids:
                existing += 1
            elif apply and team is not None:
                label = create_label(
                    repositories, team.workspace_id, team.team_id, LabelCreate(name=name, color=label_color(name))
                )
                ids[name.lower()] = label.label_id
        by_team.append(ids)
    return by_team, StepOutcome("labels", existing, wanted - existing, tables)


def team_titles(repositories: Repositories, team: Team) -> set[str]:
    """Every issue title a team already holds.

    Args:
        repositories: The stage's repositories.
        team: The team.

    Returns:
        The titles.
    """
    titles: set[str] = set()
    start: Mapping[str, object] | None = None
    while True:
        page = repositories.issues.list_for_team(team.workspace_id, team.team_id, limit=ISSUE_PAGE, start_key=start)
        titles.update(str(item.get("title", "")) for item in page.items)
        start = page.last_evaluated_key
        if not start:
            return titles


ISSUE_TABLES: Final = ("issues", "counters", "activity", "subscriptions")
"""The tables an issue create writes."""


def _issues_step(
    repositories: Repositories,
    shape: Shape,
    context: AuthzContext | None,
    teams: Sequence[Team | None],
    labels: Sequence[Mapping[str, str]],
    titles: Sequence[set[str]],
    *,
    apply: bool,
) -> list[StepOutcome]:
    """Create each team's missing issues by title, as the agent, in the production status mix.

    Args:
        repositories: The stage's repositories.
        shape: The fixture's shape.
        context: The agent's context, `None` on a dry run without an agent.
        teams: The teams in shape order, `None` for one a dry run would create.
        labels: Each team's label ids by lowercased name.
        titles: Each team's existing issue titles, which this adds to.
        apply: Whether to write.

    Returns:
        One outcome per team.
    """
    from app.common.api.schemas.issues import IssueCreate
    from app.common.issue_rules import team_estimates
    from app.common.issue_writes import create_issue

    tables = _tables(*ISSUE_TABLES)
    outcomes: list[StepOutcome] = []
    for index, size in enumerate(shape.team_sizes):
        team = teams[index]
        key = team_key(index)
        held = titles[index]
        missing = [row for row in range(size) if issue_title(key, row) not in held]
        if apply and team is not None and context is not None and missing:
            statuses = {
                status.name: status.status_id
                for status in repositories.team_config.list_statuses(team.workspace_id, team.team_id)
            }
            estimates = team_estimates(team) if team.estimate_scale != "off" else ()
            for row in missing:
                status = status_for(row)
                estimate = str((row % 5) + 1)
                created = create_issue(
                    repositories,
                    context,
                    IssueCreate(
                        team_id=team.team_id,
                        title=issue_title(key, row),
                        body=f"Synthetic issue {row} for production-scale load measurement.",
                        status_id=statuses[status],
                        priority=PRIORITIES[row % len(PRIORITIES)],
                        label_ids=[labels[index][name.lower()] for name in issue_labels(shape, row)],
                        assignee_id=context.user_id if status == STARTED_STATUS else None,
                        estimate=estimate if estimate in estimates else None,
                    ),
                )
                held.add(created.title)
        outcomes.append(StepOutcome("issues", size - len(missing), len(missing), tables, team=key))
    return outcomes


def _projects_step(
    repositories: Repositories,
    shape: Shape,
    context: AuthzContext | None,
    workspace_id: str | None,
    teams: Sequence[Team | None],
    titles: Sequence[set[str]],
    *,
    apply: bool,
) -> list[StepOutcome]:
    """Create the missing projects by name, each on one team in turn, and their missing issues by title.

    Args:
        repositories: The stage's repositories.
        shape: The fixture's shape.
        context: The agent's context, `None` on a dry run without an agent.
        workspace_id: The fixture's id, `None` when a dry run would create it.
        teams: The teams in shape order, `None` for one a dry run would create.
        titles: Each team's existing issue titles, which this adds to.
        apply: Whether to write.

    Returns:
        The outcomes for projects and for project issues.
    """
    from app.common.api.schemas.issues import IssueCreate
    from app.common.api.schemas.planning import ProjectCreate
    from app.common.issue_writes import FreshRows, create_issue
    from app.common.project_writes import create_project

    projects = (
        {project.name: project for project in repositories.planning.list_projects(workspace_id)} if workspace_id else {}
    )
    existing_projects = 0
    existing_issues = 0
    for index in range(shape.project_count):
        name = project_name(index)
        slot = index % len(teams)
        team = teams[slot]
        project = projects.get(name)
        if project is not None:
            existing_projects += 1
        elif apply and team is not None and context is not None:
            read = create_project(repositories, context, ProjectCreate(name=name, team_ids=[team.team_id]))
            project = repositories.planning.get_project(context.workspace_id, read.project_id)
        for issue in range(shape.issues_per_project):
            title = project_issue_title(name, issue)
            if title in titles[slot]:
                existing_issues += 1
            elif apply and team is not None and context is not None and project is not None:
                create_issue(
                    repositories,
                    context,
                    IssueCreate(team_id=team.team_id, title=title, project_id=project.project_id),
                    fresh=FreshRows(project=project),
                )
                titles[slot].add(title)
    return [
        StepOutcome(
            "projects", existing_projects, shape.project_count - existing_projects, _tables("planning", "activity")
        ),
        StepOutcome(
            "project_issues", existing_issues, shape.project_issue_count - existing_issues, _tables(*ISSUE_TABLES)
        ),
    ]


def seed(repositories: Repositories, shape: Shape = PRODUCTION_SHAPE, *, apply: bool) -> list[StepOutcome]:
    """Bring the fixture up to `shape`, or say what that would take.

    Args:
        repositories: The stage's repositories.
        shape: The counts to seed to.
        apply: Whether to write; without it nothing is written, audit included.

    Returns:
        Every step's outcome, in order.

    Raises:
        ForeignWorkspace: When the slug is held by a workspace that is not provably the fixture.
    """
    workspace, workspace_outcome = _workspace_step(repositories, apply=apply)
    if workspace_outcome.existing and workspace is not None and fixture_refusal(repositories, workspace) is not None:
        msg = f"refused: the workspace on slug {WORKSPACE_SLUG} is not provably the fixture"
        raise ForeignWorkspace(msg)
    outcomes = [workspace_outcome, _comp_step(repositories, workspace, apply=apply)]
    agent_id, agent_outcome = _agent_step(repositories, workspace, apply=apply)
    outcomes.append(agent_outcome)
    workspace_id = workspace.id if workspace is not None else None
    context = agent_context(workspace_id, agent_id) if workspace_id is not None and agent_id is not None else None
    teams, teams_outcome = _teams_step(repositories, shape, context, workspace_id, apply=apply)
    outcomes.extend([teams_outcome, _cycles_step(repositories, teams, apply=apply)])
    labels, labels_outcome = _labels_step(repositories, shape, teams, apply=apply)
    outcomes.append(labels_outcome)
    titles = [team_titles(repositories, team) if team is not None else set[str]() for team in teams]
    outcomes.extend(_issues_step(repositories, shape, context, teams, labels, titles, apply=apply))
    outcomes.extend(_projects_step(repositories, shape, context, workspace_id, teams, titles, apply=apply))
    return outcomes


def add_viewer(repositories: Repositories, email: str, *, apply: bool) -> tuple[str, str | None]:
    """Add one existing person to the fixture as a `viewer`, the way accepting a viewer invite does.

    Refused for an unknown, disabled, deleted or agent account, a missing fixture, a
    workspace on the slug that is not provably the fixture, a person in any other
    workspace, and a fixture member at another role.

    Args:
        repositories: The stage's repositories.
        email: The person's sign-in address.
        apply: Whether to write.

    Returns:
        The outcome and the person's user id, `None` when there is no such person.
    """
    from app.common import audit, billing, plan_usage
    from app.common.api.schemas.workspaces import display_name_for
    from app.common.db.dynamo.memberships import VIEWER_ROLE, Membership, workspace_member_key
    from app.common.plan_limits import LimitedResource

    user: User | None = repositories.users.get_by_email(email)
    if user is None:
        return USER_NOT_FOUND, None
    if user.disabled or user.is_deleted:
        return USER_INACTIVE, user.id
    if user.is_app:
        return USER_IS_AGENT, user.id
    workspace = repositories.workspaces.get_by_slug(WORKSPACE_SLUG)
    if workspace is None:
        return WORKSPACE_NOT_FOUND, user.id
    refusal = fixture_refusal(repositories, workspace)
    if refusal is not None:
        return refusal, user.id
    memberships = repositories.memberships.list_workspaces_for_user(user.id)
    if any(row.workspace_id != workspace.id for row in memberships):
        return MEMBER_ELSEWHERE, user.id
    current = next((row for row in memberships if row.workspace_id == workspace.id), None)
    if current is not None:
        return (UNCHANGED if current.role == VIEWER_ROLE else OTHER_ROLE), user.id
    if not apply:
        return ADDED, user.id
    guest = plan_usage.guest_share(VIEWER_ROLE)
    plan_usage.commit(
        repositories,
        workspace.id,
        [
            repositories.memberships.create_action(
                Membership(
                    workspace_id=workspace.id,
                    member_key=workspace_member_key(user.id),
                    user_id=user.id,
                    role=VIEWER_ROLE,
                )
            )
        ],
        [plan_usage.Delta(LimitedResource.MEMBERS, 1, guest)],
        guests=plan_usage.GuestRule() if guest else None,
    )
    billing.sync_seats(repositories, workspace.id)
    audit.record_system(
        repositories,
        workspace.id,
        "member.joined",
        actor_id=ACTOR_ID,
        target_type="member",
        target_id=user.id,
        target_label=display_name_for(user),
        after={"role": VIEWER_ROLE},
    )
    return ADDED, user.id


def _print_seed(outcomes: Sequence[StepOutcome], stage: Stage, *, apply: bool) -> None:
    """Print one line per step and the issue totals.

    Args:
        outcomes: Every step's outcome.
        stage: The stage seeded.
        apply: Whether the seed wrote.
    """
    prefix = "" if apply else "dry-run "
    verb = "created" if apply else "create"
    for outcome in outcomes:
        team = f" team={outcome.team}" if outcome.team else ""
        print(
            f"{prefix}seed stage={stage} step={outcome.step}{team} existing={outcome.existing} "
            f"{verb}={outcome.created} tables={','.join(outcome.tables)}"
        )
    issues = [outcome for outcome in outcomes if outcome.step in ("issues", "project_issues")]
    print(
        f"{prefix}seed stage={stage} step=total_issues existing={sum(o.existing for o in issues)} "
        f"{verb}={sum(o.created for o in issues)}"
    )


def main(
    argv: Sequence[str] | None = None,
    *,
    account_of: Callable[[], str] = caller_account,
    shape: Shape = PRODUCTION_SHAPE,
) -> int:
    """Parse the flags, check the stage and the credentials, bind the stage's tables and seed or add a viewer.

    Args:
        argv: The command line, the process's when `None`.
        account_of: Answers the AWS account the credentials belong to.
        shape: The counts to seed to.

    Returns:
        The exit status: 0 on success, 1 for a refused viewer, 2 for a refused stage,
            account or a workspace on the slug that is not provably the fixture.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--stage", required=True, choices=get_args(Stage), help="The environment whose tables to write")
    parser.add_argument("--allow-production", action="store_true", help="Required to touch production")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--seed", action="store_true", help="Create and seed the fixture workspace")
    mode.add_argument("--add-viewer", metavar="EMAIL", help="Add one existing person to the fixture as a viewer")
    parser.add_argument("--apply", action="store_true", help="Write the change; without it nothing is written")
    arguments = parser.parse_args(argv)
    stage: Stage = arguments.stage
    if stage == "production" and not arguments.allow_production:
        print("refused: --stage production needs --allow-production", file=sys.stderr)
        return GUARD_REFUSED
    refusal = account_refusal(stage, account_of())
    if refusal is not None:
        print(refusal, file=sys.stderr)
        return GUARD_REFUSED
    os.environ["DYNAMODB_TABLE_PREFIX"] = f"standupless-{stage}"
    from app.common.api.dependencies.repositories import ALL_REPOSITORY_NAMES, build_bundle

    repositories = build_bundle(ALL_REPOSITORY_NAMES, name="seed-prod-scale-fixture")
    if arguments.add_viewer:
        outcome, user_id = add_viewer(repositories, arguments.add_viewer, apply=arguments.apply)
        prefix = "" if arguments.apply else "dry-run "
        print(f"{prefix}add-viewer stage={stage} user={user_id or 'unknown'} role=viewer outcome={outcome}")
        if outcome == FOREIGN_WORKSPACE:
            return GUARD_REFUSED
        return OUTCOME_REFUSED if outcome in VIEWER_REFUSALS else 0
    try:
        outcomes = seed(repositories, shape, apply=arguments.apply)
    except ForeignWorkspace as refused:
        print(str(refused), file=sys.stderr)
        return GUARD_REFUSED
    _print_seed(outcomes, stage, apply=arguments.apply)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
