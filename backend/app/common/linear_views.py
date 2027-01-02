"""The Linear importer's last phase: the workspace's shared issue views, with their filters.

A shared Linear issue view becomes a Standupless view with the same name,
description, filter, owner and team, through the same service a person's own
create goes through and as its owner, so its validation and permissions apply.
`linear_view_filters` translates the filter, and a view with any part it cannot
express exactly is left out and named in the import's problems with that part.

Every Linear view lands in one tally: `views` for the ones written,
`views_personal` and `views_not_issues` for the two kinds the import does not
bring over, and `views_blocked` for the ones named in the problems.

A later import finds a view by the id derived from its Linear id. Linear's name,
description and filter win over what was edited since, as Linear's values do for
the rest of the import, while its owner, sharing and display settings stay as
they are in Standupless. A view deleted in Standupless comes back, and one whose
filter can no longer be expressed is left as it is.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from functools import cached_property
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException

from app.common.api.schemas.views import VIEW_DESCRIPTION_MAX, VIEW_NAME_MAX, ViewCreate, ViewUpdate
from app.common.cell_excerpt import cell_excerpt
from app.common.db.dynamo.team_config import WORKSPACE_SCOPE
from app.common.linear_api import CUSTOM_VIEWS_QUERY, USERS_QUERY, VIEW_LABELS_QUERY, LinearClient, LinearError
from app.common.linear_import import (
    StepResult,
    TeamContext,
    _email,
    _estimate,
    _page,
    _people,
    _ref,
    _status,
    _team_context,
    linear_row_id,
    read_states,
    skippable,
)
from app.common.linear_view_filters import Blocked, ViewLabel, ViewState, translate
from app.common.recurring_issues import creator_context
from app.common.saved_views import create_saved_view, update_saved_view

if TYPE_CHECKING:
    from app.common.api.dependencies.repositories import Repositories
    from app.common.db.dynamo.views import SavedView
    from app.common.issue_import import ImportJob

_log = logging.getLogger(__name__)

WRITTEN = "views"

PERSONAL = "views_personal"

NOT_ISSUES = "views_not_issues"

BLOCKED = "views_blocked"

ISSUE_MODEL = "Issue"
"""The `modelName` of a Linear view that lists issues; any other lists projects, initiatives or updates."""

LABEL_NAME_MAX = 60
"""Where the importer cuts a label's name, so a label is looked up under the name it was given."""

MAX_CYCLES = 1_000

DIGEST_START = 10
"""Where the digest starts in an imported row's id, after the part that holds its creation time."""


def views_step(repositories: Repositories, job: ImportJob, client: LinearClient) -> StepResult:
    """Write one page of the Linear workspace's shared issue views.

    The phase is fail-soft: a key that may not read views, or a query Linear
    rejects, ends it with a warning and the import still completes.

    Args:
        repositories: The repositories the import writes through.
        job: The running import, whose `after` says which page to read.
        client: The Linear client holding the import's key.

    Returns:
        The step's tallies, problems and the cursor of the next page.

    Raises:
        LinearError: When Linear refused the key itself, or a retry may still succeed.
    """
    result = StepResult()
    try:
        page = _page(client, CUSTOM_VIEWS_QUERY, ("customViews",), {}, job.after)
    except LinearError as exc:
        if not skippable(exc):
            raise
        _log.warning(
            "Linear rejected the views query, so the import goes on without them.",
            extra={"event": "issue.import.linear_views_skipped", "import_id": job.import_id, "code": exc.code},
        )
        result.warn(WRITTEN, f"Linear would not list views ({exc.code}), left out")
        return result
    result.next_after = page.end_cursor if page.has_next else None
    records = _Records(repositories, job, client)
    for node in page.nodes:
        if node.get("modelName") != ISSUE_MODEL:
            result.add(NOT_ISSUES)
        elif node.get("shared") is not True:
            result.add(PERSONAL)
        else:
            try:
                _write_view(records, node, result)
            except Blocked as exc:
                result.add(BLOCKED)
                result.warn(WRITTEN, f'View "{cell_excerpt(str(node.get("name") or ""))}" left out: {exc}')
            else:
                result.add(WRITTEN)
    return result


