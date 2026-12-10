"""Project update list, create, edit and delete, shared by the update routes and the MCP tools.

Held in `common` because the integrations image may not import another domain's
code, and an update an agent posts must pass the same edit rights and move the
project's health the same way a person's does.

The newest update is what the project row mirrors: posting one sets the
project's `health` and `last_update_at`, editing the newest one re-applies its
health, and deleting the newest one falls back to the one before it.
"""

from __future__ import annotations

from typing import Any, Mapping

from fastapi import HTTPException, status
from webbpulse.dynamodb import ConditionFailed, encode_start_key

from app.common import document_templates, pulse
from app.common.api.dependencies.authz import AuthzContext
from app.common.api.dependencies.repositories import Repositories
from app.common.api.pagination import resume_key
from app.common.api.schemas.planning import (
    MAX_LIMIT,
    UPDATES_DEFAULT_LIMIT,
    ProjectUpdateCreate,
    ProjectUpdatePatch,
    ProjectUpdateRead,
)
from app.common.db.dynamo.base import utc_now
from app.common.db.dynamo.planning import (
    Project,
    ProjectUpdateRow,
    new_planning_id,
    project_update_key,
    project_update_prefix,
)
from app.common.planning_rules import (
    forbidden,
    load_readable_project,
    not_found,
    require_project_editor,
    team_role,
    unprocessable,
)
from app.common.project_update_report import take_snapshot
from app.common.project_update_threads import summarise_updates
from app.common.recent_updates import RECENT_UPDATE_SCAN, recent_updates


def cursor_scope(workspace_id: str, project_id: str) -> str:
    """The scope a feed cursor is minted under, so it only resumes the same feed."""
    return f"project_updates:{workspace_id}:{project_id}"


def _start_key(cursor: str | None, workspace_id: str, project_id: str) -> Mapping[str, Any] | None:
    """A decoded cursor, or `None` when it would resume outside this project's updates.

    The cursor is not signed, so the key it carries is held to this workspace and
    this project's prefix rather than trusted to be the one the feed minted.
    """
    start = resume_key(cursor, cursor_scope(workspace_id, project_id))
    if start is None:
        return None
    if start.get("workspace_id") != workspace_id:
        return None
    if not str(start.get("planning_key", "")).startswith(project_update_prefix(project_id)):
        return None
    return start


def can_edit_update(
    repositories: Repositories, context: AuthzContext, teams: list[str], update: ProjectUpdateRow
) -> bool:
    """Whether the caller may edit or delete one update.

    Its author may, and so may a workspace admin or an admin of any of the
    project's teams the caller sees, who moderate what is posted there.
    """
    if update.author_id == context.user_id or context.acts_as_workspace_admin:
        return True
    return any(team_role(repositories, context, team_id) == "admin" for team_id in teams)


def _read(
    repositories: Repositories, context: AuthzContext, teams: list[str], update: ProjectUpdateRow
) -> ProjectUpdateRead:
    """One update in its response shape, with this caller's edit right."""
    return ProjectUpdateRead.from_row(update, can_edit=can_edit_update(repositories, context, teams, update))


def list_project_updates(
    repositories: Repositories,
    context: AuthzContext,
    project_id: str,
    *,
    cursor: str | None,
    limit: int | None,
) -> tuple[list[ProjectUpdateRead], str | None]:
    """One page of a readable project's updates, newest first, and the next cursor."""
    project, teams = load_readable_project(repositories, context, project_id)
    size = max(1, min(limit or UPDATES_DEFAULT_LIMIT, MAX_LIMIT))
    rows, last_key = repositories.planning.list_project_updates(
        context.workspace_id,
        project.project_id,
        limit=size,
        start_key=_start_key(cursor, context.workspace_id, project.project_id),
    )
    return (
        summarise_updates(repositories, context, [_read(repositories, context, teams, row) for row in rows]),
        encode_start_key(last_key, scope=cursor_scope(context.workspace_id, project.project_id)),
    )


