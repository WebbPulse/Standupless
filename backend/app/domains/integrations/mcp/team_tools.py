"""The MCP tools for a workspace's teams, their members, statuses, labels and saved views.

Each one answers or writes exactly what the matching HTTP route does for the same
caller, through the same `app.common` paths and the same capability check, so a
team the credential cannot see is the same not-found here as over HTTP, and a
write a person's role forbids is refused here too. Creating a team needs what the
create route needs, a non-guest workspace role, and deleting one what the delete
route needs, a workspace owner or admin; every other team setting, and the
membership, status and label writes, need team admin, except joining or leaving a
team, which acts on the caller alone.
"""

from __future__ import annotations

from typing import Any, Callable, Mapping, Optional, get_args

from app.common import audit, issue_triage, label_merge, member_status, team_members, team_workflow, team_writes
from app.common.api.dependencies.authz import Capability, check_capability
from app.common.api.schemas.member_status import UserStatusRead
from app.common.api.schemas.projects_display import stored_projects_display
from app.common.api.schemas.teams import (
    ArchiveSettingsUpdate,
    AutoCloseSettingsUpdate,
    CycleSettingsUpdate,
    LabelCreate,
    LabelUpdate,
    ParentAutoCloseSettingsUpdate,
    SlaSettingsUpdate,
    StatusCreate,
    StatusUpdate,
    TeamCreate,
    TeamDisplayDefaultsRead,
    TeamDisplayDefaultsUpdate,
    TeamUpdate,
    TriageSettingsRead,
    display_name,
)
from app.common.api.schemas.views import (
    COMPLETED_WINDOWS,
    GROUP_BY_PROPERTIES,
    GROUP_HEADERS,
    VIEW_ENTITIES,
    VISIBLE_PROPERTIES,
    LayoutField,
    SortField,
    completed_window_of,
    group_header_of,
    grouping_pattern,
)
from app.common.db.dynamo.memberships import Membership
from app.common.db.dynamo.team_config import (
    MAX_SLA_HOURS,
    MAX_SLA_PAUSED_STATUSES,
    MAX_UPCOMING_CYCLES,
    SLA_CALENDARS,
    SLA_PRIORITIES,
    SLA_START_MODES,
    TEAM_SCOPE,
    ArchiveSettings,
    AutoCloseSettings,
    CycleSettings,
    Label,
    ParentAutoCloseSettings,
    SlaSettings,
    Status,
)
from app.common.db.dynamo.teams import REQUIRED_ISSUE_FIELDS, Team
from app.common.db.dynamo.users import User
from app.common.icons import icon_url
from app.common.issue_rules import (
    require_team_admin,
    require_team_reader,
    statuses_named,
    team_role,
    visible_team_ids,
)
from app.common.labels import create_label, label_path, ordered_labels
from app.common.saved_views import readable_views
from app.common.status_appearance import ICONS_BY_CATEGORY, STATUS_COLORS, STATUS_ICONS
from app.common.triage_rules import rule_warnings
from app.domains.integrations.mcp.toolkit import (
    NOT_VISIBLE,
    Tool,
    ToolCall,
    enum,
    insights_display_schema,
    nullable,
    nullable_enum,
    object_schema,
    projects_display_schema,
    string,
    team_id_ref,
    team_ref,
)
from app.domains.integrations.mcp.transport import ToolError

VIEW_SCOPES: tuple[str, ...] = ("mine", "team", "workspace", "all")

PARENT_ARGUMENT = (
    "Parent team: id, key such as ENG, or name. The team becomes its sub-team and inherits its statuses and labels. "
    "Teams nest one level"
)

PARENT_CLEARED = "null makes the team top-level again, and its issues leave the parent's statuses and labels"

ESTIMATE_SCALES: tuple[str, ...] = ("off", "exponential", "fibonacci", "linear", "tshirt")

ESTIMATE_ARGUMENTS: tuple[str, ...] = (
    "estimate_scale",
    "estimate_extended",
    "estimate_allow_zero",
    "estimate_count_unestimated",
    "timezone",
)
"""The team estimate and timezone settings create and update both take."""

STATUS_CATEGORIES: tuple[str, ...] = ("backlog", "unstarted", "started", "completed", "cancelled")

TEAM_ROLES: tuple[str, ...] = ("admin", "member")

ARCHIVE_PERIODS: tuple[int, ...] = (1, 3, 6, 9, 12)

AUTO_CLOSE_PERIODS: tuple[int, ...] = (1, 3, 6, 9, 12)

TEAM_ARGUMENT = "Team: id, key such as ENG, or name"

ICON_ARGUMENT = (
    "An icon variant of the status's category, the first being its default. "
    + "; ".join(f"{category}: {', '.join(icons)}" for category, icons in ICONS_BY_CATEGORY.items())
    + ". progress fills by the status's rank among the team's started statuses"
)


def integer(description: str, minimum: int, maximum: int) -> dict[str, Any]:
    """An integer property bounded as the route's schema bounds it."""
    return {"type": "integer", "minimum": minimum, "maximum": maximum, "description": description}


def boolean(description: str) -> dict[str, Any]:
    """A boolean property carrying its description."""
    return {"type": "boolean", "description": description}


def given_arguments(call: ToolCall, names: tuple[str, ...]) -> dict[str, Any]:
    """The named arguments the caller actually sent, so a patch leaves the rest alone."""
    return {name: call.arguments[name] for name in names if name in call.arguments}


def _parent_arguments(call: ToolCall) -> dict[str, Any]:
    """`parent_team_id` as the caller sent it, a team reference resolved to its id, or null to clear it."""
    if "parent_team_id" not in call.arguments:
        return {}
    value = call.arguments["parent_team_id"]
    if value is None:
        return {"parent_team_id": None}
    return {"parent_team_id": team_ref(call, value, administer=True).team_id}


def _copy_arguments(call: ToolCall) -> dict[str, Any]:
    """`copy_settings_from_team_id` as a team reference resolved to the id of a team the caller can read."""
    value = call.arguments.get("copy_settings_from_team_id")
    if value is None:
        return {}
    return {"copy_settings_from_team_id": team_ref(call, value).team_id}


def _team_json(call: ToolCall, team: Team) -> dict[str, Any]:
    """One team's identity, as every team tool answers it."""
    return {
        "team_id": team.team_id,
        "name": team.name,
        "key_prefix": team.key_prefix,
        "parent_team_id": team.parent_team_id,
        "description": team.description,
        "estimate_scale": team.estimate_scale,
        "estimate_extended": team.estimate_extended,
        "estimate_allow_zero": team.estimate_allow_zero,
        "estimate_count_unestimated": team.estimate_count_unestimated,
        "sync_pr_labels": team.sync_pr_labels,
        "required_fields": list(team.required_fields),
        "timezone": team.timezone,
        "private": call.repositories.memberships.is_private_team(call.context.workspace_id, team.team_id),
        "icon_url": icon_url(team.icon_key),
        "retired_at": team.retired_at.isoformat() if team.retired_at else None,
    }


def status_json(row: Status) -> dict[str, Any]:
    """One status as the tools answer it, with where it comes from and how the team overrides it."""
    return {
        "status_id": row.status_id,
        "name": row.name,
        "category": row.category,
        "position": row.position,
        "color": row.color,
        "icon": row.icon,
        "scope": row.scope,
        "hidden": row.hidden,
        "inherited_name": row.inherited_name,
        "description": row.description,
        "inherited_description": row.inherited_description,
    }


def _statuses(call: ToolCall, team_id: str, *, include_hidden: bool = False) -> list[dict[str, Any]]:
    """One team's statuses in board order, with their categories."""
    return [
        status_json(row)
        for row in team_workflow.ordered_statuses(
            call.repositories, call.context.workspace_id, team_id, include_hidden=include_hidden
        )
    ]


