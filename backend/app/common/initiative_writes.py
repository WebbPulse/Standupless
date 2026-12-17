"""Initiative list, create, patch, delete, project membership and updates, shared by the routes and the MCP tools.

Held in `common` because the integrations image may not import another domain's
code, and an initiative an agent edits must pass the same rules a person's does.

An initiative spans teams and may name one lead team. Every member but a guest
reads an initiative and may create, edit and post updates on one, unless its
lead team is private, when only that team's members see it at all and everyone
else gets the 404 an absent one gets. The projects it rolls up are narrowed to
the ones the caller can see, so an initiative never reveals work on a hidden
team, and a hidden sub-initiative or parent is left out of its tree. A
project joins initiatives through its own `initiative_ids`, so it may belong to
several, and joining or leaving one is an edit of that project alone. Only
the initiative's creator, its owner or a workspace admin deletes it.

An initiative may sit under a parent as a sub-initiative. The parent's rollup
takes in every project below it, and deleting an initiative lifts its
sub-initiatives up to its own parent rather than leaving them pointing at a row
that is gone.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Optional

from fastapi import HTTPException, status
from webbpulse.dynamodb import ConditionFailed, encode_start_key

from app.common import audit, document_templates, pulse
from app.common.api.dependencies.authz import AuthzContext
from app.common.api.dependencies.repositories import Repositories
from app.common.api.pagination import decode_offset_cursor, digest_scope, encode_offset_cursor, resume_key
from app.common.api.schemas.planning import (
    MAX_LIMIT,
    PROJECT_INITIATIVES_MAX,
    UPDATES_DEFAULT_LIMIT,
    InitiativeCreate,
    InitiativeRead,
    InitiativeUpdate,
    InitiativeUpdateCreate,
    InitiativeUpdatePatch,
    InitiativeUpdateRead,
    ProjectRead,
)
from app.common.body_versions import body_changed, body_condition, is_stale
from app.common.date_resolution import DateEdge, settle_date_fields, stored_resolution
from app.common.db.dynamo.base import utc_now
from app.common.db.dynamo.planning import (
    INITIATIVE_INDEX_KEY_ATTRIBUTES,
    INITIATIVE_STATUSES,
    Initiative,
    InitiativeUpdateRow,
    Project,
    index_start_key,
    initiative_key,
    initiative_update_key,
    initiative_update_prefix,
    new_planning_id,
)
from app.common.description_editor_writes import stamp_editor
from app.common.initiative_tree import MAX_INITIATIVE_DEPTH, InitiativeTree
from app.common.initiative_update_report import take_snapshot, update_report
from app.common.order_keys import order_key_first
from app.common.planning_rules import (
    can_see_initiative,
    forbidden,
    load_readable_project,
    not_found,
    require_project_editor,
    require_team_member,
    require_workspace_member,
    unprocessable,
    visible_project_teams,
    visible_team_ids,
)
from app.common.project_cadence import workspace_interval
from app.common.recent_updates import RECENT_UPDATE_SCAN, recent_updates
from app.common.update_thread_rules import summarise_threads

NOT_NULLABLE = ("name", "status")
"""Patch fields that may be omitted but never cleared, because every initiative has one."""

NO_TEAM = "none"
"""The team filter value that keeps only workspace level initiatives."""


def require_initiative_access(context: AuthzContext) -> None:
    """Hold that the caller is a workspace member rather than a guest, or 403.

    A guest sees only the teams it was invited to, and an initiative spans the
    workspace, so it is refused outright rather than shown a partial one.
    """
    if context.is_guest:
        raise forbidden()


def load_initiative(repositories: Repositories, context: AuthzContext, initiative_id: str) -> Initiative:
    """One initiative the caller can see, or a 403 for a guest and a 404 when absent or on a hidden private team."""
    require_initiative_access(context)
    initiative = repositories.planning.get_initiative(context.workspace_id, initiative_id)
    if initiative is None or not can_see_initiative(context, initiative):
        raise not_found()
    return initiative


def require_initiative_target(repositories: Repositories, context: AuthzContext, initiative_id: str) -> None:
    """Hold that a project may be put in one initiative, or 403 for a guest and 422 when absent or hidden."""
    require_initiative_access(context)
    initiative = repositories.planning.get_initiative(context.workspace_id, initiative_id)
    if initiative is None or not can_see_initiative(context, initiative):
        raise unprocessable(f"No such initiative: {initiative_id}")


def visible_initiatives(repositories: Repositories, context: AuthzContext) -> list[Initiative]:
    """Every initiative of the workspace the caller can see."""
    if context.is_guest:
        return []
    return [
        row for row in repositories.planning.list_initiatives(context.workspace_id) if can_see_initiative(context, row)
    ]


def visible_projects_by_initiative(repositories: Repositories, context: AuthzContext) -> dict[str, list[Project]]:
    """The projects the caller can see, grouped under every initiative each belongs to."""
    visible = set(visible_team_ids(repositories, context))
    grouped: dict[str, list[Project]] = {}
    for project in repositories.planning.list_projects(context.workspace_id):
        if project.initiative_ids and visible_project_teams(project, visible):
            for member_of in project.initiative_ids:
                grouped.setdefault(member_of, []).append(project)
    return grouped


def shared_projects_by_initiative(repositories: Repositories, context: AuthzContext) -> dict[str, list[Project]]:
    """The projects every workspace member can see, on at least one team that is not private, by initiative."""
    grouped: dict[str, list[Project]] = {}
    for project in repositories.planning.list_projects(context.workspace_id):
        if project.initiative_ids and any(not context.is_private_team(team) for team in project.team_ids):
            for member_of in project.initiative_ids:
                grouped.setdefault(member_of, []).append(project)
    return grouped


def initiative_tree(repositories: Repositories, workspace_id: str, *rows: Initiative) -> InitiativeTree:
    """The workspace's sub-initiative tree, with any freshly written rows taking the place of what the list read."""
    indexed = {row.initiative_id: row for row in repositories.planning.list_initiatives(workspace_id)}
    for row in rows:
        indexed[row.initiative_id] = row
    return InitiativeTree.build(indexed.values())


