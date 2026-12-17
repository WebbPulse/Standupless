"""Team routes: create, read, list, update and delete a team, and set its icon.

Reading and listing go through the authorization dependency, which is what makes
a guest see only the teams they hold a membership in, and a private team seen
only by its members. The list route filters with `AuthzContext.can_find_team`
rather than a query of its own, so the same decision that guards a single team
guards the collection. A workspace owner or admin also finds the private teams
they are outside, flagged `private` with `is_member` false, so they can
administer them without reading their issues.

The list answers in the caller's own sidebar order, saved on their workspace
membership, so the order follows the person to every device they sign in on.
A team may sit under one parent team, and `parent_team_id` on the list narrows it
to that parent's sub-teams.
"""

from __future__ import annotations

from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from webbpulse.http import conditional_response

from app.common import audit, team_writes
from app.common.api.dependencies.authz import (
    AuthzContext,
    Capability,
    require,
)
from app.common.api.dependencies.repositories import Repositories, get_repositories
from app.common.api.schemas.teams import (
    ArchiveSettingsRead,
    ArchiveSettingsUpdate,
    AutoCloseSettingsRead,
    AutoCloseSettingsUpdate,
    CycleSettingsRead,
    CycleSettingsSaved,
    CycleSettingsUpdate,
    ParentAutoCloseSettingsRead,
    ParentAutoCloseSettingsUpdate,
    SlaSettingsRead,
    SlaSettingsUpdate,
    TeamCreate,
    TeamDisplayDefaultsRead,
    TeamDisplayDefaultsUpdate,
    TeamListRead,
    TeamOrderUpdate,
    TeamRead,
    TeamUpdate,
)
from app.common.db.dynamo.memberships import Membership
from app.common.db.dynamo.teams import Team
from app.common.icons import (
    IconCommit,
    IconUploadCreate,
    IconUploadRead,
    delete_icon_objects,
    presign_icon,
    team_owner,
    verify_upload,
)
from app.common.team_writes import NOT_FOUND

router = APIRouter()

NO_TEAM_ORDER = "Only a workspace member can keep a team order"
"""The detail a caller with no membership row of their own is refused with."""


