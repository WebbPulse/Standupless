"""Resolving the parts of an issue filter that need a read beyond the issue rows.

`build_issue_filter` turns wire values into a filter without touching a table, so
it can run anywhere a filter is parsed. Some parts of a filter cannot be decided
from the row alone: a relative cycle such as `current` names a different cycle in
each team and on each day, a relation filter needs the workspace's links, and a
subscriber filter needs each named person's subscriptions, and `my_teams` needs
the viewer's team memberships, and an "Added to cycle" phase needs each cycle's
start in its team's timezone. Every
list, export, insight and share read runs the filter through here once, after it
knows which teams it fans out over, so they all agree on what a filter selects.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import TYPE_CHECKING, Any, Iterable, Mapping, Optional, Sequence

from fastapi import HTTPException, status

from app.common.customer_index import CUSTOMER_SORTS, REVENUE_SORT, CustomerIndex, load_customer_index
from app.common.cycle_added import cycle_start_instant
from app.common.cycle_schedule import RELATIVE_CYCLES, relative_cycle
from app.common.db.dynamo.planning import Cycle
from app.common.db.dynamo.team_config import Label, Status
from app.common.issue_filters import MY_TEAMS, FilterValues, IssueFilter, parse_groups
from app.common.issue_rules import TRIAGE_STATUS_ID, match_status, unknown_status_message
from app.common.team_refs import find_team
from app.common.team_time import team_timezone, teams_today

if TYPE_CHECKING:
    from app.common.api.dependencies.authz import AuthzContext
    from app.common.api.dependencies.repositories import Repositories

NO_CYCLE_MATCH = "\x00no-cycle"
"""A cycle id no issue carries, standing in for a relative cycle a team does not have.

Kept in the set rather than dropping the value, because an empty set means the
filter is absent and would select every issue instead of none.
"""

NO_TEAM_MATCH = "\x00no-team"
"""A team id no issue carries, standing in for `my_teams` when the viewer belongs to no team."""

TEAM_CYCLE_LIMIT = 500
"""The most cycles one team's read takes, far past any schedule a team keeps."""

SUBSCRIPTION_READ_CAP = 50_000
"""The most subscribed issue ids one person's read takes for a subscriber filter.

The index is keys only, so a query answers several thousand ids and only a person
following that many issues pays for more than one.
"""


TEAM_FILTER_KEYS = ("team_id_in", "team_id_not")
"""The filter keys whose values name teams, each a team id, a key prefix such as ENG, or `my_teams`."""


def unknown_team(value: str) -> HTTPException:
    """The 400 a team filter value naming no team the caller can see answers, naming the value."""
    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail={
            "error_code": "UNKNOWN_TEAM",
            "message": f"No team {value} in this workspace. Pass a team id, a team key such as ENG, or my_teams.",
            "value": value,
        },
    )


def team_filter_value(repositories: Repositories, context: AuthzContext, value: str) -> str:
    """The team id one team filter value names, refusing a value that names no team.

    `my_teams` is kept for `resolve_issue_filter` to swap out. An id is kept when
    a team holds it, seen by the caller or not, so a shared view naming a private
    team still lists for someone outside it; an id is not guessable, so that
    tells a guest nothing. A key prefix resolves only to a team the caller can
    see, so a guest cannot probe for the keys of teams outside their reach.

    Raises:
        HTTPException: A 400 `UNKNOWN_TEAM` naming the value.
    """
    if value == MY_TEAMS:
        return value
    team = find_team(repositories.teams, context.workspace_id, value)
    if team is None:
        raise unknown_team(value)
    if team.team_id != value.strip() and not context.can_see_team(team.team_id):
        raise unknown_team(value)
    return team.team_id


def _team_values(repositories: Repositories, context: AuthzContext, values: FilterValues) -> FilterValues:
    """One team set with each value resolved to the id it names."""
    return frozenset(value if value is None else team_filter_value(repositories, context, value) for value in values)