def rollup_projects(tree: InitiativeTree, grouped: Mapping[str, list[Project]], initiative_id: str) -> list[Project]:
    """The visible projects of an initiative and of every sub-initiative below it, its own first, each once.

    A project in both an initiative and one of its sub-initiatives counts once.
    """
    seen: dict[str, Project] = {}
    for node in tree.subtree(initiative_id):
        for project in grouped.get(node, []):
            seen.setdefault(project.project_id, project)
    return list(seen.values())


def _initiative_read(
    initiative: Initiative,
    tree: InitiativeTree,
    grouped: Mapping[str, list[Project]],
    default_interval_days: int,
    hidden: frozenset[str] = frozenset(),
) -> InitiativeRead:
    """One initiative in its response shape from an already built tree and project grouping.

    `hidden` names the initiatives the caller cannot see, which are dropped from
    its parents and sub-initiatives while their visible projects still roll up.
    """
    shown = initiative
    if initiative.parent_initiative_id in hidden:
        shown = initiative.model_copy(update={"parent_initiative_id": None})
    return InitiativeRead.from_row(
        shown,
        rollup_projects(tree, grouped, initiative.initiative_id),
        direct_project_ids=[project.project_id for project in grouped.get(initiative.initiative_id, [])],
        ancestors=[node for node in tree.ancestors(initiative.initiative_id) if node.initiative_id not in hidden],
        sub_initiative_ids=[child for child in tree.children.get(initiative.initiative_id, []) if child not in hidden],
        default_interval_days=default_interval_days,
    )


def hidden_initiative_ids(context: AuthzContext, rows: Iterable[Initiative]) -> frozenset[str]:
    """The ids among `rows` the caller cannot see."""
    return frozenset(row.initiative_id for row in rows if not can_see_initiative(context, row))


def initiative_scope(
    repositories: Repositories, context: AuthzContext, initiative: Initiative
) -> tuple[InitiativeTree, dict[str, list[Project]]]:
    """The tree and visible projects one initiative's read needs, read off its own branches once backfilled.

    Once `initiative_order_ready` answers true, the tree holds the initiative, its
    ancestors and its subtree alone, and the projects are read through the
    membership rows of its subtree, so the cost follows the initiative rather than
    the workspace. Before then both come from the whole-workspace read.

    Args:
        repositories: The repositories to read from.
        context: The caller and their workspace.
        initiative: The initiative read, as freshly written when it was just saved.

    Returns:
        A tree whose `ancestors`, `children` and `subtree` answer for the initiative,
        and the projects the caller can see grouped under each initiative of its subtree.
    """
    if not repositories.planning.initiative_order_ready():
        return (
            initiative_tree(repositories, context.workspace_id, initiative),
            visible_projects_by_initiative(repositories, context),
        )
    tree = _page_tree(repositories, context.workspace_id, [initiative])
    return tree, _visible_member_projects(repositories, context, tree.subtree(initiative.initiative_id))