@router.get("/{workspace_id}/teams", response_model=TeamListRead)
def list_teams(
    request: Request,
    context: Annotated[AuthzContext, Depends(require(Capability.WORKSPACE_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
    parent_team_id: Annotated[Optional[str], Query(min_length=1)] = None,
) -> Response:
    """Every team in the workspace the caller may see, in the caller's saved order.

    A guest sees only the teams they are a member of, which is the same rule
    the single team route applies, read off the context rather than repeated.
    Teams the saved order does not name follow it, oldest first. With
    `parent_team_id`, only that team's sub-teams. Retired teams are listed with
    `retired_at` set, so the client can keep them out of the sidebar and pickers
    while workspace settings still lists them for un-retiring.

    The answer carries a weak `ETag` over its body, so a poll that sends it
    back in `If-None-Match` gets a 304 with no body while nothing changed.
    """
    membership = repositories.memberships.get(context.workspace_id, context.user_id)
    order = membership.team_order if membership is not None else []
    return conditional_response(request, _team_list(repositories, context, order, parent_team_id=parent_team_id))


@router.put("/{workspace_id}/teams/order", response_model=TeamListRead)
def set_team_order(
    payload: TeamOrderUpdate,
    context: Annotated[AuthzContext, Depends(require(Capability.WORKSPACE_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> TeamListRead:
    """Save the caller's sidebar team order and answer the list in it.

    Only ids of teams the caller can see now are kept, once each, so a stale
    client naming a deleted team or a guest naming a hidden one stores nothing
    about it. A caller with no membership row of their own, such as a
    workspace key, has no order to keep and is refused.
    """
    visible = {team.team_id for team in _visible_teams(repositories, context)}
    order = [team_id for team_id in dict.fromkeys(payload.team_ids) if team_id in visible]
    saved = repositories.memberships.set_team_order(context.workspace_id, context.user_id, order)
    if saved is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=NO_TEAM_ORDER)
    return _team_list(repositories, context, saved.team_order)


@router.post("/{workspace_id}/teams", response_model=TeamRead, status_code=status.HTTP_201_CREATED)
def create_team(
    payload: TeamCreate,
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_CREATE))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> TeamRead:
    """Create a team, make the caller its admin and seed the default statuses.

    All three land as one `TransactWriteItems` across the three tables, seven items
    in total, because a team written without its statuses is unusable and cannot
    be recreated: the prefix is taken, so a retry 409s while issue creation 422s on
    the missing statuses. All or nothing means a failure leaves the prefix free.
    A parent team must be one the caller can find, and a team created under one
    records the parent change as joining it later does. A team copied from
    another must copy one whose content the caller can read.
    """
    team = team_writes.create_team(
        repositories,
        context.workspace_id,
        context.user_id,
        payload,
        can_see=context.can_find_team,
        can_read=context.can_see_team,
    )
    audit.record_team_created(repositories, context, team, private=payload.private)
    return TeamRead.from_row(team, "admin", member_count=1, is_member=True, private=payload.private)


@router.get("/{workspace_id}/teams/{team_id}", response_model=TeamRead)
def read_team(
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> TeamRead:
    """One team the caller may read, with its member count and retired prefixes."""
    return _read(repositories, context, _load(repositories, context))


@router.patch("/{workspace_id}/teams/{team_id}", response_model=TeamRead)
def update_team(
    payload: TeamUpdate,
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_ADMIN))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> TeamRead:
    """Change a team's name, key prefix, description, estimate scale or parent team.

    A new key prefix is applied first, in its own transaction, so a 409 on a
    taken prefix leaves every other field of the patch unapplied too. An
    explicit null `parent_team_id` makes the team top-level again, and any
    change of parent or of privacy is recorded in the audit log.
    """
    before = _load(repositories, context).parent_team_id
    was_private = repositories.memberships.is_private_team(context.workspace_id, str(context.team_id))
    team = team_writes.update_team(
        repositories,
        context.workspace_id,
        str(context.team_id),
        payload,
        actor_id=context.user_id,
        source=context.source,
        can_see=context.can_find_team,
    )
    audit.record_parent_change(repositories, context, team, before)
    audit.record_privacy_change(repositories, context, team, was_private, payload.private)
    return _read(repositories, context, team)


@router.post(
    "/{workspace_id}/teams/{team_id}/icon/uploads",
    response_model=IconUploadRead,
    status_code=status.HTTP_201_CREATED,
)
def create_team_icon_upload(
    payload: IconUploadCreate,
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_ADMIN))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> IconUploadRead:
    """Sign a PUT for a new team icon, which the commit call then makes current."""
    team = _load(repositories, context)
    return presign_icon(team_owner(context.workspace_id, team.team_id), payload)


@router.put("/{workspace_id}/teams/{team_id}/icon", response_model=TeamRead)
def set_team_icon(
    payload: IconCommit,
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_ADMIN))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> TeamRead:
    """Make an uploaded image the team icon and delete the one it replaces."""
    team_id = str(context.team_id)
    owner = team_owner(context.workspace_id, team_id)
    key = verify_upload(owner, payload.upload_id)
    team = repositories.teams.set_icon(context.workspace_id, team_id, key)
    if team is None:
        delete_icon_objects(owner.prefix)
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=NOT_FOUND)
    delete_icon_objects(owner.prefix, keep=key)
    return _read(repositories, context, team)


@router.delete("/{workspace_id}/teams/{team_id}/icon", response_model=TeamRead)
def clear_team_icon(
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_ADMIN))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> TeamRead:
    """Remove the team icon, falling back to its initials, and delete the image."""
    team_id = str(context.team_id)
    team = repositories.teams.set_icon(context.workspace_id, team_id, None)
    if team is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=NOT_FOUND)
    delete_icon_objects(team_owner(context.workspace_id, team_id).prefix)
    return _read(repositories, context, team)