def resolve_team_filters(repositories: Repositories, context: AuthzContext, wanted: IssueFilter) -> IssueFilter:
    """The filter with every `team_id_in` and `team_id_not` value, groups included, resolved to a team id.

    A team key such as ENG is what an issue key shows and what a person or an
    agent writes, so it resolves here once, before the filter fans out, rather
    than matching no issue's team id and answering an empty list. A filter
    naming no team comes back as it went in and costs no read.

    Raises:
        HTTPException: A 400 `UNKNOWN_TEAM` for a value naming no team.
    """
    if not wanted.team_ids and not wanted.team_ids_not and not wanted.groups:
        return wanted
    return replace(
        wanted,
        team_ids=_team_values(repositories, context, wanted.team_ids),
        team_ids_not=_team_values(repositories, context, wanted.team_ids_not),
        groups=tuple(resolve_team_filters(repositories, context, group) for group in wanted.groups),
    )


def resolve_stored_team_filters(
    repositories: Repositories, context: AuthzContext, stored: Mapping[str, Any]
) -> dict[str, Any]:
    """A saved filter with each team value, groups included, stored as the team id it names.

    A view stores ids rather than keys, so renaming a team's key leaves its
    views listing the same team.

    Raises:
        HTTPException: A 400 `UNKNOWN_TEAM` for a value naming no team.
    """
    resolved = dict(stored)
    for name in TEAM_FILTER_KEYS:
        raw = resolved.get(name)
        if raw is None:
            continue
        items = [raw] if isinstance(raw, str) else list(raw)
        resolved[name] = [
            team_filter_value(repositories, context, str(item).strip()) for item in items if str(item).strip()
        ]
    if resolved.get("groups"):
        resolved["groups"] = [
            resolve_stored_team_filters(repositories, context, group) for group in parse_groups(resolved["groups"])
        ]
    return resolved


def unknown_cycle(value: str) -> HTTPException:
    """The 400 a cycle value naming no cycle of the teams answers, naming the value."""
    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail={
            "error_code": "UNKNOWN_CYCLE",
            "message": f"Unknown cycle_id {value}. Use a cycle id, none, {', '.join(RELATIVE_CYCLES)}.",
            "value": value,
        },
    )


def _resolve_cycles(values: FilterValues, by_team: dict[str, list[Cycle]], days: Mapping[str, date]) -> FilterValues:
    """One cycle set with relative values expanded per team, each on its own today, and every id checked."""
    known = {cycle.cycle_id for cycles in by_team.values() for cycle in cycles}
    resolved: set[Optional[str]] = set()
    for value in values:
        if value is None:
            resolved.add(None)
        elif value in RELATIVE_CYCLES:
            hits = {
                cycle.cycle_id
                for team, cycles in by_team.items()
                if (cycle := relative_cycle(cycles, value, days[team])) is not None
            }
            resolved.update(hits or {NO_CYCLE_MATCH})
        elif value in known:
            resolved.add(value)
        else:
            raise unknown_cycle(value)
    return frozenset(resolved)


def unknown_status(
    repositories: Repositories, workspace_id: str, teams: Sequence[str], statuses: Sequence[Status], value: str
) -> HTTPException:
    """The 400 a status value naming no status of the teams, or more than one, answers, listing the statuses.

    One team's refusal is the one its writes give, closest name included. A name
    two teams' statuses share under different ids names neither, so it is refused
    with each candidate's id rather than guessing.
    """
    folded = value.casefold()
    named = {row.status_id: row for row in statuses if row.name.casefold() == folded}
    if named:
        listed = ", ".join(f"{row.name} ({row.status_id})" for row in named.values())
        message = f"Status {value} names more than one status: {listed}. Use one of their ids."
    elif len(teams) == 1:
        message = unknown_status_message(repositories, workspace_id, teams[0], value)
    else:
        unique = {row.status_id: row for row in statuses if not row.hidden}
        ordered = sorted(unique.values(), key=lambda row: (row.name.casefold(), row.status_id))
        listed = ", ".join(f"{row.name} ({row.status_id})" for row in ordered) or "none"
        message = f"No such status: {value}. These teams' statuses are: {listed}."
    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail={"error_code": "UNKNOWN_STATUS", "message": message, "value": value},
    )


