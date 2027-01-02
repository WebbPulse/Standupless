"""Project list, create, patch, archive and delete, shared by the project routes and the MCP tools.

Held in `common` because the integrations image may not import another domain's
code, and a project an agent creates or edits must pass the same team, lead and
date rules a person's does.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional, get_args

from fastapi import HTTPException, status
from webbpulse.dynamodb import ConditionFailed, encode_start_key

from app.common import project_activity, pulse
from app.common.api.dependencies.authz import AuthzContext, require_scopes_present
from app.common.api.dependencies.repositories import Repositories
from app.common.api.pagination import decode_offset_cursor, digest_scope, encode_offset_cursor, resume_key
from app.common.api.schemas.planning import (
    ProjectCreate,
    ProjectMilestoneMarkerRead,
    ProjectOpenIssues,
    ProjectRead,
    ProjectSortField,
    ProjectUpdate,
)
from app.common.body_versions import body_changed, body_condition, is_stale
from app.common.customer_index import (
    CUSTOMER_SORTS,
    IMPORTANT_SORT,
    REVENUE_SORT,
    CustomerIndex,
    customer_match,
    load_customer_index,
    require_customer_list_reader,
)
from app.common.date_resolution import DateEdge, settle_date_fields, stored_resolution
from app.common.db.dynamo.base import utc_now
from app.common.db.dynamo.issues import Issue
from app.common.db.dynamo.planning import (
    PROJECT_INDEX_KEY_ATTRIBUTES,
    PROJECT_ORDER_ATTRIBUTE,
    Project,
    ProjectStatusRow,
    new_planning_id,
    normalise_project_status,
    project_key,
    project_order,
)
from app.common.db.dynamo.workspaces import WorkspaceFeature
from app.common.description_editor_writes import stamp_editor
from app.common.initiative_writes import require_initiative_access, require_initiative_target
from app.common.issue_rules import COMPLETED_CATEGORIES, require_team_member
from app.common.issue_writes import apply_patch, store_patch
from app.common.order_keys import order_key_first
from app.common.planning_rules import (
    check_project_dates,
    load_readable_project,
    not_found,
    require_project_admin,
    require_project_editor,
    require_team_changes,
    require_team_reader,
    require_workspace_member,
    unprocessable,
    visible_project_teams,
    visible_team_ids,
)
from app.common.project_cadence import workspace_interval
from app.common.project_filters import ProjectPropertyFilter
from app.common.project_labels import label_match, label_scope, label_values, require_project_labels
from app.common.project_link_writes import with_links
from app.common.project_relations import Dependencies, dependency_map, fill_one, with_dependencies
from app.common.project_statuses import (
    choose_project_status,
    project_in_filter,
    status_filter_match,
    workspace_project_statuses,
)
from app.common.project_templates import add_template_rows, fill_project, find_project_template
from app.common.relation_effects import cancelled_status, categories_for
from app.common.sub_teams import listed_teams
from app.common.workspace_features import refuse_if_disabled

NOT_NULLABLE = (
    "name",
    "status",
    "status_id",
    "team_ids",
    "priority",
    "member_ids",
    "label_ids",
    "sort_order",
)
"""Patch fields that may be omitted but never cleared, because every project has one."""

CLOSED_STATUSES = frozenset({"completed", "canceled"})
"""The project statuses that close a project, after which its open issues are asked about."""


def requested_initiatives(initiative_ids: Optional[list[str]], initiative_id: Optional[str]) -> list[str]:
    """The initiative set a create or patch asks for: the list when sent, else the single value as a set of one."""
    if initiative_ids is not None:
        return list(dict.fromkeys(value for value in initiative_ids if value))
    return [initiative_id] if initiative_id else []


def merged_team_ids(project: Project, visible: list[str], requested: list[str]) -> tuple[list[str], list[str]]:
    """The project's team list after a patch, and the teams the patch changes.

    `requested` replaces only the teams the caller can see; the ones they cannot
    are carried over untouched, so a guest's edit never removes a team it was
    never shown. A requested team already on the project, seen or not, is not a
    change.
    """
    hidden = [team_id for team_id in project.team_ids if team_id not in visible]
    added = [team_id for team_id in requested if team_id not in project.team_ids]
    removed = [team_id for team_id in visible if team_id not in requested]
    merged = list(requested) + [team_id for team_id in hidden if team_id not in requested]
    return merged, added + removed


def milestone_markers(
    repositories: Repositories, workspace_id: str, project_ids: set[str]
) -> dict[str, list[ProjectMilestoneMarkerRead]]:
    """The dated milestones of each listed project, earliest first, read under each project's own key.

    Undated milestones are left out, since the timeline has nowhere to mark them.
    The reads grow with the listed projects at most, not with the workspace.
    """
    markers: dict[str, list[ProjectMilestoneMarkerRead]] = {}
    for project_id, milestones in repositories.planning.list_milestones_of_projects(workspace_id, project_ids).items():
        rows = [ProjectMilestoneMarkerRead.from_row(milestone) for milestone in milestones if milestone.target_date]
        if rows:
            markers[project_id] = sorted(rows, key=lambda marker: (marker.target_date, marker.milestone_id))
    return markers


PROJECT_DEFAULT_SORT = "target_asc"
"""The projects list's own order: by target date, undated last."""

PROJECT_SORTS: frozenset[str] = frozenset(get_args(ProjectSortField))
"""Every order the projects list takes."""


def customer_values(raw: Optional[list[str]]) -> frozenset[Optional[str]]:
    """Customer filter values as a set, `none` standing for no customer request."""
    values: set[Optional[str]] = set()
    for item in raw or []:
        value = str(item).strip()
        if value:
            values.add(None if value == "none" else value)
    return frozenset(values)


def customer_scope(values: frozenset[Optional[str]]) -> str:
    """One customer filter set spelled stably for a cursor scope."""
    return ",".join(sorted("none" if value is None else value for value in values))