def label_json(label: Label) -> dict[str, Any]:
    """One label as the tools answer it, a workspace label listed outside any team carrying no team_id."""
    return {
        "label_id": label.label_id,
        "team_id": label.team_id or None,
        "name": label.name,
        "color": label.color,
        "description": label.description,
        "scope": label.scope,
        "hidden": label.hidden,
        "inherited_name": label.inherited_name,
        "is_group": label.is_group,
        "allow_multiple": label.allow_multiple,
        "parent_id": label.parent_id,
    }


def _cycle_settings_json(settings: CycleSettings) -> dict[str, Any]:
    """A team's automatic cycle settings as the tools answer them."""
    return {
        "enabled": settings.enabled,
        "duration_weeks": settings.duration_weeks,
        "cooldown_weeks": settings.cooldown_weeks,
        "start_weekday": settings.start_weekday,
        "upcoming_count": settings.upcoming_count,
        "auto_add_started": settings.auto_add_started,
        "auto_add_completed": settings.auto_add_completed,
        "move_unfinished": settings.move_unfinished,
    }


def _auto_close_settings_json(settings: AutoCloseSettings) -> dict[str, Any]:
    """A team's auto-close period and target status as the tools answer them."""
    return {
        "enabled": settings.period_months is not None,
        "period_months": settings.period_months,
        "status_id": settings.status_id,
    }


def _parent_auto_close_settings_json(settings: ParentAutoCloseSettings) -> dict[str, Any]:
    """Whether a team's parents and sub-issues close together, as the tools answer it."""
    return {"close_parent": settings.close_parent, "close_sub_issues": settings.close_sub_issues}


def _display_defaults_json(call: ToolCall, team_id: str) -> dict[str, Any]:
    """A team's display defaults as the display defaults route answers them, without the team id."""
    workspace_id = call.context.workspace_id
    defaults = team_writes.display_defaults(call.repositories, workspace_id, team_id)
    workspace = team_writes.workspace_display_defaults(call.repositories, workspace_id)
    body = TeamDisplayDefaultsRead.from_row(defaults, workspace).model_dump(mode="json")
    body.pop("team_id", None)
    return body


def _archive_settings_json(settings: ArchiveSettings) -> dict[str, Any]:
    """A team's auto-archive period as the tools answer it."""
    return {"period_months": settings.period_months}


SLA_HOUR_FIELDS: tuple[str, ...] = tuple(f"{priority}_hours" for priority in SLA_PRIORITIES)
"""The SLA settings fields holding each priority's hours."""


def _sla_settings_json(settings: SlaSettings) -> dict[str, Any]:
    """A team's SLA rules as the tools answer them."""
    return {
        "enabled": settings.enabled,
        **{name: getattr(settings, name) for name in SLA_HOUR_FIELDS},
        "paused_status_ids": list(settings.paused_status_ids),
        "start_mode": settings.start_mode,
        "calendar": settings.calendar,
    }


def _paused_status_arguments(call: ToolCall, team_id: str) -> dict[str, Any]:
    """`paused_status_ids` as the caller sent it, each status name resolved to its id within the team."""
    if "paused_status_ids" not in call.arguments:
        return {}
    raw = call.arguments["paused_status_ids"]
    if raw is None:
        return {"paused_status_ids": None}
    if not isinstance(raw, list):
        raise ToolError("paused_status_ids must be a list of status ids or names")
    statuses = call.repositories.team_config.list_statuses(call.context.workspace_id, team_id)
    resolved: list[str] = []
    for item in raw:
        reference = str(item).strip()
        if any(row.status_id == reference for row in statuses):
            resolved.append(reference)
            continue
        named = [row for row in statuses if row.name.casefold() == reference.casefold()]
        if len(named) != 1:
            raise ToolError(f"No single status of this team is named {reference}")
        resolved.append(named[0].status_id)
    return {"paused_status_ids": resolved}


def _member_json(
    membership: Membership, user: Optional[User], user_status: Optional[UserStatusRead] = None
) -> dict[str, Any]:
    """One member as the tools answer it: who they are, the role they hold and any status in force."""
    return {
        "user_id": membership.user_id,
        "display_name": display_name(user),
        "email": user.email if user is not None else "",
        "avatar_url": icon_url(user.icon_key) if user is not None else None,
        "role": membership.role,
        "user_status": user_status.model_dump(mode="json") if user_status is not None else None,
    }


def _team_statuses(call: ToolCall, memberships: list[Membership]) -> dict[str, UserStatusRead]:
    """The current statuses of one visible team's members, all of whom share it with the caller."""
    rows = call.repositories.memberships.get_many(call.context.workspace_id, [row.user_id for row in memberships])
    answer: dict[str, UserStatusRead] = {}
    for user_id, row in rows.items():
        current = member_status.status_for(row, None)
        if current is not None:
            answer[user_id] = current
    return answer


def _team_member_json(call: ToolCall, membership: Membership) -> dict[str, Any]:
    """One team membership with its user row and when it was added."""
    body = _member_json(membership, call.repositories.users.get(membership.user_id))
    body["team_id"] = membership.team_id
    body["added_at"] = membership.joined_at.isoformat()
    return body


def admin_team(call: ToolCall) -> Team:
    """The team named in `team_id`, held to team admin exactly as its routes are.

    A workspace owner or admin reaches a private team they are outside here, as
    the routes let them, to manage its settings and members.
    """
    team = team_ref(call, call.require("team_id"), administer=True)
    check_capability(call.repositories, call.context, Capability.TEAM_ADMIN, team.team_id)
    return team


def _reader_team(call: ToolCall) -> Team:
    """The team named in `team_id`, held to team read exactly as its routes are.

    Like `admin_team` it admits a private team a workspace admin is outside, since
    the membership tools are how they add themselves.
    """
    team = team_ref(call, call.require("team_id"), administer=True)
    check_capability(call.repositories, call.context, Capability.TEAM_READ, team.team_id)
    return team


def status_ref(call: ToolCall, team_id: str, value: Any) -> Status:
    """One status of a team, named by its id or its name, in any case and under the US or UK spelling.

    A category name is not accepted here: these tools change or delete the status
    itself, so they need the status named, not the one a category happens to hold.
    """
    reference = str(value).strip()
    workspace_id = call.context.workspace_id
    found = call.repositories.team_config.get_status(workspace_id, team_id, reference)
    if found is None:
        rows = call.repositories.team_config.list_statuses(workspace_id, team_id)
        named = statuses_named(rows, reference)
        if len(named) > 1:
            raise ToolError(f"More than one status is named {reference}; pass its status_id")
        found = named[0] if named else None
    if found is None:
        raise ToolError(NOT_VISIBLE)
    return found


def label_ref(call: ToolCall, team_id: str, value: Any) -> Label:
    """One label of a team, named by its id, its name or its `Group/Label` path, case-insensitively."""
    reference = str(value).strip()
    workspace_id = call.context.workspace_id
    found = call.repositories.team_config.get_label(workspace_id, team_id, reference)
    if found is None:
        found = named_label(call.repositories.team_config.list_labels(workspace_id, team_id), reference, "label")
    if found is None:
        raise ToolError(NOT_VISIBLE)
    return found


def named_label(rows: list[Label], reference: str, noun: str) -> Label | None:
    """The label a name or a `Group/Label` path names, refusing a name two labels share."""
    folded = reference.casefold()
    by_id = {row.label_id: row for row in rows}
    pathed = [row for row in rows if row.parent_id and label_path(row, by_id).casefold() == folded]
    if len(pathed) == 1:
        return pathed[0]
    named = [row for row in rows if row.name.casefold() == folded]
    if len(named) > 1:
        raise ToolError(f"More than one {noun} is named {reference}; pass its label_id or its Group/Label path")
    return named[0] if named else None


def group_argument(call: ToolCall, rows: list[Label]) -> tuple[bool, str | None]:
    """Whether the call names a `group`, and the group's id, None when it asks to take the label out of one."""
    if not call.present("group"):
        return False, None
    value = call.arguments.get("group")
    reference = str(value).strip() if value is not None else ""
    if not reference:
        return True, None
    for row in rows:
        if row.label_id == reference and row.is_group:
            return True, row.label_id
    folded = reference.casefold()
    groups = [row for row in rows if row.is_group and row.name.casefold() == folded]
    if len(groups) > 1:
        raise ToolError(f"More than one label group is named {reference}; pass its label_id")
    if not groups:
        raise ToolError(f"No label group named {reference}")
    return True, groups[0].label_id