def _status_id(value: str, statuses: Sequence[Status]) -> Optional[str]:
    """The one status id a filter value names among `statuses`, or `None` when it names none or several.

    An id names itself, `triage` in any case is the synthetic triage status, and
    otherwise the value resolves as a write's status does: a name in any case and
    under the US or UK spelling, then a category name its one visible status carries.
    """
    if any(row.status_id == value for row in statuses):
        return value
    if value.casefold() == TRIAGE_STATUS_ID:
        return TRIAGE_STATUS_ID
    found = match_status(statuses, value)
    return found.status_id if found is not None else None


def _resolve_statuses(values: FilterValues, statuses: Sequence[Status]) -> FilterValues:
    """One status set with each name swapped for its id, a value naming no one status kept as given."""
    return frozenset(value if value is None else (_status_id(value, statuses) or value) for value in values)


def _unresolved_status(values: FilterValues, statuses: Sequence[Status]) -> Optional[str]:
    """The first value of a status set that names no one status, in a stable order, or `None`."""
    for value in sorted(item for item in values if item is not None):
        if _status_id(value, statuses) is None:
            return value
    return None


def _check_statuses(
    repositories: Repositories, workspace_id: str, teams: Sequence[str], statuses: Sequence[Status], wanted: IssueFilter
) -> None:
    """Refuse a filter, groups included, whose status values do not each name one status of the teams."""
    for values in (wanted.status_ids, wanted.status_ids_not):
        value = _unresolved_status(values, statuses)
        if value is not None:
            raise unknown_status(repositories, workspace_id, teams, statuses, value)
    for group in wanted.groups:
        _check_statuses(repositories, workspace_id, teams, statuses, group)


CHOICES_LISTED = 50
"""The most choices a refusal of an unknown label, project, milestone or person lists before counting the rest."""


@dataclass(frozen=True)
class Choice:
    """One row a filter value may name: its id, the names that reach it and how a refusal lists it.

    Attributes:
        choice_id: The id the filter compares against the issue.
        names: Every name that resolves to the row, compared case-insensitively.
        shown: How a refusal lists the row.
        listed: Whether a refusal lists the row, false for hidden labels and former members.
    """

    choice_id: str
    names: tuple[str, ...]
    shown: str
    listed: bool = True