def list_projects(
    repositories: Repositories,
    context: AuthzContext,
    *,
    team_id: Optional[str],
    status_filter: Optional[str],
    cursor: Optional[str],
    limit: int,
    initiative_id: Optional[str] = None,
    include_sub_teams: bool = False,
    is_blocked: Optional[bool] = None,
    is_blocking: Optional[bool] = None,
    customer_id: Optional[list[str]] = None,
    customer_id_not: Optional[list[str]] = None,
    sort: Optional[str] = None,
    label_id: Optional[list[str]] = None,
    include_archived: bool = False,
    properties: Optional[ProjectPropertyFilter] = None,
    ids: Optional[list[str]] = None,
    name_query: Optional[str] = None,
) -> tuple[list[ProjectRead], Optional[str]]:
    """One page of the workspace's projects the caller can see, and the next cursor.

    A project is listed when the caller can see at least one of its teams, and
    `team_id` narrows to the projects that team is on and `initiative_id` to the
    ones in that initiative, which a guest may not filter by. The rows are filtered
    and paged over the filtered order, so a page is never left short by projects
    the caller cannot see. `include_sub_teams` widens `team_id` to the team and
    its sub-teams the caller may read, as the issue list does. `is_blocked` keeps
    the projects an open visible blocker holds up, or with false the rest, and
    `is_blocking` the open projects that hold a visible project up, or with false
    the rest, the same reading as the list's blocked and blocking flags.

    `customer_id` keeps the projects one of the named customers asked for and
    `customer_id_not` drops them, `none` standing for no request and `important`
    for any important one. `sort` set to `customer_requests_desc`,
    `customer_important_desc` or `customer_revenue_desc` orders by request count,
    important request count or the asking customers' summed revenue, highest
    first, target date breaking ties. Each reads the workspace's requests once and
    fills `customer_request_count` and `customer_important_count`,
    and neither is open to a guest. `label_id` keeps the projects carrying any of
    the named project labels, `none` standing for a project with no label.
    Archived projects are left out unless `include_archived` is set, as Linear
    hides them from its lists, though they still count as blockers.
    `status_filter` names a project status, a team's included, or a category to keep
    every status in it, the legacy `done` included. `properties` holds the
    health, priority, member, date and update age filters, update age measured
    back from now. `name_query` keeps the projects whose name contains it, case
    ignored, so a picker finds any project without reading them all.

    `ids` instead answers the named projects the caller can see, at most
    `MAX_BY_ID_READ` of them, archived ones included, in the order named and
    with no next cursor. It is one batched read by key, for resolving the
    projects a page of issues points at. The row filters still apply, but a
    cursor, a customer filter or sort, or a dependency filter is refused with it,
    since those order or narrow a list rather than a set of named rows.

    Once the project order index is whole, a page reads only what it answers: the
    order index for the default list, and with a customer or dependency filter the
    workspace's requests or dependencies plus the projects they name, or the order
    index with those filters applied row by row. A customer sort orders the whole
    list by request counts, and before the index backfill there is no index to
    page, so either reads every project and pages by offset.
    """
    statuses = workspace_project_statuses(repositories, context.workspace_id) if status_filter is not None else []
    wanted_status = None if status_filter is None else status_filter_match(statuses, status_filter)
    wanted_teams: set[str] | None = None
    if team_id is not None:
        require_team_reader(repositories, context, team_id)
        wanted_teams = set(listed_teams(repositories, context, team_id, include_sub_teams=include_sub_teams))
    if initiative_id is not None:
        require_initiative_access(context)
    if sort is not None and sort not in PROJECT_SORTS:
        raise unprocessable(f"Unknown project sort: {sort}")
    wanted_ids = _wanted_ids(ids, cursor, sort, customer_id, customer_id_not, is_blocked, is_blocking)
    needle = name_query.strip().casefold() if name_query is not None else ""
    wanted_customers = customer_values(customer_id)
    wanted_labels = label_values(label_id)
    unwanted_customers = customer_values(customer_id_not)
    filtered = bool(wanted_customers or unwanted_customers)
    require_customer_list_reader(context, filtered, sort)
    index: Optional[CustomerIndex] = None
    if filtered or sort in CUSTOMER_SORTS:
        index = load_customer_index(repositories, context.workspace_id, with_revenue=sort == REVENUE_SORT)

    listed = _ProjectFilter(
        visible=set(visible_team_ids(repositories, context)),
        wanted_teams=wanted_teams,
        statuses=statuses,
        wanted_status=wanted_status,
        initiative_id=initiative_id,
        wanted_labels=wanted_labels,
        properties=properties if properties is not None and properties.active else None,
        include_archived=include_archived or wanted_ids is not None,
        now=utc_now(),
        name_query=needle or None,
    )
    default_days = workspace_interval(repositories.workspaces, context.workspace_id)
    if wanted_ids is not None:
        return _projects_by_id(repositories, context, listed, default_days, wanted_ids), None
    narrowed = f"{team_id}:subs" if include_sub_teams and team_id is not None else team_id or "all"
    customers = f"{customer_scope(wanted_customers)}!{customer_scope(unwanted_customers)}"
    scope = (
        f"projects:{context.workspace_id}:{narrowed}:{':'.join(wanted_status) if wanted_status else 'all'}"
        f":{initiative_id or 'all'}"
        f":{customers}:{sort or PROJECT_DEFAULT_SORT}"
    )
    if wanted_labels:
        scope = f"{scope}:labels={label_scope(wanted_labels)}"
    if listed.properties is not None:
        scope = f"{scope}:{listed.properties.scope()}"
    if include_archived:
        scope = f"{scope}:archived"
    if listed.name_query is not None:
        scope = f"{scope}:q={listed.name_query}"
    if is_blocked is not None or is_blocking is not None:
        scope = f"{scope}:{_flag_scope(is_blocked)}{_flag_scope(is_blocking)}"
    if sort not in CUSTOMER_SORTS and repositories.planning.project_order_ready():
        keyed_scope = digest_scope(f"keyed:{scope}")
        if index is None and is_blocked is None and is_blocking is None:
            return _keyed_project_page(repositories, context, listed, default_days, cursor, limit, keyed_scope)
        narrowing = _Narrowing(
            listed=listed,
            index=index,
            wanted_customers=wanted_customers,
            unwanted_customers=unwanted_customers,
            is_blocked=is_blocked,
            is_blocking=is_blocking,
            dependencies=_dependency_state(repositories, context.workspace_id, listed.visible)
            if is_blocked is not None or is_blocking is not None
            else None,
        )
        return _narrowed_project_page(repositories, context, narrowing, default_days, cursor, limit, keyed_scope)

    bodies: list[ProjectRead] = []
    readable: set[str] = set()
    closed: set[str] = set()
    for row in repositories.planning.list_projects(context.workspace_id):
        teams = visible_project_teams(row, listed.visible)
        if not teams:
            continue
        readable.add(row.project_id)
        if normalise_project_status(row.status) in CLOSED_STATUSES:
            closed.add(row.project_id)
        if not listed.keeps(row, teams):
            continue
        if index is not None and not customer_match(
            wanted_customers,
            unwanted_customers,
            index.customer_ids("project", row.project_id),
            index.important_count("project", row.project_id),
        ):
            continue
        body = ProjectRead.from_row(row, teams, default_interval_days=default_days)
        if index is not None:
            body.customer_request_count = index.request_count("project", row.project_id)
            body.customer_important_count = index.important_count("project", row.project_id)
            if sort == REVENUE_SORT:
                body.customer_revenue = index.revenue_of("project", row.project_id)
        bodies.append(body)
    if sort == "customer_requests_desc":
        bodies.sort(key=lambda body: -(body.customer_request_count or 0))
    elif sort == IMPORTANT_SORT:
        bodies.sort(key=lambda body: -(body.customer_important_count or 0))
    elif sort == REVENUE_SORT:
        bodies.sort(key=lambda body: -(body.customer_revenue or 0))

    dependencies = dependency_map(repositories.planning.list_project_relations(context.workspace_id), readable)
    if is_blocked is not None or is_blocking is not None:
        bodies = [
            body
            for body in bodies
            if _dependency_flags_match(body.project_id, dependencies, closed, is_blocked, is_blocking)
        ]
    scope = digest_scope(scope)
    offset = decode_offset_cursor(cursor, scope)
    window = [with_dependencies(body, dependencies) for body in bodies[offset : offset + limit]]
    markers = milestone_markers(repositories, context.workspace_id, {body.project_id for body in window})
    for body in window:
        body.milestone_markers = markers.get(body.project_id, [])
    next_offset = offset + len(window)
    next_cursor = encode_offset_cursor(next_offset, scope) if next_offset < len(bodies) else None
    return window, next_cursor