def _write_view(records: _Records, node: dict[str, Any], result: StepResult) -> None:
    """Create one Linear view, or write Linear's values over the one an earlier import created.

    Raises:
        Blocked: When the view has no exact equivalent or its owner may not save it.
    """
    repositories, job = records.repositories, records.job
    workspace_id = job.workspace_id
    linear_team = _ref(node.get("team"))
    team_id = records.target_team(str(linear_team["id"])) if linear_team is not None else None
    scope = _ViewScope(records, _team_line(linear_team))
    stored = translate(node.get("filterData"), scope)
    if team_id is not None:
        stored["team_id"] = team_id
    name = str(node.get("name") or "").strip()
    if not name:
        raise Blocked("", "has no name")
    description = str(node.get("description") or "").strip()
    view_id = linear_row_id(workspace_id, "view", str(node["id"]), node.get("createdAt"))
    existing = records.views.get(view_id)
    if existing is not None and existing.team_id and existing.team_id != team_id:
        raise Blocked("", "belongs to another team in Linear than the view an earlier import created")
    owner_id = existing.owner_id if existing is not None else records.members.get(_email(node.get("owner")))
    context = creator_context(repositories, workspace_id, owner_id) if owner_id else None
    if context is None:
        raise Blocked("", "has an owner who is not an active member of this workspace")
    fields: dict[str, Any] = {
        "name": name[:VIEW_NAME_MAX],
        "description": description[:VIEW_DESCRIPTION_MAX] or None,
        "filter": stored,
    }
    try:
        if existing is None:
            payload = ViewCreate(**fields, team_id=team_id, shared=team_id is None)
            create_saved_view(repositories, context, payload, view_id=view_id)
        elif any(getattr(existing, key) != value for key, value in fields.items()):
            update_saved_view(repositories, context, view_id, ViewUpdate(**fields))
    except HTTPException as exc:
        raise Blocked("", _refusal(exc)) from exc
    if len(name) > VIEW_NAME_MAX or len(description) > VIEW_DESCRIPTION_MAX:
        result.warn(WRITTEN, f'View "{cell_excerpt(name)}" had its name or description cut to the length a view takes')


def _team_line(linear_team: dict[str, Any] | None) -> tuple[str, ...]:
    """A Linear team's id and then its parents', whose labels its issues may carry too."""
    line: list[str] = []
    while linear_team is not None:
        line.append(str(linear_team["id"]))
        linear_team = _ref(linear_team.get("parent"))
    return tuple(line)


def _refusal(exc: HTTPException) -> str:
    """Why the view service refused a view, as the end of a sentence."""
    if exc.status_code in (403, 404):
        return "has an owner who may not save it there"
    detail = exc.detail.get("message") if isinstance(exc.detail, dict) else exc.detail
    return f"was refused: {cell_excerpt(str(detail or exc.status_code))}"