@dataclass(frozen=True)
class Catalog:
    """The rows one kind of filter value may name among the teams a read fans out over.

    Attributes:
        noun: The kind of row, as a refusal names it.
        parameter: The wire name of the filter, as a refusal names it.
        error_code: The `error_code` a refusal answers.
        choices: Every row a value may name.
        children: For a label group, the ids of its labels, which a filter on the group also matches.
    """

    noun: str
    parameter: str
    error_code: str
    choices: tuple[Choice, ...]
    children: Mapping[str, frozenset[str]] = field(default_factory=dict)

    def named(self, value: str) -> frozenset[str]:
        """The ids `value` names: itself when it is an id, else every row carrying it as a name, in any case.

        Args:
            value: One filter value as the caller sent it.

        Returns:
            The ids it names, empty when it names none.
        """
        if any(choice.choice_id == value for choice in self.choices):
            return frozenset({value})
        folded = value.strip().casefold()
        return frozenset(
            choice.choice_id for choice in self.choices if any(name.casefold() == folded for name in choice.names)
        )

    def resolve(self, values: FilterValues, *, expand: bool) -> FilterValues:
        """One filter set with each name swapped for its id, a value naming no one row kept as given.

        Args:
            values: The filter set to resolve.
            expand: Whether a label group also brings in its labels.

        Returns:
            The resolved set.
        """
        resolved: set[Optional[str]] = set()
        for value in values:
            if value is None:
                resolved.add(None)
                continue
            named = self.named(value)
            chosen = next(iter(named)) if len(named) == 1 else value
            resolved.add(chosen)
            if expand:
                resolved.update(self.children.get(chosen, frozenset()))
        return frozenset(resolved)

    def check(self, values: FilterValues) -> None:
        """Refuse the first value, in a stable order, that names no row or more than one.

        Args:
            values: The filter set to check.

        Raises:
            HTTPException: A 400 naming the value and listing the rows it may name.
        """
        for value in sorted(item for item in values if item is not None):
            named = self.named(value)
            if len(named) != 1:
                raise self.refusal(value, named)

    def refusal(self, value: str, named: frozenset[str]) -> HTTPException:
        """The 400 a value naming no row, or several, answers.

        Args:
            value: The value refused.
            named: The ids it names, two or more when the name is ambiguous.

        Returns:
            The exception to raise.
        """
        if named:
            listed = ", ".join(choice.shown for choice in self.choices if choice.choice_id in named)
            message = (
                f"{self.noun.capitalize()} {value} names more than one {self.noun}: {listed}. Use one of their ids."
            )
        else:
            shown = sorted(
                {choice.shown for choice in self.choices if choice.listed}, key=lambda text: (text.casefold(), text)
            )
            listed = ", ".join(shown[:CHOICES_LISTED]) or "none"
            if len(shown) > CHOICES_LISTED:
                listed = f"{listed} and {len(shown) - CHOICES_LISTED} more"
            message = f"No such {self.noun} for {self.parameter}: {value}. The choices are: {listed}."
        return HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error_code": self.error_code, "message": message, "value": value},
        )


@dataclass(frozen=True)
class Catalogs:
    """The label, project, milestone and people catalogs one filter needs, each read once for every group.

    Attributes:
        labels: The teams' labels, or `None` when no label value needs one.
        projects: The teams' projects, or `None` when no project value needs one.
        milestones: The milestones of the teams' projects, or `None` when no milestone value needs one.
        people: The workspace's members, or `None` when no person value needs one.
    """

    labels: Optional[Catalog] = None
    projects: Optional[Catalog] = None
    milestones: Optional[Catalog] = None
    people: Optional[Catalog] = None

    def check(self, wanted: IssueFilter) -> None:
        """Refuse a filter, groups included, holding a value that names no one row of its kind.

        Args:
            wanted: The filter to check.

        Raises:
            HTTPException: A 400 naming the first such value and listing its choices.
        """
        for catalog, values in self._fields(wanted):
            catalog.check(values)
        for group in wanted.groups:
            self.check(group)

    def _fields(self, wanted: IssueFilter) -> list[tuple[Catalog, FilterValues]]:
        """Each filter set of `wanted` paired with the catalog it is read against, for the catalogs read."""
        pairs: list[tuple[Catalog, FilterValues]] = []
        if self.labels is not None:
            pairs += [(self.labels, wanted.label_ids), (self.labels, wanted.label_ids_not)]
            pairs.append((self.labels, wanted.label_ids_all))
        if self.projects is not None:
            pairs += [(self.projects, wanted.project_ids), (self.projects, wanted.project_ids_not)]
        if self.milestones is not None:
            pairs += [
                (self.milestones, wanted.project_milestone_ids),
                (self.milestones, wanted.project_milestone_ids_not),
            ]
        if self.people is not None:
            people = self.people
            pairs += [(people, wanted.assignee_ids), (people, wanted.assignee_ids_not)]
            pairs += [(people, wanted.delegate_ids), (people, wanted.delegate_ids_not)]
            pairs += [(people, wanted.creator_ids), (people, wanted.creator_ids_not)]
        return pairs

    def apply(self, wanted: IssueFilter) -> IssueFilter:
        """One filter, not its groups, with every name of a catalog read swapped for its id.

        A label group on `label_id` or `label_id_not` also brings in its labels, so
        the group matches an issue carrying any of them. `label_id_all` keeps the
        group's own id, since every label of an exclusive group is never held at once.

        Args:
            wanted: The filter to resolve.

        Returns:
            The resolved filter.
        """
        labels, projects, milestones, people = self.labels, self.projects, self.milestones, self.people
        if labels is not None:
            wanted = replace(
                wanted,
                label_ids=labels.resolve(wanted.label_ids, expand=True),
                label_ids_not=labels.resolve(wanted.label_ids_not, expand=True),
                label_ids_all=labels.resolve(wanted.label_ids_all, expand=False),
            )
        if projects is not None:
            wanted = replace(
                wanted,
                project_ids=projects.resolve(wanted.project_ids, expand=False),
                project_ids_not=projects.resolve(wanted.project_ids_not, expand=False),
            )
        if milestones is not None:
            wanted = replace(
                wanted,
                project_milestone_ids=milestones.resolve(wanted.project_milestone_ids, expand=False),
                project_milestone_ids_not=milestones.resolve(wanted.project_milestone_ids_not, expand=False),
            )
        if people is not None:
            wanted = replace(
                wanted,
                assignee_ids=people.resolve(wanted.assignee_ids, expand=False),
                assignee_ids_not=people.resolve(wanted.assignee_ids_not, expand=False),
                delegate_ids=people.resolve(wanted.delegate_ids, expand=False),
                delegate_ids_not=people.resolve(wanted.delegate_ids_not, expand=False),
                creator_ids=people.resolve(wanted.creator_ids, expand=False),
                creator_ids_not=people.resolve(wanted.creator_ids_not, expand=False),
            )
        return wanted