@router.get("/{workspace_id}/teams/{team_id}/cycle-settings", response_model=CycleSettingsRead)
def read_cycle_settings(
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> CycleSettingsRead:
    """A team's automatic cycle settings, the defaults when none were saved."""
    team = _load(repositories, context)
    return CycleSettingsRead.from_row(team_writes.cycle_settings(repositories, context.workspace_id, team.team_id))


@router.patch("/{workspace_id}/teams/{team_id}/cycle-settings", response_model=CycleSettingsSaved)
def update_cycle_settings(
    payload: CycleSettingsUpdate,
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_ADMIN))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> CycleSettingsSaved:
    """Change a team's automatic cycle settings.

    When cycles are on after the change, the team's missing current and upcoming
    cycles are created before the response, so the cycles page shows them at
    once rather than after the next hourly run. A lower upcoming count removes
    the empty surplus upcoming cycles and says how many it removed and kept.
    Turning cycles off keeps every cycle already created.
    """
    team = _load(repositories, context)
    saved, trimmed = team_writes.update_cycle_settings(repositories, context.workspace_id, team.team_id, payload)
    return CycleSettingsSaved.from_save(saved, len(trimmed.removed), trimmed.kept)


@router.get("/{workspace_id}/teams/{team_id}/display-defaults", response_model=TeamDisplayDefaultsRead)
def read_display_defaults(
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> TeamDisplayDefaultsRead:
    """What the team's issue list, board and projects page open with for a member who has not changed them."""
    team = _load(repositories, context)
    return TeamDisplayDefaultsRead.from_row(
        team_writes.display_defaults(repositories, context.workspace_id, team.team_id),
        team_writes.workspace_display_defaults(repositories, context.workspace_id),
    )


@router.patch("/{workspace_id}/teams/{team_id}/display-defaults", response_model=TeamDisplayDefaultsRead)
def update_display_defaults(
    payload: TeamDisplayDefaultsUpdate,
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_ADMIN))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> TeamDisplayDefaultsRead:
    """Set or clear the layout, grouping, ordering and properties the team's pages open with.

    A team admin's call. Members who changed a page's display keep their own
    options until they reset to the team default.
    """
    team = _load(repositories, context)
    saved = team_writes.update_display_defaults(
        repositories, context.workspace_id, team.team_id, context.user_id, payload
    )
    return TeamDisplayDefaultsRead.from_row(
        saved, team_writes.workspace_display_defaults(repositories, context.workspace_id)
    )


@router.get("/{workspace_id}/teams/{team_id}/auto-close-settings", response_model=AutoCloseSettingsRead)
def read_auto_close_settings(
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> AutoCloseSettingsRead:
    """A team's auto-close period and close status, off when none was saved."""
    team = _load(repositories, context)
    return AutoCloseSettingsRead.from_row(
        team_writes.auto_close_settings(repositories, context.workspace_id, team.team_id)
    )


@router.patch("/{workspace_id}/teams/{team_id}/auto-close-settings", response_model=AutoCloseSettingsRead)
def update_auto_close_settings(
    payload: AutoCloseSettingsUpdate,
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_ADMIN))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> AutoCloseSettingsRead:
    """Change after how many months a team's untouched backlog and triage issues close, and into which status.

    The hourly sweep reads the new setting on its next run, so issues already
    past a new period close within the hour rather than at once.
    """
    team = _load(repositories, context)
    saved = team_writes.update_auto_close_settings(repositories, context.workspace_id, team.team_id, payload)
    return AutoCloseSettingsRead.from_row(saved)


@router.get("/{workspace_id}/teams/{team_id}/parent-auto-close-settings", response_model=ParentAutoCloseSettingsRead)
def read_parent_auto_close_settings(
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> ParentAutoCloseSettingsRead:
    """Whether a team closes a parent with its last sub-issue and open sub-issues with their parent."""
    team = _load(repositories, context)
    return ParentAutoCloseSettingsRead.from_row(
        team_writes.parent_auto_close_settings(repositories, context.workspace_id, team.team_id)
    )


@router.patch("/{workspace_id}/teams/{team_id}/parent-auto-close-settings", response_model=ParentAutoCloseSettingsRead)
def update_parent_auto_close_settings(
    payload: ParentAutoCloseSettingsUpdate,
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_ADMIN))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> ParentAutoCloseSettingsRead:
    """Turn closing a parent once every sub-issue is done, or open sub-issues once their parent is, on or off.

    The change applies to the next status move; issues already finished are left as they are.
    """
    team = _load(repositories, context)
    saved = team_writes.update_parent_auto_close_settings(repositories, context.workspace_id, team.team_id, payload)
    return ParentAutoCloseSettingsRead.from_row(saved)