def _team_member_ref(call: ToolCall, team_id: str, value: Any) -> Membership:
    """One team membership, its person named by `me`, an email address or a user id.

    Resolved against the team's own memberships rather than the workspace's, so
    someone who has left the workspace can still be removed from a team, and an
    address outside the workspace answers the same not-found as an absent member.
    """
    reference = str(value).strip()
    if not reference:
        raise ToolError("user is required")
    user_id: Optional[str] = reference
    if reference == "me":
        user_id = call.context.user_id
    elif "@" in reference:
        user = call.repositories.users.get_by_email(reference.lower())
        user_id = user.id if user is not None else None
    membership = (
        call.repositories.memberships.get_team_membership(call.context.workspace_id, team_id, user_id)
        if user_id
        else None
    )
    if membership is None:
        raise ToolError(NOT_VISIBLE)
    return membership


def _workspace_user_ref(call: ToolCall, value: Any) -> str:
    """A workspace member's user id from `me`, an email or an id.

    Someone outside the workspace answers the route's own 400, that a team
    membership cannot grant workspace access, rather than a bare not-found.
    """
    reference = str(value).strip()
    if not reference:
        raise ToolError("user is required")
    if reference == "me":
        return call.context.user_id
    if "@" in reference:
        user = call.repositories.users.get_by_email(reference.lower())
        return user.id if user is not None else reference
    return reference


def _list_teams(call: ToolCall) -> Any:
    """Every team this credential may read, with what an agent needs to write, or one parent's sub-teams.

    Retired teams are left out unless `include_retired` asks for them.
    """
    teams = call.repositories.teams.list_for_workspace(call.context.workspace_id)
    visible = [row for row in teams if call.context.can_see_team(row.team_id)]
    if not call.arguments.get("include_retired"):
        visible = [row for row in visible if row.retired_at is None]
    if call.arguments.get("parent_team_id") is not None:
        parent_id = team_ref(call, call.arguments["parent_team_id"]).team_id
        visible = [row for row in visible if row.parent_team_id == parent_id]
    return {
        "teams": [
            {
                "team_id": row.team_id,
                "name": row.name,
                "key_prefix": row.key_prefix,
                "parent_team_id": row.parent_team_id,
                "estimate_scale": row.estimate_scale,
                "private": call.context.is_private_team(row.team_id),
                "retired_at": row.retired_at.isoformat() if row.retired_at else None,
            }
            for row in sorted(visible, key=lambda row: row.name.lower())
        ]
    }


def _get_team(call: ToolCall) -> Any:
    """One visible team with its statuses, labels, settings and the caller's role in it.

    The role is what the write tools check, so an agent can tell before trying
    whether it may create issues or labels there.
    """
    team = team_ref(call, call.require("team_id"))
    require_team_reader(call.repositories, call.context, team.team_id)
    workspace_id = call.context.workspace_id
    body = _team_json(call, team)
    body["caller_role"] = team_role(call.repositories, call.context, team.team_id)
    body["statuses"] = _statuses(call, team.team_id)
    body["labels"] = [label_json(row) for row in ordered_labels(call.repositories, workspace_id, team.team_id)]
    body["cycle_settings"] = _cycle_settings_json(
        team_writes.cycle_settings(call.repositories, workspace_id, team.team_id)
    )
    body["auto_close_settings"] = _auto_close_settings_json(
        team_writes.auto_close_settings(call.repositories, workspace_id, team.team_id)
    )
    body["parent_auto_close_settings"] = _parent_auto_close_settings_json(
        team_writes.parent_auto_close_settings(call.repositories, workspace_id, team.team_id)
    )
    body["archive_settings"] = _archive_settings_json(
        team_writes.archive_settings(call.repositories, workspace_id, team.team_id)
    )
    body["sla_settings"] = _sla_settings_json(team_writes.sla_settings(call.repositories, workspace_id, team.team_id))
    triage = issue_triage.triage_settings(call.repositories, workspace_id, team.team_id)
    read = TriageSettingsRead.from_row(triage, rule_warnings(call.repositories, triage))
    body["triage_settings"] = {
        "enabled": read.enabled,
        "responsible_user_ids": list(read.responsible_user_ids),
        "responsibility_action": read.responsibility_action,
        "require_priority": read.require_priority,
        "rules": [rule.model_dump(mode="json") for rule in read.rules],
    }
    body["display_defaults"] = _display_defaults_json(call, team.team_id)
    return body


def _create_team(call: ToolCall) -> Any:
    """Create a team with the caller as its admin, as the create route does, under a parent when one is named."""
    check_capability(call.repositories, call.context, Capability.TEAM_CREATE)
    arguments = given_arguments(call, ("name", "key_prefix", "description", *ESTIMATE_ARGUMENTS, "private"))
    payload = TeamCreate.model_validate({**arguments, **_parent_arguments(call), **_copy_arguments(call)})
    team = team_writes.create_team(
        call.repositories,
        call.context.workspace_id,
        call.context.user_id,
        payload,
        can_see=call.context.can_find_team,
        can_read=call.context.can_see_team,
    )
    audit.record_team_created(call.repositories, call.context, team, private=payload.private)
    body = _team_json(call, team)
    body["caller_role"] = "admin"
    body["statuses"] = _statuses(call, team.team_id)
    return body


def _update_team(call: ToolCall) -> Any:
    """Change a team's name, prefix, description, estimates, timezone, label sync, privacy, parent or required fields.

    A change of parent or of privacy is recorded in the audit log, as the REST patch records it.
    """
    team = admin_team(call)
    arguments = given_arguments(
        call,
        ("name", "key_prefix", "description", *ESTIMATE_ARGUMENTS, "sync_pr_labels", "private", "required_fields"),
    )
    payload = TeamUpdate.model_validate({**arguments, **_parent_arguments(call)})
    was_private = call.repositories.memberships.is_private_team(call.context.workspace_id, team.team_id)
    updated = team_writes.update_team(
        call.repositories,
        call.context.workspace_id,
        team.team_id,
        payload,
        actor_id=call.context.user_id,
        source=call.context.source,
        can_see=call.context.can_find_team,
    )
    audit.record_parent_change(call.repositories, call.context, updated, team.parent_team_id)
    audit.record_privacy_change(call.repositories, call.context, updated, was_private, payload.private)
    body = _team_json(call, updated)
    body["retired_key_prefixes"] = call.repositories.teams.list_aliases(call.context.workspace_id, team.team_id)
    return body


def _delete_team(call: ToolCall) -> Any:
    """Delete a team through the delete route's own path, held to a workspace owner or admin."""
    team = team_ref(call, call.require("team_id"))
    check_capability(call.repositories, call.context, Capability.TEAM_DELETE, team.team_id)
    if team_writes.delete_team(call.repositories, call.context.workspace_id, team.team_id):
        audit.record(
            call.repositories,
            call.context,
            "team.deleted",
            target_type="team",
            target_id=team.team_id,
            target_label=team.name,
            before={"key_prefix": team.key_prefix},
        )
    return {"deleted": True, "team_id": team.team_id, "name": team.name, "key_prefix": team.key_prefix}


def _retire_team(call: ToolCall) -> Any:
    """Retire a team through the retire route's own path, held to team admin."""
    team = admin_team(call)
    retired, changed = team_writes.retire_team(
        call.repositories, call.context.workspace_id, team.team_id, call.context.user_id
    )
    if changed:
        audit.record(
            call.repositories,
            call.context,
            "team.retired",
            target_type="team",
            target_id=retired.team_id,
            target_label=retired.name,
            before={"retired": False},
            after={"retired": True},
        )
    return _team_json(call, retired)


