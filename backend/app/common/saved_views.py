"""Saved view reads and writes, shared by the view routes and the MCP tools.

Held in `common` because the integrations image may not import another domain's
code, and which views a caller may read or change is decided once. Reads are built
from what the caller may read rather than filtered afterwards. A personal view is
its owner's alone, a team view needs team membership to create and its owner or a
team admin to change or delete, and a workspace view is read by every member but a
guest and changed by its owner or a workspace admin. Handing a shared view to
another member is its owner's or a workspace admin's call alone.
"""

from __future__ import annotations

from typing import Any, Optional, Sequence

from fastapi import HTTPException, status
from webbpulse.dynamodb import ConditionFailed

from app.common import audit
from app.common.api.dependencies.authz import AuthzContext
from app.common.api.dependencies.repositories import Repositories
from app.common.api.schemas.projects_display import ProjectsDisplay, stored_projects_display
from app.common.api.schemas.views import (
    DISPLAY_SWITCHES,
    ViewCreate,
    ViewRead,
    ViewUpdate,
    completed_window_of,
    invalid_project_filter_keys,
    malformed_filter_keys,
    stored_visible_properties,
    unknown_filter_keys,
)
from app.common.db.dynamo.base import utc_now
from app.common.db.dynamo.views import FAVORITES_MAX, FavoriteItem, SavedView, new_view_id, view_key_for
from app.common.filter_resolution import resolve_stored_team_filters
from app.common.issue_rules import (
    not_found,
    require_team_member,
    require_team_reader,
    team_role,
    unprocessable,
    visible_team_ids,
)

FORBIDDEN = {"error_code": "FORBIDDEN", "message": "Not allowed"}


def invalid_filter(unknown: Sequence[str]) -> HTTPException:
    """The contract's `INVALID_FILTER` 422, naming the keys outside the set or of the wrong shape."""
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail={
            "error_code": "INVALID_FILTER",
            "message": f"filter carries unknown or malformed keys: {', '.join(unknown)}",
        },
    )


def readable_views(
    repositories: Repositories,
    context: AuthzContext,
    scope: str,
    team_id: Optional[str],
    entity: Optional[str] = None,
) -> list[SavedView]:
    """Saved views the caller may read, narrowed by scope and what they list, in name order.

    `mine` is the caller's own views, `team` the shared views of one team or of
    every team they can see, `workspace` the views shared with the whole
    workspace, and `all` every one of those. For a guest the teams are only the
    ones they hold a membership in, and workspace views are not theirs to read.
    `entity` keeps only issue views or only project views when set.
    """
    rows: list[SavedView] = []

    if scope in ("mine", "all"):
        rows.extend(repositories.views.list_personal(context.workspace_id, context.user_id))

    if scope in ("workspace", "all") and not context.is_guest and not team_id:
        rows.extend(repositories.views.list_workspace(context.workspace_id))

    if scope in ("team", "all"):
        if team_id:
            require_team_reader(repositories, context, team_id)
            wanted = [team_id]
        else:
            wanted = visible_team_ids(repositories, context)
        rows.extend(repositories.views.list_for_teams(context.workspace_id, wanted))

    if scope == "mine" and team_id:
        rows = [row for row in rows if row.team_id == team_id]

    if entity is not None:
        rows = [row for row in rows if row.lists_projects == (entity == "projects")]

    return sorted(rows, key=lambda row: (row.name.lower(), row.view_id))


def load_visible_view(repositories: Repositories, context: AuthzContext, view_id: str) -> SavedView:
    """One saved view the caller may read, or a 404.

    Looked for only under the keys this caller could hold, their own personal key
    and the team keys of the teams they can see, so a view they may not read is
    never found rather than found and refused.
    """
    view = repositories.views.find(
        context.workspace_id,
        view_id,
        context.user_id,
        visible_team_ids(repositories, context),
        workspace_shared=not context.is_guest,
    )
    if view is None:
        raise not_found()
    return view


def require_view_writer(repositories: Repositories, context: AuthzContext, view: SavedView) -> None:
    """Hold that the caller may change one saved view, or 403.

    A personal view is its owner's alone, a team view is the owner's or a team
    admin's, and a workspace view the owner's or a workspace admin's. The view was
    already found, so only the verb is in doubt.
    """
    if view.owner_id == context.user_id:
        return
    if view.scope == "workspace" and context.acts_as_workspace_admin:
        return
    if view.team_id and (context.acts_as_workspace_admin or team_role(repositories, context, view.team_id) == "admin"):
        return
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=FORBIDDEN)


def may_change_owner(context: AuthzContext, view: SavedView) -> bool:
    """Whether the caller may hand a view to someone else: its owner or a workspace admin."""
    return view.owner_id == context.user_id or context.acts_as_workspace_admin


