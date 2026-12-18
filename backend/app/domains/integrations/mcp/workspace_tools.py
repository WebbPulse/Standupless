"""The MCP tools for workspace settings, members, agents and invites.

Each tool checks the capability its workspaces route requires, through
`check_capability`, and then runs the same `app.common.workspace_members` function
the route runs, so owner rules, the last owner, plan limits and the invite email
are identical on both surfaces. Nothing here grants ownership, changes the slug,
deletes the workspace, or touches billing or API keys.
"""

from __future__ import annotations

from typing import Any

from app.common import agent_updates, agents, approved_domains, team_writes, workspace_members
from app.common.api.dependencies.authz import Capability, check_capability
from app.common.api.schemas.agents import AgentRead, AgentUpdate
from app.common.api.schemas.teams import WorkspaceDisplayDefaultsRead, WorkspaceDisplayDefaultsUpdate
from app.common.api.schemas.workspaces import (
    InviteCreate,
    InviteRead,
    MemberUpdate,
    WorkspaceUpdate,
)
from app.common.db.dynamo.invites import Invite
from app.common.db.dynamo.workspaces import WorkspaceFeature
from app.common.email.invite import accept_url
from app.common.project_cadence import INTERVAL_OPTIONS
from app.domains.integrations.mcp.toolkit import (
    NOT_VISIBLE,
    Tool,
    ToolCall,
    enum,
    filter_values,
    nullable,
    object_schema,
    one_or_many,
    projects_display_schema,
    string,
    string_list,
    user_ref,
)
from app.domains.integrations.mcp.transport import ToolError

ASSIGNABLE_ROLES: tuple[str, ...] = ("admin", "member", "guest", "viewer")

MEMBER_STATUSES: tuple[str, ...] = ("active", "suspended", "invited")

USER_ARGUMENT = "The member: 'me', an email address or a user id"


def _invite_json(invite: InviteRead) -> dict[str, Any]:
    """One invite as the tools answer it, never carrying a token."""
    return invite.model_dump(mode="json")


def _invite_ref(call: ToolCall, value: Any) -> Invite:
    """One outstanding invite of this workspace, named by its id or the invited email.

    An email matching more than one invite is refused rather than guessed, so a
    revoke never lands on the wrong row.
    """
    reference = str(value).strip()
    if not reference:
        raise ToolError("invite is required")
    workspace_id = call.context.workspace_id
    if "@" not in reference:
        invite = call.repositories.invites.get(workspace_id, reference)
        if invite is None:
            raise ToolError(NOT_VISIBLE)
        return invite
    address = reference.lower()
    matches = [row for row in call.repositories.invites.list_for_workspace(workspace_id) if row.email == address]
    if not matches:
        raise ToolError(NOT_VISIBLE)
    if len(matches) > 1:
        raise ToolError("More than one invite goes to that address; name one by its invite_id")
    return matches[0]


def _assignable_role(call: ToolCall) -> str:
    """The role argument, refusing `owner`, which this surface never grants."""
    role = str(call.require("role")).strip().lower()
    if role == "owner":
        raise ToolError("Ownership is granted by an owner in the app, not through this tool")
    if role not in ASSIGNABLE_ROLES:
        raise ToolError(f"role must be one of: {', '.join(ASSIGNABLE_ROLES)}")
    return role


def _display_defaults_json(call: ToolCall) -> dict[str, Any]:
    """The workspace display defaults as the display defaults route answers them."""
    defaults = team_writes.workspace_display_defaults(call.repositories, call.context.workspace_id)
    return WorkspaceDisplayDefaultsRead.from_row(defaults).model_dump(mode="json")


def _get_workspace(call: ToolCall) -> Any:
    """The bound workspace with the caller's role, any scheduled deletion and its display defaults."""
    check_capability(call.repositories, call.context, Capability.WORKSPACE_READ)
    body = workspace_members.read_workspace(call.repositories, call.context).model_dump(mode="json")
    body["display_defaults"] = _display_defaults_json(call)
    return body