def _visible_member_projects(
    repositories: Repositories, context: AuthzContext, initiative_ids: Iterable[str]
) -> dict[str, list[Project]]:
    """The projects the caller can see under each of `initiative_ids`, read through their membership rows.

    Args:
        repositories: The repositories to read from.
        context: The caller and their workspace.
        initiative_ids: The initiatives whose projects are read.

    Returns:
        Each initiative with a project mapped to the projects of it the caller can see.
    """
    visible = set(visible_team_ids(repositories, context))
    return {
        initiative_id: [project for project in projects if visible_project_teams(project, visible)]
        for initiative_id, projects in repositories.planning.initiative_projects(
            context.workspace_id, initiative_ids
        ).items()
    }


def read_initiative(repositories: Repositories, context: AuthzContext, initiative: Initiative) -> InitiativeRead:
    """One initiative in its response shape, rolled up from the projects this caller sees across its subtree."""
    tree, grouped = initiative_scope(repositories, context, initiative)
    return _initiative_read(
        initiative,
        tree,
        grouped,
        workspace_interval(repositories.workspaces, context.workspace_id),
        hidden_initiative_ids(context, tree.rows.values()),
    )


def get_initiative(repositories: Repositories, context: AuthzContext, initiative_id: str) -> InitiativeRead:
    """One initiative the caller may read, rolled up."""
    return read_initiative(repositories, context, load_initiative(repositories, context, initiative_id))


def list_initiatives(
    repositories: Repositories,
    context: AuthzContext,
    *,
    status_filter: Optional[str],
    cursor: Optional[str],
    limit: int,
    team_filter: Optional[str] = None,
) -> tuple[list[InitiativeRead], Optional[str]]:
    """One page of the initiatives the caller sees by target date, undated last, and the next cursor.

    `team_filter` keeps one lead team's initiatives, or with `none` only the
    workspace level ones; a team the caller cannot see answers an empty page.
    """
    require_initiative_access(context)
    if status_filter is not None and status_filter not in INITIATIVE_STATUSES:
        raise unprocessable(f"Unknown initiative status: {status_filter}")
    default_days = workspace_interval(repositories.workspaces, context.workspace_id)
    scope = f"initiatives:{context.workspace_id}:{status_filter or 'all'}:{team_filter or 'all'}"
    if repositories.planning.initiative_order_ready():
        return _keyed_initiative_page(
            repositories,
            context,
            _InitiativeFilter(status_filter, team_filter),
            default_days,
            cursor,
            limit,
            digest_scope(f"keyed:{scope}"),
        )
    grouped = visible_projects_by_initiative(repositories, context)
    rows = repositories.planning.list_initiatives(context.workspace_id)
    tree = InitiativeTree.build(rows)
    hidden = hidden_initiative_ids(context, rows)
    wanted_team = None if team_filter in (None, NO_TEAM) else team_filter
    bodies = [
        _initiative_read(row, tree, grouped, default_days, hidden)
        for row in rows
        if row.initiative_id not in hidden
        and (status_filter is None or row.status == status_filter)
        and (team_filter is None or row.team_id == wanted_team)
    ]
    offset = decode_offset_cursor(cursor, scope)
    window = bodies[offset : offset + limit]
    next_offset = offset + len(window)
    next_cursor = encode_offset_cursor(next_offset, scope) if next_offset < len(bodies) else None
    return window, next_cursor


@dataclass(frozen=True)
class _InitiativeFilter:
    """The row filters of one initiative list call.

    Attributes:
        status: The one status listed, or `None` for every status.
        team: The lead team listed, `none` for workspace level initiatives alone, or `None` for every one.
    """

    status: Optional[str]
    team: Optional[str]

    def keeps(self, context: AuthzContext, row: Initiative) -> bool:
        """Whether the caller can see an initiative and it passes the status and team filters.

        Args:
            context: The caller and their workspace.
            row: The stored initiative.

        Returns:
            True when the initiative belongs in the list.
        """
        if not can_see_initiative(context, row):
            return False
        if self.status is not None and row.status != self.status:
            return False
        return self.team is None or row.team_id == (None if self.team == NO_TEAM else self.team)


