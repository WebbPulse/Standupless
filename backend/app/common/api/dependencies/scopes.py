"""Which scopes each REST route needs, as one table read by the one authorization path.

The m6 contract assigns a scope to a capability, not to a role, and the two do not
line up: `POST /issues` and `GET /issues` both declare `WORKSPACE_READ`, because a
member may do either. So the required scope cannot be derived from the capability a
route already declares, and deriving it from the HTTP verb alone would be wrong in
the other direction, since `POST /inbox/read` writes nothing a key should need
`issues:write` for.

What does determine it is the route itself, which is why this is a table keyed by
the method and the router-relative path template that `request.scope["route"]`
carries. Every workspace-scoped router mounts under the same `/api/workspaces`
prefix, so that template is unique across the product, which `test_scopes.py`
holds.

The table is exhaustive and fail closed. A route absent from it refuses every API
key, so adding a route without deciding its scope denies a key rather than handing
it one, and `test_scopes.py` fails until the decision is recorded here.
"""

from __future__ import annotations

from typing import Mapping, Optional

NO_KEY_ACCESS: tuple[str, ...] = ()
"""A route no API key may reach, whatever scopes it carries.

Spelled as an empty requirement rather than an omission so the table stays
exhaustive: `None` from a lookup means a route nobody thought about, and this means
a route somebody decided against. Workspace deletion, credential minting, billing,
the GitHub installation and anything else irreversible at workspace level land here.
"""

ISSUES_READ = ("issues:read",)

ISSUES_WRITE = ("issues:write",)

COMMENTS_WRITE = ("comments:write",)

AGENT_SESSIONS_READ = ("agent_sessions:read",)

AGENT_SESSIONS_WRITE = ("agent_sessions:write",)

TEAMS_READ = ("teams:read",)

TEAMS_WRITE = ("teams:write",)

MEMBERS_READ = ("members:read",)

MEMBERS_WRITE = ("members:write",)

STATUSES_READ = ("statuses:read",)

STATUSES_WRITE = ("statuses:write",)

LABELS_READ = ("labels:read",)

LABELS_WRITE = ("labels:write",)

PROJECTS_READ = ("projects:read",)

PROJECTS_WRITE = ("projects:write",)

ISSUES_PROJECTS_WRITE = ("issues:write", "projects:write")
"""Converting an issue into a project, which writes both an issue and a new project."""

MILESTONES_PROJECTS_WRITE = ("milestones:write", "projects:write", "issues:write")
"""Converting a milestone into a project, which removes a milestone, creates a project and moves issues."""

MILESTONES_READ = ("milestones:read",)

MILESTONES_WRITE = ("milestones:write",)

CYCLES_READ = ("cycles:read",)

CYCLES_WRITE = ("cycles:write",)

RELEASES_READ = ("releases:read",)

RELEASES_WRITE = ("releases:write",)

VIEWS_READ = ("views:read",)

VIEWS_WRITE = ("views:write",)

NOTIFICATIONS_READ = ("notifications:read",)

NOTIFICATIONS_WRITE = ("notifications:write",)

SETTINGS_READ = ("settings:read",)

SETTINGS_WRITE_ADMIN = ("settings:write", "admin")

MEMBERS_READ_ADMIN = ("members:read", "admin")

MEMBERS_WRITE_ADMIN = ("members:write", "admin")
"""Workspace administration: the resource scope and `admin` together.

`admin` is live only for an owner or an admin, and the route still checks the
role, so the pair is what lets a credential exercise that role at all.
"""

SETTINGS_READ_ADMIN = ("settings:read", "admin")
"""Workspace exports, imports and the audit log, which span the whole workspace and so need the admin role."""

STATUSES_WRITE_ADMIN = ("statuses:write", "admin")
"""Workspace status writes, which every team inherits, so held to workspace administration."""

LABELS_WRITE_ADMIN = ("labels:write", "admin")
"""Workspace label writes, which every team inherits, so held to workspace administration."""

TEAMS_WRITE_ADMIN = ("teams:write", "admin")
"""Workspace template writes, which every team offers, so held to workspace administration."""

TEAM_CONFIG_READ = ("teams:read", "statuses:read", "labels:read", "members:read", "cycles:read")
"""Every team's config at once, which answers what each team's statuses, labels, members and cycles routes answer."""

SYNC_REFERENCE_READ = (*TEAM_CONFIG_READ, "projects:read", "milestones:read")
"""A local store's reference body, which answers what the team config, projects and milestones routes answer."""

SYNC_CHANGES_READ = ("issues:read", *SYNC_REFERENCE_READ)
"""A local store's change pull, which answers changed issues and, when it moved, the reference body."""