@dataclass(frozen=True)
class _ProjectFilter:
    """The row filters of one project list call, every one decided by the project row alone.

    Attributes:
        visible: The teams the caller can see; a project on none of them is never listed.
        wanted_teams: The teams `team_id` narrows to, or `None` for every team.
        statuses: The workspace's project statuses, read only when a status filter is set.
        wanted_status: What the status filter keeps, as `status_filter_match` answers it.
        initiative_id: The initiative the list narrows to, or `None`.
        wanted_labels: The project labels a listed project carries one of, empty for any.
        properties: The active health, priority, member, date and update age filters, or `None`.
        include_archived: Whether archived projects are listed.
        now: The instant update age filters measure back from.
        name_query: Text a listed project's name contains, casefolded, or `None` for any name.
    """

    visible: set[str]
    wanted_teams: set[str] | None
    statuses: list[ProjectStatusRow]
    wanted_status: tuple[str, str] | None
    initiative_id: Optional[str]
    wanted_labels: frozenset[Optional[str]]
    properties: Optional[ProjectPropertyFilter]
    include_archived: bool
    now: datetime
    name_query: Optional[str] = None

    def keeps(self, row: Project, teams: list[str]) -> bool:
        """Whether a project the caller can see passes every row filter.

        Args:
            row: The stored project.
            teams: The project's teams the caller can see, never empty.

        Returns:
            True when the project belongs in the list.
        """
        if row.archived_at is not None and not self.include_archived:
            return False
        if self.wanted_teams is not None and self.wanted_teams.isdisjoint(teams):
            return False
        if self.wanted_status is not None and not project_in_filter(self.statuses, row, self.wanted_status):
            return False
        if self.initiative_id is not None and self.initiative_id not in row.initiative_ids:
            return False
        if not label_match(self.wanted_labels, row.label_ids):
            return False
        if self.name_query is not None and self.name_query not in row.name.casefold():
            return False
        return self.properties is None or self.properties.matches(row, self.now)

    def accepts(self, row: Project) -> bool:
        """Whether the caller can see a project and it passes every row filter.

        Args:
            row: The stored project.

        Returns:
            True when the project belongs in the list.
        """
        teams = visible_project_teams(row, self.visible)
        return bool(teams) and self.keeps(row, teams)


def _keyed_project_page(
    repositories: Repositories,
    context: AuthzContext,
    listed: _ProjectFilter,
    default_days: int,
    cursor: Optional[str],
    limit: int,
    scope: str,
) -> tuple[list[ProjectRead], Optional[str]]:
    """One page of the default-ordered project list, read off the project order index.

    The cursor is the index key the previous page ended on, so a page reads only
    the rows it answers and the rows the filters turn away, never the whole
    workspace. Dependencies are resolved for the page alone: a linked project
    outside it is read by key to learn whether the caller may see it.

    Args:
        repositories: The repositories to read from.
        context: The caller and their workspace.
        listed: The row filters of this call.
        default_days: The workspace's project update interval, for each body.
        cursor: The previous page's cursor, or `None` for the first page.
        limit: The most projects to answer.
        scope: The digest a cursor is bound to.

    Returns:
        The page's projects and the next page's cursor, or `None` at the end.
    """
    start_key = _project_start_key(resume_key(cursor, scope), context.workspace_id)
    rows, last_key = repositories.planning.page_projects(
        context.workspace_id, limit=limit, start_key=start_key, keep=listed.accepts
    )
    window = _page_bodies(repositories, context, listed, default_days, rows)
    return window, encode_start_key(last_key, scope=scope) if last_key is not None else None