def _keyed_initiative_page(
    repositories: Repositories,
    context: AuthzContext,
    listed: _InitiativeFilter,
    default_days: int,
    cursor: Optional[str],
    limit: int,
    scope: str,
) -> tuple[list[InitiativeRead], Optional[str]]:
    """One page of the initiative list, read off the initiative order index.

    The cursor is the index key the previous page ended on. The tree each body
    needs is built from the page's initiatives, their ancestors and their
    subtrees alone, and the projects rolled up are read through the membership
    rows of those initiatives, so a page never reads the whole workspace.

    Args:
        repositories: The repositories to read from.
        context: The caller and their workspace.
        listed: The row filters of this call.
        default_days: The workspace's initiative update interval, for each body.
        cursor: The previous page's cursor, or `None` for the first page.
        limit: The most initiatives to answer.
        scope: The digest a cursor is bound to.

    Returns:
        The page's initiatives and the next page's cursor, or `None` at the end.
    """
    workspace_id = context.workspace_id
    start_key = index_start_key(resume_key(cursor, scope), INITIATIVE_INDEX_KEY_ATTRIBUTES, workspace_id)
    rows, last_key = repositories.planning.page_initiatives(
        workspace_id, limit=limit, start_key=start_key, keep=lambda row: listed.keeps(context, row)
    )
    tree = _page_tree(repositories, workspace_id, rows)
    grouped = _visible_member_projects(repositories, context, tree.rows)
    hidden = hidden_initiative_ids(context, tree.rows.values())
    window = [_initiative_read(row, tree, grouped, default_days, hidden) for row in rows]
    return window, encode_start_key(last_key, scope=scope) if last_key is not None else None


def _page_tree(repositories: Repositories, workspace_id: str, rows: list[Initiative]) -> InitiativeTree:
    """The part of the sub-initiative tree a page of initiatives needs: each one's ancestors and subtree.

    Ancestors are read by key one level at a time and subtrees through the parent
    index one parent at a time, so the reads follow the page's own branches.
    Every walk stops at an initiative already read, so a cycle that slipped in
    reads as a cut branch, as `InitiativeTree` reads it.

    Args:
        repositories: The repositories to read from.
        workspace_id: The workspace the page belongs to.
        rows: The page's initiatives.

    Returns:
        A tree whose `ancestors`, `children` and `subtree` answer for every page initiative
        as the whole workspace's tree would, its rows in the list's order so children
        come out in the same order too.
    """
    known = {row.initiative_id: row for row in rows}
    wanted = {row.parent_initiative_id for row in rows if row.parent_initiative_id}
    for _ in range(MAX_INITIATIVE_DEPTH):
        wanted -= set(known)
        if not wanted:
            break
        parents = repositories.planning.get_initiatives(workspace_id, wanted)
        known.update((parent.initiative_id, parent) for parent in parents)
        wanted = {parent.parent_initiative_id for parent in parents if parent.parent_initiative_id}
    frontier = [row.initiative_id for row in rows]
    expanded: set[str] = set()
    while frontier:
        next_frontier: list[str] = []
        for parent_id in frontier:
            if parent_id in expanded:
                continue
            expanded.add(parent_id)
            for child in repositories.planning.initiative_children(workspace_id, parent_id):
                if child.initiative_id not in known:
                    known[child.initiative_id] = child
                next_frontier.append(child.initiative_id)
        frontier = next_frontier
    ordered = sorted(
        known.values(), key=lambda row: (row.target_date is None, row.target_date or "", row.initiative_id)
    )
    return InitiativeTree.build(ordered)


def require_parent(
    repositories: Repositories, context: AuthzContext, initiative_id: Optional[str], parent_id: str
) -> None:
    """Hold that an initiative may sit under a parent: 422 for a hidden or missing parent, a cycle or a deep chain."""
    tree = initiative_tree(repositories, context.workspace_id)
    parent = tree.rows.get(parent_id)
    if parent is not None and not can_see_initiative(context, parent):
        raise unprocessable(f"No such initiative: {parent_id}")
    refusal = tree.refusal(initiative_id, parent_id)
    if refusal is not None:
        raise unprocessable(refusal)


def record_team_change(
    repositories: Repositories, context: AuthzContext, initiative: Initiative, previous_team_id: Optional[str]
) -> None:
    """Audit a change of an initiative's lead team, a new one with a team counting as a change from none."""
    if initiative.team_id == previous_team_id:
        return
    audit.record(
        repositories,
        context,
        "initiative.team_changed",
        target_type="initiative",
        target_id=initiative.initiative_id,
        target_label=initiative.name,
        before={"team_id": previous_team_id},
        after={"team_id": initiative.team_id},
    )