def label_catalog(repositories: Repositories, workspace_id: str, teams: Sequence[str]) -> Catalog:
    """The labels of `teams`, workspace and inherited labels included, each label group with its labels.

    Args:
        repositories: The repositories to read through.
        workspace_id: The workspace read.
        teams: The teams the read fans out over.

    Returns:
        The catalog, a hidden label named but not listed.
    """
    rows: dict[str, Label] = {}
    for team in teams:
        for row in repositories.team_config.list_labels(workspace_id, team):
            rows.setdefault(row.label_id, row)
    children: dict[str, set[str]] = {}
    for row in rows.values():
        if row.parent_id is not None:
            children.setdefault(row.parent_id, set()).add(row.label_id)
    return Catalog(
        noun="label",
        parameter="label_id",
        error_code="UNKNOWN_LABEL",
        choices=tuple(
            Choice(row.label_id, (row.name,), f"{row.name} ({row.label_id})", listed=not row.hidden)
            for row in rows.values()
        ),
        children={group: frozenset(ids) for group, ids in children.items()},
    )


def project_catalogs(
    repositories: Repositories, workspace_id: str, teams: Sequence[str], *, milestones: bool
) -> tuple[Catalog, Optional[Catalog]]:
    """The projects any of `teams` is on, and when asked the milestones of those projects.

    A milestone is shown with its project, since two projects often hold a
    milestone of the same name.

    Args:
        repositories: The repositories to read through.
        workspace_id: The workspace read.
        teams: The teams the read fans out over.
        milestones: Whether to read the milestones too.

    Returns:
        The project catalog and the milestone catalog, `None` when not asked.
    """
    wanted = set(teams)
    projects = {
        row.project_id: row
        for row in repositories.planning.list_projects(workspace_id)
        if wanted.intersection(row.team_ids)
    }
    project_catalog = Catalog(
        noun="project",
        parameter="project_id",
        error_code="UNKNOWN_PROJECT",
        choices=tuple(
            Choice(row.project_id, (row.name,), f"{row.name} ({row.project_id})") for row in projects.values()
        ),
    )
    if not milestones:
        return project_catalog, None
    milestone_catalog = Catalog(
        noun="milestone",
        parameter="project_milestone_id",
        error_code="UNKNOWN_MILESTONE",
        choices=tuple(
            Choice(row.milestone_id, (row.name,), f"{row.name} in {projects[row.project_id].name} ({row.milestone_id})")
            for row in repositories.planning.list_workspace_milestones(workspace_id)
            if row.project_id in projects
        ),
    )
    return project_catalog, milestone_catalog