def _page_bodies(
    repositories: Repositories,
    context: AuthzContext,
    listed: _ProjectFilter,
    default_days: int,
    rows: list[Project],
) -> list[ProjectRead]:
    """The bodies of one page's projects, with their visible dependencies and milestone markers.

    Args:
        repositories: The repositories to read from.
        context: The caller and their workspace.
        listed: The row filters of this call, for the teams the caller can see.
        default_days: The workspace's project update interval, for each body.
        rows: The page's projects, in the order they are answered.

    Returns:
        One body per row, in the rows' order.
    """
    window_ids = {row.project_id for row in rows}
    dependencies = _page_dependencies(repositories, context.workspace_id, window_ids, listed.visible)
    markers = milestone_markers(repositories, context.workspace_id, window_ids)
    window: list[ProjectRead] = []
    for row in rows:
        body = ProjectRead.from_row(row, visible_project_teams(row, listed.visible), default_interval_days=default_days)
        body = with_dependencies(body, dependencies)
        body.milestone_markers = markers.get(row.project_id, [])
        window.append(body)
    return window


MAX_BY_ID_READ = 100
"""The most projects one by-id list call may name, one batched read by key."""


def _wanted_ids(
    ids: Optional[list[str]],
    cursor: Optional[str],
    sort: Optional[str],
    customer_id: Optional[list[str]],
    customer_id_not: Optional[list[str]],
    is_blocked: Optional[bool],
    is_blocking: Optional[bool],
) -> Optional[list[str]]:
    """The distinct project ids a by-id list call names, in the order named, or `None` for a plain list.

    Args:
        ids: The `ids` parameter as sent, or `None` when it was left out.
        cursor: The call's cursor, which a by-id read has no use for.
        sort: The call's sort, which only the default order may accompany.
        customer_id: The call's customer filter.
        customer_id_not: The call's excluded customers.
        is_blocked: The call's blocked filter.
        is_blocking: The call's blocking filter.

    Returns:
        The ids to read, or `None` when the call names none.

    Raises:
        HTTPException: A 422 when it names too many, or combines `ids` with a
            cursor, a customer filter or sort, or a dependency filter.
    """
    if ids is None:
        return None
    wanted = list(dict.fromkeys(project_id for project_id in ids if project_id))
    if len(wanted) > MAX_BY_ID_READ:
        raise unprocessable(f"ids names at most {MAX_BY_ID_READ} projects")
    paged = cursor is not None or sort in CUSTOMER_SORTS
    narrowed = bool(customer_id or customer_id_not) or is_blocked is not None or is_blocking is not None
    if paged or narrowed:
        raise unprocessable("ids takes no cursor, customer filter or sort, or dependency filter")
    return wanted


def _projects_by_id(
    repositories: Repositories,
    context: AuthzContext,
    listed: _ProjectFilter,
    default_days: int,
    project_ids: list[str],
) -> list[ProjectRead]:
    """The named projects the caller can see that pass the row filters, in the order named.

    Args:
        repositories: The repositories to read from.
        context: The caller and their workspace.
        listed: The row filters of this call, archived projects let through.
        default_days: The workspace's project update interval, for each body.
        project_ids: The distinct ids to read.

    Returns:
        The projects found, an unknown or hidden id left out.
    """
    found = {
        row.project_id: row
        for row in repositories.planning.get_projects(context.workspace_id, project_ids)
        if listed.accepts(row)
    }
    rows = [found[project_id] for project_id in project_ids if project_id in found]
    return _page_bodies(repositories, context, listed, default_days, rows)


CANDIDATE_READ_LIMIT = 200
"""The most projects a narrowed list reads by key; a wider candidate set pages the project order index instead."""


@dataclass(frozen=True)
class _DependencyState:
    """The workspace's dependencies whose both ends the caller can see, and each project's blocked and blocking state.

    Attributes:
        dependencies: Each visible project's visible blockers and blocked projects.
        blocked: The visible projects an open visible blocker holds up.
        blocking: The open visible projects that hold a visible project up.
        rows: The visible projects at either end of a dependency, by id.
    """

    dependencies: Dependencies
    blocked: frozenset[str]
    blocking: frozenset[str]
    rows: Mapping[str, Project]


def _dependency_state(repositories: Repositories, workspace_id: str, visible: set[str]) -> _DependencyState:
    """Read the workspace's dependencies and the projects at their ends, never the projects without one.

    Dependencies are a small set people draw by hand, so they are read whole in one
    query, and the projects they name are read by key in batches. A project no
    dependency names is neither blocked nor blocking, so it needs no read.

    Args:
        repositories: The repositories to read from.
        workspace_id: The workspace being listed.
        visible: The teams the caller can see.

    Returns:
        The visible dependencies and the blocked and blocking projects among them.
    """
    relations = repositories.planning.list_project_relations(workspace_id)
    ends = {end for relation in relations for end in (relation.project_id, relation.target_project_id)}
    rows = {
        row.project_id: row
        for row in repositories.planning.get_projects(workspace_id, ends)
        if visible_project_teams(row, visible)
    }
    closed = {project_id for project_id, row in rows.items() if normalise_project_status(row.status) in CLOSED_STATUSES}
    dependencies = dependency_map(relations, set(rows))
    blocked = frozenset(
        project_id
        for project_id, (blockers, _) in dependencies.items()
        if any(blocker not in closed for blocker in blockers)
    )
    blocking = frozenset(
        project_id for project_id, (_, held) in dependencies.items() if project_id not in closed and held
    )
    return _DependencyState(dependencies=dependencies, blocked=blocked, blocking=blocking, rows=rows)


