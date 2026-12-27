"""Every table item a profile seeds, built with the app's own item builders.

Rows are what the product would have written, with deterministic ids and times, and every
issue, comment and project carries the seed's `import_batch_id`, so the stream consumers that
notify people or post to integrations skip them while rollup and search still run.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import cache
from typing import Any, Final

from webbpulse.seed import SeedItem

from app.common.db.dynamo.activity import build_activity, index_attributes
from app.common.db.dynamo.base import as_item
from app.common.db.dynamo.comments import as_comment_item, build_comment
from app.common.db.dynamo.counters import NEXT_NUMBER_ATTRIBUTE, USED_ATTRIBUTE, issue_counter_key, plan_usage_key
from app.common.db.dynamo.issues import CHANGED_AT, Issue, as_issue_item, issue_key, serialize_datetime
from app.common.db.dynamo.memberships import Membership, team_member_key, workspace_member_key
from app.common.db.dynamo.planning import Project, ProjectStatus, as_project_item, project_key
from app.common.db.dynamo.tables import (
    ACTIVITY,
    COMMENTS,
    COUNTERS,
    ISSUES,
    MEMBERSHIPS,
    PLANNING,
    TEAM_CONFIG,
    TEAMS,
    WORKSPACES,
    TableSpec,
)
from app.common.db.dynamo.team_config import (
    DEFAULT_STATUSES,
    WORKSPACE_SCOPE,
    Label,
    Status,
    as_label_item,
    as_status_item,
    label_key,
    workspace_label_key,
    workspace_status_key,
)
from app.common.db.dynamo.teams import Team, as_team_item
from app.common.db.dynamo.workspaces import Plan, Workspace, as_workspace_item
from app.common.plan_limits import LimitedResource
from seed.ids import seed_id
from seed.profile import BODY_CAP, STATUS_MIX, TITLE_CAP, Profile, TeamShape

BASE_TIME: Final = datetime(2025, 12, 1, tzinfo=timezone.utc)
"""When the seeded history starts. Fixed, so every run builds the same rows."""

ISSUE_STEP: Final = timedelta(minutes=15)
"""The time between one team's consecutive issues."""

PROJECT_STATUS: Final[ProjectStatus] = "in_progress"
"""The status every seeded project sits in, typed so a value the read schema rejects fails the type check."""

PRIORITIES: Final[tuple[str, ...]] = ("none", "urgent", "high", "medium", "low")
"""The priorities issues cycle through."""

WORDS: Final[tuple[str, ...]] = (
    "deploy",
    "latency",
    "budget",
    "review",
    "schema",
    "rollout",
    "index",
    "cache",
    "queue",
    "retry",
    "staging",
    "release",
    "migration",
    "token",
    "webhook",
    "cursor",
    "filter",
    "board",
    "cycle",
    "project",
    "label",
    "status",
    "comment",
    "thread",
    "search",
    "export",
    "import",
    "parity",
    "audit",
    "rollup",
)
"""The vocabulary seeded text is drawn from."""

LABEL_COLORS: Final[tuple[str, ...]] = ("#5e6ad2", "#26b5ce", "#4cb782", "#f2c94c", "#eb5757", "#bb87fc")
"""The colors labels cycle through."""

PROJECT_FREE_EVERY: Final = 11
"""Of every this many issues, `PROJECT_FREE_SHARE` are on no project, as about 18% are in the source."""

PROJECT_FREE_SHARE: Final = 2
"""How many of every `PROJECT_FREE_EVERY` issues are on no project."""


@dataclass(frozen=True)
class Row:
    """One item to store and the table it belongs in, before it becomes a `SeedItem`.

    Attributes:
        table: The table's spec.
        item: The stored item, keys included.
    """

    table: TableSpec
    item: dict[str, Any]

    def seed_item(self) -> SeedItem:
        """The row as the seed writes it: the table's logical name, its key and the rest.

        Returns:
            The seed item.
        """
        names = [self.table.partition_key.name]
        if self.table.sort_key is not None:
            names.append(self.table.sort_key.name)
        key = {name: self.item[name] for name in names}
        attributes = {name: value for name, value in self.item.items() if name not in key}
        return SeedItem(table=self.table.suffix, key=key, attributes=attributes)