def _unretire_team(call: ToolCall) -> Any:
    """Bring a retired team back through the un-retire route's own path, held to team admin."""
    team = admin_team(call)
    restored, changed = team_writes.unretire_team(call.repositories, call.context.workspace_id, team.team_id)
    if changed:
        audit.record(
            call.repositories,
            call.context,
            "team.unretired",
            target_type="team",
            target_id=restored.team_id,
            target_label=restored.name,
            before={"retired": True},
            after={"retired": False},
        )
    return _team_json(call, restored)


def _update_cycle_settings(call: ToolCall) -> Any:
    """Change a team's automatic cycle settings, creating due cycles and trimming surplus empty ones."""
    team = admin_team(call)
    fields = (
        "enabled",
        "duration_weeks",
        "cooldown_weeks",
        "start_weekday",
        "upcoming_count",
        "auto_add_started",
        "auto_add_completed",
        "move_unfinished",
    )
    payload = CycleSettingsUpdate.model_validate(given_arguments(call, fields))
    saved, trimmed = team_writes.update_cycle_settings(
        call.repositories, call.context.workspace_id, team.team_id, payload
    )
    return {
        "team_id": team.team_id,
        **_cycle_settings_json(saved),
        "removed_cycles": len(trimmed.removed),
        "kept_cycles": trimmed.kept,
    }


def _update_auto_close_settings(call: ToolCall) -> Any:
    """Change after how many months a team's stale backlog and triage issues close, and into which status.

    The status is named by id or name and must be one of the team's cancelled
    statuses; null falls back to the first one.
    """
    team = admin_team(call)
    arguments = given_arguments(call, ("period_months",))
    if "status" in call.arguments:
        value = call.arguments["status"]
        arguments["status_id"] = None if value is None else status_ref(call, team.team_id, value).status_id
    payload = AutoCloseSettingsUpdate.model_validate(arguments)
    saved = team_writes.update_auto_close_settings(call.repositories, call.context.workspace_id, team.team_id, payload)
    return {"team_id": team.team_id, **_auto_close_settings_json(saved)}


def _update_parent_auto_close_settings(call: ToolCall) -> Any:
    """Turn closing a parent with its last sub-issue, or open sub-issues with their parent, on or off."""
    team = admin_team(call)
    payload = ParentAutoCloseSettingsUpdate.model_validate(given_arguments(call, ("close_parent", "close_sub_issues")))
    saved = team_writes.update_parent_auto_close_settings(
        call.repositories, call.context.workspace_id, team.team_id, payload
    )
    return {"team_id": team.team_id, **_parent_auto_close_settings_json(saved)}


def _update_display_defaults(call: ToolCall) -> Any:
    """Set or clear what a team's issue list, board and projects page open with for members who kept theirs."""
    team = admin_team(call)
    payload = TeamDisplayDefaultsUpdate.model_validate(
        given_arguments(call, ("list_display", "board_display", "projects_display", "insights_display"))
    )
    team_writes.update_display_defaults(
        call.repositories, call.context.workspace_id, team.team_id, call.context.user_id, payload
    )
    return {"team_id": team.team_id, **_display_defaults_json(call, team.team_id)}


def _display_grouping(description: str) -> dict[str, Any]:
    """A team default grouping: a property name, `label_group:<id>` for one label group, or none."""
    return {
        "type": "string",
        "pattern": grouping_pattern("none"),
        "description": f"{description}. One of {', '.join(GROUP_BY_PROPERTIES)}, none, or label_group:<id>",
    }


def _display_options_schema(page: str) -> dict[str, Any]:
    """The options object one team page takes, null clearing it back to the built-in default."""
    return {
        "type": ["object", "null"],
        "description": (
            f"What the team's {page} opens with, replacing its saved default whole; null clears it. "
            "Leave a field out to keep the built-in default for it"
        ),
        "properties": {
            "layout": enum(get_args(LayoutField), "list or board"),
            "group_by": _display_grouping("Group rows by this property, none for no grouping"),
            "sub_group_by": _display_grouping("Sub group within each group, needs group_by; none for no sub grouping"),
            "ordering": enum(get_args(SortField), "Ordering within groups"),
            "ordering_reversed": {"type": "boolean", "description": "Reverse the ordering"},
            "order_completed_by_recency": {
                "type": "boolean",
                "description": "Sort completed and cancelled issues by when they closed, newest first",
            },
            "visible_properties": {
                "type": "array",
                "items": {"type": "string", "enum": list(VISIBLE_PROPERTIES)},
                "description": "Row properties to show, in order",
            },
            "show_sub_issues": {"type": "boolean", "description": "Show sub-issues"},
            "completed_window": enum(
                COMPLETED_WINDOWS, "Which completed and cancelled issues to show: all, past_week, past_month or none"
            ),
            "show_empty_groups": {"type": "boolean", "description": "Show groups with no issues"},
            "show_archived": {"type": "boolean", "description": "Show archived issues"},
            "group_header": enum(GROUP_HEADERS, "What group headers read: count (issues) or estimate (total points)"),
        },
        "additionalProperties": False,
    }


def _update_archive_settings(call: ToolCall) -> Any:
    """Change after how many months a team's closed issues are archived."""
    team = admin_team(call)
    payload = ArchiveSettingsUpdate.model_validate(given_arguments(call, ("period_months",)))
    saved = team_writes.update_archive_settings(call.repositories, call.context.workspace_id, team.team_id, payload)
    return {"team_id": team.team_id, **_archive_settings_json(saved)}


def _update_sla_settings(call: ToolCall) -> Any:
    """Turn a team's SLAs on or off, change the hours each priority gets, and pick the paused statuses."""
    team = admin_team(call)
    payload = SlaSettingsUpdate.model_validate(
        {
            **given_arguments(call, ("enabled", "start_mode", "calendar", *SLA_HOUR_FIELDS)),
            **_paused_status_arguments(call, team.team_id),
        }
    )
    saved = team_writes.update_sla_settings(call.repositories, call.context.workspace_id, team.team_id, payload)
    return {"team_id": team.team_id, **_sla_settings_json(saved)}


def _list_team_members(call: ToolCall) -> Any:
    """Everyone explicitly added to one visible team, with their team roles."""
    team = _reader_team(call)
    memberships = call.repositories.memberships.list_team_members(call.context.workspace_id, team.team_id)
    users = call.repositories.users.get_many([row.user_id for row in memberships])
    statuses = _team_statuses(call, memberships)
    members = [_member_json(row, users.get(row.user_id), statuses.get(row.user_id)) for row in memberships]
    return {"members": sorted(members, key=lambda row: (row["display_name"].lower(), row["user_id"]))}


def _add_team_member(call: ToolCall) -> Any:
    """Add a workspace member to a team, or change the role they hold there."""
    team = admin_team(call)
    user_id = _workspace_user_ref(call, call.require("user"))
    role = str(call.optional("role", "member"))
    if role not in TEAM_ROLES:
        raise ToolError(f"role must be one of: {', '.join(TEAM_ROLES)}")
    membership = team_members.put_team_member(call.repositories, call.context, team.team_id, user_id, role)
    return _team_member_json(call, membership)


def _update_team_member_role(call: ToolCall) -> Any:
    """Change the role of someone already in a team."""
    team = admin_team(call)
    role = str(call.require("role"))
    if role not in TEAM_ROLES:
        raise ToolError(f"role must be one of: {', '.join(TEAM_ROLES)}")
    current = _team_member_ref(call, team.team_id, call.require("user"))
    membership = team_members.put_team_member(call.repositories, call.context, team.team_id, current.user_id, role)
    return _team_member_json(call, membership)


def _remove_team_member(call: ToolCall) -> Any:
    """Remove someone from a team, refusing its last admin."""
    team = admin_team(call)
    current = _team_member_ref(call, team.team_id, call.require("user"))
    team_members.remove_team_member(call.repositories, call.context, team.team_id, current.user_id)
    return {"removed": True, "team_id": team.team_id, "user_id": current.user_id}


def _join_team(call: ToolCall) -> Any:
    """Join a visible team as a member, or answer the membership already held."""
    team = _reader_team(call)
    membership = team_members.join_team(call.repositories, call.context, team.team_id)
    return _team_member_json(call, membership)