@dataclass(frozen=True)
class _Narrowing:
    """The row filters of one project list call that also narrows by customer or by dependency state.

    Attributes:
        listed: The filters decided by the project row alone.
        index: The workspace's customer requests, when a customer filter is set.
        wanted_customers: The customer values a listed project matches one of.
        unwanted_customers: The customer values a listed project matches none of.
        is_blocked: Whether a listed project is held up by an open visible blocker, or `None` for either.
        is_blocking: Whether a listed project holds a visible project up, or `None` for either.
        dependencies: The visible dependency state, when either dependency filter is set.
    """

    listed: _ProjectFilter
    index: Optional[CustomerIndex]
    wanted_customers: frozenset[Optional[str]]
    unwanted_customers: frozenset[Optional[str]]
    is_blocked: Optional[bool]
    is_blocking: Optional[bool]
    dependencies: Optional[_DependencyState]

    def accepts(self, row: Project) -> bool:
        """Whether the caller can see a project and it passes every filter of the call.

        Args:
            row: The stored project.

        Returns:
            True when the project belongs in the list.
        """
        if not self.listed.accepts(row):
            return False
        if self.index is not None and not customer_match(
            self.wanted_customers,
            self.unwanted_customers,
            self.index.customer_ids("project", row.project_id),
            self.index.important_count("project", row.project_id),
        ):
            return False
        if self.dependencies is None:
            return True
        if self.is_blocked is not None and (row.project_id in self.dependencies.blocked) != self.is_blocked:
            return False
        return self.is_blocking is None or (row.project_id in self.dependencies.blocking) == self.is_blocking

    def candidates(self) -> Optional[frozenset[str]]:
        """The only projects that can pass the filters, when a filter names them, or `None` when any project can.

        `is_blocked` and `is_blocking` set to true name the projects the dependency
        state holds, and a customer filter that asks only for named customers or
        `important` names the projects those requests are for. Filters that keep
        projects with no request or no dependency name nothing.

        Returns:
            The intersection of every named set, or `None` when no filter names one.
        """
        named: list[frozenset[str]] = []
        if self.dependencies is not None and self.is_blocked:
            named.append(self.dependencies.blocked)
        if self.dependencies is not None and self.is_blocking:
            named.append(self.dependencies.blocking)
        if self.index is not None and self.wanted_customers and None not in self.wanted_customers:
            named.append(
                frozenset(
                    target_id
                    for (kind, target_id), held in self.index.customers.items()
                    if kind == "project"
                    and customer_match(
                        self.wanted_customers,
                        self.unwanted_customers,
                        held,
                        self.index.important_count(kind, target_id),
                    )
                )
            )
        if not named:
            return None
        return frozenset.intersection(*named)


def _narrowed_project_page(
    repositories: Repositories,
    context: AuthzContext,
    narrowing: _Narrowing,
    default_days: int,
    cursor: Optional[str],
    limit: int,
    scope: str,
) -> tuple[list[ProjectRead], Optional[str]]:
    """One page of the default-ordered project list narrowed by customer or dependency state.

    When a filter names the only projects that can pass, and there are at most
    `CANDIDATE_READ_LIMIT` of them not already read, those are read by key and
    ordered here; otherwise the project order index is paged with every filter
    applied to each row, as the unfiltered list is. Both answer the same index key
    cursor, so a walk may cross from one to the other as the candidates change.

    Args:
        repositories: The repositories to read from.
        context: The caller and their workspace.
        narrowing: Every filter of this call.
        default_days: The workspace's project update interval, for each body.
        cursor: The previous page's cursor, or `None` for the first page.
        limit: The most projects to answer.
        scope: The digest a cursor is bound to.

    Returns:
        The page's projects and the next page's cursor, or `None` at the end.
    """
    workspace_id = context.workspace_id
    start_key = _project_start_key(resume_key(cursor, scope), workspace_id)
    candidates = narrowing.candidates()
    known: Mapping[str, Project] = narrowing.dependencies.rows if narrowing.dependencies is not None else {}
    if candidates is not None and len(candidates - known.keys()) <= CANDIDATE_READ_LIMIT:
        rows, last_key = _candidate_page(repositories, workspace_id, narrowing, candidates, known, start_key, limit)
    else:
        rows, last_key = repositories.planning.page_projects(
            workspace_id, limit=limit, start_key=start_key, keep=narrowing.accepts
        )
    window_ids = {row.project_id for row in rows}
    if narrowing.dependencies is not None:
        dependencies = narrowing.dependencies.dependencies
    else:
        dependencies = _page_dependencies(repositories, workspace_id, window_ids, narrowing.listed.visible)
    markers = milestone_markers(repositories, workspace_id, window_ids)
    window: list[ProjectRead] = []
    for row in rows:
        teams = visible_project_teams(row, narrowing.listed.visible)
        body = with_dependencies(ProjectRead.from_row(row, teams, default_interval_days=default_days), dependencies)
        body.milestone_markers = markers.get(row.project_id, [])
        if narrowing.index is not None:
            body.customer_request_count = narrowing.index.request_count("project", row.project_id)
            body.customer_important_count = narrowing.index.important_count("project", row.project_id)
        window.append(body)
    return window, encode_start_key(last_key, scope=scope) if last_key is not None else None