@dataclass(frozen=True)
class SeededTeam:
    """The ids one seeded team's issues refer to.

    Attributes:
        index: The team's position in the profile.
        shape: The team's shape.
        team_id: The team's id.
        label_ids: The team's own label ids.
        project_ids: The ids of the projects it leads.
    """

    index: int
    shape: TeamShape
    team_id: str
    label_ids: tuple[str, ...]
    project_ids: tuple[str, ...]


def workspace_id(profile: Profile) -> str:
    """The seeded workspace's id, the same on every run of one profile.

    Args:
        profile: The profile.

    Returns:
        The workspace id.
    """
    return seed_id(profile.name, "workspace", 0, BASE_TIME)


def import_batch(profile: Profile) -> str:
    """The `import_batch_id` every seeded issue, comment and project carries.

    Args:
        profile: The profile.

    Returns:
        The batch id.
    """
    return f"seed-{profile.name}-v{profile.version}"


def text(seed: int, chars: int) -> str:
    """Deterministic prose of exactly `chars` characters.

    Args:
        seed: Which text; the same seed always gives the same words.
        chars: The length.

    Returns:
        The text.
    """
    words: list[str] = []
    length = 0
    position = seed
    while length < chars:
        word = WORDS[(position * 7 + seed) % len(WORDS)]
        words.append(word)
        length += len(word) + 1
        position += 1
    return " ".join(words)[:chars].rstrip().ljust(chars, ".")


def status_category(number: int) -> str:
    """The status category issue `number` sits in, spreading issues over `STATUS_MIX`.

    Args:
        number: The issue's number within its team.

    Returns:
        The category.
    """
    bucket = (number * 37) % 100
    for category, share in STATUS_MIX:
        if bucket < share:
            return category
        bucket -= share
    return STATUS_MIX[-1][0]


def parents(profile: Profile, team: TeamShape, huge: bool) -> dict[int, int]:
    """Each sub-issue's parent, by issue number within one team.

    The huge team carries the widest parent, issue 1, and the deepest chain right after its
    children. Every team then has a parent of typical width every `typical_parent_every` issues.

    Args:
        profile: The profile.
        team: The team.
        huge: Whether this is the huge team, which carries the pathological trees.

    Returns:
        Each child's number mapped to its parent's.
    """
    links: dict[int, int] = {}
    start = 1
    if huge:
        wide = profile.pathologies.wide_parent_children
        for child in range(2, wide + 2):
            links[child] = 1
        root = wide + 2
        for depth in range(1, profile.pathologies.deep_chain + 1):
            links[root + depth] = root + depth - 1
        start = root + profile.pathologies.deep_chain + 1
    every = profile.typical_parent_every
    first = start + (-start % every) or every
    for parent in range(first, team.issues - profile.typical_children + 1, every):
        for offset in range(1, profile.typical_children + 1):
            links[parent + offset] = parent
    return links


def project_of(profile: Profile, team: SeededTeam, number: int) -> str | None:
    """The project issue `number` of one team is on, or none.

    The huge team's first issues fill its first project to the pathological size.

    Args:
        profile: The profile.
        team: The team.
        number: The issue's number.

    Returns:
        The project id, or `None`.
    """
    if not team.project_ids:
        return None
    if team.index == 0 and number <= profile.pathologies.huge_project_issues:
        return team.project_ids[0]
    if number % PROJECT_FREE_EVERY < PROJECT_FREE_SHARE:
        return None
    pool = team.project_ids[1:] if team.index == 0 and len(team.project_ids) > 1 else team.project_ids
    return pool[(number * 7919) % len(pool)]