def _leave_team(call: ToolCall) -> Any:
    """Leave a team, refusing its last admin."""
    team = _reader_team(call)
    team_members.leave_team(call.repositories, call.context, team.team_id)
    return {"left": True, "team_id": team.team_id, "user_id": call.context.user_id}


def _list_statuses(call: ToolCall) -> Any:
    """One visible team's statuses in board order, with their categories and scope."""
    team_id = team_id_ref(call, call.require("team_id"))
    require_team_reader(call.repositories, call.context, team_id)
    return {"statuses": _statuses(call, team_id, include_hidden=bool(call.optional("include_hidden")))}


def _create_status(call: ToolCall) -> Any:
    """Add a status to a team, at the end of the order unless a position is given."""
    team = admin_team(call)
    payload = StatusCreate.model_validate(
        given_arguments(call, ("name", "category", "position", "color", "icon", "description"))
    )
    return status_json(team_workflow.create_status(call.repositories, call.context.workspace_id, team.team_id, payload))


def _update_status(call: ToolCall) -> Any:
    """Rename, recategorise, recolor or move a status; a null color or icon resets it."""
    team = admin_team(call)
    found = status_ref(call, team.team_id, call.require("status"))
    payload = StatusUpdate.model_validate(
        given_arguments(call, ("name", "category", "position", "color", "icon", "description"))
    )
    updated = team_workflow.update_status(
        call.repositories, call.context.workspace_id, team.team_id, found.status_id, payload
    )
    return status_json(updated)


def _delete_status(call: ToolCall) -> Any:
    """Delete a status, moving its issues to the named replacement, as the status route does."""
    team = admin_team(call)
    found = status_ref(call, team.team_id, call.require("status"))
    named = call.optional("replacement_status")
    replacement = status_ref(call, team.team_id, named) if named else None
    team_workflow.delete_status(
        call.repositories,
        call.context.workspace_id,
        team.team_id,
        found.status_id,
        actor_id=call.context.user_id,
        source=call.context.source,
        replacement_status_id=replacement.status_id if replacement else None,
        can_see=call.context.can_see_team,
    )
    return {
        "deleted": True,
        "status_id": found.status_id,
        "name": found.name,
        "replacement_status_id": replacement.status_id if replacement else None,
    }


def _list_labels(call: ToolCall) -> Any:
    """One visible team's labels in name order, or every visible team's own labels plus the workspace ones once."""
    team = call.optional("team_id")
    include_hidden = bool(call.optional("include_hidden"))
    workspace_id = call.context.workspace_id
    if team:
        team_id = team_id_ref(call, team)
        require_team_reader(call.repositories, call.context, team_id)
        rows = ordered_labels(call.repositories, workspace_id, team_id, include_hidden=include_hidden)
        return {"labels": [label_json(row) for row in rows]}
    labels = [label_json(row) for row in call.repositories.team_config.list_workspace_labels(workspace_id)]
    for candidate in visible_team_ids(call.repositories, call.context):
        labels.extend(
            label_json(row)
            for row in ordered_labels(call.repositories, workspace_id, candidate, include_hidden=include_hidden)
            if row.scope == TEAM_SCOPE
        )
    return {"labels": labels}


def _create_label(call: ToolCall) -> Any:
    """Add a label to a team the caller administers, as the label route does."""
    team_id = team_id_ref(call, call.require("team_id"))
    require_team_admin(call.repositories, call.context, team_id)
    own = [
        row
        for row in call.repositories.team_config.list_labels(call.context.workspace_id, team_id)
        if row.scope == TEAM_SCOPE
    ]
    _, group_id = group_argument(call, own)
    payload = LabelCreate.model_validate(
        {
            "name": call.require("name"),
            "color": call.require("color"),
            "description": call.optional("description"),
            "is_group": bool(call.optional("is_group", False)),
            "allow_multiple": bool(call.optional("allow_multiple", False)),
            "parent_id": group_id,
        }
    )
    return label_json(
        create_label(call.repositories, call.context.workspace_id, team_id, payload, can_see=call.context.can_see_team)
    )


def _update_label(call: ToolCall) -> Any:
    """Rename, recolour, group or ungroup a label."""
    team = admin_team(call)
    found = label_ref(call, team.team_id, call.require("label"))
    fields = given_arguments(call, ("name", "color", "description", "allow_multiple"))
    own = [
        row
        for row in call.repositories.team_config.list_labels(call.context.workspace_id, team.team_id)
        if row.scope == TEAM_SCOPE
    ]
    named, group_id = group_argument(call, own)
    if named:
        fields["parent_id"] = group_id
    payload = LabelUpdate.model_validate(fields)
    updated = team_workflow.update_label(
        call.repositories,
        call.context.workspace_id,
        team.team_id,
        found.label_id,
        payload,
        can_see=call.context.can_see_team,
    )
    return label_json(updated)


def _delete_label(call: ToolCall) -> Any:
    """Delete a label from a team."""
    team = admin_team(call)
    found = label_ref(call, team.team_id, call.require("label"))
    team_workflow.delete_label(
        call.repositories,
        call.context.workspace_id,
        team.team_id,
        found.label_id,
        actor_id=call.context.user_id,
        source=call.context.source,
    )
    return {"deleted": True, "label_id": found.label_id, "name": found.name}


MERGE_UNFINISHED = "The merge ran out of time partway. Call the tool again with the same labels to finish it."


def merge_answer(outcome: label_merge.MergeOutcome) -> dict[str, Any]:
    """What a merge tool answers: the result, the kept label as label tools show it, and a nudge when unfinished."""
    answer: dict[str, Any] = label_merge.merge_read(outcome).model_dump(exclude={"target"})
    answer["target"] = label_json(outcome.target)
    if not outcome.record.complete:
        answer["message"] = MERGE_UNFINISHED
    return answer


def merged_source(call: ToolCall, team_id: str | None, value: Any, find: Callable[[Any], Label]) -> str:
    """The id of the label being merged, or the raw id of one an earlier call already merged away.

    The merged label is deleted once the merge finishes, so a retry naming it by
    id would not resolve. The merge itself answers the finished result then.
    """
    try:
        return str(find(value).label_id)
    except ToolError:
        reference = str(value).strip()
        if call.repositories.team_config.get_label_merge(call.context.workspace_id, team_id, reference) is None:
            raise
        return reference


def _merge_labels(call: ToolCall) -> Any:
    """Fold one of a team's labels into another of its labels."""
    team = admin_team(call)
    source_id = merged_source(call, team.team_id, call.require("label"), lambda ref: label_ref(call, team.team_id, ref))
    target = label_ref(call, team.team_id, call.require("into"))
    outcome = label_merge.merge_team_label(call.repositories, call.context, team.team_id, source_id, target.label_id)
    return merge_answer(outcome)


def _list_users(call: ToolCall) -> Any:
    """The workspace's members, or one visible team's explicit members.

    The workspace list is what the members route answers to any workspace member,
    guests included, so an agent can resolve an assignee by name or email. With
    `team_id` it narrows to that team's memberships, and the role is the team role.
    Each carries `user_status` while one is in force, hidden from a guest for
    anyone outside their teams.
    """
    team = call.optional("team_id")
    if team:
        team_id = team_id_ref(call, team)
        require_team_reader(call.repositories, call.context, team_id)
        memberships = call.repositories.memberships.list_team_members(call.context.workspace_id, team_id)
        statuses = _team_statuses(call, memberships)
    else:
        memberships = call.repositories.memberships.list_members(call.context.workspace_id)
        visible = member_status.visible_user_ids(call.repositories, call.context)
        statuses = {
            row.user_id: current
            for row in memberships
            if (current := member_status.status_for(row, visible)) is not None
        }
    users = call.repositories.users.get_many([row.user_id for row in memberships])
    members = [_member_json(row, users.get(row.user_id), statuses.get(row.user_id)) for row in memberships]
    return {"users": sorted(members, key=lambda row: (row["display_name"].lower(), row["user_id"]))}