def create_initiative(repositories: Repositories, context: AuthzContext, payload: InitiativeCreate) -> InitiativeRead:
    """Create an initiative with no projects yet, under a parent when one is named; any member but a guest may.

    It is placed first in the shared manual order, the way a new project is.
    """
    require_initiative_access(context)
    if payload.owner_id is not None:
        require_workspace_member(repositories, context, payload.owner_id)
    if payload.team_id is not None:
        require_team_member(repositories, context, payload.team_id)
    if payload.parent_initiative_id is not None:
        require_parent(repositories, context, None, payload.parent_initiative_id)
    first = order_key_first(row.sort_order for row in repositories.planning.list_initiatives(context.workspace_id))
    initiative_id = new_planning_id()
    initiative = Initiative(
        workspace_id=context.workspace_id,
        planning_key=initiative_key(initiative_id),
        initiative_id=initiative_id,
        name=payload.name,
        description=payload.description,
        owner_id=payload.owner_id,
        team_id=payload.team_id,
        parent_initiative_id=payload.parent_initiative_id,
        status=payload.status,
        health=payload.health,
        start_date=payload.start_date,
        start_date_resolution=stored_resolution(payload.start_date_resolution),
        target_date=payload.target_date,
        target_date_resolution=stored_resolution(payload.target_date_resolution),
        update_interval_days=payload.update_interval_days,
        sort_order=first,
        created_by=context.user_id,
    )
    initiative = stamp_editor(repositories, context, None, initiative, initiative.created_at)
    try:
        created = repositories.planning.create_initiative(initiative)
    except ConditionFailed as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"error_code": "CONFLICT", "message": "That initiative already exists"},
        ) from exc
    record_team_change(repositories, context, created, None)
    return read_initiative(repositories, context, created)


def update_initiative(
    repositories: Repositories, context: AuthzContext, initiative_id: str, payload: InitiativeUpdate
) -> InitiativeRead:
    """Patch an initiative's fields; null clears the description, owner, team, health, date, cadence or parent.

    A new lead team must be one the caller writes in, as a project's team must;
    clearing it makes the initiative workspace level. `base_body_version` guards
    a new description the way a project patch's does: a stale one is the
    `BODY_CHANGED` 409, and the write is conditioned on the text still being the
    one read. A changed description names the caller as its editor.
    """
    existing = load_initiative(repositories, context, initiative_id)
    fields: dict[str, Any] = payload.model_dump(exclude_unset=True, exclude={"base_body_version"})
    base = payload.base_body_version
    guarded = (
        base is not None and "description" in fields and (fields["description"] or "") != (existing.description or "")
    )
    if guarded and is_stale(base, existing.description):
        raise body_changed(existing.description)
    for name in NOT_NULLABLE:
        if name in fields and fields[name] is None:
            raise unprocessable(f"{name} must not be null")
    owner_id = fields.get("owner_id")
    if owner_id is not None and owner_id != existing.owner_id:
        require_workspace_member(repositories, context, owner_id)
    team_id = fields.get("team_id")
    if team_id is not None and team_id != existing.team_id:
        require_team_member(repositories, context, team_id)
    parent_id = fields.get("parent_initiative_id")
    if parent_id is not None and parent_id != existing.parent_initiative_id:
        require_parent(repositories, context, existing.initiative_id, parent_id)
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
    if updated.start_date and updated.target_date and updated.target_date < updated.start_date:
        raise unprocessable("target_date must not be before start_date")
    try:
        stored = repositories.planning.replace_initiative(
            updated, condition=body_condition(existing.description, "description") if guarded else None
        )
    except ConditionFailed as exc:
        if guarded:
            current = repositories.planning.get_initiative(context.workspace_id, initiative_id)
            if current is not None and is_stale(base, current.description):
                raise body_changed(current.description) from exc
        raise not_found() from exc
    if "health" in fields:
        pulse.record_health_change(
            repositories,
            context,
            subject_type="initiative",
            subject_id=stored.initiative_id,
            health=stored.health,
            previous_health=existing.health,
        )
    record_team_change(repositories, context, stored, existing.team_id)
    return read_initiative(repositories, context, stored)