def _candidate_page(
    repositories: Repositories,
    workspace_id: str,
    narrowing: _Narrowing,
    candidates: frozenset[str],
    known: Mapping[str, Project],
    start_key: Optional[dict[str, Any]],
    limit: int,
) -> tuple[list[Project], Optional[dict[str, Any]]]:
    """One page of the named candidate projects that pass every filter, in the project order index's order.

    Args:
        repositories: The repositories to read from.
        workspace_id: The workspace being listed.
        narrowing: Every filter of this call.
        candidates: The only projects that can pass.
        known: Projects already read, which are not read again.
        start_key: The index key the previous page ended on, or `None` for the first page.
        limit: The most projects to answer.

    Returns:
        The page's projects and the index key of its last one, or `None` for the key
        when no accepted project follows it.
    """
    fetched = repositories.planning.get_projects(workspace_id, candidates - known.keys())
    found = [known[project_id] for project_id in candidates if project_id in known] + fetched
    ordered = sorted((row for row in found if narrowing.accepts(row)), key=project_order)
    after = start_key[PROJECT_ORDER_ATTRIBUTE] if start_key is not None else None
    rest = [row for row in ordered if after is None or project_order(row) > after]
    page = rest[: max(limit, 0)]
    if len(rest) <= len(page) or not page:
        return page, None
    last = page[-1]
    return page, {
        "workspace_id": workspace_id,
        "planning_key": project_key(last.project_id),
        PROJECT_ORDER_ATTRIBUTE: project_order(last),
    }


def _project_start_key(payload: Optional[dict[str, Any]], workspace_id: str) -> Optional[dict[str, Any]]:
    """A decoded cursor as a project order index key, or `None` to start from the first page.

    Args:
        payload: The cursor's decoded start key, or `None` when it would not decode.
        workspace_id: The workspace being listed, which the key must name.

    Returns:
        The key, when it holds exactly the index's string attributes and this workspace.
    """
    if payload is None or set(payload) != set(PROJECT_INDEX_KEY_ATTRIBUTES):
        return None
    if not all(isinstance(value, str) for value in payload.values()) or payload["workspace_id"] != workspace_id:
        return None
    return payload


def _page_dependencies(
    repositories: Repositories, workspace_id: str, window_ids: set[str], visible: set[str]
) -> Dependencies:
    """The blockers and blocked projects of one page's projects, both ends visible to the caller.

    Args:
        repositories: The repositories to read from.
        workspace_id: The workspace the page belongs to.
        window_ids: The page's projects, every one visible to the caller.
        visible: The teams the caller can see.

    Returns:
        Each page project's visible blockers and blocked projects.
    """
    if not window_ids:
        return {}
    relations = repositories.planning.list_relations_of_projects(workspace_id, window_ids)
    readable = set(window_ids)
    others = {end for relation in relations for end in (relation.project_id, relation.target_project_id)}
    for project_id in sorted(others - window_ids):
        row = repositories.planning.get_project(workspace_id, project_id)
        if row is not None and visible_project_teams(row, visible):
            readable.add(project_id)
    return dependency_map(relations, readable)


def _flag_scope(flag: Optional[bool]) -> str:
    """One dependency filter as a letter of the cursor scope, so a cursor never crosses filters."""
    return "a" if flag is None else ("y" if flag else "n")


def _dependency_flags_match(
    project_id: str,
    dependencies: Dependencies,
    closed: set[str],
    is_blocked: Optional[bool],
    is_blocking: Optional[bool],
) -> bool:
    """Whether a project's blocked and blocking state is the one each set filter asks for."""
    blockers, held = dependencies.get(project_id, ([], []))
    blocked = any(blocker not in closed for blocker in blockers)
    blocking = project_id not in closed and bool(held)
    if is_blocked is not None and blocked != is_blocked:
        return False
    return is_blocking is None or blocking == is_blocking


def create_project(repositories: Repositories, context: AuthzContext, payload: ProjectCreate) -> ProjectRead:
    """Create a project on one or more teams.

    The caller must be able to write in every team named, since a project put on a
    team appears in that team's planning. A named project template fills the
    fields left out before anything is checked, and its milestones and issues
    are added once the project exists, its dates counted from today. Any
    template issue left out is named in `skipped_template_issues`. The new
    project takes a manual position ahead of every placed one, so it opens the
    manual ordering.
    """
    teams = payload.teams
    require_team_changes(repositories, context, teams)
    template = None
    today = utc_now().date()
    if payload.template_id:
        template = find_project_template(repositories, context, teams, payload.template_id)
        payload = fill_project(repositories, context, payload, template, today)
    if payload.lead_id is not None:
        require_workspace_member(repositories, context, payload.lead_id)
    for member_id in payload.member_ids:
        require_workspace_member(repositories, context, member_id)
    initiative_ids = requested_initiatives(payload.initiative_ids, payload.initiative_id)
    if initiative_ids:
        refuse_if_disabled(repositories, context.workspace_id, WorkspaceFeature.INITIATIVES)
        for wanted in initiative_ids:
            require_initiative_target(repositories, context, wanted)
    require_project_labels(repositories, context.workspace_id, payload.label_ids, teams)
    explicit = "status" in payload.model_fields_set or payload.status_id is None
    chosen = choose_project_status(
        repositories,
        context.workspace_id,
        status_value=payload.status if explicit else None,
        status_id=payload.status_id,
        team_ids=teams,
    )
    category, status_id = chosen if chosen is not None else (payload.status, payload.status)

    first = order_key_first(row.sort_order for row in repositories.planning.list_projects(context.workspace_id))
    project_id = new_planning_id()
    project = Project(
        workspace_id=context.workspace_id,
        planning_key=project_key(project_id),
        project_id=project_id,
        team_ids=teams,
        name=payload.name,
        description=payload.description,
        lead_id=payload.lead_id,
        start_date=payload.start_date,
        target_date=payload.target_date,
        start_date_resolution=stored_resolution(payload.start_date_resolution),
        target_date_resolution=stored_resolution(payload.target_date_resolution),
        status=category,
        status_id=status_id,
        icon=payload.icon,
        color=payload.color,
        health=payload.health,
        priority=payload.priority,
        member_ids=list(payload.member_ids),
        label_ids=list(payload.label_ids),
        update_interval_days=payload.update_interval_days,
        initiative_ids=initiative_ids,
        completed_at=utc_now() if category in CLOSED_STATUSES else None,
        sort_order=first,
        created_by=context.user_id,
    )
    project = stamp_editor(repositories, context, None, project, project.created_at)
    try:
        created = repositories.planning.create_project(project)
    except ConditionFailed as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"error_code": "CONFLICT", "message": "That project already exists"},
        ) from exc
    project_activity.record_project_created(repositories, context, created)
    body = ProjectRead.from_row(
        created, teams, default_interval_days=workspace_interval(repositories.workspaces, context.workspace_id)
    )
    if template is not None:
        body.skipped_template_issues = add_template_rows(repositories, context, created, template, today)
    return body