def _update_workspace_display_defaults(call: ToolCall) -> Any:
    """Set or clear the projects arrangement members open the workspace projects page with, as the PATCH route does."""
    check_capability(call.repositories, call.context, Capability.WORKSPACE_ADMIN)
    if not call.present("projects_display"):
        raise ToolError("projects_display is required, null to clear the workspace default")
    payload = WorkspaceDisplayDefaultsUpdate.model_validate({"projects_display": call.arguments["projects_display"]})
    team_writes.update_workspace_display_defaults(
        call.repositories, call.context.workspace_id, call.context.user_id, payload
    )
    return _display_defaults_json(call)


UPDATE_WORKSPACE_ARGUMENTS = (
    "name",
    "slug",
    "accent_color",
    "project_update_interval_days",
    "branch_format",
    "invite_permission",
    "team_creation_permission",
    "features",
)


def _update_workspace(call: ToolCall) -> Any:
    """Rename the workspace or set its slug, accent, cadence, branch format, permissions or features, as PATCH does.

    An absent argument is left alone and a null `accent_color` returns the
    accent to the default, so the tool patches exactly what the caller named.
    """
    check_capability(call.repositories, call.context, Capability.WORKSPACE_ADMIN)
    body = {name: call.arguments[name] for name in UPDATE_WORKSPACE_ARGUMENTS if call.present(name)}
    if not body:
        raise ToolError(f"{', '.join(UPDATE_WORKSPACE_ARGUMENTS[:-1])} or {UPDATE_WORKSPACE_ARGUMENTS[-1]} is required")
    payload = WorkspaceUpdate.model_validate(body)
    return workspace_members.update_workspace(call.repositories, call.context, payload).model_dump(mode="json")


def _list_members(call: ToolCall) -> Any:
    """Everyone in the workspace with their workspace role and status, filtered by `status` when given."""
    check_capability(call.repositories, call.context, Capability.WORKSPACE_READ)
    statuses = filter_values(call.arguments.get("status"))
    unknown = sorted(set(statuses or ()) - set(MEMBER_STATUSES))
    if unknown:
        raise ToolError(f"status must be one of {', '.join(MEMBER_STATUSES)}")
    return workspace_members.list_members(call.repositories, call.context, statuses).model_dump(mode="json")


def _update_member_role(call: ToolCall) -> Any:
    """Change a member's workspace role under the route's owner and last owner rules."""
    check_capability(call.repositories, call.context, Capability.WORKSPACE_ADMIN)
    role = _assignable_role(call)
    user_id = user_ref(call, call.require("user"))
    payload = MemberUpdate.model_validate({"role": role})
    member = workspace_members.update_member_role(call.repositories, call.context, user_id, payload)
    return member.model_dump(mode="json")


def _remove_member(call: ToolCall) -> Any:
    """Remove a member from the workspace, as the member DELETE route does."""
    check_capability(call.repositories, call.context, Capability.WORKSPACE_READ)
    user_id = user_ref(call, call.require("user"))
    workspace_members.remove_member(call.repositories, call.context, user_id)
    return {"removed": True, "user_id": user_id}


def _suspend_member(call: ToolCall) -> Any:
    """Suspend a member under the suspend route's admin, self and last owner rules."""
    check_capability(call.repositories, call.context, Capability.WORKSPACE_ADMIN)
    user_id = user_ref(call, call.require("user"))
    return workspace_members.suspend_member(call.repositories, call.context, user_id).model_dump(mode="json")


def _reactivate_member(call: ToolCall) -> Any:
    """Reactivate a suspended member with the role and teams they held."""
    check_capability(call.repositories, call.context, Capability.WORKSPACE_ADMIN)
    user_id = user_ref(call, call.require("user"))
    return workspace_members.reactivate_member(call.repositories, call.context, user_id).model_dump(mode="json")


def _list_agents(call: ToolCall) -> Any:
    """Every agent of the workspace, as the agents list route answers."""
    check_capability(call.repositories, call.context, Capability.WORKSPACE_READ)
    return agents.list_agents(call.repositories, call.context.workspace_id).model_dump(mode="json")


def _get_agent(call: ToolCall) -> Any:
    """One agent of the workspace, or the not found a person's or another workspace's id answers."""
    check_capability(call.repositories, call.context, Capability.WORKSPACE_READ)
    membership, user = agents.find_agent(call.repositories, call.context.workspace_id, call.require("agent_id"))
    return AgentRead.from_rows(membership, user).model_dump(mode="json")