def can_delete_initiative(context: AuthzContext, initiative: Initiative) -> bool:
    """Whether the caller may delete one initiative: its creator, its owner or a workspace admin."""
    return context.acts_as_workspace_admin or context.user_id in (initiative.created_by, initiative.owner_id)


def delete_initiative(repositories: Repositories, context: AuthzContext, initiative_id: str) -> None:
    """Delete an initiative with its updates and documents, leaving every project it held in place outside it.

    Every project carrying it is detached, the ones on teams the caller cannot
    see included, so no project is left pointing at an initiative that is gone.
    Its sub-initiatives move up to its own parent, which keeps them within the
    depth cap since each sits one level higher than before.
    """
    initiative = load_initiative(repositories, context, initiative_id)
    if not can_delete_initiative(context, initiative):
        raise forbidden()
    for project in repositories.planning.list_projects(context.workspace_id):
        if initiative.initiative_id in project.initiative_ids:
            kept = [other for other in project.initiative_ids if other != initiative.initiative_id]
            repositories.planning.set_project_initiatives(context.workspace_id, project.project_id, kept)
    for child in repositories.planning.list_initiatives(context.workspace_id):
        if child.parent_initiative_id == initiative.initiative_id:
            lifted = child.model_copy(
                update={"parent_initiative_id": initiative.parent_initiative_id, "updated_at": utc_now()}
            )
            try:
                repositories.planning.replace_initiative(lifted)
            except ConditionFailed:
                continue
    repositories.planning.delete_initiative_updates(context.workspace_id, initiative.initiative_id)
    repositories.documents.delete_for_parent(context.workspace_id, "initiative", initiative.initiative_id)
    repositories.planning.delete(context.workspace_id, initiative.planning_key)


def _membership_project(
    repositories: Repositories, context: AuthzContext, initiative_id: str, project_id: str
) -> tuple[Initiative, Project, list[str]]:
    """The initiative, a project the caller may edit and its visible teams, for a membership change."""
    initiative = load_initiative(repositories, context, initiative_id)
    project, teams = load_readable_project(repositories, context, project_id)
    require_project_editor(repositories, context, teams)
    return initiative, project, teams


def _project_read(repositories: Repositories, context: AuthzContext, project: Project, teams: list[str]) -> ProjectRead:
    """One project as the caller reads it after a membership change.

    Built from the row the write returned rather than a fresh read, which may
    not yet see the change.
    """
    return ProjectRead.from_row(
        project, teams, default_interval_days=workspace_interval(repositories.workspaces, context.workspace_id)
    )


def add_project_to_initiative(
    repositories: Repositories, context: AuthzContext, initiative_id: str, project_id: str
) -> ProjectRead:
    """Add an initiative to a project's set, keeping every other initiative it was in."""
    initiative, project, teams = _membership_project(repositories, context, initiative_id, project_id)
    if initiative.initiative_id not in project.initiative_ids:
        if len(project.initiative_ids) >= PROJECT_INITIATIVES_MAX:
            raise unprocessable(f"A project may belong to at most {PROJECT_INITIATIVES_MAX} initiatives")
        written = repositories.planning.set_project_initiatives(
            context.workspace_id, project.project_id, [*project.initiative_ids, initiative.initiative_id]
        )
        if written is None:
            raise not_found()
        project = written
    return _project_read(repositories, context, project, teams)


def remove_project_from_initiative(
    repositories: Repositories, context: AuthzContext, initiative_id: str, project_id: str
) -> ProjectRead:
    """Take a project out of one initiative, leaving the others it is in, or 404 when it is not in that one."""
    initiative, project, teams = _membership_project(repositories, context, initiative_id, project_id)
    if initiative.initiative_id not in project.initiative_ids:
        raise not_found()
    kept = [other for other in project.initiative_ids if other != initiative.initiative_id]
    written = repositories.planning.set_project_initiatives(context.workspace_id, project.project_id, kept)
    if written is None:
        raise not_found()
    return _project_read(repositories, context, written, teams)


def update_cursor_scope(workspace_id: str, initiative_id: str) -> str:
    """The scope a feed cursor is minted under, so it only resumes the same feed."""
    return f"initiative_updates:{workspace_id}:{initiative_id}"


def _start_key(cursor: str | None, workspace_id: str, initiative_id: str) -> Mapping[str, Any] | None:
    """A decoded cursor, or `None` when it would resume outside this initiative's updates."""
    start = resume_key(cursor, update_cursor_scope(workspace_id, initiative_id))
    if start is None:
        return None
    if start.get("workspace_id") != workspace_id:
        return None
    if not str(start.get("planning_key", "")).startswith(initiative_update_prefix(initiative_id)):
        return None
    return start