def check_new_owner(
    repositories: Repositories, context: AuthzContext, view: SavedView, owner: str, *, shared: Optional[bool] = None
) -> None:
    """Hold that a view may pass to this member, or refuse.

    Only the owner or a workspace admin hands a view over, and only a shared one:
    a personal view lives under its owner's key and nobody else can read it.
    `shared` is a move the same patch makes, judged as already made. The new
    owner must be a member who can read the view, so a guest takes only a view of
    a team they belong to, and a private team's view stays with its members.
    """
    if not may_change_owner(context, view):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=FORBIDDEN)
    scope = view.scope
    if shared is not None and not view.team_id:
        scope = "workspace" if shared else "personal"
    if scope == "personal":
        raise unprocessable("Share a personal view with a team or the workspace before changing its owner")
    membership = repositories.memberships.get(context.workspace_id, owner)
    if membership is None:
        raise unprocessable("The new owner must be a member of this workspace")
    team = view.team_id
    if membership.role == "guest":
        if team is None or repositories.memberships.get_team_membership(context.workspace_id, team, owner) is None:
            raise unprocessable("The new owner cannot read this view")
    if team and repositories.memberships.is_private_team(context.workspace_id, team):
        if repositories.memberships.get_team_membership(context.workspace_id, team, owner) is None:
            raise unprocessable("The new owner cannot read this view")


def check_filter(value: Optional[dict[str, Any]], entity: str = "issues") -> None:
    """Refuse a filter the issue list, or for a project view the projects page, could not run, naming the keys."""
    if entity == "projects":
        bad = invalid_project_filter_keys(value)
    else:
        bad = sorted(set(unknown_filter_keys(value)) | set(malformed_filter_keys(value)))
    if bad:
        raise invalid_filter(bad)


def require_issue_view(view: SavedView) -> None:
    """Refuse a project view where only an issue view's filter can run, as a 422."""
    if view.lists_projects:
        raise unprocessable("A project view lists projects, not issues")


def check_sub_group(group_by: Optional[str], sub_group_by: Optional[str]) -> None:
    """Refuse a sub grouping with no grouping, or one repeating the grouping.

    Judged against the view as it will be after the write, so a patch that only
    moves one of the two is held to the other's stored value.
    """
    if sub_group_by is None:
        return
    if group_by is None:
        raise unprocessable("sub_group_by needs group_by")
    if sub_group_by == group_by:
        raise unprocessable("sub_group_by must differ from group_by")


def create_saved_view(
    repositories: Repositories, context: AuthzContext, payload: ViewCreate, *, view_id: Optional[str] = None
) -> SavedView:
    """Save a new view, personal unless it names a team or is shared.

    A team view needs the caller to be a member of that team, so a reader cannot
    leave a shared view on a team they cannot write in, and a guest cannot share
    a view with a workspace they only partly see. The owner is the caller. A
    project view stores its projects arrangement and none of the issue display
    fields, and an issue view refuses a projects arrangement. An issue view's team
    filter values are stored as the team ids they name, so a key rename keeps
    the view on its teams. An importer passes an issue view's `view_id` so a
    later import finds it; anyone else gets a new one.
    """
    projects = payload.entity == "projects"
    check_filter(payload.filter, payload.entity)
    if projects:
        return _create(repositories, context, payload, _project_view(context, payload))
    if payload.projects_display is not None:
        raise unprocessable("projects_display applies only to a project view")
    check_sub_group(payload.group_by, payload.sub_group_by)

    window = completed_window_of(payload.completed_window, payload.show_completed)
    view_id = view_id or new_view_id()
    view = SavedView(
        workspace_id=context.workspace_id,
        view_key=view_key_for(context.user_id, payload.team_id, view_id, shared=payload.shared),
        view_id=view_id,
        name=payload.name,
        kind=payload.kind,
        team_id=payload.team_id,
        filter=resolve_stored_team_filters(repositories, context, payload.filter),
        sort=payload.sort,
        group_by=payload.group_by,
        sub_group_by=payload.sub_group_by,
        ordering=payload.ordering,
        ordering_reversed=payload.ordering_reversed,
        order_completed_by_recency=payload.order_completed_by_recency,
        visible_properties=stored_visible_properties(payload.visible_properties),
        layout=payload.layout or payload.kind,
        show_sub_issues=payload.show_sub_issues,
        show_completed=window != "none",
        completed_window=window,
        show_archived=payload.show_archived,
        group_header=payload.group_header,
        collapsed_groups=list(payload.collapsed_groups),
        insights_display=payload.insights_display.as_row() if payload.insights_display is not None else None,
        icon=payload.icon,
        color=payload.color,
        description=payload.description,
        owner_id=context.user_id,
    )
    return _create(repositories, context, payload, view)