AGENT_UPDATE_FIELDS: tuple[str, ...] = ("name", "full_name", "description", "aliases")


def _update_agent(call: ToolCall) -> Any:
    """Change an agent's handle, name, description or aliases under the agents route's admin and clash rules.

    This function only reads `users`, so the write runs in the workspaces agents
    consumer, which verifies the caller's own bearer and applies the same rules.
    """
    check_capability(call.repositories, call.context, Capability.WORKSPACE_ADMIN)
    payload = AgentUpdate.model_validate(
        {field: call.arguments[field] for field in AGENT_UPDATE_FIELDS if call.present(field)}
    )
    updated = agent_updates.update_agent_through_members(call.bearer, call.require("agent_id"), payload)
    return updated.model_dump(mode="json")


def _list_invites(call: ToolCall) -> Any:
    """Every outstanding invite, without any token."""
    check_capability(call.repositories, call.context, Capability.WORKSPACE_ADMIN)
    listed = workspace_members.list_invites(call.repositories, call.context)
    return {"invites": [_invite_json(row) for row in listed.invites]}


def _invite_member(call: ToolCall) -> Any:
    """Invite an address and mail it the accept link, within the plan's limits.

    The accept link is answered too, as the route answers the token, so an admin
    can pass it on when this environment cannot mail the address.
    """
    check_capability(call.repositories, call.context, Capability.INVITE_CREATE)
    payload = InviteCreate.model_validate({"email": call.require("email"), "role": _assignable_role(call)})
    created = workspace_members.create_invite(call.repositories, call.context, payload)
    body = _invite_json(InviteRead.model_validate(created.model_dump(exclude={"token"})))
    body["accept_url"] = accept_url(created.token)
    return body


def _revoke_invite(call: ToolCall) -> Any:
    """Revoke one outstanding invite, so its link stops working."""
    check_capability(call.repositories, call.context, Capability.INVITE_REVOKE)
    invite = _invite_ref(call, call.require("invite"))
    workspace_members.revoke_invite(call.repositories, call.context, invite.invite_id)
    return {"revoked": True, "invite_id": invite.invite_id, "email": invite.email}


def _list_approved_domains(call: ToolCall) -> Any:
    """Every email domain whose verified addresses may join without an invite."""
    check_capability(call.repositories, call.context, Capability.WORKSPACE_ADMIN)
    return approved_domains.list_approved_domains(call.repositories, call.context).model_dump(mode="json")


def _add_approved_domain(call: ToolCall) -> Any:
    """Approve the caller's own verified email domain, as the POST route does."""
    check_capability(call.repositories, call.context, Capability.WORKSPACE_ADMIN)
    domain = str(call.require("domain"))
    return approved_domains.add_approved_domain(call.repositories, call.context, domain).model_dump(mode="json")


def _remove_approved_domain(call: ToolCall) -> Any:
    """Stop approving one email domain, as the DELETE route does."""
    check_capability(call.repositories, call.context, Capability.WORKSPACE_ADMIN)
    domain = approved_domains.remove_approved_domain(call.repositories, call.context, str(call.require("domain")))
    return {"removed": True, "domain": domain}