def can_edit_update(context: AuthzContext, initiative: Initiative, update: InitiativeUpdateRow) -> bool:
    """Whether the caller may edit or delete one update: its author, the initiative's owner or a workspace admin."""
    if context.acts_as_workspace_admin:
        return True
    return context.user_id in (update.author_id, initiative.owner_id)


def _update_read(context: AuthzContext, initiative: Initiative, update: InitiativeUpdateRow) -> InitiativeUpdateRead:
    """One update in its response shape, with this caller's edit right."""
    return InitiativeUpdateRead.from_row(
        update,
        can_edit=can_edit_update(context, initiative, update),
        report=update_report(update.snapshot, update.previous_snapshot, update.hide_details),
    )


def _summarised(
    repositories: Repositories, context: AuthzContext, initiative: Initiative, rows: list[InitiativeUpdateRead]
) -> list[InitiativeUpdateRead]:
    """Updates with each one's reaction groups and reply count filled in from its thread."""
    return summarise_threads(
        context,
        repositories.planning.initiative_update_threads,
        initiative.initiative_id,
        rows,
        lambda row: row.update_id,
    )


def list_initiative_updates(
    repositories: Repositories,
    context: AuthzContext,
    initiative_id: str,
    *,
    cursor: str | None,
    limit: int | None,
) -> tuple[list[InitiativeUpdateRead], str | None]:
    """One page of an initiative's updates, newest first, and the next cursor."""
    initiative = load_initiative(repositories, context, initiative_id)
    size = max(1, min(limit or UPDATES_DEFAULT_LIMIT, MAX_LIMIT))
    rows, last_key = repositories.planning.list_initiative_updates(
        context.workspace_id,
        initiative.initiative_id,
        limit=size,
        start_key=_start_key(cursor, context.workspace_id, initiative.initiative_id),
    )
    return (
        _summarised(repositories, context, initiative, [_update_read(context, initiative, row) for row in rows]),
        encode_start_key(last_key, scope=update_cursor_scope(context.workspace_id, initiative.initiative_id)),
    )


def create_initiative_update(
    repositories: Repositories, context: AuthzContext, initiative_id: str, payload: InitiativeUpdateCreate
) -> InitiativeUpdateRead:
    """Post an update on an initiative, from a workspace document template when one is named, and mirror its health.

    The update records where the initiative stands now beside the snapshot the
    update before it recorded, which is what its progress report diffs. The
    answer names any other update posted around the same time, read after the
    write so two authors racing each other both find out.
    """
    initiative = load_initiative(repositories, context, initiative_id)
    body = document_templates.fill_update_body(repositories, context, [], payload.body, payload.template_id)
    previous = repositories.planning.latest_initiative_update(context.workspace_id, initiative.initiative_id)
    projects = rollup_projects(
        initiative_tree(repositories, context.workspace_id),
        shared_projects_by_initiative(repositories, context),
        initiative.initiative_id,
    )
    update_id = new_planning_id()
    update = InitiativeUpdateRow(
        workspace_id=context.workspace_id,
        planning_key=initiative_update_key(initiative.initiative_id, update_id),
        update_id=update_id,
        initiative_id=initiative.initiative_id,
        body=body,
        health=payload.health,
        author_id=context.user_id,
        source=context.source,
        snapshot=take_snapshot(repositories, initiative, projects, payload.health),
        previous_snapshot=previous.snapshot if previous is not None else None,
        hide_details=payload.hide_details,
    )
    try:
        created = repositories.planning.create_initiative_update(update)
    except ConditionFailed as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"error_code": "CONFLICT", "message": "That update already exists"},
        ) from exc
    repositories.planning.record_initiative_health(
        context.workspace_id, initiative.initiative_id, health=created.health, last_update_at=created.created_at
    )
    pulse.record_initiative_update(repositories, created, initiative.health)
    newest, _ = repositories.planning.list_initiative_updates(
        context.workspace_id, initiative.initiative_id, limit=RECENT_UPDATE_SCAN
    )
    return _update_read(context, initiative, created).model_copy(
        update={"recent_updates": recent_updates(repositories, created, newest)}
    )