@dataclass
class _Records:
    """What the import wrote, read once per step and only when a view asks for it."""

    repositories: Repositories
    job: ImportJob
    client: LinearClient
    _contexts: dict[str, TeamContext] = field(default_factory=dict)
    _states: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    _cycles: dict[str, dict[str, str]] = field(default_factory=dict)

    @cached_property
    def targets(self) -> dict[str, str]:
        """The Standupless team each imported Linear team went into, by Linear id."""
        return {mapping.linear_team_id: mapping.team_id for mapping in self.job.linear_teams}

    def target_team(self, linear_team_id: str) -> str:
        """The team a Linear team's view belongs to, which must hold that Linear team's issues alone.

        Raises:
            Blocked: When the team was not imported, or shares its Standupless team with another.
        """
        team_id = self.targets.get(linear_team_id)
        if team_id is None:
            raise Blocked("", "belongs to a team this import did not bring over")
        if list(self.targets.values()).count(team_id) > 1:
            raise Blocked("", "belongs to a team that shares its Standupless team with another Linear team")
        return team_id

    @cached_property
    def members(self) -> dict[str, str]:
        """Every member's user id by lower cased email."""
        return _people(self.repositories, self.job.workspace_id)

    @cached_property
    def views(self) -> dict[str, SavedView]:
        """Every saved view of the workspace by id."""
        return {view.view_id: view for view in self.repositories.views.iter_all(self.job.workspace_id)}

    @cached_property
    def linear_users(self) -> dict[str, str]:
        """Every Linear user's email by id, people who left included."""
        return {str(node["id"]): _email(node) for node in self._listed(USERS_QUERY, "users", "people")}

    @cached_property
    def linear_labels(self) -> list[dict[str, Any]]:
        """Every Linear label with its group and team."""
        return self._listed(VIEW_LABELS_QUERY, "issueLabels", "labels")

    @cached_property
    def projects(self) -> dict[str, str]:
        """Every project's id by the digest in it."""
        return _by_digest(row.project_id for row in self.repositories.planning.list_projects(self.job.workspace_id))

    @cached_property
    def milestones(self) -> dict[str, str]:
        """Every project milestone's id by the digest in it."""
        listed = self.repositories.planning.list_milestones_of_projects(self.job.workspace_id, self.projects.values())
        return _by_digest(row.milestone_id for rows in listed.values() for row in rows)

    def context(self, team_id: str) -> TeamContext:
        """One Standupless team's statuses, labels and scale."""
        if team_id not in self._contexts:
            self._contexts[team_id] = _team_context(self.repositories, self.job.workspace_id, team_id)
        return self._contexts[team_id]

    def states(self, linear_team_id: str) -> list[dict[str, Any]]:
        """Every workflow state of one Linear team.

        Raises:
            Blocked: When Linear would not list them.
        """
        if linear_team_id not in self._states:
            try:
                self._states[linear_team_id] = read_states(self.client, linear_team_id)
            except LinearError as exc:
                raise _unread(exc, "workflow states") from exc
        return self._states[linear_team_id]

    def cycles(self, team_id: str) -> dict[str, str]:
        """One Standupless team's cycle ids by the digest in them."""
        if team_id not in self._cycles:
            rows, _ = self.repositories.planning.list_cycles(self.job.workspace_id, team_id, limit=MAX_CYCLES)
            self._cycles[team_id] = _by_digest(row.cycle_id for row in rows)
        return self._cycles[team_id]

    def digest(self, kind: str, linear_id: str) -> str:
        """The digest in the id one Linear record was imported under, whatever its creation time."""
        return linear_row_id(self.job.workspace_id, kind, linear_id)[DIGEST_START:]

    def _listed(self, query: str, connection: str, noun: str) -> list[dict[str, Any]]:
        """Every node of one workspace connection.

        Raises:
            Blocked: When Linear would not list it.
        """
        try:
            return [node for page in self.client.pages(query, (connection,)) for node in page]
        except LinearError as exc:
            raise _unread(exc, noun) from exc


def _unread(exc: LinearError, noun: str) -> Blocked:
    """The refusal of a view whose filter needs a list Linear would not give.

    Raises:
        LinearError: When Linear refused the key itself, or a retry may still succeed.
    """
    if not skippable(exc):
        raise exc
    return Blocked("", f"names {noun} Linear would not list ({exc.code})")


def _by_digest(row_ids: Iterable[str]) -> dict[str, str]:
    """Row ids by the digest each ends with."""
    return {row_id[DIGEST_START:]: row_id for row_id in row_ids}