def _project_view(context: AuthzContext, payload: ViewCreate) -> SavedView:
    """The row a project view create stores: its filter and arrangement, no issue display fields."""
    view_id = new_view_id()
    display = payload.projects_display or ProjectsDisplay()
    return SavedView(
        workspace_id=context.workspace_id,
        view_key=view_key_for(context.user_id, payload.team_id, view_id, shared=payload.shared),
        view_id=view_id,
        name=payload.name,
        entity="projects",
        team_id=payload.team_id,
        filter=dict(payload.filter),
        projects_display=display.model_dump(),
        icon=payload.icon,
        color=payload.color,
        description=payload.description,
        owner_id=context.user_id,
    )


def _create(repositories: Repositories, context: AuthzContext, payload: ViewCreate, view: SavedView) -> SavedView:
    """Store a new view once the caller may file it where it names, a team or the workspace."""
    if payload.team_id:
        require_team_member(repositories, context, payload.team_id)
    elif payload.shared and context.is_guest:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=FORBIDDEN)
    try:
        repositories.views.create(view)
    except ConditionFailed as exc:
        raise unprocessable("That view already exists") from exc
    return view


def update_saved_view(
    repositories: Repositories, context: AuthzContext, view_id: str, payload: ViewUpdate
) -> SavedView:
    """Change a saved view's name, filter, sort, grouping, display settings or owner.

    Only the fields the payload set are written. The display switches take true or
    false and never null, because a switch that could be neither would leave the
    client guessing what the view shows. The filter is judged by what the view
    lists, and only a project view takes a projects arrangement, its named fields
    moving and the rest kept. `collapsed_groups` sent as null clears every fold,
    as an empty list does. A new owner is judged against any move to the
    workspace the same patch makes, and the handover is audited. An issue view's
    team filter values are stored as the team ids they name.
    """
    view = load_visible_view(repositories, context, view_id)
    check_filter(payload.filter, "projects" if view.lists_projects else "issues")
    require_view_writer(repositories, context, view)

    changes = payload.model_dump(exclude_unset=True)
    if changes.get("filter") is not None and not view.lists_projects:
        changes["filter"] = resolve_stored_team_filters(repositories, context, changes["filter"])
    shared = changes.pop("shared", None)
    owner = changes.pop("owner_id", None)
    if "projects_display" in changes:
        if not view.lists_projects:
            raise unprocessable("projects_display applies only to a project view")
        if changes["projects_display"] is None:
            raise unprocessable("projects_display must be an arrangement, not null")
        stored = stored_projects_display(view.projects_display).model_dump()
        changes["projects_display"] = {**stored, **changes["projects_display"]}
    if "insights_display" in changes:
        if view.lists_projects:
            raise unprocessable("insights_display applies only to an issue view")
        insights = payload.insights_display
        changes["insights_display"] = insights.as_row() if insights is not None else None
    for name in DISPLAY_SWITCHES:
        if name in changes and changes[name] is None:
            if name == "completed_window":
                raise unprocessable("completed_window must be all, past_week, past_month or none")
            if name == "group_header":
                raise unprocessable("group_header must be count or estimate")
            raise unprocessable(f"{name} must be true or false")
    if changes.get("visible_properties") is not None:
        changes["visible_properties"] = stored_visible_properties(changes["visible_properties"])
    if "collapsed_groups" in changes and changes["collapsed_groups"] is None:
        changes["collapsed_groups"] = []
    if "completed_window" in changes:
        changes["show_completed"] = changes["completed_window"] != "none"
    elif "show_completed" in changes:
        changes["completed_window"] = "all" if changes["show_completed"] else "none"
    if owner is not None and owner != view.owner_id:
        check_new_owner(repositories, context, view, owner, shared=shared)
        changes["owner_id"] = owner
    if shared is not None:
        view = rescope_view(repositories, context, view, shared)
    if not changes:
        return view
    check_sub_group(changes.get("group_by", view.group_by), changes.get("sub_group_by", view.sub_group_by))

    updated = repositories.views.update(context.workspace_id, view.view_key, **changes)
    if updated is None:
        raise not_found()
    if "owner_id" in changes:
        audit.record(
            repositories,
            context,
            "view.owner_changed",
            target_type="view",
            target_id=updated.view_id,
            target_label=updated.name,
            before={"owner_id": view.owner_id},
            after={"owner_id": updated.owner_id},
        )
    return updated