def _list_views(call: ToolCall) -> Any:
    """Saved views this credential may read, in name order, with their stored filters.

    An issue view's filter uses the issue list's own keys, so it can be passed to
    `list_issues` as is. A project view carries the projects page's filter and its
    `projects_display` arrangement instead.
    """
    scope = str(call.optional("scope", "all"))
    if scope not in VIEW_SCOPES:
        raise ToolError(f"scope must be one of: {', '.join(VIEW_SCOPES)}")
    entity = call.optional("entity")
    if entity is not None and entity not in VIEW_ENTITIES:
        raise ToolError(f"entity must be one of: {', '.join(VIEW_ENTITIES)}")
    team_id = call.optional("team_id")
    rows = readable_views(call.repositories, call.context, scope, str(team_id) if team_id else None, entity)
    return {
        "views": [
            {
                "view_id": row.view_id,
                "name": row.name,
                "entity": "projects" if row.lists_projects else "issues",
                "team_id": row.team_id,
                "owner_id": row.owner_id,
                "layout": row.layout or row.kind,
                "filter": row.filter,
                "sort": row.sort,
                "group_by": row.group_by,
                "show_sub_issues": row.show_sub_issues is not False,
                "show_completed": row.show_completed is not False,
                "completed_window": completed_window_of(row.completed_window, row.show_completed),
                "show_archived": row.show_archived is True,
                "group_header": group_header_of(row.group_header),
                "projects_display": (
                    stored_projects_display(row.projects_display).model_dump() if row.lists_projects else None
                ),
            }
            for row in rows
        ]
    }


def _team_fields(required_name: bool) -> Mapping[str, Any]:
    """The team fields create and update share."""
    return {
        "name": string("The team name" if required_name else "A new name"),
        "key_prefix": string(
            "Issue key prefix, 2 to 6 uppercase letters and digits such as ENG"
            if required_name
            else "A new issue key prefix; the old one keeps resolving existing keys"
        ),
        "description": string("What the team works on"),
        "estimate_scale": enum(ESTIMATE_SCALES, "How issues are estimated"),
        "estimate_extended": boolean(
            "Whether the scale offers its larger values: exponential to 64, Fibonacci to 21, linear to 7, "
            "T-shirt to XXXL"
        ),
        "estimate_allow_zero": boolean("Whether 0 is an allowed estimate"),
        "estimate_count_unestimated": boolean(
            "Whether cycle and project progress count an unestimated issue as 1 point instead of skipping it"
        ),
        "timezone": string(
            "IANA timezone such as America/Los_Angeles, UTC by default. Cycles start, end and roll over at "
            "midnight in it, and the standup digest defaults to it. A sub-team inherits its parent's"
        ),
        "private": boolean(
            "Whether only team members can see the team and its issues; turning it on needs a plan with private teams"
        ),
        "parent_team_id": nullable(PARENT_ARGUMENT if required_name else f"{PARENT_ARGUMENT}; {PARENT_CLEARED}"),
    }