@router.get("/{workspace_id}/teams/{team_id}/archive-settings", response_model=ArchiveSettingsRead)
def read_archive_settings(
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> ArchiveSettingsRead:
    """A team's auto-archive period, the six month default when none was saved."""
    team = _load(repositories, context)
    return ArchiveSettingsRead.from_row(team_writes.archive_settings(repositories, context.workspace_id, team.team_id))


@router.patch("/{workspace_id}/teams/{team_id}/archive-settings", response_model=ArchiveSettingsRead)
def update_archive_settings(
    payload: ArchiveSettingsUpdate,
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_ADMIN))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> ArchiveSettingsRead:
    """Change after how many months a team's completed and cancelled issues are archived.

    The hourly sweep reads the new period on its next run, so a shorter period
    archives the newly due issues within the hour rather than at once.
    """
    team = _load(repositories, context)
    saved = team_writes.update_archive_settings(repositories, context.workspace_id, team.team_id, payload)
    return ArchiveSettingsRead.from_row(saved)


@router.get("/{workspace_id}/teams/{team_id}/sla-settings", response_model=SlaSettingsRead)
def read_sla_settings(
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> SlaSettingsRead:
    """A team's SLA rules by priority, off with the urgent and high defaults when none were saved."""
    team = _load(repositories, context)
    return SlaSettingsRead.from_row(team_writes.sla_settings(repositories, context.workspace_id, team.team_id))


@router.patch("/{workspace_id}/teams/{team_id}/sla-settings", response_model=SlaSettingsRead)
def update_sla_settings(
    payload: SlaSettingsUpdate,
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_ADMIN))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> SlaSettingsRead:
    """Turn a team's SLAs on or off and change the hours each priority gets.

    Open issues already carrying a deadline are fitted to the new rules at once:
    a changed window moves the deadline from the same start, and a removed rule
    or SLAs turned off drops the timer. Issues without a timer get one as they
    are created, change priority, or enter an open status.
    """
    team = _load(repositories, context)
    saved = team_writes.update_sla_settings(repositories, context.workspace_id, team.team_id, payload)
    return SlaSettingsRead.from_row(saved)


@router.delete("/{workspace_id}/teams/{team_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_team(
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_DELETE))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> Response:
    """Delete a team: tombstone it, then purge the rows this domain owns.

    The tombstone hides the team from every read and frees its key prefix before
    anything else goes, so a crash part way leaves a hidden team a retry resumes,
    never a visible half-deleted one. Memberships, statuses, labels, transitions,
    the issue counter and retired prefix aliases are purged a page at a time.
    The rows other domains own (issues, comments, cycles, views, GitHub links)
    are handed to the team purge chain, whose last stage removes the tombstoned
    row. Without the chain's queues the tombstone simply stays. A repeat call on
    a team that is gone answers 204 again, and one on a team still deleting
    starts the chain again, which is how a purge parked in a dead-letter queue
    is resumed.
    """
    team = repositories.teams.get(context.workspace_id, str(context.team_id))
    if team_writes.delete_team(repositories, context.workspace_id, str(context.team_id)):
        audit.record(
            repositories,
            context,
            "team.deleted",
            target_type="team",
            target_id=str(context.team_id),
            target_label=team.name if team is not None else "",
            before={"key_prefix": team.key_prefix} if team is not None else None,
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{workspace_id}/teams/{team_id}/retire", response_model=TeamRead)
def retire_team(
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_ADMIN, allow_retired=True))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> TeamRead:
    """Retire a team: it leaves the sidebar and pickers, and its issues, projects and cycles turn read-only.

    Retiring a team already retired answers it unchanged. A parent team with an
    active sub-team is a 409 until the sub-team is retired or moved, and a team
    with open issues, any not completed or cancelled, is a 409
    `TEAM_HAS_OPEN_ISSUES` carrying `details.open_issue_count`.
    """
    team, changed = team_writes.retire_team(repositories, context.workspace_id, str(context.team_id), context.user_id)
    if changed:
        audit.record(
            repositories,
            context,
            "team.retired",
            target_type="team",
            target_id=team.team_id,
            target_label=team.name,
            before={"retired": False},
            after={"retired": True},
        )
    return _read(repositories, context, team)