ROUTE_SCOPES: Mapping[tuple[str, str], tuple[str, ...]] = {
    ("GET", "/{workspace_id}/sync/reference"): SYNC_REFERENCE_READ,
    ("GET", "/{workspace_id}/sync/issues"): ISSUES_READ,
    ("POST", "/{workspace_id}/sync/changes"): SYNC_CHANGES_READ,
    ("GET", "/{workspace_id}"): SETTINGS_READ,
    ("PATCH", "/{workspace_id}"): SETTINGS_WRITE_ADMIN,
    ("GET", "/{workspace_id}/slug-availability"): SETTINGS_READ_ADMIN,
    ("POST", "/{workspace_id}/icon/uploads"): SETTINGS_WRITE_ADMIN,
    ("PUT", "/{workspace_id}/icon"): SETTINGS_WRITE_ADMIN,
    ("DELETE", "/{workspace_id}/icon"): SETTINGS_WRITE_ADMIN,
    ("GET", "/{workspace_id}/emoji"): SETTINGS_READ,
    ("POST", "/{workspace_id}/emoji/uploads"): NO_KEY_ACCESS,
    ("POST", "/{workspace_id}/emoji"): NO_KEY_ACCESS,
    ("DELETE", "/{workspace_id}/emoji/{name}"): NO_KEY_ACCESS,
    ("POST", "/{workspace_id}/deletion"): NO_KEY_ACCESS,
    ("DELETE", "/{workspace_id}/deletion"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/members"): MEMBERS_READ,
    ("POST", "/{workspace_id}/members/bulk"): MEMBERS_WRITE_ADMIN,
    ("PATCH", "/{workspace_id}/members/{user_id}"): MEMBERS_WRITE_ADMIN,
    ("DELETE", "/{workspace_id}/members/{user_id}"): MEMBERS_WRITE_ADMIN,
    ("POST", "/{workspace_id}/members/{user_id}/suspend"): MEMBERS_WRITE_ADMIN,
    ("POST", "/{workspace_id}/members/{user_id}/reactivate"): MEMBERS_WRITE_ADMIN,
    ("PUT", "/{workspace_id}/members/me/status"): MEMBERS_WRITE,
    ("DELETE", "/{workspace_id}/members/me/status"): MEMBERS_WRITE,
    ("GET", "/{workspace_id}/agents"): MEMBERS_READ,
    ("POST", "/{workspace_id}/agents"): MEMBERS_WRITE_ADMIN,
    ("GET", "/{workspace_id}/agents/{agent_id}"): MEMBERS_READ,
    ("PATCH", "/{workspace_id}/agents/{agent_id}"): MEMBERS_WRITE_ADMIN,
    ("DELETE", "/{workspace_id}/agents/{agent_id}"): MEMBERS_WRITE_ADMIN,
    ("GET", "/{workspace_id}/agents/{agent_id}/api-keys"): NO_KEY_ACCESS,
    ("POST", "/{workspace_id}/agents/{agent_id}/api-keys"): NO_KEY_ACCESS,
    ("DELETE", "/{workspace_id}/agents/{agent_id}/api-keys/{key_id}"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/agents/{agent_id}/webhook"): NO_KEY_ACCESS,
    ("PUT", "/{workspace_id}/agents/{agent_id}/webhook"): NO_KEY_ACCESS,
    ("DELETE", "/{workspace_id}/agents/{agent_id}/webhook"): NO_KEY_ACCESS,
    ("POST", "/{workspace_id}/agents/{agent_id}/webhook/rotate"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/agents/{agent_id}/webhook/deliveries"): NO_KEY_ACCESS,
    ("POST", "/{workspace_id}/agents/{agent_id}/webhook/ping"): NO_KEY_ACCESS,
    ("POST", "/{workspace_id}/agents/{agent_id}/webhook/deliveries/{delivery_id}/redeliver"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/invites"): MEMBERS_READ_ADMIN,
    ("POST", "/{workspace_id}/invites"): MEMBERS_WRITE,
    ("DELETE", "/{workspace_id}/invites/{invite_id}"): MEMBERS_WRITE,
    ("GET", "/{workspace_id}/invite-link"): MEMBERS_READ_ADMIN,
    ("POST", "/{workspace_id}/invite-link"): MEMBERS_WRITE,
    ("DELETE", "/{workspace_id}/invite-link"): MEMBERS_WRITE,
    ("GET", "/{workspace_id}/api-keys"): NO_KEY_ACCESS,
    ("POST", "/{workspace_id}/api-keys"): NO_KEY_ACCESS,
    ("DELETE", "/{workspace_id}/api-keys/{key_id}"): NO_KEY_ACCESS,
    ("POST", "/{workspace_id}/exports"): SETTINGS_WRITE_ADMIN,
    ("GET", "/{workspace_id}/exports"): SETTINGS_READ_ADMIN,
    ("GET", "/{workspace_id}/exports/{export_id}"): SETTINGS_READ_ADMIN,
    ("POST", "/{workspace_id}/imports/preview"): SETTINGS_WRITE_ADMIN,
    ("POST", "/{workspace_id}/imports"): SETTINGS_WRITE_ADMIN,
    ("GET", "/{workspace_id}/imports"): SETTINGS_READ_ADMIN,
    ("GET", "/{workspace_id}/imports/{import_id}"): SETTINGS_READ_ADMIN,
    ("POST", "/{workspace_id}/imports/{import_id}/cancel"): SETTINGS_WRITE_ADMIN,
    ("POST", "/{workspace_id}/imports/linear/teams"): SETTINGS_WRITE_ADMIN,
    ("POST", "/{workspace_id}/imports/linear/preview"): SETTINGS_WRITE_ADMIN,
    ("POST", "/{workspace_id}/imports/linear"): SETTINGS_WRITE_ADMIN,
    ("POST", "/{workspace_id}/imports/shortcut/teams"): SETTINGS_WRITE_ADMIN,
    ("POST", "/{workspace_id}/imports/shortcut/preview"): SETTINGS_WRITE_ADMIN,
    ("POST", "/{workspace_id}/imports/shortcut"): SETTINGS_WRITE_ADMIN,
    ("GET", "/{workspace_id}/imports/github/repositories"): SETTINGS_READ_ADMIN,
    ("POST", "/{workspace_id}/imports/github"): SETTINGS_WRITE_ADMIN,
    ("POST", "/{workspace_id}/imports/asana/projects"): SETTINGS_WRITE_ADMIN,
    ("POST", "/{workspace_id}/imports/asana/preview"): SETTINGS_WRITE_ADMIN,
    ("POST", "/{workspace_id}/imports/asana"): SETTINGS_WRITE_ADMIN,
    ("POST", "/{workspace_id}/imports/jira/projects"): SETTINGS_WRITE_ADMIN,
    ("POST", "/{workspace_id}/imports/jira/preview"): SETTINGS_WRITE_ADMIN,
    ("POST", "/{workspace_id}/imports/jira"): SETTINGS_WRITE_ADMIN,
    ("GET", "/joinable"): NO_KEY_ACCESS,
    ("POST", "/{workspace_id}/join"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/approved-domains"): MEMBERS_READ_ADMIN,
    ("POST", "/{workspace_id}/approved-domains"): MEMBERS_WRITE_ADMIN,
    ("DELETE", "/{workspace_id}/approved-domains/{domain}"): MEMBERS_WRITE_ADMIN,
    ("GET", "/{workspace_id}/sso"): NO_KEY_ACCESS,
    ("POST", "/{workspace_id}/sso/domains"): NO_KEY_ACCESS,
    ("POST", "/{workspace_id}/sso/domains/{domain}/verify"): NO_KEY_ACCESS,
    ("DELETE", "/{workspace_id}/sso/domains/{domain}"): NO_KEY_ACCESS,
    ("PUT", "/{workspace_id}/sso/connection"): NO_KEY_ACCESS,
    ("DELETE", "/{workspace_id}/sso/connection"): NO_KEY_ACCESS,
    ("POST", "/{workspace_id}/sso/connection/test-result"): NO_KEY_ACCESS,
    ("PUT", "/{workspace_id}/sso/policy"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/sso/scim"): NO_KEY_ACCESS,
    ("POST", "/{workspace_id}/sso/scim/tokens"): NO_KEY_ACCESS,
    ("DELETE", "/{workspace_id}/sso/scim/tokens/{key_id}"): NO_KEY_ACCESS,
    ("POST", "/sso/join"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/auth-policy"): NO_KEY_ACCESS,
    ("PUT", "/{workspace_id}/auth-policy"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/audit-log"): SETTINGS_READ_ADMIN,
    ("GET", "/{workspace_id}/audit-log/export"): SETTINGS_READ_ADMIN,
    ("GET", "/{workspace_id}/billing"): NO_KEY_ACCESS,
    ("POST", "/{workspace_id}/billing/checkout-session"): NO_KEY_ACCESS,
    ("POST", "/{workspace_id}/billing/portal-session"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/connected-apps"): NO_KEY_ACCESS,
    ("DELETE", "/{workspace_id}/connected-apps/{user_id}/{client_id}"): NO_KEY_ACCESS,
    ("DELETE", "/{workspace_id}/connected-apps/{client_id}"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/app-approvals"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/app-approvals/request"): NO_KEY_ACCESS,
    ("POST", "/{workspace_id}/app-approvals/requests"): NO_KEY_ACCESS,
    ("POST", "/{workspace_id}/app-approvals/{client_id}/approve"): NO_KEY_ACCESS,
    ("POST", "/{workspace_id}/app-approvals/{client_id}/deny"): NO_KEY_ACCESS,
    ("POST", "/{workspace_id}/app-approvals/{client_id}/revoke"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/teams"): TEAMS_READ,
    ("GET", "/{workspace_id}/teams/config"): TEAM_CONFIG_READ,
    ("POST", "/{workspace_id}/teams"): TEAMS_WRITE,
    ("PUT", "/{workspace_id}/teams/order"): TEAMS_WRITE,
    ("GET", "/{workspace_id}/teams/{team_id}"): TEAMS_READ,
    ("PATCH", "/{workspace_id}/teams/{team_id}"): TEAMS_WRITE,
    ("POST", "/{workspace_id}/teams/{team_id}/icon/uploads"): TEAMS_WRITE,
    ("PUT", "/{workspace_id}/teams/{team_id}/icon"): TEAMS_WRITE,
    ("DELETE", "/{workspace_id}/teams/{team_id}/icon"): TEAMS_WRITE,
    ("DELETE", "/{workspace_id}/teams/{team_id}"): NO_KEY_ACCESS,
    ("POST", "/{workspace_id}/teams/{team_id}/retire"): TEAMS_WRITE,
    ("POST", "/{workspace_id}/teams/{team_id}/unretire"): TEAMS_WRITE,
    ("GET", "/{workspace_id}/teams/{team_id}/cycle-settings"): TEAMS_READ,
    ("PATCH", "/{workspace_id}/teams/{team_id}/cycle-settings"): TEAMS_WRITE,
    ("GET", "/{workspace_id}/teams/{team_id}/auto-close-settings"): TEAMS_READ,
    ("PATCH", "/{workspace_id}/teams/{team_id}/auto-close-settings"): TEAMS_WRITE,
    ("GET", "/{workspace_id}/teams/{team_id}/parent-auto-close-settings"): TEAMS_READ,
    ("PATCH", "/{workspace_id}/teams/{team_id}/parent-auto-close-settings"): TEAMS_WRITE,
    ("GET", "/{workspace_id}/teams/{team_id}/archive-settings"): TEAMS_READ,
    ("PATCH", "/{workspace_id}/teams/{team_id}/archive-settings"): TEAMS_WRITE,
    ("GET", "/{workspace_id}/teams/{team_id}/display-defaults"): TEAMS_READ,
    ("PATCH", "/{workspace_id}/teams/{team_id}/display-defaults"): TEAMS_WRITE,
    ("GET", "/{workspace_id}/teams/{team_id}/sla-settings"): TEAMS_READ,
    ("PATCH", "/{workspace_id}/teams/{team_id}/sla-settings"): TEAMS_WRITE,
    ("GET", "/{workspace_id}/teams/{team_id}/triage-settings"): TEAMS_READ,
    ("PATCH", "/{workspace_id}/teams/{team_id}/triage-settings"): TEAMS_WRITE,
    ("GET", "/{workspace_id}/teams/{team_id}/templates"): TEAMS_READ,
    ("POST", "/{workspace_id}/teams/{team_id}/templates"): TEAMS_WRITE,
    ("PATCH", "/{workspace_id}/teams/{team_id}/templates/{template_id}"): TEAMS_WRITE,
    ("DELETE", "/{workspace_id}/teams/{team_id}/templates/{template_id}"): TEAMS_WRITE,
    ("GET", "/{workspace_id}/teams/{team_id}/recurring-issues"): TEAMS_READ,
    ("POST", "/{workspace_id}/teams/{team_id}/recurring-issues"): TEAMS_WRITE,
    ("GET", "/{workspace_id}/teams/{team_id}/recurring-issues/{recurring_id}"): TEAMS_READ,
    ("PATCH", "/{workspace_id}/teams/{team_id}/recurring-issues/{recurring_id}"): TEAMS_WRITE,
    ("DELETE", "/{workspace_id}/teams/{team_id}/recurring-issues/{recurring_id}"): TEAMS_WRITE,
    ("GET", "/{workspace_id}/teams/{team_id}/oncall-schedules"): TEAMS_READ,
    ("POST", "/{workspace_id}/teams/{team_id}/oncall-schedules"): TEAMS_WRITE,
    ("GET", "/{workspace_id}/teams/{team_id}/oncall-schedules/{schedule_id}"): TEAMS_READ,
    ("PATCH", "/{workspace_id}/teams/{team_id}/oncall-schedules/{schedule_id}"): TEAMS_WRITE,
    ("DELETE", "/{workspace_id}/teams/{team_id}/oncall-schedules/{schedule_id}"): TEAMS_WRITE,
    ("GET", "/{workspace_id}/teams/{team_id}/oncall-schedules/{schedule_id}/on-call"): TEAMS_READ,
    ("GET", "/{workspace_id}/teams/{team_id}/oncall-schedules/{schedule_id}/timeline"): TEAMS_READ,
    ("GET", "/{workspace_id}/teams/{team_id}/oncall-schedules/{schedule_id}/overrides"): TEAMS_READ,
    ("POST", "/{workspace_id}/teams/{team_id}/oncall-schedules/{schedule_id}/overrides"): TEAMS_WRITE,
    ("DELETE", "/{workspace_id}/teams/{team_id}/oncall-schedules/{schedule_id}/overrides/{override_id}"): TEAMS_WRITE,
    ("GET", "/{workspace_id}/teams/{team_id}/escalation-policies"): TEAMS_READ,
    ("POST", "/{workspace_id}/teams/{team_id}/escalation-policies"): TEAMS_WRITE,
    ("GET", "/{workspace_id}/teams/{team_id}/escalation-policies/{policy_id}"): TEAMS_READ,
    ("PATCH", "/{workspace_id}/teams/{team_id}/escalation-policies/{policy_id}"): TEAMS_WRITE,
    ("DELETE", "/{workspace_id}/teams/{team_id}/escalation-policies/{policy_id}"): TEAMS_WRITE,
    ("GET", "/{workspace_id}/teams/{team_id}/escalation-policies/{policy_id}/position"): TEAMS_READ,
    ("GET", "/{workspace_id}/teams/{team_id}/alert-integrations"): NO_KEY_ACCESS,
    ("POST", "/{workspace_id}/teams/{team_id}/alert-integrations"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/teams/{team_id}/alert-integrations/{integration_id}"): NO_KEY_ACCESS,
    ("PATCH", "/{workspace_id}/teams/{team_id}/alert-integrations/{integration_id}"): NO_KEY_ACCESS,
    ("DELETE", "/{workspace_id}/teams/{team_id}/alert-integrations/{integration_id}"): NO_KEY_ACCESS,
    ("POST", "/{workspace_id}/teams/{team_id}/alert-integrations/{integration_id}/rotate-key"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/teams/{team_id}/alerts"): TEAMS_READ,
    ("GET", "/{workspace_id}/teams/{team_id}/alerts/{alert_id}"): TEAMS_READ,
    ("GET", "/{workspace_id}/teams/{team_id}/template-settings"): TEAMS_READ,
    ("PATCH", "/{workspace_id}/teams/{team_id}/template-settings"): TEAMS_WRITE,
    ("GET", "/{workspace_id}/templates"): TEAMS_READ,
    ("POST", "/{workspace_id}/templates"): TEAMS_WRITE_ADMIN,
    ("PATCH", "/{workspace_id}/templates/{template_id}"): TEAMS_WRITE_ADMIN,
    ("DELETE", "/{workspace_id}/templates/{template_id}"): TEAMS_WRITE_ADMIN,
    ("GET", "/{workspace_id}/teams/{team_id}/members"): MEMBERS_READ,
    ("PUT", "/{workspace_id}/teams/{team_id}/members/{user_id}"): MEMBERS_WRITE,
    ("DELETE", "/{workspace_id}/teams/{team_id}/members/{user_id}"): MEMBERS_WRITE,
    ("POST", "/{workspace_id}/teams/{team_id}/join"): MEMBERS_WRITE,
    ("POST", "/{workspace_id}/teams/{team_id}/leave"): MEMBERS_WRITE,
    ("GET", "/{workspace_id}/teams/{team_id}/statuses"): STATUSES_READ,
    ("POST", "/{workspace_id}/teams/{team_id}/statuses"): STATUSES_WRITE,
    ("PATCH", "/{workspace_id}/teams/{team_id}/statuses/{status_id}"): STATUSES_WRITE,
    ("DELETE", "/{workspace_id}/teams/{team_id}/statuses/{status_id}"): STATUSES_WRITE,
    ("GET", "/{workspace_id}/teams/{team_id}/labels"): LABELS_READ,
    ("POST", "/{workspace_id}/teams/{team_id}/labels"): LABELS_WRITE,
    ("PATCH", "/{workspace_id}/teams/{team_id}/labels/{label_id}"): LABELS_WRITE,
    ("DELETE", "/{workspace_id}/teams/{team_id}/labels/{label_id}"): LABELS_WRITE,
    ("POST", "/{workspace_id}/teams/{team_id}/labels/{label_id}/merge"): LABELS_WRITE,
    ("PATCH", "/{workspace_id}/teams/{team_id}/statuses/{status_id}/override"): STATUSES_WRITE,
    ("DELETE", "/{workspace_id}/teams/{team_id}/statuses/{status_id}/override"): STATUSES_WRITE,
    ("PATCH", "/{workspace_id}/teams/{team_id}/labels/{label_id}/override"): LABELS_WRITE,
    ("DELETE", "/{workspace_id}/teams/{team_id}/labels/{label_id}/override"): LABELS_WRITE,
    ("GET", "/{workspace_id}/display-defaults"): SETTINGS_READ,
    ("PATCH", "/{workspace_id}/display-defaults"): SETTINGS_WRITE_ADMIN,
    ("GET", "/{workspace_id}/statuses"): STATUSES_READ,
    ("POST", "/{workspace_id}/statuses"): STATUSES_WRITE_ADMIN,
    ("PATCH", "/{workspace_id}/statuses/{status_id}"): STATUSES_WRITE_ADMIN,
    ("DELETE", "/{workspace_id}/statuses/{status_id}"): STATUSES_WRITE_ADMIN,
    ("GET", "/{workspace_id}/labels"): LABELS_READ,
    ("POST", "/{workspace_id}/labels"): LABELS_WRITE_ADMIN,
    ("PATCH", "/{workspace_id}/labels/{label_id}"): LABELS_WRITE_ADMIN,
    ("DELETE", "/{workspace_id}/labels/{label_id}"): LABELS_WRITE_ADMIN,
    ("POST", "/{workspace_id}/labels/{label_id}/merge"): LABELS_WRITE_ADMIN,
    ("GET", "/{workspace_id}/issues"): ISSUES_READ,
    ("POST", "/{workspace_id}/issues"): ISSUES_WRITE,
    ("PATCH", "/{workspace_id}/issues"): ISSUES_WRITE,
    ("GET", "/{workspace_id}/issues/export"): ISSUES_READ,
    ("GET", "/{workspace_id}/issues/by-key/{key}"): ISSUES_READ,
    ("GET", "/{workspace_id}/issues/by-keys"): ISSUES_READ,
    ("GET", "/{workspace_id}/issues/{issue_id}"): ISSUES_READ,
    ("PATCH", "/{workspace_id}/issues/{issue_id}"): ISSUES_WRITE,
    ("DELETE", "/{workspace_id}/issues/{issue_id}"): ISSUES_WRITE,
    ("GET", "/{workspace_id}/issues/deleted"): ISSUES_READ,
    ("POST", "/{workspace_id}/issues/{issue_id}/restore"): ISSUES_WRITE,
    ("DELETE", "/{workspace_id}/issues/{issue_id}/permanent"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/issues/{issue_id}/children"): ISSUES_READ,
    ("POST", "/{workspace_id}/issues/{issue_id}/move"): ISSUES_WRITE,
    ("POST", "/{workspace_id}/issues/{issue_id}/duplicate"): ISSUES_WRITE,
    ("POST", "/{workspace_id}/issues/{issue_id}/convert-to-project"): ISSUES_PROJECTS_WRITE,
    ("POST", "/{workspace_id}/issues/{issue_id}/archive"): ISSUES_WRITE,
    ("POST", "/{workspace_id}/issues/{issue_id}/unarchive"): ISSUES_WRITE,
    ("GET", "/{workspace_id}/issues/triage"): ISSUES_READ,
    ("GET", "/{workspace_id}/issues/triage/summary"): ISSUES_READ,
    ("POST", "/{workspace_id}/issues/{issue_id}/triage/accept"): ISSUES_WRITE,
    ("POST", "/{workspace_id}/issues/{issue_id}/triage/decline"): ISSUES_WRITE,
    ("POST", "/{workspace_id}/issues/{issue_id}/triage/duplicate"): ISSUES_WRITE,
    ("POST", "/{workspace_id}/issues/{issue_id}/triage/snooze"): ISSUES_WRITE,
    ("GET", "/{workspace_id}/issues/{issue_id}/activity"): ISSUES_READ,
    ("GET", "/{workspace_id}/issues/{issue_id}/description-versions"): ISSUES_READ,
    ("POST", "/{workspace_id}/issues/{issue_id}/description-versions/{version_id}/restore"): ISSUES_WRITE,
    ("GET", "/{workspace_id}/issues/{issue_id}/links"): ISSUES_READ,
    ("POST", "/{workspace_id}/issues/{issue_id}/links"): ISSUES_WRITE,
    ("DELETE", "/{workspace_id}/issues/{issue_id}/links/{link_id}"): ISSUES_WRITE,
    ("GET", "/{workspace_id}/issues/{issue_id}/github-links"): ISSUES_READ,
    ("GET", "/{workspace_id}/issues/{issue_id}/subscribers"): ISSUES_READ,
    ("PUT", "/{workspace_id}/issues/{issue_id}/subscribers/{user_id}"): ISSUES_WRITE,
    ("DELETE", "/{workspace_id}/issues/{issue_id}/subscribers/{user_id}"): ISSUES_WRITE,
    ("GET", "/{workspace_id}/issues/{issue_id}/comments"): ISSUES_READ,
    ("POST", "/{workspace_id}/issues/{issue_id}/comments"): COMMENTS_WRITE,
    ("GET", "/{workspace_id}/issues/{issue_id}/agent-sessions"): AGENT_SESSIONS_READ,
    ("POST", "/{workspace_id}/issues/{issue_id}/agent-sessions"): AGENT_SESSIONS_WRITE,
    ("GET", "/{workspace_id}/agent-sessions"): AGENT_SESSIONS_READ,
    ("GET", "/{workspace_id}/agent-sessions/{session_id}"): AGENT_SESSIONS_READ,
    ("PATCH", "/{workspace_id}/agent-sessions/{session_id}"): AGENT_SESSIONS_WRITE,
    ("GET", "/{workspace_id}/agent-sessions/{session_id}/activities"): AGENT_SESSIONS_READ,
    ("POST", "/{workspace_id}/agent-sessions/{session_id}/activities"): AGENT_SESSIONS_WRITE,
    ("GET", "/{workspace_id}/comments/{comment_id}"): ISSUES_READ,
    ("PATCH", "/{workspace_id}/comments/{comment_id}"): COMMENTS_WRITE,
    ("DELETE", "/{workspace_id}/comments/{comment_id}"): NO_KEY_ACCESS,
    ("PUT", "/{workspace_id}/issues/{issue_id}/comments/{comment_id}/resolution"): COMMENTS_WRITE,
    ("DELETE", "/{workspace_id}/issues/{issue_id}/comments/{comment_id}/resolution"): COMMENTS_WRITE,
    ("GET", "/{workspace_id}/documents/{document_id}/comments"): PROJECTS_READ,
    ("POST", "/{workspace_id}/documents/{document_id}/comments"): COMMENTS_WRITE,
    ("PATCH", "/{workspace_id}/documents/{document_id}/comments/{comment_id}"): COMMENTS_WRITE,
    ("DELETE", "/{workspace_id}/documents/{document_id}/comments/{comment_id}"): NO_KEY_ACCESS,
    ("PUT", "/{workspace_id}/documents/{document_id}/comments/{comment_id}/resolution"): COMMENTS_WRITE,
    ("DELETE", "/{workspace_id}/documents/{document_id}/comments/{comment_id}/resolution"): COMMENTS_WRITE,
    ("POST", "/{workspace_id}/reports"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/documents/{document_id}/subscribers"): PROJECTS_READ,
    ("PUT", "/{workspace_id}/documents/{document_id}/subscribers/{user_id}"): PROJECTS_WRITE,
    ("DELETE", "/{workspace_id}/documents/{document_id}/subscribers/{user_id}"): PROJECTS_WRITE,
    ("GET", "/{workspace_id}/reactions"): ISSUES_READ,
    ("PUT", "/{workspace_id}/reactions"): NO_KEY_ACCESS,
    ("DELETE", "/{workspace_id}/reactions"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/attachments"): ISSUES_READ,
    ("POST", "/{workspace_id}/attachments"): ISSUES_WRITE,
    ("POST", "/{workspace_id}/attachments/uploads"): ISSUES_WRITE,
    ("POST", "/{workspace_id}/attachments/url"): ISSUES_WRITE,
    ("GET", "/{workspace_id}/attachments/{attachment_id}/download"): ISSUES_READ,
    ("GET", "/{workspace_id}/attachments/media"): ISSUES_READ,
    ("GET", "/{workspace_id}/attachments/usage"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/attachments/{attachment_id}/content"): NO_KEY_ACCESS,
    ("DELETE", "/{workspace_id}/attachments/{attachment_id}"): ISSUES_WRITE,
    ("GET", "/{workspace_id}/cycles"): CYCLES_READ,
    ("POST", "/{workspace_id}/cycles"): CYCLES_WRITE,
    ("GET", "/{workspace_id}/cycles/velocity"): CYCLES_READ,
    ("GET", "/{workspace_id}/cycles/calendar-feed"): NO_KEY_ACCESS,
    ("POST", "/{workspace_id}/cycles/calendar-feed"): NO_KEY_ACCESS,
    ("DELETE", "/{workspace_id}/cycles/calendar-feed"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/teams/{team_id}/cycles.ics"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/cycles/{cycle_id}"): CYCLES_READ,
    ("GET", "/{workspace_id}/cycles/{cycle_id}/history"): CYCLES_READ,
    ("PATCH", "/{workspace_id}/cycles/{cycle_id}"): CYCLES_WRITE,
    ("POST", "/{workspace_id}/cycles/{cycle_id}/start-today"): CYCLES_WRITE,
    ("POST", "/{workspace_id}/cycles/{cycle_id}/end-today"): CYCLES_WRITE,
    ("DELETE", "/{workspace_id}/cycles/{cycle_id}"): CYCLES_WRITE,
    ("GET", "/{workspace_id}/teams/{team_id}/release-pipeline"): RELEASES_READ,
    ("PUT", "/{workspace_id}/teams/{team_id}/release-pipeline"): RELEASES_WRITE,
    ("POST", "/{workspace_id}/teams/{team_id}/release-backfill"): RELEASES_WRITE,
    ("GET", "/{workspace_id}/teams/{team_id}/releases"): RELEASES_READ,
    ("POST", "/{workspace_id}/teams/{team_id}/releases"): RELEASES_WRITE,
    ("GET", "/{workspace_id}/teams/{team_id}/releases/{release_id}"): RELEASES_READ,
    ("PATCH", "/{workspace_id}/teams/{team_id}/releases/{release_id}"): RELEASES_WRITE,
    ("DELETE", "/{workspace_id}/teams/{team_id}/releases/{release_id}"): RELEASES_WRITE,
    ("POST", "/{workspace_id}/teams/{team_id}/releases/{release_id}/stages"): RELEASES_WRITE,
    ("POST", "/{workspace_id}/teams/{team_id}/releases/{release_id}/issues"): RELEASES_WRITE,
    ("DELETE", "/{workspace_id}/teams/{team_id}/releases/{release_id}/issues/{issue_ref}"): RELEASES_WRITE,
    ("GET", "/{workspace_id}/issues/{issue_id}/releases"): RELEASES_READ,
    ("GET", "/{workspace_id}/issues/releases"): RELEASES_READ,
    ("GET", "/{workspace_id}/projects"): PROJECTS_READ,
    ("GET", "/{workspace_id}/project-labels"): PROJECTS_READ,
    ("POST", "/{workspace_id}/project-labels"): LABELS_WRITE,
    ("PATCH", "/{workspace_id}/project-labels/{label_id}"): LABELS_WRITE,
    ("DELETE", "/{workspace_id}/project-labels/{label_id}"): LABELS_WRITE,
    ("GET", "/{workspace_id}/project-statuses"): PROJECTS_READ,
    ("POST", "/{workspace_id}/project-statuses"): STATUSES_WRITE,
    ("PATCH", "/{workspace_id}/project-statuses/{status_id}"): STATUSES_WRITE,
    ("DELETE", "/{workspace_id}/project-statuses/{status_id}"): STATUSES_WRITE,
    ("POST", "/{workspace_id}/projects"): PROJECTS_WRITE,
    ("GET", "/{workspace_id}/projects/{project_id}"): PROJECTS_READ,
    ("PATCH", "/{workspace_id}/projects/{project_id}"): PROJECTS_WRITE,
    ("DELETE", "/{workspace_id}/projects/{project_id}"): PROJECTS_WRITE,
    ("POST", "/{workspace_id}/projects/{project_id}/archive"): PROJECTS_WRITE,
    ("POST", "/{workspace_id}/projects/{project_id}/unarchive"): PROJECTS_WRITE,
    ("GET", "/{workspace_id}/projects/{project_id}/history"): PROJECTS_READ,
    ("GET", "/{workspace_id}/projects/{project_id}/relations"): PROJECTS_READ,
    ("POST", "/{workspace_id}/projects/{project_id}/relations"): PROJECTS_WRITE,
    ("DELETE", "/{workspace_id}/projects/{project_id}/relations/{relation_id}"): PROJECTS_WRITE,
    ("GET", "/{workspace_id}/projects/{project_id}/milestones"): MILESTONES_READ,
    ("POST", "/{workspace_id}/projects/{project_id}/milestones"): MILESTONES_WRITE,
    ("PATCH", "/{workspace_id}/projects/{project_id}/milestones/{milestone_id}"): MILESTONES_WRITE,
    ("DELETE", "/{workspace_id}/projects/{project_id}/milestones/{milestone_id}"): MILESTONES_WRITE,
    (
        "POST",
        "/{workspace_id}/projects/{project_id}/milestones/{milestone_id}/convert-to-project",
    ): MILESTONES_PROJECTS_WRITE,
    ("GET", "/{workspace_id}/projects/{project_id}/links"): PROJECTS_READ,
    ("POST", "/{workspace_id}/projects/{project_id}/links"): PROJECTS_WRITE,
    ("PATCH", "/{workspace_id}/projects/{project_id}/links/{link_id}"): PROJECTS_WRITE,
    ("DELETE", "/{workspace_id}/projects/{project_id}/links/{link_id}"): PROJECTS_WRITE,
    ("GET", "/{workspace_id}/projects/{project_id}/updates"): PROJECTS_READ,
    ("GET", "/{workspace_id}/projects/{project_id}/activity"): PROJECTS_READ,
    ("POST", "/{workspace_id}/projects/{project_id}/updates"): PROJECTS_WRITE,
    ("PATCH", "/{workspace_id}/projects/{project_id}/updates/{update_id}"): PROJECTS_WRITE,
    ("DELETE", "/{workspace_id}/projects/{project_id}/updates/{update_id}"): PROJECTS_WRITE,
    ("GET", "/{workspace_id}/projects/{project_id}/updates/{update_id}/comments"): PROJECTS_READ,
    ("POST", "/{workspace_id}/projects/{project_id}/updates/{update_id}/comments"): COMMENTS_WRITE,
    ("PATCH", "/{workspace_id}/projects/{project_id}/updates/{update_id}/comments/{comment_id}"): COMMENTS_WRITE,
    ("DELETE", "/{workspace_id}/projects/{project_id}/updates/{update_id}/comments/{comment_id}"): NO_KEY_ACCESS,
    ("PUT", "/{workspace_id}/projects/{project_id}/updates/{update_id}/reactions"): NO_KEY_ACCESS,
    ("DELETE", "/{workspace_id}/projects/{project_id}/updates/{update_id}/reactions"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/pulse"): PROJECTS_READ,
    ("GET", "/{workspace_id}/pulse/count"): PROJECTS_READ,
    ("POST", "/{workspace_id}/pulse/read"): PROJECTS_WRITE,
    ("GET", "/{workspace_id}/projects/{project_id}/follow"): PROJECTS_READ,
    ("PUT", "/{workspace_id}/projects/{project_id}/follow"): PROJECTS_WRITE,
    ("DELETE", "/{workspace_id}/projects/{project_id}/follow"): PROJECTS_WRITE,
    ("GET", "/{workspace_id}/initiatives/{initiative_id}/follow"): PROJECTS_READ,
    ("PUT", "/{workspace_id}/initiatives/{initiative_id}/follow"): PROJECTS_WRITE,
    ("DELETE", "/{workspace_id}/initiatives/{initiative_id}/follow"): PROJECTS_WRITE,
    ("GET", "/{workspace_id}/initiatives"): PROJECTS_READ,
    ("POST", "/{workspace_id}/initiatives"): PROJECTS_WRITE,
    ("GET", "/{workspace_id}/initiatives/{initiative_id}"): PROJECTS_READ,
    ("GET", "/{workspace_id}/initiatives/{initiative_id}/progress"): PROJECTS_READ,
    ("PATCH", "/{workspace_id}/initiatives/{initiative_id}"): PROJECTS_WRITE,
    ("DELETE", "/{workspace_id}/initiatives/{initiative_id}"): PROJECTS_WRITE,
    ("PUT", "/{workspace_id}/initiatives/{initiative_id}/projects/{project_id}"): PROJECTS_WRITE,
    ("DELETE", "/{workspace_id}/initiatives/{initiative_id}/projects/{project_id}"): PROJECTS_WRITE,
    ("GET", "/{workspace_id}/initiatives/{initiative_id}/updates"): PROJECTS_READ,
    ("POST", "/{workspace_id}/initiatives/{initiative_id}/updates"): PROJECTS_WRITE,
    ("PATCH", "/{workspace_id}/initiatives/{initiative_id}/updates/{update_id}"): PROJECTS_WRITE,
    ("DELETE", "/{workspace_id}/initiatives/{initiative_id}/updates/{update_id}"): PROJECTS_WRITE,
    ("GET", "/{workspace_id}/initiatives/{initiative_id}/updates/{update_id}/comments"): PROJECTS_READ,
    ("POST", "/{workspace_id}/initiatives/{initiative_id}/updates/{update_id}/comments"): COMMENTS_WRITE,
    ("PATCH", "/{workspace_id}/initiatives/{initiative_id}/updates/{update_id}/comments/{comment_id}"): COMMENTS_WRITE,
    ("DELETE", "/{workspace_id}/initiatives/{initiative_id}/updates/{update_id}/comments/{comment_id}"): NO_KEY_ACCESS,
    ("PUT", "/{workspace_id}/initiatives/{initiative_id}/updates/{update_id}/reactions"): NO_KEY_ACCESS,
    ("DELETE", "/{workspace_id}/initiatives/{initiative_id}/updates/{update_id}/reactions"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/teams/{team_id}/documents"): PROJECTS_READ,
    ("POST", "/{workspace_id}/teams/{team_id}/documents"): PROJECTS_WRITE,
    ("GET", "/{workspace_id}/teams/{team_id}/document-templates"): PROJECTS_READ,
    ("GET", "/{workspace_id}/projects/{project_id}/documents"): PROJECTS_READ,
    ("POST", "/{workspace_id}/projects/{project_id}/documents"): PROJECTS_WRITE,
    ("GET", "/{workspace_id}/initiatives/{initiative_id}/documents"): PROJECTS_READ,
    ("POST", "/{workspace_id}/initiatives/{initiative_id}/documents"): PROJECTS_WRITE,
    ("GET", "/{workspace_id}/projects/{project_id}/document-templates"): PROJECTS_READ,
    ("GET", "/{workspace_id}/initiatives/{initiative_id}/document-templates"): PROJECTS_READ,
    ("GET", "/{workspace_id}/documents"): PROJECTS_READ,
    ("GET", "/{workspace_id}/documents/{document_id}"): PROJECTS_READ,
    ("PATCH", "/{workspace_id}/documents/{document_id}"): PROJECTS_WRITE,
    ("DELETE", "/{workspace_id}/documents/{document_id}"): PROJECTS_WRITE,
    ("GET", "/{workspace_id}/documents/{document_id}/versions"): PROJECTS_READ,
    ("POST", "/{workspace_id}/documents/{document_id}/versions/{version_id}/restore"): PROJECTS_WRITE,
    ("GET", "/{workspace_id}/issues/{issue_id}/documents"): PROJECTS_READ,
    ("GET", "/{workspace_id}/customers"): PROJECTS_READ,
    ("POST", "/{workspace_id}/customers"): PROJECTS_WRITE,
    ("GET", "/{workspace_id}/customers/requests"): PROJECTS_READ,
    ("GET", "/{workspace_id}/customers/statuses"): PROJECTS_READ,
    ("POST", "/{workspace_id}/customers/statuses"): PROJECTS_WRITE,
    ("PATCH", "/{workspace_id}/customers/statuses/{status_id}"): PROJECTS_WRITE,
    ("DELETE", "/{workspace_id}/customers/statuses/{status_id}"): PROJECTS_WRITE,
    ("GET", "/{workspace_id}/customers/tiers"): PROJECTS_READ,
    ("POST", "/{workspace_id}/customers/tiers"): PROJECTS_WRITE,
    ("PATCH", "/{workspace_id}/customers/tiers/{tier_id}"): PROJECTS_WRITE,
    ("DELETE", "/{workspace_id}/customers/tiers/{tier_id}"): PROJECTS_WRITE,
    ("GET", "/{workspace_id}/customers/{customer_id}"): PROJECTS_READ,
    ("PATCH", "/{workspace_id}/customers/{customer_id}"): PROJECTS_WRITE,
    ("DELETE", "/{workspace_id}/customers/{customer_id}"): PROJECTS_WRITE,
    ("POST", "/{workspace_id}/customers/{customer_id}/merge"): PROJECTS_WRITE,
    ("GET", "/{workspace_id}/customers/{customer_id}/requests"): PROJECTS_READ,
    ("PATCH", "/{workspace_id}/customers/{customer_id}/requests/{request_id}"): PROJECTS_WRITE,
    ("DELETE", "/{workspace_id}/customers/{customer_id}/requests/{request_id}"): PROJECTS_WRITE,
    ("GET", "/{workspace_id}/issues/{issue_id}/customer-requests"): PROJECTS_READ,
    ("POST", "/{workspace_id}/issues/{issue_id}/customer-requests"): PROJECTS_WRITE,
    ("GET", "/{workspace_id}/projects/{project_id}/customer-requests"): PROJECTS_READ,
    ("POST", "/{workspace_id}/projects/{project_id}/customer-requests"): PROJECTS_WRITE,
    ("GET", "/{workspace_id}/roadmap"): PROJECTS_READ,
    ("GET", "/{workspace_id}/board"): VIEWS_READ,
    ("GET", "/{workspace_id}/board/columns/{status_id}"): VIEWS_READ,
    ("GET", "/{workspace_id}/views"): VIEWS_READ,
    ("GET", "/{workspace_id}/views/insights"): ISSUES_READ,
    ("GET", "/{workspace_id}/views/home"): ISSUES_READ,
    ("GET", "/{workspace_id}/views/dashboards"): VIEWS_READ,
    ("POST", "/{workspace_id}/views/dashboards"): VIEWS_WRITE,
    ("GET", "/{workspace_id}/views/dashboards/{dashboard_id}"): VIEWS_READ,
    ("PATCH", "/{workspace_id}/views/dashboards/{dashboard_id}"): VIEWS_WRITE,
    ("DELETE", "/{workspace_id}/views/dashboards/{dashboard_id}"): VIEWS_WRITE,
    ("POST", "/{workspace_id}/views/dashboards/{dashboard_id}/move"): VIEWS_WRITE,
    ("POST", "/{workspace_id}/views/dashboards/{dashboard_id}/widgets"): VIEWS_WRITE,
    ("PUT", "/{workspace_id}/views/dashboards/{dashboard_id}/widgets/order"): VIEWS_WRITE,
    ("PATCH", "/{workspace_id}/views/dashboards/{dashboard_id}/widgets/{widget_id}"): VIEWS_WRITE,
    ("DELETE", "/{workspace_id}/views/dashboards/{dashboard_id}/widgets/{widget_id}"): VIEWS_WRITE,
    ("GET", "/{workspace_id}/views/dashboards/{dashboard_id}/widgets/{widget_id}/insights"): (
        *VIEWS_READ,
        *ISSUES_READ,
    ),
    ("GET", "/{workspace_id}/views/members/{user_id}"): ISSUES_READ,
    ("GET", "/{workspace_id}/views/members/{user_id}/activity"): ISSUES_READ,
    ("GET", "/{workspace_id}/views/members/{user_id}/issues"): ISSUES_READ,
    ("GET", "/{workspace_id}/views/teams/{team_id}/subscription"): VIEWS_READ,
    ("PUT", "/{workspace_id}/views/teams/{team_id}/subscription"): VIEWS_WRITE,
    ("GET", "/{workspace_id}/views/folds"): VIEWS_READ,
    ("PUT", "/{workspace_id}/views/folds"): VIEWS_WRITE,
    ("POST", "/{workspace_id}/views"): VIEWS_WRITE,
    ("GET", "/{workspace_id}/views/{view_id}"): VIEWS_READ,
    ("PATCH", "/{workspace_id}/views/{view_id}"): VIEWS_WRITE,
    ("DELETE", "/{workspace_id}/views/{view_id}"): VIEWS_WRITE,
    ("PUT", "/{workspace_id}/views/{view_id}/favorite"): VIEWS_WRITE,
    ("DELETE", "/{workspace_id}/views/{view_id}/favorite"): VIEWS_WRITE,
    ("PUT", "/{workspace_id}/views/{view_id}/subscription"): VIEWS_WRITE,
    ("DELETE", "/{workspace_id}/views/{view_id}/subscription"): VIEWS_WRITE,
    ("GET", "/{workspace_id}/favorites"): VIEWS_READ,
    ("POST", "/{workspace_id}/favorites"): VIEWS_WRITE,
    ("PUT", "/{workspace_id}/favorites/order"): VIEWS_WRITE,
    ("POST", "/{workspace_id}/favorites/folders"): VIEWS_WRITE,
    ("PATCH", "/{workspace_id}/favorites/folders/{folder_id}"): VIEWS_WRITE,
    ("DELETE", "/{workspace_id}/favorites/folders/{folder_id}"): VIEWS_WRITE,
    ("DELETE", "/{workspace_id}/favorites/{kind}/{target_id}"): VIEWS_WRITE,
    ("GET", "/{workspace_id}/drafts"): ISSUES_READ,
    ("GET", "/{workspace_id}/drafts/new-issues"): ISSUES_READ,
    ("POST", "/{workspace_id}/drafts/new-issues"): ISSUES_WRITE,
    ("GET", "/{workspace_id}/drafts/new-issues/{draft_id}"): ISSUES_READ,
    ("PUT", "/{workspace_id}/drafts/new-issues/{draft_id}"): ISSUES_WRITE,
    ("DELETE", "/{workspace_id}/drafts/new-issues/{draft_id}"): ISSUES_WRITE,
    ("GET", "/{workspace_id}/drafts/updates"): PROJECTS_READ,
    ("GET", "/{workspace_id}/drafts/updates/projects/{project_id}"): PROJECTS_READ,
    ("PUT", "/{workspace_id}/drafts/updates/projects/{project_id}"): PROJECTS_WRITE,
    ("DELETE", "/{workspace_id}/drafts/updates/projects/{project_id}"): PROJECTS_WRITE,
    ("GET", "/{workspace_id}/drafts/updates/initiatives/{initiative_id}"): PROJECTS_READ,
    ("PUT", "/{workspace_id}/drafts/updates/initiatives/{initiative_id}"): PROJECTS_WRITE,
    ("DELETE", "/{workspace_id}/drafts/updates/initiatives/{initiative_id}"): PROJECTS_WRITE,
    ("GET", "/{workspace_id}/drafts/documents/{document_id}"): PROJECTS_READ,
    ("PUT", "/{workspace_id}/drafts/documents/{document_id}"): COMMENTS_WRITE,
    ("DELETE", "/{workspace_id}/drafts/documents/{document_id}"): COMMENTS_WRITE,
    ("GET", "/{workspace_id}/drafts/update-replies/projects/{project_id}/{update_id}"): PROJECTS_READ,
    ("PUT", "/{workspace_id}/drafts/update-replies/projects/{project_id}/{update_id}"): COMMENTS_WRITE,
    ("DELETE", "/{workspace_id}/drafts/update-replies/projects/{project_id}/{update_id}"): COMMENTS_WRITE,
    ("GET", "/{workspace_id}/drafts/update-replies/initiatives/{initiative_id}/{update_id}"): PROJECTS_READ,
    ("PUT", "/{workspace_id}/drafts/update-replies/initiatives/{initiative_id}/{update_id}"): COMMENTS_WRITE,
    ("DELETE", "/{workspace_id}/drafts/update-replies/initiatives/{initiative_id}/{update_id}"): COMMENTS_WRITE,
    ("GET", "/{workspace_id}/drafts/{issue_id}"): ISSUES_READ,
    ("PUT", "/{workspace_id}/drafts/{issue_id}"): COMMENTS_WRITE,
    ("DELETE", "/{workspace_id}/drafts/{issue_id}"): COMMENTS_WRITE,
    ("GET", "/{workspace_id}/search"): ISSUES_READ,
    ("GET", "/{workspace_id}/search/similar"): ISSUES_READ,
    ("GET", "/{workspace_id}/inbox"): NOTIFICATIONS_READ,
    ("GET", "/{workspace_id}/inbox/count"): NOTIFICATIONS_READ,
    ("POST", "/{workspace_id}/inbox/read"): NOTIFICATIONS_WRITE,
    ("POST", "/{workspace_id}/inbox/unread"): NOTIFICATIONS_WRITE,
    ("POST", "/{workspace_id}/inbox/snooze"): NOTIFICATIONS_WRITE,
    ("POST", "/{workspace_id}/inbox/clear"): NOTIFICATIONS_WRITE,
    ("POST", "/{workspace_id}/inbox/devices"): NO_KEY_ACCESS,
    ("POST", "/{workspace_id}/inbox/devices/unregister"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/inbox/reminders"): NOTIFICATIONS_READ,
    ("PUT", "/{workspace_id}/inbox/reminders/{issue_id}"): NOTIFICATIONS_WRITE,
    ("DELETE", "/{workspace_id}/inbox/reminders/{issue_id}"): NOTIFICATIONS_WRITE,
    ("GET", "/{workspace_id}/inbox/entity-reminders"): NOTIFICATIONS_READ,
    ("PUT", "/{workspace_id}/inbox/entity-reminders/{entity_type}/{entity_id}"): NOTIFICATIONS_WRITE,
    ("DELETE", "/{workspace_id}/inbox/entity-reminders/{entity_type}/{entity_id}"): NOTIFICATIONS_WRITE,
    ("DELETE", "/{workspace_id}/inbox/{notification_id}"): NOTIFICATIONS_WRITE,
    ("GET", "/{workspace_id}/reviews"): ISSUES_READ,
    ("GET", "/{workspace_id}/github/pull-requests"): ISSUES_READ,
    ("GET", "/{workspace_id}/share-links"): NO_KEY_ACCESS,
    ("POST", "/{workspace_id}/share-links"): NO_KEY_ACCESS,
    ("DELETE", "/{workspace_id}/share-links/{token_hash}"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/github/install-url"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/github/installation"): NO_KEY_ACCESS,
    ("DELETE", "/{workspace_id}/github/installation"): NO_KEY_ACCESS,
    ("PUT", "/{workspace_id}/github/installation/label-set"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/github/repositories"): NO_KEY_ACCESS,
    ("PATCH", "/{workspace_id}/github/repositories/{repository_id}"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/slack"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/slack/install-url"): NO_KEY_ACCESS,
    ("DELETE", "/{workspace_id}/slack"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/slack/me"): NO_KEY_ACCESS,
    ("PUT", "/{workspace_id}/slack/me"): NO_KEY_ACCESS,
    ("DELETE", "/{workspace_id}/slack/me"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/discord/me"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/discord/me/link-url"): NO_KEY_ACCESS,
    ("DELETE", "/{workspace_id}/discord/me"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/discord"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/discord/install-url"): NO_KEY_ACCESS,
    ("DELETE", "/{workspace_id}/discord"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/gitlab/connections"): NO_KEY_ACCESS,
    ("POST", "/{workspace_id}/gitlab/connections"): NO_KEY_ACCESS,
    ("POST", "/{workspace_id}/gitlab/connections/{connection_id}/rotate-secret"): NO_KEY_ACCESS,
    ("DELETE", "/{workspace_id}/gitlab/connections/{connection_id}"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/teams/{team_id}/github-transitions"): TEAMS_READ,
    ("POST", "/{workspace_id}/teams/{team_id}/github-transitions"): TEAMS_WRITE,
    ("PUT", "/{workspace_id}/teams/{team_id}/github-transitions"): TEAMS_WRITE,
    ("PATCH", "/{workspace_id}/teams/{team_id}/github-transitions/{transition_id}"): TEAMS_WRITE,
    ("DELETE", "/{workspace_id}/teams/{team_id}/github-transitions/{transition_id}"): TEAMS_WRITE,
    ("GET", "/{workspace_id}/teams/{team_id}/webhooks/channels"): TEAMS_READ,
    ("GET", "/{workspace_id}/teams/{team_id}/webhooks/slack-channels"): TEAMS_READ,
    ("GET", "/{workspace_id}/teams/{team_id}/webhooks/discord-channels"): TEAMS_READ,
    ("POST", "/{workspace_id}/teams/{team_id}/webhooks/channels"): TEAMS_WRITE,
    ("PATCH", "/{workspace_id}/teams/{team_id}/webhooks/channels/{channel_id}"): TEAMS_WRITE,
    ("DELETE", "/{workspace_id}/teams/{team_id}/webhooks/channels/{channel_id}"): TEAMS_WRITE,
    ("POST", "/{workspace_id}/teams/{team_id}/webhooks/channels/{channel_id}/test"): TEAMS_WRITE,
    ("GET", "/{workspace_id}/teams/{team_id}/webhooks/slack-intake"): TEAMS_READ,
    ("PUT", "/{workspace_id}/teams/{team_id}/webhooks/slack-intake"): TEAMS_WRITE,
    ("DELETE", "/{workspace_id}/teams/{team_id}/webhooks/slack-intake"): TEAMS_WRITE,
    ("GET", "/{workspace_id}/teams/{team_id}/webhooks/slack-status-posts"): TEAMS_READ,
    ("PUT", "/{workspace_id}/teams/{team_id}/webhooks/slack-status-posts"): TEAMS_WRITE,
    ("GET", "/{workspace_id}/webhooks/channels"): SETTINGS_READ_ADMIN,
    ("GET", "/{workspace_id}/slack/channels"): SETTINGS_READ_ADMIN,
    ("GET", "/{workspace_id}/discord/channels"): SETTINGS_READ_ADMIN,
    ("POST", "/{workspace_id}/webhooks/channels"): SETTINGS_WRITE_ADMIN,
    ("PATCH", "/{workspace_id}/webhooks/channels/{channel_id}"): SETTINGS_WRITE_ADMIN,
    ("DELETE", "/{workspace_id}/webhooks/channels/{channel_id}"): SETTINGS_WRITE_ADMIN,
    ("POST", "/{workspace_id}/webhooks/channels/{channel_id}/test"): SETTINGS_WRITE_ADMIN,
    ("GET", "/{workspace_id}/teams/{team_id}/github-sync"): TEAMS_READ,
    ("PUT", "/{workspace_id}/teams/{team_id}/github-sync"): NO_KEY_ACCESS,
    ("DELETE", "/{workspace_id}/teams/{team_id}/github-sync"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/teams/{team_id}/email-intake"): TEAMS_READ,
    ("PUT", "/{workspace_id}/teams/{team_id}/email-intake"): TEAMS_WRITE,
    ("POST", "/{workspace_id}/teams/{team_id}/email-intake/regenerate"): TEAMS_WRITE,
    ("DELETE", "/{workspace_id}/teams/{team_id}/email-intake"): TEAMS_WRITE,
    ("GET", "/{workspace_id}/issues/{issue_id}/github-sync"): ISSUES_READ,
    ("GET", "/{workspace_id}/issues/{issue_id}/github-sync/thread-targets"): ISSUES_READ,
    ("PUT", "/{workspace_id}/issues/{issue_id}/github-sync/threads/{comment_id}"): COMMENTS_WRITE,
    ("DELETE", "/{workspace_id}/issues/{issue_id}/github-sync/threads/{comment_id}"): COMMENTS_WRITE,
    ("GET", "/{workspace_id}/teams/{team_id}/standup"): TEAMS_READ,
    ("GET", "/{workspace_id}/teams/{team_id}/standup/settings"): TEAMS_READ,
    ("PATCH", "/{workspace_id}/teams/{team_id}/standup/settings"): TEAMS_WRITE,
    ("GET", "/{workspace_id}/teams/{team_id}/standup/note"): TEAMS_READ,
    ("PUT", "/{workspace_id}/teams/{team_id}/standup/note"): COMMENTS_WRITE,
    ("DELETE", "/{workspace_id}/teams/{team_id}/standup/note"): COMMENTS_WRITE,
    ("GET", "/{workspace_id}/webhooks"): NO_KEY_ACCESS,
    ("POST", "/{workspace_id}/webhooks"): NO_KEY_ACCESS,
    ("PATCH", "/{workspace_id}/webhooks/{webhook_id}"): NO_KEY_ACCESS,
    ("POST", "/{workspace_id}/webhooks/{webhook_id}/rotate"): NO_KEY_ACCESS,
    ("DELETE", "/{workspace_id}/webhooks/{webhook_id}"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/webhooks/{webhook_id}/deliveries"): NO_KEY_ACCESS,
    ("POST", "/{workspace_id}/webhooks/{webhook_id}/ping"): NO_KEY_ACCESS,
    ("POST", "/{workspace_id}/webhooks/{webhook_id}/deliveries/{delivery_id}/redeliver"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/teams/{team_id}/webhooks"): NO_KEY_ACCESS,
    ("POST", "/{workspace_id}/teams/{team_id}/webhooks"): NO_KEY_ACCESS,
    ("PATCH", "/{workspace_id}/teams/{team_id}/webhooks/{webhook_id}"): NO_KEY_ACCESS,
    ("POST", "/{workspace_id}/teams/{team_id}/webhooks/{webhook_id}/rotate"): NO_KEY_ACCESS,
    ("DELETE", "/{workspace_id}/teams/{team_id}/webhooks/{webhook_id}"): NO_KEY_ACCESS,
    ("GET", "/{workspace_id}/teams/{team_id}/webhooks/{webhook_id}/deliveries"): NO_KEY_ACCESS,
    ("POST", "/{workspace_id}/teams/{team_id}/webhooks/{webhook_id}/ping"): NO_KEY_ACCESS,
    ("POST", "/{workspace_id}/teams/{team_id}/webhooks/{webhook_id}/deliveries/{delivery_id}/redeliver"): NO_KEY_ACCESS,
}
"""Every workspace-scoped route, against the scopes an API key needs to reach it.

Keyed by the method and the router-relative template rather than the full path,
because that is what a dependency can read off the matched route without knowing
which prefix its router was included under.
"""


def scopes_for_route(method: str, route_path: Optional[str]) -> Optional[tuple[str, ...]]:
    """The scopes this route needs, or `None` when the table does not name it.

    `None` is the fail-closed answer the caller turns into a refusal, so a route
    added without an entry here denies every key instead of admitting one.
    """
    if not route_path:
        return None
    return ROUTE_SCOPES.get((method.upper(), route_path))