def open_project_issues(
    repositories: Repositories, context: AuthzContext, project_id: str, team_ids: list[str]
) -> list[Issue]:
    """The unarchived issues of the named teams in one project whose status is neither completed nor canceled.

    Only the teams the caller can see are passed, so a count or a sweep never
    reaches an issue in a team hidden from them.
    """
    categories = categories_for(repositories, context.workspace_id, team_ids)
    issues: list[Issue] = []
    for team_id in team_ids:
        for issue in repositories.issues.iter_for_project(context.workspace_id, team_id, project_id):
            if issue.archived_at is None and categories.get(issue.status_id) not in COMPLETED_CATEGORIES:
                issues.append(issue)
    return issues


def plan_open_issues(
    repositories: Repositories,
    context: AuthzContext,
    project_id: str,
    issues: list[Issue],
    choice: ProjectOpenIssues,
) -> list[tuple[Issue, Issue]]:
    """Each open issue beside what a move or a cancel leaves it as, validated and unsaved.

    All or nothing, as a bulk issue patch is: the caller must be able to write
    in every team holding an open issue, a move target must be another project
    on each issue's team, and a cancel needs a canceled status in each team,
    so a refusal leaves the project and every issue as they were. A narrowed
    credential also needs `issues:write`, since the sweep writes issues.
    """
    if not issues:
        return []
    require_scopes_present(context, ("issues:write",))
    teams = list(dict.fromkeys(issue.team_id for issue in issues))
    for team_id in teams:
        require_team_member(repositories, context, team_id)
    attributes: dict[str, dict[str, Any]] = {}
    if choice.action == "move":
        if choice.project_id == project_id:
            raise unprocessable("open_issues.project_id must name another project")
        attributes = {team_id: {"project_id": choice.project_id} for team_id in teams}
    else:
        for team_id in teams:
            target = cancelled_status(repositories, context.workspace_id, team_id)
            if target is None:
                raise unprocessable("A team with open issues in this project has no canceled status")
            attributes[team_id] = {"status_id": target.status_id}
    return [(issue, apply_patch(repositories, context, issue, attributes[issue.team_id])) for issue in issues]


def store_open_issues(repositories: Repositories, context: AuthzContext, planned: list[tuple[Issue, Issue]]) -> int:
    """Write each planned issue through the single patch path, answering how many were written.

    An issue deleted or changed since it was read is skipped rather than failing
    the rest, as the bulk issue patch does, and so stays counted as open.
    """
    written = 0
    for issue, updated in planned:
        try:
            store_patch(repositories, context, issue, updated)
        except HTTPException as exc:
            if exc.status_code not in (status.HTTP_404_NOT_FOUND, status.HTTP_409_CONFLICT):
                raise
            continue
        written += 1
    return written


def closed_since(existing: Project, closed: bool, now: datetime) -> Optional[datetime]:
    """When a patched project closed: now on closing, kept while closed, None once open.

    A project that moves between completed and canceled keeps the time it first
    closed, and one closed before the field existed takes the time of the patch
    that next touches it, so the projects list can always window closed rows.
    """
    if not closed:
        return None
    if normalise_project_status(existing.status) in CLOSED_STATUSES and existing.completed_at is not None:
        return existing.completed_at
    return now