TEAM_TOOLS: tuple[Tool, ...] = (
    Tool(
        name="list_teams",
        description=(
            "Every team this credential can read, with key prefix, estimate scale and parent team. "
            "parent_team_id narrows the list to that team's sub-teams. Retired teams are read-only and "
            "left out unless include_retired is true."
        ),
        scopes=("teams:read",),
        schema=object_schema(
            {
                "parent_team_id": string("Only this team's sub-teams: id, key such as ENG, or name"),
                "include_retired": boolean("Also list retired teams, which are read-only"),
            }
        ),
        handler=_list_teams,
    ),
    Tool(
        name="get_team",
        description=(
            "One team with its statuses in board order, labels, cycle, auto-close, archive and SLA settings, "
            "and the caller's role in it. team_id: id, key such as ENG, or name."
        ),
        scopes=("teams:read",),
        schema=object_schema({"team_id": string(TEAM_ARGUMENT)}, required=("team_id",)),
        handler=_get_team,
    ),
    Tool(
        name="create_team",
        description=(
            "Create a team with the default statuses and the caller as its admin. Guests may not create teams, and "
            "members only while the workspace lets every member create them. "
            "A private team is seen only by its members, who join by being added. parent_team_id creates it as a "
            "sub-team of that top-level team, inheriting its statuses, labels, estimates and cycle settings. "
            "copy_settings_from_team_id instead starts it with a copy of another team's statuses, labels, "
            "templates, estimates and cycle, triage, SLA, archive, auto-close and display settings; members, "
            "issues, cycles, projects and integrations are not copied."
        ),
        scopes=("teams:write",),
        schema=object_schema(
            {
                **_team_fields(True),
                "copy_settings_from_team_id": string(
                    "Team to copy settings from: id, key such as ENG, or name. Cannot be combined with parent_team_id"
                ),
            },
            required=("name", "key_prefix"),
        ),
        handler=_create_team,
    ),
    Tool(
        name="update_team",
        description=(
            "Change a team's name, key prefix, description, estimate settings, timezone, privacy, whether its issue "
            "labels are copied onto linked GitHub pull requests, or required_fields: the fields every issue outside "
            "triage must carry, enforced on create, on leaving triage and on a patch that would clear one; an empty "
            "list turns the rule off. Needs team admin. team_id: id, key such as ENG, or name."
        ),
        scopes=("teams:write",),
        schema=object_schema(
            {
                "team_id": string(TEAM_ARGUMENT),
                **_team_fields(False),
                "sync_pr_labels": boolean(
                    "Whether linked GitHub pull requests carry this team's issue labels, on by default"
                ),
                "required_fields": {
                    "type": "array",
                    "items": {"type": "string", "enum": list(REQUIRED_ISSUE_FIELDS)},
                    "description": (
                        "The full set of fields every issue outside triage must carry; an estimate is only "
                        "required while the team's estimate scale is on"
                    ),
                },
            },
            required=("team_id",),
        ),
        handler=_update_team,
        administers_team=True,
    ),
    Tool(
        name="delete_team",
        description=(
            "Permanently delete a team and all its issues, comments, cycles, statuses, labels and saved views. "
            "Needs a workspace owner or admin. This cannot be undone. team_id: id, key such as ENG, or name."
        ),
        scopes=("teams:write", "admin"),
        schema=object_schema({"team_id": string(TEAM_ARGUMENT)}, required=("team_id",)),
        handler=_delete_team,
        destructive=True,
        idempotent=True,
    ),
    Tool(
        name="retire_team",
        description=(
            "Retire a team: it leaves the sidebar and team pickers, and its issues, projects and cycles stay "
            "readable and searchable but can no longer be changed. A parent with active sub-teams cannot be "
            "retired, and neither can a team with open issues: the refusal names how many are left. Needs team "
            "admin. Undo with unretire_team. team_id: id, key such as ENG, or name."
        ),
        scopes=("teams:write",),
        schema=object_schema({"team_id": string(TEAM_ARGUMENT)}, required=("team_id",)),
        handler=_retire_team,
        idempotent=True,
        administers_team=True,
    ),
    Tool(
        name="unretire_team",
        description=(
            "Bring a retired team back so it shows in the sidebar and takes changes again. A sub-team "
            "needs its parent un-retired first. Needs team admin. team_id: id, key such as ENG, or name."
        ),
        scopes=("teams:write",),
        schema=object_schema({"team_id": string(TEAM_ARGUMENT)}, required=("team_id",)),
        handler=_unretire_team,
        idempotent=True,
        administers_team=True,
    ),
    Tool(
        name="update_team_cycle_settings",
        description=(
            "Turn a team's automatic cycles on or off and set their length, cooldown, start day and "
            "how many upcoming cycles exist, whether started or completed issues join the current cycle, "
            "and whether unfinished issues move to the next cycle when one ends. Needs team admin. "
            "Turning cycles off keeps existing cycles."
        ),
        scopes=("teams:write",),
        schema=object_schema(
            {
                "team_id": string(TEAM_ARGUMENT),
                "enabled": boolean("Whether cycles are created automatically"),
                "duration_weeks": integer("Cycle length in weeks", 1, 8),
                "cooldown_weeks": integer("Weeks between cycles", 0, 2),
                "start_weekday": integer("Day cycles start, Monday 0 to Sunday 6", 0, 6),
                "upcoming_count": integer("How many upcoming cycles to keep created", 1, MAX_UPCOMING_CYCLES),
                "auto_add_started": boolean("Add issues to the current cycle when they are started"),
                "auto_add_completed": boolean("Add issues to the current cycle when they are completed"),
                "move_unfinished": boolean("Move unfinished issues to the next cycle when a cycle ends"),
            },
            required=("team_id",),
        ),
        handler=_update_cycle_settings,
        administers_team=True,
    ),
    Tool(
        name="update_team_auto_close_settings",
        description=(
            "Set after how many months without an update a team's backlog and triage issues close "
            "(1, 3, 6, 9 or 12, null turns it off), and the cancelled status they close into "
            "(null uses the first one). Needs team admin."
        ),
        scopes=("teams:write",),
        schema=object_schema(
            {
                "team_id": string(TEAM_ARGUMENT),
                "period_months": {
                    "type": ["integer", "null"],
                    "enum": [*AUTO_CLOSE_PERIODS, None],
                    "description": "Months without an update, null for off",
                },
                "status": {
                    "type": ["string", "null"],
                    "description": "Cancelled status to close into: id or name, null for the first cancelled status",
                },
            },
            required=("team_id",),
        ),
        handler=_update_auto_close_settings,
        administers_team=True,
    ),
    Tool(
        name="update_team_parent_auto_close_settings",
        description=(
            "Turn on or off closing a team's parent issue in its first completed status once every sub-issue "
            "is completed or cancelled (close_parent), and closing a parent's open sub-issues in the same kind "
            "of status once the parent is completed or cancelled (close_sub_issues). Both are off by default; "
            "a field left out keeps its value. Needs team admin."
        ),
        scopes=("teams:write",),
        schema=object_schema(
            {
                "team_id": string(TEAM_ARGUMENT),
                "close_parent": boolean("Close a parent once every sub-issue is completed or cancelled"),
                "close_sub_issues": boolean("Close open sub-issues once their parent is completed or cancelled"),
            },
            required=("team_id",),
        ),
        handler=_update_parent_auto_close_settings,
        administers_team=True,
    ),
    Tool(
        name="update_team_display_defaults",
        description=(
            "Set the default layout, grouping, ordering, row properties and switches a team's issue list "
            "(list_display), board (board_display) and projects page (projects_display) open with for members "
            "who have not changed their own display, and the insights panel beside the list and board "
            "(insights_display). A page left out keeps its default and null clears it, so "
            "the projects page falls back to the workspace default. Needs team admin."
        ),
        scopes=("teams:write",),
        schema=object_schema(
            {
                "team_id": string(TEAM_ARGUMENT),
                "list_display": _display_options_schema("issue list"),
                "board_display": _display_options_schema("board"),
                "projects_display": projects_display_schema(
                    "What the team's projects page opens with: layout, group and direction, rows, order, "
                    "closed, lead_team, empty, zoom, dependencies and columns, replacing the saved default whole; "
                    "a missing field takes the built-in choice and null clears the team default",
                    clearable=True,
                ),
                "insights_display": insights_display_schema(
                    "The insights panel the team's list and board open with for members without picks of their "
                    "own: measure, group_by, segment_by and layout, replacing the saved default whole; a missing "
                    "field takes the panel's built-in choice and null clears the team default",
                    clearable=True,
                ),
            },
            required=("team_id",),
        ),
        handler=_update_display_defaults,
        administers_team=True,
    ),
    Tool(
        name="update_team_archive_settings",
        description=(
            "Set after how many months a team's completed and cancelled issues are archived "
            "(1, 3, 6, 9 or 12). Needs team admin."
        ),
        scopes=("teams:write",),
        schema=object_schema(
            {
                "team_id": string(TEAM_ARGUMENT),
                "period_months": {
                    "type": "integer",
                    "enum": list(ARCHIVE_PERIODS),
                    "description": "Months after closing",
                },
            },
            required=("team_id", "period_months"),
        ),
        handler=_update_archive_settings,
        administers_team=True,
    ),
    Tool(
        name="update_team_sla_settings",
        description=(
            "Turn a team's SLAs on or off, set how many hours an open issue of each priority may go "
            "before it breaches (null removes a priority's rule), and pick the open statuses that pause the "
            "timer, such as On Staging. start_mode picks whether timers start when an issue leaves triage "
            "or count from when it was created, triage included. calendar picks whether the hours run around "
            "the clock or skip Saturdays and Sundays in the team's timezone. Running timers on open issues "
            "follow new hours at once from the same start, and a removed rule or SLAs turned off clears them. "
            "Needs team admin."
        ),
        scopes=("teams:write",),
        schema=object_schema(
            {
                "team_id": string(TEAM_ARGUMENT),
                "enabled": boolean("Whether the team's SLAs run"),
                **{
                    name: {
                        "type": ["integer", "null"],
                        "minimum": 1,
                        "maximum": MAX_SLA_HOURS,
                        "description": f"Hours for {name.removesuffix('_hours')} priority issues, null for no SLA",
                    }
                    for name in SLA_HOUR_FIELDS
                },
                "paused_status_ids": {
                    "type": ["array", "null"],
                    "items": {"type": "string"},
                    "maxItems": MAX_SLA_PAUSED_STATUSES,
                    "description": (
                        "The whole set of open statuses, by id or name, whose time does not count toward a "
                        "breach; the timer resumes with the time it had left. [] or null pauses in none"
                    ),
                },
                "start_mode": {
                    "type": "string",
                    "enum": list(SLA_START_MODES),
                    "description": (
                        "on_triage_exit starts a timer when the issue leaves triage; on_creation counts from when "
                        "it was created, triage included. Running timers keep their start until the issue next moves"
                    ),
                },
                "calendar": {
                    "type": "string",
                    "enum": list(SLA_CALENDARS),
                    "description": (
                        "calendar counts every hour; business_days skips Saturdays and Sundays in the team's "
                        "timezone. Open timers move to the new clock at once, keeping their start"
                    ),
                },
            },
            required=("team_id",),
        ),
        handler=_update_sla_settings,
        administers_team=True,
    ),
    Tool(
        name="list_team_members",
        description="Everyone explicitly added to a team, with team roles and any user_status in force. "
        "team_id: id, key such as ENG, or name.",
        scopes=("members:read",),
        schema=object_schema({"team_id": string(TEAM_ARGUMENT)}, required=("team_id",)),
        handler=_list_team_members,
        administers_team=True,
    ),
    Tool(
        name="add_team_member",
        description=(
            "Add a workspace member to a team as member (default) or admin, or change the role they hold. "
            "Needs team admin. user: me, email or user id."
        ),
        scopes=("members:write",),
        schema=object_schema(
            {
                "team_id": string(TEAM_ARGUMENT),
                "user": string("me, an email address or a user id"),
                "role": enum(TEAM_ROLES, "The team role, member by default"),
            },
            required=("team_id", "user"),
        ),
        handler=_add_team_member,
        administers_team=True,
    ),
    Tool(
        name="update_team_member_role",
        description=(
            "Change the team role of someone already in a team. Needs team admin, "
            "and a team keeps at least one admin. user: me, email or user id."
        ),
        scopes=("members:write",),
        schema=object_schema(
            {
                "team_id": string(TEAM_ARGUMENT),
                "user": string("me, an email address or a user id"),
                "role": enum(TEAM_ROLES, "The new team role"),
            },
            required=("team_id", "user", "role"),
        ),
        handler=_update_team_member_role,
        administers_team=True,
    ),
    Tool(
        name="remove_team_member",
        description=(
            "Remove someone from a team. Needs team admin; the last admin cannot be removed. "
            "A guest removed from a team loses all access to it."
        ),
        scopes=("members:write",),
        schema=object_schema(
            {"team_id": string(TEAM_ARGUMENT), "user": string("me, an email address or a user id")},
            required=("team_id", "user"),
        ),
        handler=_remove_team_member,
        administers_team=True,
        destructive=True,
    ),
    Tool(
        name="join_team",
        description="Join a team the caller can see as a member. team_id: id, key such as ENG, or name.",
        scopes=("members:write",),
        schema=object_schema({"team_id": string(TEAM_ARGUMENT)}, required=("team_id",)),
        handler=_join_team,
        administers_team=True,
    ),
    Tool(
        name="leave_team",
        description=(
            "Leave a team. The last admin must hand the role on first. A guest who leaves loses all access to the team."
        ),
        scopes=("members:write",),
        schema=object_schema({"team_id": string(TEAM_ARGUMENT)}, required=("team_id",)),
        handler=_leave_team,
        administers_team=True,
        destructive=True,
    ),
    Tool(
        name="list_statuses",
        description=(
            "One team's statuses in board order, with their categories. Each carries its scope: team for the "
            "team's own, workspace for one every team inherits. team_id: id, key such as ENG, or name."
        ),
        scopes=("statuses:read",),
        schema=object_schema(
            {
                "team_id": string(TEAM_ARGUMENT),
                "include_hidden": boolean("Also list the inherited statuses the team hid"),
            },
            required=("team_id",),
        ),
        handler=_list_statuses,
    ),
    Tool(
        name="create_status",
        description=(
            "Add a workflow status to a team, at the end of the board unless a position is given. Needs team admin."
        ),
        scopes=("statuses:write",),
        schema=object_schema(
            {
                "team_id": string(TEAM_ARGUMENT),
                "name": string("The status name"),
                "category": enum(STATUS_CATEGORIES, "Which board category it belongs to"),
                "position": integer("Zero-based position in the board order", 0, 10000),
                "color": enum(STATUS_COLORS, "A palette color; omit for the category default"),
                "icon": enum(STATUS_ICONS, ICON_ARGUMENT),
                "description": string("What the status means, shown under its name in status pickers"),
            },
            required=("team_id", "name", "category"),
        ),
        handler=_create_status,
    ),
    Tool(
        name="update_status",
        description=(
            "Rename a team's status, change its category, color, icon or description, or move it in the board order. "
            "Needs team admin."
        ),
        scopes=("statuses:write",),
        schema=object_schema(
            {
                "team_id": string(TEAM_ARGUMENT),
                "status": string("The status: its id or its name"),
                "name": string("A new name"),
                "category": enum(STATUS_CATEGORIES, "A new category"),
                "position": integer("A new zero-based position", 0, 10000),
                "color": nullable_enum(STATUS_COLORS, "A palette color, or null for the category default"),
                "icon": nullable_enum(STATUS_ICONS, f"{ICON_ARGUMENT}, or null for the category default"),
                "description": nullable("What the status means, or null to remove it"),
            },
            required=("team_id", "status"),
        ),
        handler=_update_status,
    ),
    Tool(
        name="delete_status",
        description=(
            "Permanently delete a team's status. Needs team admin; the last status of a category cannot be "
            "deleted. Issues in it, archived ones included, move to replacement_status, which is required "
            "while any are there."
        ),
        scopes=("statuses:write",),
        schema=object_schema(
            {
                "team_id": string(TEAM_ARGUMENT),
                "status": string("The status: its id or its name"),
                "replacement_status": string("The visible status its issues move to: its id or its name"),
            },
            required=("team_id", "status"),
        ),
        handler=_delete_status,
        destructive=True,
    ),
    Tool(
        name="list_labels",
        description=(
            "Labels of one team, or the workspace labels plus the own labels of every team this credential can "
            "read, in name order. Each carries its scope: team or workspace."
        ),
        scopes=("labels:read",),
        schema=object_schema(
            {
                "team_id": string("Narrow to one team: id, key such as ENG, or name"),
                "include_hidden": boolean("With team_id, also list the inherited labels the team hid"),
            }
        ),
        handler=_list_labels,
    ),
    Tool(
        name="create_label",
        description=(
            "Add a label or a label group to a team. Needs team admin. team_id: id, key such as ENG, or name. "
            "A group holds labels and is never put on an issue, and an issue carries one label per group "
            "unless the group sets allow_multiple."
        ),
        scopes=("labels:write",),
        schema=object_schema(
            {
                "team_id": string(TEAM_ARGUMENT),
                "name": string("The label name, unique within the team"),
                "color": string("A hex colour such as #5e6ad2"),
                "description": string("A short description, up to 100 characters, shown on synced GitHub repositories"),
                "is_group": boolean("Create a label group rather than a label"),
                "allow_multiple": boolean("For a group, let an issue carry several of its labels rather than one"),
                "group": string("Put the label in this team label group: its id or its name"),
            },
            required=("team_id", "name", "color"),
        ),
        handler=_create_label,
    ),
    Tool(
        name="update_label",
        description=(
            "Rename, recolour, group or ungroup a team's label. Needs team admin. label: its id, its name or "
            "its Group/Label path. Moving a label into a group fails while an issue carries it and another "
            "label of that group."
        ),
        scopes=("labels:write",),
        schema=object_schema(
            {
                "team_id": string(TEAM_ARGUMENT),
                "label": string("The label: its id, its name or its Group/Label path"),
                "name": string("A new name"),
                "color": string("A new hex colour such as #5e6ad2"),
                "description": string("A new description; an empty string clears it"),
                "allow_multiple": boolean("For a group, whether an issue may carry several of its labels"),
                "group": string("Move it into this team label group, by id or name; an empty string ungroups it"),
            },
            required=("team_id", "label"),
        ),
        handler=_update_label,
    ),
    Tool(
        name="delete_label",
        description=(
            "Permanently delete a team's label. Needs team admin. It is removed from every issue carrying it "
            "and can no longer be applied or filtered on, and this cannot be undone. Deleting a label group "
            "keeps its labels as ungrouped labels."
        ),
        scopes=("labels:write",),
        schema=object_schema(
            {"team_id": string(TEAM_ARGUMENT), "label": string("The label: its id or its name")},
            required=("team_id", "label"),
        ),
        handler=_delete_label,
        destructive=True,
    ),
    Tool(
        name="merge_labels",
        description=(
            "Merge one of a team's labels into another of its labels. Needs team admin. Every issue carrying "
            "`label` carries `into` instead, once, saved views and templates naming it name `into`, and `label` "
            "is deleted; this cannot be undone. Both must be the team's own labels and neither a group. A large "
            "merge may answer complete false: call again with the same labels to finish, which is safe to repeat."
        ),
        scopes=("labels:write",),
        schema=object_schema(
            {
                "team_id": string(TEAM_ARGUMENT),
                "label": string("The label to merge away: its id, its name or its Group/Label path"),
                "into": string("The label to keep: its id, its name or its Group/Label path"),
            },
            required=("team_id", "label", "into"),
        ),
        handler=_merge_labels,
        destructive=True,
    ),
    Tool(
        name="list_users",
        description=(
            "Workspace members with id, display name, email, workspace role and user_status (emoji, text, away "
            "and until) while one is in force, or one team's members and team roles with team_id. Use the user_id "
            "as an assignee."
        ),
        scopes=("members:read",),
        schema=object_schema({"team_id": string("Narrow to one team's members: id, key such as ENG, or name")}),
        handler=_list_users,
    ),
    Tool(
        name="list_views",
        description=(
            "Saved views this credential can read: 'mine' the caller's own, 'team' shared team views, "
            "'workspace' views shared with the whole workspace, 'all' every one (the default). Each carries "
            "its issue list filter and sort, or for a project view its projects filter and projects_display."
        ),
        scopes=("views:read",),
        schema=object_schema(
            {
                "scope": enum(VIEW_SCOPES, "Which views, defaulting to all"),
                "team_id": string("Narrow to one team"),
                "entity": enum(VIEW_ENTITIES, "Only issue views or only project views"),
            }
        ),
        handler=_list_views,
    ),
)