def create_project_update(
    repositories: Repositories, context: AuthzContext, project_id: str, payload: ProjectUpdateCreate
) -> ProjectUpdateRead:
    """Post an update on a project the caller may edit, from a document template when one is named.

    The update records where the project stands now beside the snapshot the
    update before it recorded, which is what its progress report diffs. The
    answer names any other update posted around the same time, read after the
    write so two authors racing each other both find out.
    """
    project, teams = load_readable_project(repositories, context, project_id)
    require_project_editor(repositories, context, teams)
    body = document_templates.fill_update_body(repositories, context, teams, payload.body, payload.template_id)
    previous = repositories.planning.latest_project_update(context.workspace_id, project.project_id)
    update_id = new_planning_id()
    update = ProjectUpdateRow(
        workspace_id=context.workspace_id,
        planning_key=project_update_key(project.project_id, update_id),
        update_id=update_id,
        project_id=project.project_id,
        body=body,
        health=payload.health,
        author_id=context.user_id,
        source=context.source,
        snapshot=take_snapshot(repositories, project),
        previous_snapshot=previous.snapshot if previous is not None else None,
        hide_details=payload.hide_details,
    )
    try:
        created = repositories.planning.create_project_update(update)
    except ConditionFailed as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"error_code": "CONFLICT", "message": "That update already exists"},
        ) from exc
    repositories.planning.record_project_health(
        context.workspace_id, project.project_id, health=created.health, last_update_at=created.created_at
    )
    pulse.record_project_update(repositories, created, project.health)
    newest, _ = repositories.planning.list_project_updates(
        context.workspace_id, project.project_id, limit=RECENT_UPDATE_SCAN
    )
    return _read(repositories, context, teams, created).model_copy(
        update={"recent_updates": recent_updates(repositories, created, newest)}
    )


def _load_editable(
    repositories: Repositories, context: AuthzContext, project_id: str, update_id: str
) -> tuple[Project, list[str], ProjectUpdateRow]:
    """A readable project, its visible teams and one of its updates the caller may change."""
    project, teams = load_readable_project(repositories, context, project_id)
    update = repositories.planning.get_project_update(context.workspace_id, project.project_id, update_id)
    if update is None:
        raise not_found()
    if not can_edit_update(repositories, context, teams, update):
        raise forbidden()
    return project, teams, update


def _is_latest(repositories: Repositories, update: ProjectUpdateRow) -> bool:
    """Whether one update is its project's newest, the one the project row mirrors."""
    latest = repositories.planning.latest_project_update(update.workspace_id, update.project_id)
    return latest is not None and latest.update_id == update.update_id


def update_project_update(
    repositories: Repositories,
    context: AuthzContext,
    project_id: str,
    update_id: str,
    payload: ProjectUpdatePatch,
) -> ProjectUpdateRead:
    """Edit an update's body, health or report visibility; a health change on the newest one moves the project."""
    _, teams, existing = _load_editable(repositories, context, project_id, update_id)
    fields: dict[str, Any] = payload.model_dump(exclude_unset=True)
    for name in ("body", "health", "hide_details"):
        if name in fields and fields[name] is None:
            raise unprocessable(f"{name} must not be null")
    if not fields:
        return summarise_updates(repositories, context, [_read(repositories, context, teams, existing)])[0]
    now = utc_now()
    rewritten = bool(fields.keys() - {"hide_details"})
    stamps = {"updated_at": now, "edited_at": now} if rewritten else {"updated_at": now}
    edited = existing.model_copy(update={**fields, **stamps})
    try:
        stored = repositories.planning.replace_project_update(edited)
    except ConditionFailed as exc:
        raise not_found() from exc
    if stored.health != existing.health and _is_latest(repositories, stored):
        repositories.planning.record_project_health(
            context.workspace_id, stored.project_id, health=stored.health, last_update_at=stored.created_at
        )
    if rewritten:
        pulse.revise_update(
            repositories, context.workspace_id, stored.update_id, body=stored.body, health=stored.health, edited_at=now
        )
    return summarise_updates(repositories, context, [_read(repositories, context, teams, stored)])[0]


def delete_project_update(repositories: Repositories, context: AuthzContext, project_id: str, update_id: str) -> None:
    """Delete an update; removing the newest one falls the project back to the one before it.

    With no update left the project keeps the health it last reported, as a
    health set by hand would stay, and only `last_update_at` is cleared. The
    update's replies and reactions go with it.
    """
    _, _, existing = _load_editable(repositories, context, project_id, update_id)
    was_latest = _is_latest(repositories, existing)
    if not repositories.planning.delete(context.workspace_id, existing.planning_key):
        raise not_found()
    repositories.planning.update_threads.delete_thread(context.workspace_id, existing.project_id, existing.update_id)
    pulse.remove_update(repositories, context.workspace_id, existing.update_id)
    if not was_latest:
        return
    previous = repositories.planning.latest_project_update(context.workspace_id, existing.project_id)
    repositories.planning.record_project_health(
        context.workspace_id,
        existing.project_id,
        health=previous.health if previous is not None else None,
        last_update_at=previous.created_at if previous is not None else None,
    )