def people_catalog(
    repositories: Repositories, workspace_id: str, values: frozenset[str], viewer_id: Optional[str]
) -> Catalog:
    """The workspace's members, each reachable by id, email, display name or full name.

    A value that is the id of a user outside the membership, such as a former
    member whose issues still carry them, names that user without being listed,
    and so does the viewer.

    Args:
        repositories: The repositories to read through.
        workspace_id: The workspace read.
        values: The person values the filter holds, other than the viewer.
        viewer_id: The person reading, who always names themself.

    Returns:
        The catalog.
    """
    members = [row.user_id for row in repositories.memberships.list_members(workspace_id)]
    users = repositories.users.get_many(members) if members else {}
    choices: list[Choice] = []
    for user_id in members:
        user = users.get(user_id)
        if user is None:
            choices.append(Choice(user_id, (), user_id))
            continue
        names = tuple(name for name in (user.email, user.display_name, user.full_name) if name)
        shown = f"{user.display_name or user.full_name or user.email} <{user.email}> ({user_id})"
        choices.append(Choice(user_id, names, shown))
    known = set(members)
    others = {value for value in values if value not in known and "@" not in value}
    if viewer_id is not None and viewer_id not in known:
        choices.append(Choice(viewer_id, (), viewer_id, listed=False))
    for value in sorted(others):
        if value != viewer_id and repositories.users.get(value) is not None:
            choices.append(Choice(value, (), value, listed=False))
    return Catalog(
        noun="person", parameter="assignee_id or creator_id", error_code="UNKNOWN_USER", choices=tuple(choices)
    )


def read_catalogs(
    repositories: Repositories, workspace_id: str, teams: Sequence[str], wanted: IssueFilter
) -> Optional[Catalogs]:
    """The catalogs `wanted` needs for its label, project, milestone and person values, or `None` for none.

    Args:
        repositories: The repositories to read through.
        workspace_id: The workspace read.
        teams: The teams the read fans out over.
        wanted: The filter whose values are resolved.

    Returns:
        The catalogs read, or `None` when the filter names no such value.
    """
    people_values = wanted.people_values
    needs_projects, needs_milestones = wanted.needs_projects, wanted.needs_milestones
    if not (wanted.needs_labels or needs_projects or needs_milestones or people_values):
        return None
    labels = label_catalog(repositories, workspace_id, teams) if wanted.needs_labels else None
    projects: Optional[Catalog] = None
    milestones: Optional[Catalog] = None
    if needs_projects or needs_milestones:
        read, milestones = project_catalogs(repositories, workspace_id, teams, milestones=needs_milestones)
        projects = read if needs_projects else None
    people = people_catalog(repositories, workspace_id, people_values, wanted.viewer_id) if people_values else None
    return Catalogs(labels=labels, projects=projects, milestones=milestones, people=people)


def cycle_starts(
    repositories: Repositories, workspace_id: str, by_team: Mapping[str, list[Cycle]]
) -> dict[str, datetime]:
    """Each cycle's start instant, midnight of its start date in its team's timezone, keyed by cycle id."""
    starts: dict[str, datetime] = {}
    for team, cycles in by_team.items():
        zone = team_timezone(repositories, workspace_id, team)
        for cycle in cycles:
            start = cycle_start_instant(cycle.start_date, zone)
            if start is not None:
                starts[cycle.cycle_id] = start
    return starts