def initiative_template_offer(
    repositories: Repositories, context: AuthzContext, initiative_id: str
) -> document_templates.Offer:
    """The document templates an initiative offers, the workspace's, or the initiative's 403 or 404."""
    load_initiative(repositories, context, initiative_id)
    return document_templates.offer(repositories, context, [])


def _load_editable_update(
    repositories: Repositories, context: AuthzContext, initiative_id: str, update_id: str
) -> tuple[Initiative, InitiativeUpdateRow]:
    """An initiative and one of its updates the caller may change."""
    initiative = load_initiative(repositories, context, initiative_id)
    update = repositories.planning.get_initiative_update(context.workspace_id, initiative.initiative_id, update_id)
    if update is None:
        raise not_found()
    if not can_edit_update(context, initiative, update):
        raise forbidden()
    return initiative, update


def _is_latest(repositories: Repositories, update: InitiativeUpdateRow) -> bool:
    """Whether one update is its initiative's newest, the one the initiative row mirrors."""
    latest = repositories.planning.latest_initiative_update(update.workspace_id, update.initiative_id)
    return latest is not None and latest.update_id == update.update_id


def _carry_health_forward(
    repositories: Repositories, stored: InitiativeUpdateRow, following: InitiativeUpdateRow
) -> None:
    """Hold the next update's report to an edited health, since it diffs against this update's.

    The next update's own edit state is left alone: nobody rewrote what it says.
    """
    if following.previous_snapshot is None:
        return
    previous = following.previous_snapshot.model_copy(update={"health": stored.health})
    try:
        repositories.planning.replace_initiative_update(following.model_copy(update={"previous_snapshot": previous}))
    except ConditionFailed:
        return


def update_initiative_update(
    repositories: Repositories,
    context: AuthzContext,
    initiative_id: str,
    update_id: str,
    payload: InitiativeUpdatePatch,
) -> InitiativeUpdateRead:
    """Edit an update's body, health or report visibility; a health change on the newest one moves the initiative.

    The snapshot records the health the update called, so a health edit rewrites
    it too, and the report's health line never contradicts the update's pill.
    """
    initiative, existing = _load_editable_update(repositories, context, initiative_id, update_id)
    fields: dict[str, Any] = payload.model_dump(exclude_unset=True)
    for name in ("body", "health", "hide_details"):
        if name in fields and fields[name] is None:
            raise unprocessable(f"{name} must not be null")
    if not fields:
        return _summarised(repositories, context, initiative, [_update_read(context, initiative, existing)])[0]
    now = utc_now()
    rewritten = bool(fields.keys() - {"hide_details"})
    stamps = {"updated_at": now, "edited_at": now} if rewritten else {"updated_at": now}
    if "health" in fields and existing.snapshot is not None:
        fields["snapshot"] = existing.snapshot.model_copy(update={"health": fields["health"]})
    edited = existing.model_copy(update={**fields, **stamps})
    try:
        stored = repositories.planning.replace_initiative_update(edited)
    except ConditionFailed as exc:
        raise not_found() from exc
    if stored.health != existing.health:
        following = repositories.planning.next_initiative_update(stored)
        if following is None:
            repositories.planning.record_initiative_health(
                context.workspace_id, stored.initiative_id, health=stored.health, last_update_at=stored.created_at
            )
        else:
            _carry_health_forward(repositories, stored, following)
    if rewritten:
        pulse.revise_update(
            repositories, context.workspace_id, stored.update_id, body=stored.body, health=stored.health, edited_at=now
        )
    return _summarised(repositories, context, initiative, [_update_read(context, initiative, stored)])[0]


def delete_initiative_update(
    repositories: Repositories, context: AuthzContext, initiative_id: str, update_id: str
) -> None:
    """Delete an update and its thread; removing the newest one falls the initiative back to the one before it."""
    _, existing = _load_editable_update(repositories, context, initiative_id, update_id)
    was_latest = _is_latest(repositories, existing)
    if not repositories.planning.delete(context.workspace_id, existing.planning_key):
        raise not_found()
    repositories.planning.initiative_update_threads.delete_thread(
        context.workspace_id, existing.initiative_id, existing.update_id
    )
    pulse.remove_update(repositories, context.workspace_id, existing.update_id)
    if not was_latest:
        return
    previous = repositories.planning.latest_initiative_update(context.workspace_id, existing.initiative_id)
    repositories.planning.record_initiative_health(
        context.workspace_id,
        existing.initiative_id,
        health=previous.health if previous is not None else None,
        last_update_at=previous.created_at if previous is not None else None,
    )