@router.post("/{workspace_id}/teams/{team_id}/unretire", response_model=TeamRead)
def unretire_team(
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_ADMIN, allow_retired=True))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> TeamRead:
    """Bring a retired team back into the sidebar and pickers, writable again.

    A team that is not retired answers unchanged. A sub-team whose parent is
    still retired is a 409 until the parent comes back.
    """
    team, changed = team_writes.unretire_team(repositories, context.workspace_id, str(context.team_id))
    if changed:
        audit.record(
            repositories,
            context,
            "team.unretired",
            target_type="team",
            target_id=team.team_id,
            target_label=team.name,
            before={"retired": True},
            after={"retired": False},
        )
    return _read(repositories, context, team)


def _load(repositories: Repositories, context: AuthzContext) -> Team:
    """The team named in the path, or a 404.

    Authorization has already run, so a missing row here means the team was
    deleted between the membership read and this one.
    """
    return team_writes.load_team(repositories, context.workspace_id, str(context.team_id))


def _read(repositories: Repositories, context: AuthzContext, team: Team) -> TeamRead:
    """One team as the single team routes answer it, counts and aliases included."""
    members = repositories.memberships.list_team_members(context.workspace_id, team.team_id)
    return TeamRead.from_row(
        team,
        context.team_role,
        member_count=len(members),
        is_member=any(member.user_id == context.user_id for member in members),
        retired_key_prefixes=repositories.teams.list_aliases(context.workspace_id, team.team_id),
        private=repositories.memberships.is_private_team(context.workspace_id, team.team_id),
    )


def _visible_teams(repositories: Repositories, context: AuthzContext) -> list[Team]:
    """Every live team of the workspace the caller may find, oldest first."""
    teams = repositories.teams.list_for_workspace(context.workspace_id)
    return [team for team in teams if context.can_find_team(team.team_id)]


def _team_list(
    repositories: Repositories, context: AuthzContext, order: list[str], *, parent_team_id: str | None = None
) -> TeamListRead:
    """The visible teams with counts and roles, sorted by a saved order.

    The sort is stable, so the teams the order does not name keep their oldest
    first order after the ones it does, and a name for a team that is gone is
    simply never matched. `parent_team_id` keeps only that team's sub-teams.
    """
    rank = {team_id: index for index, team_id in enumerate(order)}
    teams = _visible_teams(repositories, context)
    if parent_team_id is not None:
        teams = [team for team in teams if team.parent_team_id == parent_team_id]
    visible = sorted(teams, key=lambda team: rank.get(team.team_id, len(rank)))
    memberships = repositories.memberships.list_all_team_memberships(context.workspace_id)
    counts: dict[str, int] = {}
    joined: set[str] = set()
    for membership in memberships:
        if membership.team_id is None:
            continue
        counts[membership.team_id] = counts.get(membership.team_id, 0) + 1
        if membership.user_id == context.user_id:
            joined.add(membership.team_id)
    roles = _team_roles(context, [p.team_id for p in visible], memberships)
    return TeamListRead(
        teams=[
            TeamRead.from_row(
                p,
                roles.get(p.team_id),
                member_count=counts.get(p.team_id, 0),
                is_member=p.team_id in joined,
                private=context.is_private_team(p.team_id),
            )
            for p in visible
        ]
    )


def _team_roles(context: AuthzContext, team_ids: list[str], memberships: list[Membership]) -> dict[str, str]:
    """The caller's role on each listed team, explicit membership winning.

    A workspace owner or admin implies team admin, and a member implies team
    member, which is the mapping the contract states for the `role` field. The
    role reported is the one the caller acts as, so an owner's key without the
    `admin` scope reads team member, matching what its team-admin routes allow.
    """
    implied = context.implied_team_role
    roles: dict[str, str] = {}
    if implied is not None:
        roles = {team_id: implied for team_id in team_ids}

    for membership in memberships:
        if membership.user_id == context.user_id and membership.team_id in team_ids:
            roles[membership.team_id] = membership.role
    return roles