def _resolve_teams(values: FilterValues, mine: frozenset[str], *, keep: bool) -> FilterValues:
    """One team set with `my_teams` swapped for the viewer's teams; a kept set that empties matches nothing."""
    if MY_TEAMS not in values:
        return values
    resolved = (values - {MY_TEAMS}) | mine
    if keep and not resolved:
        return frozenset({NO_TEAM_MATCH})
    return resolved


def viewer_team_ids(repositories: Repositories, workspace_id: str, viewer_id: Optional[str]) -> frozenset[str]:
    """The teams one person holds an explicit membership of, empty for no person."""
    if not viewer_id:
        return frozenset()
    rows = repositories.memberships.list_team_memberships_for_user(workspace_id, viewer_id)
    return frozenset(row.team_id for row in rows if row.team_id is not None)


def resolve_issue_filter(
    repositories: Repositories,
    workspace_id: str,
    teams: Iterable[str],
    wanted: IssueFilter,
    *,
    today: Optional[date] = None,
    sort: Optional[str] = None,
    check_names: bool = True,
) -> IssueFilter:
    """The filter with relative cycles, names and `my_teams` resolved and every index it needs attached.

    The link, subscription, customer and release indexes are each read only when
    the filter or its groups ask for them.

    The customer index is read when the filter names a customer or `sort` orders
    by customer requests, so a list sorting that way finds the counts on the
    filter it already carries. A condition on a customer's status, tier, revenue
    or size reads the customers in that same query, so any number of customer
    conditions, groups included, costs one planning query.

    An "Added to cycle" phase reads the same cycles and attaches each one's start,
    so an issue is judged against the cycle it sits in.

    A relative cycle is read on each team's own today, in its timezone, unless
    `today` pins one day for every team.

    A cycle value that is neither `none`, a relative cycle nor a cycle of one of
    `teams` is refused with a 400 naming it, rather than quietly matching nothing.
    A status value may be a status id or a status name, in any case; a name
    resolves to the one status id it names among `teams`. A value naming no status
    of `teams`, or a name that two of them hold under different ids, is refused
    with a 400 listing the statuses.

    Label, project and milestone values resolve the same way among `teams`, and
    assignee and creator values among the workspace's members by id, email,
    display name or full name. A label group also matches the labels in it. A
    value naming none of them, or a name more than one carries, is refused with a
    400 listing the choices: UNKNOWN_LABEL, UNKNOWN_PROJECT, UNKNOWN_MILESTONE or
    UNKNOWN_USER.

    With `check_names` false, as for a matcher reading a subset of a saved view's
    teams, no name is refused and an unresolved value passes through.
    Groups are resolved with the same reads, taken once for the whole filter. A
    filter needing no read comes back as it went in, so the common path costs
    nothing.
    """
    people = wanted.subscribers
    needs_customers = wanted.needs_customers or sort in CUSTOMER_SORTS
    needs_memberships = wanted.needs_memberships
    needs_releases = wanted.needs_releases
    needs_starts = wanted.needs_cycle_starts
    if not (
        wanted.needs_cycles
        or wanted.needs_statuses
        or needs_starts
        or wanted.needs_relations
        or people
        or needs_customers
        or needs_memberships
        or needs_releases
        or wanted.needs_labels
        or wanted.needs_projects
        or wanted.needs_milestones
        or wanted.people_values
    ):
        return wanted
    mine = viewer_team_ids(repositories, workspace_id, wanted.viewer_id) if needs_memberships else None
    statuses: Optional[list[Status]] = None
    if wanted.needs_statuses:
        listed = list(dict.fromkeys(teams))
        statuses = [row for team in listed for row in repositories.team_config.list_statuses(workspace_id, team)]
        if check_names:
            _check_statuses(repositories, workspace_id, listed, statuses, wanted)
    catalogs = read_catalogs(repositories, workspace_id, list(dict.fromkeys(teams)), wanted)
    if catalogs is not None and check_names:
        catalogs.check(wanted)
    by_team: Optional[dict[str, list[Cycle]]] = None
    days: dict[str, date] = {}
    starts: Optional[dict[str, datetime]] = None
    if wanted.needs_cycles or needs_starts:
        read: dict[str, list[Cycle]] = {}
        for team in dict.fromkeys(teams):
            rows, _ = repositories.planning.list_cycles(workspace_id, team, limit=TEAM_CYCLE_LIMIT)
            read[team] = rows
        if wanted.needs_cycles:
            by_team = read
            days = (
                {team: today for team in read} if today is not None else teams_today(repositories, workspace_id, read)
            )
        if needs_starts:
            starts = cycle_starts(repositories, workspace_id, read)
    relation_ids = repositories.relations.issue_ids_by_type(workspace_id) if wanted.needs_relations else None
    subscribed: Optional[dict[str, frozenset[str]]] = None
    if people:
        subscribed = {
            person: frozenset(
                repositories.subscriptions.issue_ids_for_user(workspace_id, person, max_items=SUBSCRIPTION_READ_CAP)
            )
            for person in sorted(people)
        }
    customers: Optional[CustomerIndex] = None
    if needs_customers:
        customers = load_customer_index(
            repositories,
            workspace_id,
            with_revenue=sort == REVENUE_SORT,
            with_profiles=wanted.needs_customer_profiles,
        )
    releases = repositories.releases.release_ids_by_issue(workspace_id) if needs_releases else None
    return _attach(
        wanted, by_team, days, relation_ids, subscribed, customers, mine, releases, starts, statuses, catalogs
    )