WORKSPACE_TOOLS: tuple[Tool, ...] = (
    Tool(
        name="get_workspace",
        description="The workspace this credential belongs to: name, slug, plan, the caller's role, any "
        "scheduled deletion, the display defaults its projects page opens with, and `features`, which areas "
        "(initiatives, customers, releases, documents, pulse) are on. Write tools in an area that is off are "
        "refused with FEATURE_DISABLED; read tools still answer.",
        scopes=("settings:read",),
        schema=object_schema({}),
        handler=_get_workspace,
    ),
    Tool(
        name="update_workspace",
        description="Rename the workspace, change its URL slug, set its accent color, set the default cadence "
        "project leads are reminded to post updates at, set the git branch name format, or choose whether only "
        "admins or every member may invite people and create teams, or turn areas of the product on or off. "
        "A changed slug keeps the old one as a redirect, and the slug can change 3 times a day. "
        "Pass at least one of name, slug, accent_color, project_update_interval_days, branch_format, "
        "invite_permission, team_creation_permission and features. Turning an area off keeps its data. Needs "
        "workspace owner or admin.",
        scopes=("settings:write", "admin"),
        schema=object_schema(
            {
                "name": string("The new workspace name, 1 to 80 characters"),
                "slug": string(
                    "The new workspace URL slug, 3 to 40 characters of a to z, 0 to 9 and hyphens; links with the "
                    "old slug keep working"
                ),
                "accent_color": nullable("The accent color as #rrggbb, or null for the Standupless default"),
                "project_update_interval_days": {
                    "type": "integer",
                    "enum": list(INTERVAL_OPTIONS),
                    "description": "Default days between project updates: 7, 14 or 30, or 0 for no reminders",
                },
                "branch_format": {
                    "type": "string",
                    "enum": ["key_title", "user_key_title", "key"],
                    "description": "How copied git branch names are built: key_title (abc-1-fix-login), "
                    "user_key_title (handle/abc-1-fix-login) or key (abc-1)",
                },
                "invite_permission": {
                    "type": "string",
                    "enum": ["admins", "members"],
                    "description": "Who may invite new members: admins, or every member (at member or guest only)",
                },
                "team_creation_permission": {
                    "type": "string",
                    "enum": ["admins", "members"],
                    "description": "Who may create teams: admins, or every member",
                },
                "features": {
                    "type": "object",
                    "properties": {
                        feature.value: {"type": "boolean", "description": f"Whether {feature.value} is on"}
                        for feature in WorkspaceFeature
                    },
                    "additionalProperties": False,
                    "description": "Areas to turn on (true) or off (false); an area left out stays as it is",
                },
            }
        ),
        handler=_update_workspace,
    ),
    Tool(
        name="update_workspace_display_defaults",
        description="Set the projects page arrangement every member opens with until they arrange it "
        "themselves, unless their team set its own default. null clears it back to the built-in arrangement. "
        "Needs workspace owner or admin.",
        scopes=("settings:write", "admin"),
        schema=object_schema(
            {
                "projects_display": projects_display_schema(
                    "The projects page arrangement: layout, group and direction, rows, order, closed, lead_team, "
                    "empty, zoom, dependencies and columns, replacing the saved default whole; a missing field "
                    "takes the built-in choice and null clears the workspace default",
                    clearable=True,
                ),
            },
        ),
        handler=_update_workspace_display_defaults,
    ),
    Tool(
        name="list_workspace_members",
        description="Every workspace member with user id, email, display name, workspace role, join date, "
        "status and, for an admin, last active time (null when never seen). Active and suspended members "
        "by default; pass status to filter, and invited to include pending invites, which only an admin sees.",
        scopes=("members:read",),
        schema=object_schema({"status": one_or_many("active, suspended or invited; one or a list")}),
        handler=_list_members,
    ),
    Tool(
        name="list_agents",
        description="The workspace's agents: accounts for automation that act as themselves, take no seat and "
        "are created by a workspace admin. Each has its id, handle (name), display name, description and "
        "status. Agents also appear in list_workspace_members with the role app.",
        scopes=("members:read",),
        schema=object_schema({}),
        handler=_list_agents,
    ),
    Tool(
        name="get_agent",
        description="One agent of the workspace by its id. A person's id is not found.",
        scopes=("members:read",),
        schema=object_schema({"agent_id": string("The agent's user id")}, required=("agent_id",)),
        handler=_get_agent,
    ),
    Tool(
        name="update_agent",
        description="Change an agent's handle (name), display name, description or mention aliases. aliases "
        "replaces the whole set: extra handles such as a short form that an @mention resolves to the agent "
        "exactly like its handle, notifying and waking it the same way; an empty list removes them. A handle "
        "or alias another member answers to is refused. Needs a workspace admin.",
        scopes=("members:write", "admin"),
        schema=object_schema(
            {
                "agent_id": string("The agent's user id"),
                "name": string("A new handle, the word a mention names the agent by"),
                "full_name": string("A new display name"),
                "description": string("A new description of what the agent does"),
                "aliases": string_list("The full new set of mention aliases, each shaped like a handle"),
            },
            required=("agent_id",),
        ),
        handler=_update_agent,
    ),
    Tool(
        name="update_member_role",
        description="Set a member's workspace role to admin, member or guest. Needs owner or admin; only an owner "
        "may change an owner's role, the last owner cannot be demoted, and ownership is never granted here.",
        scopes=("members:write", "admin"),
        schema=object_schema(
            {"user": string(USER_ARGUMENT), "role": enum(ASSIGNABLE_ROLES, "The new workspace role")},
            required=("user", "role"),
        ),
        handler=_update_member_role,
    ),
    Tool(
        name="remove_member",
        description="Remove a member from the workspace. They lose access to every team, issue and view in it "
        "until invited again. Needs owner or admin; the last owner cannot be removed.",
        scopes=("members:write", "admin"),
        schema=object_schema({"user": string(USER_ARGUMENT)}, required=("user",)),
        handler=_remove_member,
        destructive=True,
    ),
    Tool(
        name="suspend_member",
        description="Suspend a member. They keep their role, teams and history, but every session, key and token "
        "they hold stops working in this workspace and they leave billable seats, pickers and notifications until "
        "reactivated. Needs owner or admin; nobody can suspend themselves, only an owner may suspend an owner, and "
        "the last active owner cannot be suspended.",
        scopes=("members:write", "admin"),
        schema=object_schema({"user": string(USER_ARGUMENT)}, required=("user",)),
        handler=_suspend_member,
        destructive=True,
    ),
    Tool(
        name="reactivate_member",
        description="Reactivate a suspended member with the same role and teams. Needs owner or admin; only an "
        "owner may reactivate an owner.",
        scopes=("members:write", "admin"),
        schema=object_schema({"user": string(USER_ARGUMENT)}, required=("user",)),
        handler=_reactivate_member,
    ),
    Tool(
        name="list_invites",
        description="Outstanding workspace invites with email, role, inviter and expiry. Needs owner or admin.",
        scopes=("members:read", "admin"),
        schema=object_schema({}),
        handler=_list_invites,
    ),
    Tool(
        name="invite_member",
        description="Invite an email address to the workspace as admin, member or guest and email them the "
        "accept link, which is also answered. Needs owner or admin, or a member when the workspace lets members "
        "invite, who may invite only as member or guest. Inviting as admin needs the admin scope. Counts against "
        "the plan's limits.",
        scopes=("members:write",),
        schema=object_schema(
            {"email": string("The address to invite"), "role": enum(ASSIGNABLE_ROLES, "The role they join with")},
            required=("email", "role"),
        ),
        handler=_invite_member,
    ),
    Tool(
        name="revoke_invite",
        description="Revoke an outstanding invite so its link stops working; the invitee would need a new invite. "
        "invite: an invite_id or the invited email address. Needs owner or admin with the admin scope, or the "
        "member who sent the invite.",
        scopes=("members:write",),
        schema=object_schema({"invite": string("An invite_id, or the invited email address")}, required=("invite",)),
        handler=_revoke_invite,
        destructive=True,
    ),
    Tool(
        name="list_approved_domains",
        description="Email domains whose people may join the workspace as members without an invite, once their "
        "address is verified. Needs owner or admin.",
        scopes=("members:read", "admin"),
        schema=object_schema({}),
        handler=_list_approved_domains,
    ),
    Tool(
        name="add_approved_domain",
        description="Approve an email domain so anyone with a verified address on it can join as a member, within "
        "the plan's member limit. It must be the domain of the caller's own verified email, and public providers "
        "such as gmail.com are refused. Needs owner or admin.",
        scopes=("members:write", "admin"),
        schema=object_schema({"domain": string("The domain, such as example.com")}, required=("domain",)),
        handler=_add_approved_domain,
    ),
    Tool(
        name="remove_approved_domain",
        description="Stop approving an email domain. People who already joined through it stay members. Needs "
        "owner or admin.",
        scopes=("members:write", "admin"),
        schema=object_schema({"domain": string("The approved domain to remove")}, required=("domain",)),
        handler=_remove_approved_domain,
    ),
)