def title_for(profile: Profile, team: TeamShape, number: int) -> str:
    """Issue `number`'s title: ordinary lengths, and one in `long_title_every` at the cap.

    Args:
        profile: The profile.
        team: The team.
        number: The issue's number.

    Returns:
        The title.
    """
    head = f"{team.key_prefix} seeded issue {number:05d}"
    if number % profile.pathologies.long_title_every == 0:
        return f"{head} {text(number, TITLE_CAP - len(head) - 1)}"
    return f"{head} {text(number, 10 + (number * 13) % 75)}"


def body_for(profile: Profile, team_index: int, number: int) -> str:
    """Issue `number`'s description: around the median, some long, and a few at the byte cap.

    Args:
        profile: The profile.
        team_index: The team's position in the profile.
        number: The issue's number.

    Returns:
        The description.
    """
    seed = team_index * 100_000 + number
    if team_index == 0 and 2 <= number < 2 + profile.pathologies.capped_bodies:
        return text(seed, BODY_CAP)
    if number % profile.pathologies.long_body_every == 0:
        return text(seed, profile.pathologies.long_body_chars)
    median = profile.median_body_chars
    return text(seed, median // 2 + (number * 31) % median)


def comment_count(profile: Profile, team_index: int, number: int) -> int:
    """How many comments issue `number` carries: none to two, and the deep thread on the huge team's first.

    Args:
        profile: The profile.
        team_index: The team's position in the profile.
        number: The issue's number.

    Returns:
        The comment count.
    """
    if team_index == 0 and number == 1:
        return profile.pathologies.deep_thread_comments
    return number % 3


@cache
def workspace_statuses(profile: Profile) -> dict[str, str]:
    """Each status category's workspace status id.

    Args:
        profile: The profile.

    Returns:
        The status id of each category.
    """
    return {category: seed_id(profile.name, "status", category, BASE_TIME) for _, category, _ in DEFAULT_STATUSES}


@cache
def workspace_label_ids(profile: Profile) -> tuple[str, ...]:
    """The workspace label ids.

    Args:
        profile: The profile.

    Returns:
        The label ids, in order.
    """
    return tuple(
        seed_id(profile.name, "workspace-label", index, BASE_TIME) for index in range(profile.workspace_labels)
    )


@cache
def seeded_team(profile: Profile, index: int) -> SeededTeam:
    """The ids one team's rows and issues refer to.

    Args:
        profile: The profile.
        index: The team's position in the profile.

    Returns:
        The team's ids.
    """
    shape = profile.teams[index]
    return SeededTeam(
        index=index,
        shape=shape,
        team_id=seed_id(profile.name, "team", shape.key_prefix, BASE_TIME),
        label_ids=tuple(
            seed_id(profile.name, f"label-{shape.key_prefix}", number, BASE_TIME) for number in range(shape.labels)
        ),
        project_ids=tuple(
            seed_id(profile.name, f"project-{shape.key_prefix}", number, BASE_TIME) for number in range(shape.projects)
        ),
    )


@cache
def team_parents(profile: Profile, index: int) -> dict[int, int]:
    """Each sub-issue's parent number in one team.

    Args:
        profile: The profile.
        index: The team's position in the profile.

    Returns:
        Each child's number mapped to its parent's.
    """
    return parents(profile, profile.teams[index], huge=index == 0)


@cache
def _team_starts(profile: Profile) -> tuple[int, ...]:
    """The workspace-wide issue index each team's first issue has.

    Args:
        profile: The profile.

    Returns:
        One start per team, in order.
    """
    starts: list[int] = []
    total = 0
    for team in profile.teams:
        starts.append(total)
        total += team.issues
    return tuple(starts)


def locate_issue(profile: Profile, issue_index: int) -> tuple[int, int]:
    """Which team and number the workspace-wide issue index names.

    Args:
        profile: The profile.
        issue_index: The issue's index among every issue, from 0.

    Returns:
        The team's position and the issue's number within it.
    """
    starts = _team_starts(profile)
    team_index = bisect_right(starts, issue_index) - 1
    return team_index, issue_index - starts[team_index] + 1


def workspace_rows(profile: Profile, owner_id: str) -> Iterator[Row]:
    """The workspace's own rows: the workspace, its owner, statuses, labels and plan usage.

    Args:
        profile: The profile.
        owner_id: The user who owns the workspace, admins every team, and authors the rows.

    Yields:
        Each row.
    """
    ws = workspace_id(profile)
    yield Row(
        WORKSPACES,
        as_workspace_item(
            Workspace(
                id=ws,
                name=profile.workspace_name,
                slug=profile.workspace_slug,
                comp_plan=Plan.BUSINESS.value,
                comp_reason=f"Seed profile {profile.name}",
                comp_granted_at=BASE_TIME,
                created_at=BASE_TIME,
            )
        ),
    )
    yield Row(
        MEMBERSHIPS,
        as_item(
            Membership(
                workspace_id=ws,
                member_key=workspace_member_key(owner_id),
                user_id=owner_id,
                role="owner",
                joined_at=BASE_TIME,
            )
        ),
    )
    statuses = workspace_statuses(profile)
    for name, category, position in DEFAULT_STATUSES:
        status_id = statuses[category]
        yield Row(
            TEAM_CONFIG,
            as_status_item(
                Status(
                    workspace_id=ws,
                    config_key=workspace_status_key(status_id),
                    status_id=status_id,
                    name=name,
                    category=category,
                    position=position,
                    scope=WORKSPACE_SCOPE,
                    created_at=BASE_TIME,
                )
            ),
        )
    for index, label_id in enumerate(workspace_label_ids(profile)):
        yield Row(
            TEAM_CONFIG,
            as_label_item(
                Label(
                    workspace_id=ws,
                    config_key=workspace_label_key(label_id),
                    label_id=label_id,
                    name=f"area-{index:03d}",
                    color=LABEL_COLORS[index % len(LABEL_COLORS)],
                    scope=WORKSPACE_SCOPE,
                    created_at=BASE_TIME,
                )
            ),
        )
    yield Row(
        COUNTERS,
        {
            "workspace_id": ws,
            "counter_key": plan_usage_key(LimitedResource.TEAMS.value),
            USED_ATTRIBUTE: len(profile.teams),
        },
    )
    yield Row(
        COUNTERS, {"workspace_id": ws, "counter_key": plan_usage_key(LimitedResource.MEMBERS.value), USED_ATTRIBUTE: 1}
    )


def team_rows(profile: Profile, owner_id: str, index: int) -> Iterator[Row]:
    """One team's rows: the team, its admin, labels, projects and issue counter.

    Args:
        profile: The profile.
        owner_id: The owner's user id.
        index: The team's position in the profile.

    Yields:
        Each row.
    """
    ws = workspace_id(profile)
    team = seeded_team(profile, index)
    shape = team.shape
    team_id = team.team_id
    yield Row(
        TEAMS,
        as_team_item(
            Team(
                workspace_id=ws,
                team_id=team_id,
                name=shape.name,
                key_prefix=shape.key_prefix,
                created_at=BASE_TIME,
                updated_at=BASE_TIME,
            )
        ),
    )
    yield Row(
        MEMBERSHIPS,
        as_item(
            Membership(
                workspace_id=ws,
                member_key=team_member_key(team_id, owner_id),
                user_id=owner_id,
                role="admin",
                team_id=team_id,
                joined_at=BASE_TIME,
            )
        ),
    )
    for number, label_id in enumerate(team.label_ids):
        yield Row(
            TEAM_CONFIG,
            as_label_item(
                Label(
                    workspace_id=ws,
                    config_key=label_key(team_id, label_id),
                    team_id=team_id,
                    label_id=label_id,
                    name=f"{shape.key_prefix.lower()}-{number:03d}",
                    color=LABEL_COLORS[number % len(LABEL_COLORS)],
                    created_at=BASE_TIME,
                )
            ),
        )
    batch = import_batch(profile)
    for number, project_id in enumerate(team.project_ids):
        yield Row(
            PLANNING,
            as_project_item(
                Project(
                    workspace_id=ws,
                    planning_key=project_key(project_id),
                    project_id=project_id,
                    team_ids=[team_id],
                    name=f"{shape.key_prefix} project {number:03d}",
                    status=PROJECT_STATUS,
                    created_by=owner_id,
                    created_at=BASE_TIME,
                    updated_at=BASE_TIME,
                    import_batch_id=batch,
                )
            ),
        )
    yield Row(
        COUNTERS, {"workspace_id": ws, "counter_key": issue_counter_key(team_id), NEXT_NUMBER_ATTRIBUTE: shape.issues}
    )


def issue_id_for(profile: Profile, team: TeamShape, number: int) -> str:
    """The id of issue `number` of one team.

    Args:
        profile: The profile.
        team: The team.
        number: The issue's number.

    Returns:
        The issue id.
    """
    return seed_id(profile.name, f"issue-{team.key_prefix}", number, issue_created_at(number))


def issue_created_at(number: int) -> datetime:
    """When issue `number` of any team was created.

    Args:
        number: The issue's number.

    Returns:
        The creation time.
    """
    return BASE_TIME + ISSUE_STEP * number


def issue_rows(profile: Profile, owner_id: str, issue_index: int) -> Iterator[Row]:
    """One issue's rows: the issue, its created activity row and its comments.

    Args:
        profile: The profile.
        owner_id: The owner's user id.
        issue_index: The issue's index among every issue, from 0.

    Yields:
        Each row.
    """
    ws = workspace_id(profile)
    team_index, number = locate_issue(profile, issue_index)
    team = seeded_team(profile, team_index)
    links = team_parents(profile, team_index)
    statuses = workspace_statuses(profile)
    workspace_labels = workspace_label_ids(profile)
    shape = team.shape
    created = issue_created_at(number)
    issue_id = issue_id_for(profile, shape, number)
    category = status_category(number)
    labels: list[str] = []
    if team.label_ids and number % 2 == 0:
        labels.append(team.label_ids[number % len(team.label_ids)])
    if workspace_labels and number % 3 == 0:
        labels.append(workspace_labels[number % len(workspace_labels)])
    parent = links.get(number)
    closed = created + timedelta(days=1)
    issue = Issue(
        workspace_id=ws,
        issue_id=issue_id,
        team_id=team.team_id,
        key=issue_key(shape.key_prefix, number),
        number=number,
        title=title_for(profile, shape, number),
        body=body_for(profile, team.index, number),
        status_id=statuses[category],
        priority=PRIORITIES[number % len(PRIORITIES)],
        assignee_id=owner_id if number % 4 == 0 else None,
        label_ids=labels,
        parent_id=issue_id_for(profile, shape, parent) if parent is not None else None,
        project_id=project_of(profile, team, number),
        created_by=owner_id,
        created_at=created,
        updated_at=closed,
        updated_by=owner_id,
        started_at=created + timedelta(hours=1) if category in ("started", "completed") else None,
        completed_at=closed if category == "completed" else None,
        cancelled_at=closed if category == "cancelled" else None,
        status_changed_at=closed if category != "backlog" else None,
        import_batch_id=import_batch(profile),
    )
    yield Row(ISSUES, {**as_issue_item(issue), CHANGED_AT: serialize_datetime(closed)})
    activity = build_activity(ws, team.team_id, issue_id, owner_id, "created").model_copy(
        update={"activity_id": seed_id(profile.name, "activity", issue_id, created), "created_at": created}
    )
    yield Row(ACTIVITY, as_item(activity, **index_attributes(activity)))
    for position in range(comment_count(profile, team.index, number)):
        at = created + timedelta(minutes=position + 1)
        long = team.index == 0 and number == 1 and position == profile.pathologies.deep_thread_comments // 2
        length = profile.pathologies.long_comment_chars if long else 200 + (number * 17 + position * 101) % 1400
        comment = build_comment(ws, issue_id, team.team_id, owner_id, text(number + position, length)).model_copy(
            update={
                "comment_id": seed_id(profile.name, "comment", f"{issue_id}:{position}", at),
                "created_at": at,
                "import_batch_id": import_batch(profile),
            }
        )
        yield Row(COMMENTS, as_comment_item(comment))