def update_project(
    repositories: Repositories, context: AuthzContext, project_id: str, payload: ProjectUpdate
) -> ProjectRead:
    """Patch a project's fields or its teams.

    Any writer on one of the project's visible teams may edit its fields. Changing
    `team_ids` also needs write access to every team added or removed. Setting a
    date, the lead, the description or the initiative to null clears it. The row
    is read first and written whole, so the counters the consumer maintains ride
    along untouched. Only members newly added are checked against the workspace, so a patch that
    keeps someone who has since left does not fail on them.

    A patch that completes or cancels the project answers `open_issue_count`, the
    issues still open in it, read from the issues rather than the counters the
    consumer has yet to move. `open_issues` then keeps, moves or cancels those
    issues, and is refused on a patch that leaves the project open.

    `base_body_version` holds a patch that changes the description to the
    version the editor read: a stale one is the `BODY_CHANGED` 409, and the
    write is conditioned on the description still being the one read.
    """
    existing, teams = load_readable_project(repositories, context, project_id, payload.team_id)
    require_project_editor(repositories, context, teams)

    choice = payload.open_issues
    fields: dict[str, Any] = payload.model_dump(
        exclude_unset=True, exclude={"team_id", "open_issues", "base_body_version"}
    )
    base = payload.base_body_version
    before = existing.description or ""
    guarded = base is not None and "description" in fields and (fields["description"] or "") != before
    if guarded and is_stale(base, existing.description):
        raise body_changed(existing.description)
    for name in NOT_NULLABLE:
        if name in fields and fields[name] is None:
            raise unprocessable(f"{name} must not be null")

    visible = set(visible_team_ids(repositories, context))
    if "team_ids" in fields:
        merged, changed = merged_team_ids(existing, teams, fields["team_ids"])
        require_team_changes(repositories, context, changed)
        if not any(team_id in visible for team_id in merged):
            raise unprocessable("team_ids must keep at least one team you can see")
        fields["team_ids"] = merged
    if fields.get("lead_id") is not None:
        require_workspace_member(repositories, context, fields["lead_id"])
    for member_id in fields.get("member_ids") or []:
        if member_id not in existing.member_ids:
            require_workspace_member(repositories, context, member_id)
    if "label_ids" in fields:
        require_project_labels(
            repositories,
            context.workspace_id,
            [label_id for label_id in fields["label_ids"] if label_id not in existing.label_ids],
            fields.get("team_ids", existing.team_ids),
        )
    new_initiatives: Optional[list[str]] = None
    if "initiative_ids" in fields or "initiative_id" in fields:
        new_initiatives = requested_initiatives(fields.pop("initiative_ids", None), fields.pop("initiative_id", None))
        if new_initiatives != existing.initiative_ids:
            refuse_if_disabled(repositories, context.workspace_id, WorkspaceFeature.INITIATIVES)
            require_initiative_access(context)
            for wanted in new_initiatives:
                if wanted not in existing.initiative_ids:
                    require_initiative_target(repositories, context, wanted)
    chosen = choose_project_status(
        repositories,
        context.workspace_id,
        status_value=fields.pop("status", None),
        status_id=fields.pop("status_id", None),
        team_ids=fields.get("team_ids", existing.team_ids),
        current=existing,
    )
    if chosen is not None:
        fields["status"], fields["status_id"] = chosen
    dates: tuple[tuple[str, DateEdge, Optional[str]], ...] = (
        ("start_date", "start", existing.start_date),
        ("target_date", "end", existing.target_date),
    )
    for date_name, edge, current in dates:
        refusal = settle_date_fields(fields, date_name, f"{date_name}_resolution", edge, current)
        if refusal is not None:
            raise unprocessable(refusal)

    now = utc_now()
    updated = existing.model_copy(update={**fields, "updated_at": now, "updated_by": context.user_id})
    updated = stamp_editor(repositories, context, existing.description, updated, now)
    if new_initiatives is not None:
        updated = updated.with_initiatives(new_initiatives)
    check_project_dates(updated.start_date, updated.target_date)

    closed = normalise_project_status(updated.status) in CLOSED_STATUSES
    updated.completed_at = closed_since(existing, closed, now)
    if choice is not None and not closed:
        raise unprocessable("open_issues applies only to a patch that leaves the project completed or canceled")
    open_issues: list[Issue] = []
    planned: list[tuple[Issue, Issue]] = []
    if closed and ("status" in fields or choice is not None):
        swept = list(dict.fromkeys([*teams, *visible_project_teams(updated, visible)]))
        open_issues = open_project_issues(repositories, context, project_id, swept)
        if choice is not None and choice.action != "keep":
            planned = plan_open_issues(repositories, context, project_id, open_issues, choice)

    try:
        stored = repositories.planning.replace_project(
            updated, condition=body_condition(existing.description, "description") if guarded else None
        )
    except ConditionFailed as exc:
        if guarded:
            current = repositories.planning.get_project(context.workspace_id, project_id)
            if current is not None and is_stale(base, current.description):
                raise body_changed(current.description) from exc
        raise not_found() from exc
    project_activity.record_project_changes(repositories, context, existing, stored)
    if "health" in fields:
        pulse.record_health_change(
            repositories,
            context,
            subject_type="project",
            subject_id=stored.project_id,
            health=stored.health,
            previous_health=existing.health,
        )
    body = ProjectRead.from_row(
        stored,
        visible_project_teams(stored, visible),
        default_interval_days=workspace_interval(repositories.workspaces, context.workspace_id),
    )
    fill_one(repositories, context, body)
    with_links(repositories, body)
    if closed and ("status" in fields or choice is not None):
        body.open_issue_count = len(open_issues) - store_open_issues(repositories, context, planned)
    return body


def delete_project(
    repositories: Repositories, context: AuthzContext, project_id: str, team_id: Optional[str] = None
) -> None:
    """Delete a project with its milestones, links, updates, history, documents and dependencies.

    Every issue that pointed at it stays in place.

    Takes an administrator of every one of the project's teams, because the
    delete detaches issues in each of them.
    """
    project, _ = load_readable_project(repositories, context, project_id, team_id)
    require_project_admin(repositories, context, project)
    repositories.planning.delete_project_milestones(context.workspace_id, project_id)
    repositories.planning.delete_project_links(context.workspace_id, project_id)
    repositories.planning.delete_project_updates(context.workspace_id, project_id)
    repositories.planning.update_threads.delete_project_threads(context.workspace_id, project_id)
    repositories.planning.delete_project_activity(context.workspace_id, project_id)
    repositories.planning.delete_project_history(context.workspace_id, project_id)
    repositories.planning.delete_project_relations_for(context.workspace_id, project_id)
    repositories.documents.delete_for_parent(context.workspace_id, "project", project_id)
    repositories.planning.delete(context.workspace_id, project_key(project_id))


def set_project_archived(
    repositories: Repositories,
    context: AuthzContext,
    project_id: str,
    archived: bool,
    team_id: Optional[str] = None,
) -> ProjectRead:
    """Archive or restore one project, recording an `archived` or `unarchived` activity row.

    Any writer on one of the project's visible teams may, as in Linear. Its
    issues, milestones and updates stay as they are. Idempotent: archiving an
    archived project or restoring a live one answers it unchanged and records
    nothing.
    """
    existing, teams = load_readable_project(repositories, context, project_id, team_id)
    require_project_editor(repositories, context, teams)
    stored = existing
    if (existing.archived_at is not None) != archived:
        now = utc_now()
        updated = existing.model_copy(
            update={"archived_at": now if archived else None, "updated_at": now, "updated_by": context.user_id}
        )
        try:
            stored = repositories.planning.replace_project(updated)
        except ConditionFailed as exc:
            raise not_found() from exc
        project_activity.record_project_archive(
            repositories, context, project_id, "archived" if archived else "unarchived"
        )
    body = ProjectRead.from_row(
        stored, teams, default_interval_days=workspace_interval(repositories.workspaces, context.workspace_id)
    )
    fill_one(repositories, context, body)
    return with_links(repositories, body)