def rescope_view(repositories: Repositories, context: AuthzContext, view: SavedView, shared: bool) -> SavedView:
    """Move a view without a team between its owner and the whole workspace.

    The scope lives in the sort key, so the row is written under its new key with
    the same view id and the old row removed, which keeps links and favorites
    pointing at it. A team view is already shared with its team, a guest cannot
    publish to a workspace they only partly see, and only the owner may take a
    workspace view back to private, so nobody else's view vanishes into theirs.
    """
    if view.team_id:
        raise unprocessable("shared applies only to a view without a team")
    if shared == (view.scope == "workspace"):
        return view
    if shared and context.is_guest:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=FORBIDDEN)
    if not shared and view.owner_id != context.user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=FORBIDDEN)
    moved = view.model_copy(
        update={"view_key": view_key_for(view.owner_id, None, view.view_id, shared=shared), "updated_at": utc_now()}
    )
    repositories.views.create(moved)
    repositories.views.delete(context.workspace_id, view.view_key)
    return moved


def delete_saved_view(repositories: Repositories, context: AuthzContext, view_id: str) -> SavedView:
    """Remove a saved view, the owner's or a team admin's call, answering the row removed."""
    view = load_visible_view(repositories, context, view_id)
    require_view_writer(repositories, context, view)
    repositories.views.delete(context.workspace_id, view.view_key)
    _drop_view_favorite(repositories, context, view.view_id)
    repositories.views.delete_view_subscriptions(context.workspace_id, view.view_id)
    return view


def _drop_view_favorite(repositories: Repositories, context: AuthzContext, view_id: str) -> None:
    """Take one view out of the caller's favorites, leaving every other favorite where it was."""
    items = repositories.views.favorite_items(context.workspace_id, context.user_id)
    kept = [row for row in items if not (row.kind == "view" and row.target_id == view_id)]
    if len(kept) != len(items):
        repositories.views.set_favorite_items(context.workspace_id, context.user_id, kept)


def favorite_ids(repositories: Repositories, context: AuthzContext) -> set[str]:
    """The caller's favorite view ids, for marking a read or a listing."""
    return set(repositories.views.favorites(context.workspace_id, context.user_id))


def set_view_favorite(repositories: Repositories, context: AuthzContext, view_id: str, favorite: bool) -> SavedView:
    """Star or unstar a view the caller may read, answering the view.

    Starring a view already starred, or unstarring one that is not, is a no-op
    rather than an error, so a double click never surfaces as a failure. A new
    star goes last, which is the order the sidebar lists them in.
    """
    view = load_visible_view(repositories, context, view_id)
    if not favorite:
        _drop_view_favorite(repositories, context, view.view_id)
        return view
    items = repositories.views.favorite_items(context.workspace_id, context.user_id)
    if not any(row.kind == "view" and row.target_id == view.view_id for row in items):
        if len(items) >= FAVORITES_MAX:
            raise unprocessable(f"A member keeps at most {FAVORITES_MAX} favorites")
        starred = FavoriteItem(kind="view", target_id=view.view_id)
        repositories.views.set_favorite_items(context.workspace_id, context.user_id, [*items, starred])
    return view


def view_read(repositories: Repositories, context: AuthzContext, view: SavedView, *, favorite: bool) -> ViewRead:
    """One view as the caller reads it, with their star, whether they follow it and how many do."""
    subscribers = repositories.views.subscriber_ids(context.workspace_id, view.view_id)
    return ViewRead.from_row(
        view,
        favorite=favorite,
        subscribed=context.user_id in subscribers,
        subscriber_count=len(subscribers),
    )


def view_reads(repositories: Repositories, context: AuthzContext, views: Sequence[SavedView]) -> list[ViewRead]:
    """A listing's views as the caller reads them, the subscriptions taken in one workspace read."""
    starred = favorite_ids(repositories, context)
    counts: dict[str, int] = {}
    mine: set[str] = set()
    for row in repositories.views.list_subscriptions(context.workspace_id):
        counts[row.view_id] = counts.get(row.view_id, 0) + 1
        if row.user_id == context.user_id:
            mine.add(row.view_id)
    return [
        ViewRead.from_row(
            view,
            favorite=view.view_id in starred,
            subscribed=view.view_id in mine,
            subscriber_count=counts.get(view.view_id, 0),
        )
        for view in views
    ]


def set_view_subscription(
    repositories: Repositories, context: AuthzContext, view_id: str, subscribed: bool
) -> SavedView:
    """Follow or stop following a view the caller may read, answering the view.

    A follower hears about each issue, or for a project view each project, that
    newly matches the view from then on; rows that already matched stay quiet,
    because the subscription only watches transitions. Following twice, or
    unfollowing a view not followed, is a no-op.
    """
    view = load_visible_view(repositories, context, view_id)
    if not subscribed:
        repositories.views.unsubscribe(context.workspace_id, view.view_id, context.user_id)
        return view
    repositories.views.subscribe(context.workspace_id, view, context.user_id)
    return view