def _attach(
    wanted: IssueFilter,
    by_team: Optional[dict[str, list[Cycle]]],
    days: Mapping[str, date],
    relation_ids: Optional[Mapping[str, frozenset[str]]],
    subscribed: Optional[Mapping[str, frozenset[str]]],
    customers: Optional[CustomerIndex] = None,
    mine: Optional[frozenset[str]] = None,
    releases: Optional[Mapping[str, frozenset[str]]] = None,
    starts: Optional[Mapping[str, datetime]] = None,
    statuses: Optional[Sequence[Status]] = None,
    catalogs: Optional[Catalogs] = None,
) -> IssueFilter:
    """One filter and each of its groups with the reads `resolve_issue_filter` took applied."""
    if catalogs is not None:
        wanted = catalogs.apply(wanted)
    status_ids, status_ids_not = wanted.status_ids, wanted.status_ids_not
    if statuses is not None:
        status_ids = _resolve_statuses(status_ids, statuses)
        status_ids_not = _resolve_statuses(status_ids_not, statuses)
    cycle_ids, cycle_ids_not = wanted.cycle_ids, wanted.cycle_ids_not
    if by_team is not None:
        cycle_ids = _resolve_cycles(cycle_ids, by_team, days)
        cycle_ids_not = _resolve_cycles(cycle_ids_not, by_team, days)
    team_ids, team_ids_not = wanted.team_ids, wanted.team_ids_not
    if mine is not None:
        team_ids = _resolve_teams(team_ids, mine, keep=True)
        team_ids_not = _resolve_teams(team_ids_not, mine, keep=False)
    return replace(
        wanted,
        team_ids=team_ids,
        team_ids_not=team_ids_not,
        status_ids=status_ids,
        status_ids_not=status_ids_not,
        cycle_ids=cycle_ids,
        cycle_ids_not=cycle_ids_not,
        relation_ids=relation_ids if relation_ids is not None else wanted.relation_ids,
        subscribed_issue_ids=subscribed if subscribed is not None else wanted.subscribed_issue_ids,
        customer_index=customers if customers is not None else wanted.customer_index,
        release_index=releases if releases is not None else wanted.release_index,
        cycle_starts=starts if starts is not None else wanted.cycle_starts,
        groups=tuple(
            _attach(
                group, by_team, days, relation_ids, subscribed, customers, mine, releases, starts, statuses, catalogs
            )
            for group in wanted.groups
        ),
    )