@dataclass(frozen=True)
class _ViewScope:
    """What one view's Linear ids became, held to its team when it has one.

    Attributes:
        records: What the import wrote.
        team_line: The Linear team the view belongs to and then its parents, empty for none.
    """

    records: _Records
    team_line: tuple[str, ...]

    @property
    def pinned(self) -> bool:
        """Whether the view belongs to one team."""
        return bool(self.team_line)

    @property
    def _targets(self) -> dict[str, str]:
        """The imported teams the view can list: its own, or every one."""
        targets = self.records.targets
        return {self.team_line[0]: targets[self.team_line[0]]} if self.team_line else targets

    def teams(self) -> Mapping[str, str]:
        """The Standupless team id of every imported Linear team, by Linear id."""
        return self.records.targets

    def states(self) -> list[ViewState]:
        """Every workflow state of the teams the view can list, with the status its issues were given."""
        found: list[ViewState] = []
        for linear_team_id, team_id in self._targets.items():
            context = self.records.context(team_id)
            for node in self.records.states(linear_team_id):
                status = _status(context, node)
                found.append(
                    ViewState(
                        linear_id=str(node["id"]),
                        name=str(node.get("name") or ""),
                        type=str(node.get("type") or ""),
                        status_id=status.status_id,
                        category=status.category,
                        team_id=team_id,
                        shared=status.scope == WORKSPACE_SCOPE,
                    )
                )
        return found

    def labels(self) -> list[ViewLabel]:
        """Every Linear label an issue the view can list may carry.

        A team's view is given its own labels, those of its parent teams and the workspace's.
        """
        contexts = [self.records.context(team_id) for team_id in dict.fromkeys(self._targets.values())]
        found: list[ViewLabel] = []
        for node in self.records.linear_labels:
            linear_team = _ref(node.get("team"))
            if self.team_line and linear_team is not None and str(linear_team["id"]) not in self.team_line:
                continue
            rows = [row for context in contexts if (row := _label_row(context, node)) is not None]
            found.append(
                ViewLabel(
                    linear_id=str(node["id"]),
                    is_group=node.get("isGroup") is True,
                    label_ids=frozenset(row.label_id for row in rows),
                    shared=linear_team is not None and any(row.scope == WORKSPACE_SCOPE for row in rows),
                )
            )
        return found

    def person(self, linear_id: str) -> str | None:
        """The member a Linear user is, matched by email."""
        email = self.records.linear_users.get(linear_id)
        return self.records.members.get(email) if email else None

    def project(self, linear_id: str) -> str | None:
        """The project a Linear project became."""
        return self.records.projects.get(self.records.digest("project", linear_id))

    def milestone(self, linear_id: str) -> str | None:
        """The milestone a Linear project milestone became."""
        return self.records.milestones.get(self.records.digest("milestone", linear_id))

    def cycle(self, linear_id: str) -> str | None:
        """The cycle a Linear cycle became, in a team the view can list."""
        digest = self.records.digest("cycle", linear_id)
        found = (self.records.cycles(team_id).get(digest) for team_id in self._targets.values())
        return next((cycle_id for cycle_id in found if cycle_id is not None), None)

    def estimates(self, value: float) -> list[str] | None:
        """The estimate on the scale of every team the view can list, or `None` when one of them lacks it."""
        found: list[str] = []
        for team_id in self._targets.values():
            estimate = _estimate(self.records.context(team_id), value, "", StepResult())
            if estimate is None:
                return None
            found.append(estimate)
        return list(dict.fromkeys(found))


def _label_row(context: TeamContext, node: dict[str, Any]) -> Any:
    """The team label a Linear label's issues were given, found the way the importer finds it, or `None`."""
    parent = _ref(node.get("parent"))
    group = _label_name(parent) if parent is not None else ""
    return context.labels.get((group if group in context.groups else "", _label_name(node)))


def _label_name(node: dict[str, Any]) -> str:
    """A Linear label's name as labels are indexed."""
    return str(node.get("name") or "").strip()[:LABEL_NAME_MAX].lower()
