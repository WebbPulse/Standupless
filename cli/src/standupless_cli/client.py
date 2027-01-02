"""A curated HTTP client over the Standupless REST API.

Only the endpoints the CLI's commands need are wrapped, each returning the TypedDict
generated from `backend/openapi.json`, so a renamed field shows up as a type error
here rather than a `KeyError` in a user's terminal. `tests/test_openapi_contract.py`
holds every path and method below to the published document.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any, Literal, cast
from urllib.parse import quote

import httpx

from standupless_cli import __version__
from standupless_cli._generated.models import (
    ActivityRead,
    AgentActivityCreate,
    AgentActivityRead,
    AgentApiKeyCreate,
    AgentCreate,
    AgentListRead,
    AgentProfileListRead,
    AgentProfileSnapshotRead,
    AgentProfileVersionListRead,
    AgentRead,
    AgentSessionCreate,
    AgentSessionIssueListRead,
    AgentSessionRead,
    AgentSessionUpdate,
    AgentUpdate,
    ApiKeyCreated,
    ApiKeyListRead,
    AppCommonApiSchemasIssuesIssueRead,
    ChannelCreate,
    ChannelRead,
    ChannelTestRead,
    ChannelUpdate,
    CommentCreate,
    CommentRead,
    CycleRead,
    CycleSettingsRead,
    CycleSettingsUpdate,
    DocumentCreate,
    DocumentListRead,
    DocumentPatch,
    DocumentRead,
    DocumentSummaryRead,
    InitiativeCreate,
    InitiativeRead,
    InitiativeUpdate,
    InitiativeUpdateCreate,
    InitiativeUpdateRead,
    InsightsRead,
    IssueCreate,
    IssueExportRead,
    IssueMove,
    IssueUpdate,
    LabelCreate,
    LabelListRead,
    LabelRead,
    LabelUpdate,
    MemberListRead,
    MemberRead,
    OverrideUpdate,
    ProjectCreate,
    ProjectRead,
    ProjectUpdate,
    RecurringCreate,
    RecurringListRead,
    RecurringRead,
    RecurringUpdate,
    ReleaseBackfill,
    ReleaseBackfillRead,
    ReleaseCreate,
    ReleaseDetailRead,
    ReleaseIssuesAdd,
    ReleasePipelineRead,
    ReleasePipelineUpdate,
    ReleaseRead,
    ReleaseStageAdvance,
    StandupDigest,
    StandupNoteRead,
    StandupNoteWrite,
    StandupSettingsRead,
    StandupSettingsUpdate,
    StatusCreate,
    StatusListRead,
    StatusOverrideUpdate,
    StatusRead,
    StatusUpdate,
    SubscribersRead,
    TeamCreate,
    TeamListRead,
    TeamRead,
    TeamSyncRead,
    TeamSyncWrite,
    TeamUpdate,
    TemplateCreate,
    TemplateListRead,
    TemplateRead,
    TriageAccept,
    TriageDecline,
    TriageSettingsRead,
    TriageSettingsUpdate,
    TriageSnooze,
    UserRead,
    UserStatusUpdate,
    ViewListRead,
    ViewRead,
    WorkspaceExportCreate,
    WorkspaceExportListRead,
    WorkspaceExportRead,
    WorkspaceListRead,
    WorkspaceRead,
    WorkspaceUpdate,
)

Issue = AppCommonApiSchemasIssuesIssueRead

PAGE_LIMIT = 100


class ApiError(Exception):
    """A non-2xx answer, carrying the error envelope's status, message, code and details."""

    def __init__(
        self,
        status: int,
        message: str,
        error_code: str | None = None,
        request_id: str | None = None,
        details: dict[str, Any] | None = None,
    ):
        super().__init__(message)
        self.status = status
        self.message = message
        self.error_code = error_code
        self.request_id = request_id
        self.details = details or {}

    def __str__(self) -> str:
        """The message with the status and code, which is what a user can act on."""
        code = f" {self.error_code}" if self.error_code else ""
        return f"{self.message} (HTTP {self.status}{code})"


def _raise_for(response: httpx.Response) -> None:
    """Turn an error response into `ApiError`, reading the envelope when there is one."""
    if response.is_success:
        return
    message = response.reason_phrase or "Request failed"
    error_code = None
    request_id = None
    details: dict[str, Any] | None = None
    try:
        body = response.json()
    except ValueError:
        body = None
    if isinstance(body, dict):
        if isinstance(body.get("detail"), dict):
            body = body["detail"]
        message = str(body.get("message") or body.get("detail") or message)
        error_code = body.get("error_code")
        request_id = body.get("request_id")
        if isinstance(body.get("details"), dict):
            details = body["details"]
    raise ApiError(response.status_code, message, error_code, request_id, details)


class StanduplessClient:
    """One authenticated connection to one API base URL."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        extra_headers: Mapping[str, str] | None = None,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 30.0,
    ):
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
            "User-Agent": f"standupless-cli/{__version__}",
            **(extra_headers or {}),
        }
        self._http = httpx.Client(base_url=base_url, headers=headers, timeout=timeout, transport=transport)

    def close(self) -> None:
        """Release the connection pool."""
        self._http.close()

    def __enter__(self) -> StanduplessClient:
        """Use as a context manager so the pool closes on exit."""
        return self

    def __exit__(self, *exc: object) -> None:
        """Close on leaving the block."""
        self.close()

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        """Send one request and return the decoded body, raising `ApiError` on failure."""
        try:
            response = self._http.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise ApiError(0, f"Could not reach {self._http.base_url}: {exc}") from exc
        _raise_for(response)
        if response.status_code == 204 or not response.content:
            return None
        return response.json()

    def _pages(self, path: str, key: str, params: Mapping[str, Any], limit: int | None) -> Iterator[Any]:
        """Follow `next_cursor` until the server stops or `limit` items have been yielded."""
        cursor: str | None = None
        seen = 0
        while True:
            page_size = PAGE_LIMIT if limit is None else max(1, min(PAGE_LIMIT, limit - seen))
            query = {**params, "limit": page_size}
            if cursor:
                query["cursor"] = cursor
            body = self._request("GET", path, params=query)
            for item in body.get(key) or []:
                yield item
                seen += 1
                if limit is not None and seen >= limit:
                    return
            cursor = body.get("next_cursor")
            if not cursor:
                return

    def list_workspaces(self) -> list[WorkspaceRead]:
        """Every workspace the key's user belongs to."""
        return cast(WorkspaceListRead, self._request("GET", "/api/workspaces"))["workspaces"]

    def get_workspace(self, workspace_id: str) -> WorkspaceRead:
        """One workspace, which also proves the key is bound to it."""
        return cast(WorkspaceRead, self._request("GET", f"/api/workspaces/{workspace_id}"))

    def update_workspace(self, workspace_id: str, body: WorkspaceUpdate) -> WorkspaceRead:
        """Rename the workspace or change its accent color, with workspace admin."""
        return cast(WorkspaceRead, self._request("PATCH", f"/api/workspaces/{workspace_id}", json=body))

    def list_agents(self, workspace_id: str) -> AgentListRead:
        """Every agent of the workspace, suspended ones included."""
        return cast(AgentListRead, self._request("GET", f"/api/workspaces/{workspace_id}/agents"))

    def create_agent(self, workspace_id: str, body: AgentCreate) -> AgentRead:
        """Create an agent, with workspace admin."""
        return cast(AgentRead, self._request("POST", f"/api/workspaces/{workspace_id}/agents", json=body))

    def get_agent(self, workspace_id: str, agent_id: str) -> AgentRead:
        """One agent of the workspace."""
        return cast(AgentRead, self._request("GET", f"/api/workspaces/{workspace_id}/agents/{quote(agent_id)}"))

    def update_agent(self, workspace_id: str, agent_id: str, body: AgentUpdate) -> AgentRead:
        """Change an agent's handle, name or description, with workspace admin."""
        path = f"/api/workspaces/{workspace_id}/agents/{quote(agent_id)}"
        return cast(AgentRead, self._request("PATCH", path, json=body))

    def deactivate_agent(self, workspace_id: str, agent_id: str) -> None:
        """Deactivate an agent, revoking its keys and keeping its account for authorship, with workspace admin."""
        self._request("DELETE", f"/api/workspaces/{workspace_id}/agents/{quote(agent_id)}")

    def list_agent_api_keys(self, workspace_id: str, agent_id: str) -> ApiKeyListRead:
        """The keys that act as one agent, revoked ones included, with workspace admin."""
        path = f"/api/workspaces/{workspace_id}/agents/{quote(agent_id)}/api-keys"
        return cast(ApiKeyListRead, self._request("GET", path))

    def create_agent_api_key(self, workspace_id: str, agent_id: str, body: AgentApiKeyCreate) -> ApiKeyCreated:
        """Mint a key that acts as the agent, with workspace admin; the secret is shown only here."""
        path = f"/api/workspaces/{workspace_id}/agents/{quote(agent_id)}/api-keys"
        return cast(ApiKeyCreated, self._request("POST", path, json=body))

    def revoke_agent_api_key(self, workspace_id: str, agent_id: str, key_id: str) -> None:
        """Revoke one of the agent's keys, with workspace admin."""
        self._request("DELETE", f"/api/workspaces/{workspace_id}/agents/{quote(agent_id)}/api-keys/{quote(key_id)}")

    def start_workspace_export(self, workspace_id: str, body: WorkspaceExportCreate) -> WorkspaceExportRead:
        """Queue an export of the whole workspace, with workspace admin."""
        path = f"/api/workspaces/{workspace_id}/exports"
        return cast(WorkspaceExportRead, self._request("POST", path, json=body))

    def get_workspace_export(self, workspace_id: str, export_id: str) -> WorkspaceExportRead:
        """One export, with a fresh download link once it is ready."""
        path = f"/api/workspaces/{workspace_id}/exports/{export_id}"
        return cast(WorkspaceExportRead, self._request("GET", path))

    def list_workspace_exports(self, workspace_id: str) -> list[WorkspaceExportRead]:
        """The workspace's most recent exports, newest first."""
        path = f"/api/workspaces/{workspace_id}/exports"
        return cast(WorkspaceExportListRead, self._request("GET", path))["items"]

    def get_me(self) -> UserRead:
        """The person a personal key belongs to; a workspace key gets a 403."""
        return cast(UserRead, self._request("GET", "/api/users/me"))

    def list_agent_profiles(self) -> AgentProfileListRead:
        """The key's person's private agent profiles; the key needs settings:read."""
        return cast(AgentProfileListRead, self._request("GET", "/api/users/me/agent-profiles"))

    def list_agent_profile_versions(self, name: str) -> AgentProfileVersionListRead:
        """One agent profile's kept versions, newest first."""
        path = f"/api/users/me/agent-profiles/{quote(name, safe='')}/versions"
        return cast(AgentProfileVersionListRead, self._request("GET", path))

    def get_agent_profile(self, name: str, version: str | None = None) -> AgentProfileSnapshotRead:
        """One version of an agent profile with its files, the latest unless `version` names one."""
        path = f"/api/users/me/agent-profiles/{quote(name, safe='')}"
        params = {"version": version} if version else None
        return cast(AgentProfileSnapshotRead, self._request("GET", path, params=params))

    def list_teams(self, workspace_id: str) -> list[TeamRead]:
        """The workspace's teams."""
        return cast(TeamListRead, self._request("GET", f"/api/workspaces/{workspace_id}/teams"))["teams"]

    def create_team(self, workspace_id: str, body: TeamCreate) -> TeamRead:
        """Create a team, under a parent team when the body names one, with the caller as its admin."""
        return cast(TeamRead, self._request("POST", f"/api/workspaces/{workspace_id}/teams", json=body))

    def update_team(self, workspace_id: str, team_id: str, body: TeamUpdate) -> TeamRead:
        """Change a team's settings, with team admin."""
        return cast(TeamRead, self._request("PATCH", f"/api/workspaces/{workspace_id}/teams/{team_id}", json=body))

    def retire_team(self, workspace_id: str, team_id: str) -> TeamRead:
        """Retire a team so it turns read-only and leaves the sidebar, with team admin."""
        return cast(TeamRead, self._request("POST", f"/api/workspaces/{workspace_id}/teams/{team_id}/retire"))

    def unretire_team(self, workspace_id: str, team_id: str) -> TeamRead:
        """Un-retire a team so it takes changes again, with team admin."""
        return cast(TeamRead, self._request("POST", f"/api/workspaces/{workspace_id}/teams/{team_id}/unretire"))

    def get_team_sync(self, workspace_id: str, team_id: str) -> TeamSyncRead | None:
        """The team's GitHub issue sync link, or `None` when it has none."""
        try:
            return cast(
                TeamSyncRead, self._request("GET", f"/api/workspaces/{workspace_id}/teams/{team_id}/github-sync")
            )
        except ApiError as exc:
            if exc.status == 404:
                return None
            raise

    def put_team_sync(self, workspace_id: str, team_id: str, body: TeamSyncWrite) -> TeamSyncRead:
        """Link the team to a repository or change how it syncs, with team admin."""
        path = f"/api/workspaces/{workspace_id}/teams/{team_id}/github-sync"
        return cast(TeamSyncRead, self._request("PUT", path, json=body))

    def get_cycle_settings(self, workspace_id: str, team_id: str) -> CycleSettingsRead:
        """A team's cycle settings, the defaults when it never saved any."""
        path = f"/api/workspaces/{workspace_id}/teams/{team_id}/cycle-settings"
        return cast(CycleSettingsRead, self._request("GET", path))

    def update_cycle_settings(self, workspace_id: str, team_id: str, body: CycleSettingsUpdate) -> CycleSettingsRead:
        """Change a team's cycle settings, with team admin."""
        path = f"/api/workspaces/{workspace_id}/teams/{team_id}/cycle-settings"
        return cast(CycleSettingsRead, self._request("PATCH", path, json=body))

    def get_standup(
        self, workspace_id: str, team_id: str, date: str | None = None, cadence: str | None = None
    ) -> StandupDigest:
        """The team's standup digest for one local date, today when left out."""
        params = {name: value for name, value in (("date", date), ("cadence", cadence)) if value}
        path = f"/api/workspaces/{workspace_id}/teams/{team_id}/standup"
        return cast(StandupDigest, self._request("GET", path, params=params or None))

    def get_standup_settings(self, workspace_id: str, team_id: str) -> StandupSettingsRead:
        """When the team's digest is cut, and the date of the next one."""
        path = f"/api/workspaces/{workspace_id}/teams/{team_id}/standup/settings"
        return cast(StandupSettingsRead, self._request("GET", path))

    def update_standup_settings(
        self, workspace_id: str, team_id: str, body: StandupSettingsUpdate
    ) -> StandupSettingsRead:
        """Change the team's digest schedule, with team admin."""
        path = f"/api/workspaces/{workspace_id}/teams/{team_id}/standup/settings"
        return cast(StandupSettingsRead, self._request("PATCH", path, json=body))

    def put_standup_note(self, workspace_id: str, team_id: str, body: StandupNoteWrite) -> StandupNoteRead:
        """Write the caller's note for a digest date, the next digest when no date is given."""
        path = f"/api/workspaces/{workspace_id}/teams/{team_id}/standup/note"
        return cast(StandupNoteRead, self._request("PUT", path, json=body))

    def delete_standup_note(self, workspace_id: str, team_id: str, date: str | None = None) -> None:
        """Remove the caller's note for a digest date, the next digest when no date is given."""
        path = f"/api/workspaces/{workspace_id}/teams/{team_id}/standup/note"
        self._request("DELETE", path, params={"date": date} if date else None)

    def list_statuses(self, workspace_id: str, team_id: str, include_hidden: bool = False) -> list[StatusRead]:
        """A team's effective workflow statuses, its own and the inherited workspace ones."""
        path = f"/api/workspaces/{workspace_id}/teams/{team_id}/statuses"
        params = {"include_hidden": "true"} if include_hidden else None
        return cast(StatusListRead, self._request("GET", path, params=params))["statuses"]

    def create_status(self, workspace_id: str, team_id: str, body: StatusCreate) -> StatusRead:
        """Add a workflow status to a team."""
        path = f"/api/workspaces/{workspace_id}/teams/{team_id}/statuses"
        return cast(StatusRead, self._request("POST", path, json=body))

    def update_status(self, workspace_id: str, team_id: str, status_id: str, body: StatusUpdate) -> StatusRead:
        """Patch a status; a null color or icon resets it to the category default."""
        path = f"/api/workspaces/{workspace_id}/teams/{team_id}/statuses/{status_id}"
        return cast(StatusRead, self._request("PATCH", path, json=body))

    def delete_status(
        self, workspace_id: str, team_id: str, status_id: str, replacement_status_id: str | None = None
    ) -> None:
        """Delete one of a team's own statuses, moving its issues to `replacement_status_id`."""
        params = {"replacement_status_id": replacement_status_id} if replacement_status_id else None
        self._request("DELETE", f"/api/workspaces/{workspace_id}/teams/{team_id}/statuses/{status_id}", params=params)

    def override_status(
        self, workspace_id: str, team_id: str, status_id: str, body: StatusOverrideUpdate
    ) -> StatusRead:
        """Hide, show or rename an inherited workspace status in one team."""
        path = f"/api/workspaces/{workspace_id}/teams/{team_id}/statuses/{status_id}/override"
        return cast(StatusRead, self._request("PATCH", path, json=body))

    def clear_status_override(self, workspace_id: str, team_id: str, status_id: str) -> StatusRead:
        """Show an inherited workspace status again in one team, under its workspace name."""
        path = f"/api/workspaces/{workspace_id}/teams/{team_id}/statuses/{status_id}/override"
        return cast(StatusRead, self._request("DELETE", path))

    def list_workspace_statuses(self, workspace_id: str) -> list[StatusRead]:
        """The workspace statuses every team inherits."""
        return cast(StatusListRead, self._request("GET", f"/api/workspaces/{workspace_id}/statuses"))["statuses"]

    def create_workspace_status(self, workspace_id: str, body: StatusCreate) -> StatusRead:
        """Add a workspace status every team inherits."""
        return cast(StatusRead, self._request("POST", f"/api/workspaces/{workspace_id}/statuses", json=body))

    def update_workspace_status(self, workspace_id: str, status_id: str, body: StatusUpdate) -> StatusRead:
        """Patch a workspace status in every team at once."""
        path = f"/api/workspaces/{workspace_id}/statuses/{status_id}"
        return cast(StatusRead, self._request("PATCH", path, json=body))

    def delete_workspace_status(
        self, workspace_id: str, status_id: str, replacement_status_id: str | None = None
    ) -> None:
        """Delete a workspace status from every team, moving its issues to `replacement_status_id`."""
        params = {"replacement_status_id": replacement_status_id} if replacement_status_id else None
        self._request("DELETE", f"/api/workspaces/{workspace_id}/statuses/{status_id}", params=params)

    def list_channels(self, workspace_id: str, team_id: str) -> list[ChannelRead]:
        """The Slack and Discord channels a team posts notifications to."""
        path = f"/api/workspaces/{workspace_id}/teams/{team_id}/webhooks/channels"
        return cast(list[ChannelRead], self._request("GET", path))

    def create_channel(self, workspace_id: str, team_id: str, body: ChannelCreate) -> ChannelRead:
        """Add a Slack or Discord channel to a team."""
        path = f"/api/workspaces/{workspace_id}/teams/{team_id}/webhooks/channels"
        return cast(ChannelRead, self._request("POST", path, json=body))

    def update_channel(self, workspace_id: str, team_id: str, channel_id: str, body: ChannelUpdate) -> ChannelRead:
        """Change one of a team's channels."""
        path = f"/api/workspaces/{workspace_id}/teams/{team_id}/webhooks/channels/{channel_id}"
        return cast(ChannelRead, self._request("PATCH", path, json=body))

    def delete_channel(self, workspace_id: str, team_id: str, channel_id: str) -> None:
        """Remove one of a team's channels."""
        self._request("DELETE", f"/api/workspaces/{workspace_id}/teams/{team_id}/webhooks/channels/{channel_id}")

    def test_channel(self, workspace_id: str, team_id: str, channel_id: str) -> ChannelTestRead:
        """Post a test message to one of a team's channels."""
        path = f"/api/workspaces/{workspace_id}/teams/{team_id}/webhooks/channels/{channel_id}/test"
        return cast(ChannelTestRead, self._request("POST", path))

    def list_labels(self, workspace_id: str, team_id: str, include_hidden: bool = False) -> list[LabelRead]:
        """A team's effective labels, its own and the inherited workspace ones."""
        path = f"/api/workspaces/{workspace_id}/teams/{team_id}/labels"
        params = {"include_hidden": "true"} if include_hidden else None
        return cast(LabelListRead, self._request("GET", path, params=params))["labels"]

    def create_label(self, workspace_id: str, team_id: str, body: LabelCreate) -> LabelRead:
        """Add a label to a team."""
        path = f"/api/workspaces/{workspace_id}/teams/{team_id}/labels"
        return cast(LabelRead, self._request("POST", path, json=body))

    def update_label(self, workspace_id: str, team_id: str, label_id: str, body: LabelUpdate) -> LabelRead:
        """Rename or recolour one of a team's own labels."""
        path = f"/api/workspaces/{workspace_id}/teams/{team_id}/labels/{label_id}"
        return cast(LabelRead, self._request("PATCH", path, json=body))

    def delete_label(self, workspace_id: str, team_id: str, label_id: str) -> None:
        """Delete one of a team's own labels."""
        self._request("DELETE", f"/api/workspaces/{workspace_id}/teams/{team_id}/labels/{label_id}")

    def override_label(self, workspace_id: str, team_id: str, label_id: str, body: OverrideUpdate) -> LabelRead:
        """Hide, show or rename an inherited workspace label in one team."""
        path = f"/api/workspaces/{workspace_id}/teams/{team_id}/labels/{label_id}/override"
        return cast(LabelRead, self._request("PATCH", path, json=body))

    def clear_label_override(self, workspace_id: str, team_id: str, label_id: str) -> LabelRead:
        """Show an inherited workspace label again in one team, under its workspace name."""
        path = f"/api/workspaces/{workspace_id}/teams/{team_id}/labels/{label_id}/override"
        return cast(LabelRead, self._request("DELETE", path))

    def list_workspace_labels(self, workspace_id: str) -> list[LabelRead]:
        """The workspace labels every team inherits."""
        return cast(LabelListRead, self._request("GET", f"/api/workspaces/{workspace_id}/labels"))["labels"]

    def create_workspace_label(self, workspace_id: str, body: LabelCreate) -> LabelRead:
        """Add a workspace label every team inherits."""
        return cast(LabelRead, self._request("POST", f"/api/workspaces/{workspace_id}/labels", json=body))

    def update_workspace_label(self, workspace_id: str, label_id: str, body: LabelUpdate) -> LabelRead:
        """Rename or recolour a workspace label in every team at once."""
        path = f"/api/workspaces/{workspace_id}/labels/{label_id}"
        return cast(LabelRead, self._request("PATCH", path, json=body))

    def delete_workspace_label(self, workspace_id: str, label_id: str) -> None:
        """Delete a workspace label from every team."""
        self._request("DELETE", f"/api/workspaces/{workspace_id}/labels/{label_id}")

    def list_templates(self, workspace_id: str, team_id: str | None) -> TemplateListRead:
        """The templates a team offers and its default, or the workspace templates with no team."""
        if team_id is None:
            return cast(TemplateListRead, self._request("GET", f"/api/workspaces/{workspace_id}/templates"))
        path = f"/api/workspaces/{workspace_id}/teams/{team_id}/templates"
        return cast(TemplateListRead, self._request("GET", path))

    def create_template(self, workspace_id: str, team_id: str | None, body: TemplateCreate) -> TemplateRead:
        """Save a template on a team, or on the workspace with no team."""
        if team_id is None:
            path = f"/api/workspaces/{workspace_id}/templates"
        else:
            path = f"/api/workspaces/{workspace_id}/teams/{team_id}/templates"
        return cast(TemplateRead, self._request("POST", path, json=body))

    def delete_template(self, workspace_id: str, team_id: str | None, template_id: str) -> None:
        """Delete one of a team's own templates, or a workspace template with no team."""
        if team_id is None:
            path = f"/api/workspaces/{workspace_id}/templates/{template_id}"
        else:
            path = f"/api/workspaces/{workspace_id}/teams/{team_id}/templates/{template_id}"
        self._request("DELETE", path)

    def list_recurring(self, workspace_id: str, team_id: str) -> RecurringListRead:
        """A team's recurring issues and the timezone new ones default to."""
        path = f"/api/workspaces/{workspace_id}/teams/{team_id}/recurring-issues"
        return cast(RecurringListRead, self._request("GET", path))

    def create_recurring(self, workspace_id: str, team_id: str, body: RecurringCreate) -> RecurringRead:
        """Schedule an issue from one of a team's templates."""
        path = f"/api/workspaces/{workspace_id}/teams/{team_id}/recurring-issues"
        return cast(RecurringRead, self._request("POST", path, json=body))

    def update_recurring(
        self, workspace_id: str, team_id: str, recurring_id: str, body: RecurringUpdate
    ) -> RecurringRead:
        """Change, pause or resume one recurring issue."""
        path = f"/api/workspaces/{workspace_id}/teams/{team_id}/recurring-issues/{recurring_id}"
        return cast(RecurringRead, self._request("PATCH", path, json=body))

    def delete_recurring(self, workspace_id: str, team_id: str, recurring_id: str) -> None:
        """Delete one recurring issue; the issues it created stay."""
        self._request("DELETE", f"/api/workspaces/{workspace_id}/teams/{team_id}/recurring-issues/{recurring_id}")

    def list_members(self, workspace_id: str) -> list[MemberRead]:
        """The workspace's members."""
        return cast(MemberListRead, self._request("GET", f"/api/workspaces/{workspace_id}/members"))["members"]

    def set_my_status(self, workspace_id: str, body: UserStatusUpdate) -> MemberRead:
        """Set the caller's own status in the workspace, replacing any earlier one."""
        path = f"/api/workspaces/{workspace_id}/members/me/status"
        return cast(MemberRead, self._request("PUT", path, json=body))

    def clear_my_status(self, workspace_id: str) -> MemberRead:
        """Clear the caller's own status in the workspace."""
        path = f"/api/workspaces/{workspace_id}/members/me/status"
        return cast(MemberRead, self._request("DELETE", path))

    def list_issues(self, workspace_id: str, params: Mapping[str, Any], limit: int | None = 50) -> list[Issue]:
        """Issues matching the filter params, following cursors up to `limit`."""
        path = f"/api/workspaces/{workspace_id}/issues"
        return list(self._pages(path, "issues", params, limit))

    def export_issues(self, workspace_id: str, params: Mapping[str, Any]) -> Iterator[str]:
        """The CSV export of the issues the filter params select, one page of text at a time.

        The first page starts with the header row, so the pages joined in order are the
        whole file.
        """
        path = f"/api/workspaces/{workspace_id}/issues/export"
        cursor: str | None = None
        while True:
            query = {**params, "cursor": cursor} if cursor else dict(params)
            body = cast(IssueExportRead, self._request("GET", path, params=query))
            yield body["csv"]
            cursor = body.get("next_cursor")
            if not cursor:
                return

    def list_views(self, workspace_id: str, scope: str = "all") -> list[ViewRead]:
        """The saved views the key's user may read: `mine`, `team` or `all`."""
        path = f"/api/workspaces/{workspace_id}/views"
        return cast(ViewListRead, self._request("GET", path, params={"scope": scope})).get("views", [])

    def get_insights(self, workspace_id: str, params: Mapping[str, Any]) -> InsightsRead:
        """A breakdown of the issues the filter params, a team or a saved view select."""
        path = f"/api/workspaces/{workspace_id}/views/insights"
        return cast(InsightsRead, self._request("GET", path, params=params))

    def get_issue_by_key(self, workspace_id: str, key: str) -> Issue:
        """One issue by its human key, such as `ENG-12`."""
        return cast(Issue, self._request("GET", f"/api/workspaces/{workspace_id}/issues/by-key/{key}"))

    def create_issue(self, workspace_id: str, body: IssueCreate) -> Issue:
        """Create an issue."""
        return cast(Issue, self._request("POST", f"/api/workspaces/{workspace_id}/issues", json=body))

    def update_issue(self, workspace_id: str, issue_id: str, body: IssueUpdate) -> Issue:
        """Patch an issue; only the fields present are changed."""
        path = f"/api/workspaces/{workspace_id}/issues/{issue_id}"
        return cast(Issue, self._request("PATCH", path, json=body))

    def move_issue(self, workspace_id: str, issue_id: str, team_id: str) -> Issue:
        """Move an issue to another team, which gives it that team's next key."""
        path = f"/api/workspaces/{workspace_id}/issues/{issue_id}/move"
        body: IssueMove = {"team_id": team_id}
        return cast(Issue, self._request("POST", path, json=body))

    def list_activity(
        self, workspace_id: str, issue_id: str, source: str | None = None, limit: int | None = None
    ) -> list[ActivityRead]:
        """An issue's history, newest first, optionally only the changes made through one client."""
        path = f"/api/workspaces/{workspace_id}/issues/{issue_id}/activity"
        params = {"source": source} if source else {}
        return list(self._pages(path, "activity", params, limit))

    def list_subscribers(self, workspace_id: str, issue_id: str) -> SubscribersRead:
        """Everyone following an issue, oldest subscription first."""
        path = f"/api/workspaces/{workspace_id}/issues/{issue_id}/subscribers"
        return cast(SubscribersRead, self._request("GET", path))

    def subscribe(self, workspace_id: str, issue_id: str, user_id: str = "me") -> SubscribersRead:
        """Subscribe someone to an issue, the caller when `user_id` is `me`."""
        path = f"/api/workspaces/{workspace_id}/issues/{issue_id}/subscribers/{user_id}"
        return cast(SubscribersRead, self._request("PUT", path))

    def unsubscribe(self, workspace_id: str, issue_id: str, user_id: str = "me") -> SubscribersRead:
        """Unsubscribe someone from an issue, the caller when `user_id` is `me`."""
        path = f"/api/workspaces/{workspace_id}/issues/{issue_id}/subscribers/{user_id}"
        return cast(SubscribersRead, self._request("DELETE", path))

    def list_triage(
        self, workspace_id: str, team_id: str, snoozed: bool = False, limit: int | None = 50
    ) -> list[Issue]:
        """A team's triage inbox, newest filed first, or only its snoozed issues."""
        path = f"/api/workspaces/{workspace_id}/issues/triage"
        params = {"team_id": team_id, "snoozed": "true" if snoozed else "false"}
        return list(self._pages(path, "issues", params, limit))

    def triage_accept(self, workspace_id: str, issue_id: str, body: TriageAccept) -> Issue:
        """Accept a waiting issue into its team."""
        path = f"/api/workspaces/{workspace_id}/issues/{issue_id}/triage/accept"
        return cast(Issue, self._request("POST", path, json=body))

    def triage_decline(self, workspace_id: str, issue_id: str, body: TriageDecline) -> Issue:
        """Decline a waiting issue to its team's cancelled status."""
        path = f"/api/workspaces/{workspace_id}/issues/{issue_id}/triage/decline"
        return cast(Issue, self._request("POST", path, json=body))

    def triage_duplicate(self, workspace_id: str, issue_id: str, duplicate_of_id: str) -> Issue:
        """Close a waiting issue as a duplicate of another."""
        path = f"/api/workspaces/{workspace_id}/issues/{issue_id}/triage/duplicate"
        return cast(Issue, self._request("POST", path, json={"duplicate_of_id": duplicate_of_id}))

    def triage_snooze(self, workspace_id: str, issue_id: str, body: TriageSnooze) -> Issue:
        """Hide a waiting issue until a moment, or bring it back with `until: None`."""
        path = f"/api/workspaces/{workspace_id}/issues/{issue_id}/triage/snooze"
        return cast(Issue, self._request("POST", path, json=body))

    def update_triage_settings(self, workspace_id: str, team_id: str, body: TriageSettingsUpdate) -> TriageSettingsRead:
        """Turn a team's triage inbox on or off."""
        path = f"/api/workspaces/{workspace_id}/teams/{team_id}/triage-settings"
        return cast(TriageSettingsRead, self._request("PATCH", path, json=body))

    def list_comments(
        self,
        workspace_id: str,
        issue_id: str,
        limit: int | None = None,
        order: Literal["oldest", "newest"] = "oldest",
    ) -> list[CommentRead]:
        """An issue's comments, oldest first, or newest first so a small limit reads the latest.

        Args:
            workspace_id: The workspace the issue lives in.
            issue_id: The issue whose thread is read.
            limit: The most comments to answer, or every one when `None`.
            order: `oldest` first, the default, or `newest` first.

        Returns:
            The comments in the order asked.
        """
        path = f"/api/workspaces/{workspace_id}/issues/{issue_id}/comments"
        return list(self._pages(path, "comments", {"order": order}, limit))

    def create_comment(self, workspace_id: str, issue_id: str, body: CommentCreate) -> CommentRead:
        """Post a comment on an issue."""
        path = f"/api/workspaces/{workspace_id}/issues/{issue_id}/comments"
        return cast(CommentRead, self._request("POST", path, json=body))

    def list_issue_agent_sessions(self, workspace_id: str, issue_id: str) -> list[AgentSessionRead]:
        """Every agent session on an issue, oldest first."""
        path = f"/api/workspaces/{workspace_id}/issues/{issue_id}/agent-sessions"
        return cast(AgentSessionIssueListRead, self._request("GET", path))["items"]

    def list_agent_sessions(
        self, workspace_id: str, params: Mapping[str, str], limit: int | None = None
    ) -> list[AgentSessionRead]:
        """The workspace's agent sessions, most recently updated first, narrowed by `agent_id` or `state`."""
        return list(self._pages(f"/api/workspaces/{workspace_id}/agent-sessions", "items", params, limit))

    def create_agent_session(self, workspace_id: str, issue_id: str, body: AgentSessionCreate) -> AgentSessionRead:
        """Open an agent session on an issue, or answer the one the agent already has open there."""
        path = f"/api/workspaces/{workspace_id}/issues/{issue_id}/agent-sessions"
        return cast(AgentSessionRead, self._request("POST", path, json=body))

    def get_agent_session(self, workspace_id: str, session_id: str) -> AgentSessionRead:
        """One agent session."""
        path = f"/api/workspaces/{workspace_id}/agent-sessions/{quote(session_id)}"
        return cast(AgentSessionRead, self._request("GET", path))

    def update_agent_session(self, workspace_id: str, session_id: str, body: AgentSessionUpdate) -> AgentSessionRead:
        """Replace a session's plan or external links, as its agent."""
        path = f"/api/workspaces/{workspace_id}/agent-sessions/{quote(session_id)}"
        return cast(AgentSessionRead, self._request("PATCH", path, json=body))

    def list_agent_activities(
        self,
        workspace_id: str,
        session_id: str,
        limit: int | None = None,
        order: Literal["oldest", "newest"] = "oldest",
    ) -> list[AgentActivityRead]:
        """A session's activities without the ephemeral ones since replaced.

        Args:
            workspace_id: The workspace the session is in.
            session_id: The session to read.
            limit: The most activities to read, or None for every one.
            order: `oldest` first, or `newest` first to read the latest page.

        Returns:
            The activities in the order asked for.
        """
        path = f"/api/workspaces/{workspace_id}/agent-sessions/{quote(session_id)}/activities"
        return list(self._pages(path, "items", {"order": order}, limit))

    def create_agent_activity(self, workspace_id: str, session_id: str, body: AgentActivityCreate) -> AgentActivityRead:
        """Record one activity in a session."""
        path = f"/api/workspaces/{workspace_id}/agent-sessions/{quote(session_id)}/activities"
        return cast(AgentActivityRead, self._request("POST", path, json=body))

    def get_cycle(self, workspace_id: str, cycle_id: str) -> CycleRead:
        """One cycle by id.

        Args:
            workspace_id: The workspace the cycle is in.
            cycle_id: The cycle's id.

        Returns:
            The cycle.
        """
        return cast(CycleRead, self._request("GET", f"/api/workspaces/{workspace_id}/cycles/{quote(cycle_id)}"))

    def list_cycles(
        self, workspace_id: str, team_id: str, status: str | None = None, limit: int | None = None
    ) -> list[CycleRead]:
        """A team's cycles, optionally narrowed to one status."""
        params: dict[str, Any] = {"team_id": team_id}
        if status:
            params["status"] = status
        return list(self._pages(f"/api/workspaces/{workspace_id}/cycles", "cycles", params, limit))

    def list_projects(
        self,
        workspace_id: str,
        team_id: str | None = None,
        status: str | None = None,
        limit: int | None = None,
        initiative_id: str | None = None,
    ) -> list[ProjectRead]:
        """The workspace's projects, optionally narrowed to a team, a status or an initiative."""
        params: dict[str, Any] = {}
        if team_id:
            params["team_id"] = team_id
        if status:
            params["status"] = status
        if initiative_id:
            params["initiative_id"] = initiative_id
        return list(self._pages(f"/api/workspaces/{workspace_id}/projects", "projects", params, limit))

    def get_project(self, workspace_id: str, project_id: str) -> ProjectRead:
        """One project."""
        return cast(ProjectRead, self._request("GET", f"/api/workspaces/{workspace_id}/projects/{project_id}"))

    def create_project(self, workspace_id: str, body: ProjectCreate) -> ProjectRead:
        """Create a project on the teams the body names."""
        return cast(ProjectRead, self._request("POST", f"/api/workspaces/{workspace_id}/projects", json=body))

    def update_project(self, workspace_id: str, project_id: str, body: ProjectUpdate) -> ProjectRead:
        """Patch a project; only the fields present are changed."""
        path = f"/api/workspaces/{workspace_id}/projects/{project_id}"
        return cast(ProjectRead, self._request("PATCH", path, json=body))

    def list_initiatives(
        self, workspace_id: str, status: str | None = None, limit: int | None = None
    ) -> list[InitiativeRead]:
        """The workspace's initiatives by target date, optionally narrowed to one status."""
        params: dict[str, Any] = {"status": status} if status else {}
        return list(self._pages(f"/api/workspaces/{workspace_id}/initiatives", "initiatives", params, limit))

    def get_initiative(self, workspace_id: str, initiative_id: str) -> InitiativeRead:
        """One initiative, rolled up from its projects."""
        path = f"/api/workspaces/{workspace_id}/initiatives/{initiative_id}"
        return cast(InitiativeRead, self._request("GET", path))

    def create_initiative(self, workspace_id: str, body: InitiativeCreate) -> InitiativeRead:
        """Create an initiative with no projects yet."""
        path = f"/api/workspaces/{workspace_id}/initiatives"
        return cast(InitiativeRead, self._request("POST", path, json=body))

    def update_initiative(self, workspace_id: str, initiative_id: str, body: InitiativeUpdate) -> InitiativeRead:
        """Patch an initiative; only the fields present are changed."""
        path = f"/api/workspaces/{workspace_id}/initiatives/{initiative_id}"
        return cast(InitiativeRead, self._request("PATCH", path, json=body))

    def delete_initiative(self, workspace_id: str, initiative_id: str) -> None:
        """Delete an initiative; its projects stay, outside any initiative."""
        self._request("DELETE", f"/api/workspaces/{workspace_id}/initiatives/{initiative_id}")

    def add_initiative_project(self, workspace_id: str, initiative_id: str, project_id: str) -> ProjectRead:
        """Put a project in an initiative, moving it from any other."""
        path = f"/api/workspaces/{workspace_id}/initiatives/{initiative_id}/projects/{project_id}"
        return cast(ProjectRead, self._request("PUT", path))

    def remove_initiative_project(self, workspace_id: str, initiative_id: str, project_id: str) -> ProjectRead:
        """Take a project out of an initiative."""
        path = f"/api/workspaces/{workspace_id}/initiatives/{initiative_id}/projects/{project_id}"
        return cast(ProjectRead, self._request("DELETE", path))

    def list_initiative_updates(
        self, workspace_id: str, initiative_id: str, limit: int | None = None
    ) -> list[InitiativeUpdateRead]:
        """An initiative's updates, newest first."""
        path = f"/api/workspaces/{workspace_id}/initiatives/{initiative_id}/updates"
        return list(self._pages(path, "updates", {}, limit))

    def create_initiative_update(
        self, workspace_id: str, initiative_id: str, body: InitiativeUpdateCreate
    ) -> InitiativeUpdateRead:
        """Post an update on an initiative, setting its health."""
        path = f"/api/workspaces/{workspace_id}/initiatives/{initiative_id}/updates"
        return cast(InitiativeUpdateRead, self._request("POST", path, json=body))

    def list_documents(self, workspace_id: str, parent_kind: str, parent_id: str) -> list[DocumentSummaryRead]:
        """A project's or an initiative's documents, most recently edited first."""
        path = f"/api/workspaces/{workspace_id}/{parent_kind}s/{parent_id}/documents"
        return cast(DocumentListRead, self._request("GET", path))["documents"]

    def get_document(self, workspace_id: str, document_id: str) -> DocumentRead:
        """One document with its Markdown body."""
        return cast(DocumentRead, self._request("GET", f"/api/workspaces/{workspace_id}/documents/{document_id}"))

    def create_document(
        self, workspace_id: str, parent_kind: str, parent_id: str, body: DocumentCreate
    ) -> DocumentRead:
        """Write a new document under a project or an initiative."""
        path = f"/api/workspaces/{workspace_id}/{parent_kind}s/{parent_id}/documents"
        return cast(DocumentRead, self._request("POST", path, json=body))

    def update_document(self, workspace_id: str, document_id: str, body: DocumentPatch) -> DocumentRead:
        """Rename or rewrite a document; only the fields present are changed."""
        path = f"/api/workspaces/{workspace_id}/documents/{document_id}"
        return cast(DocumentRead, self._request("PATCH", path, json=body))

    def delete_document(self, workspace_id: str, document_id: str) -> None:
        """Delete a document with its version history."""
        self._request("DELETE", f"/api/workspaces/{workspace_id}/documents/{document_id}")

    def get_release_pipeline(self, workspace_id: str, team_id: str) -> ReleasePipelineRead:
        """A team's ordered release stages and the GitHub environments mapped to each."""
        path = f"/api/workspaces/{workspace_id}/teams/{team_id}/release-pipeline"
        return cast(ReleasePipelineRead, self._request("GET", path))

    def set_release_pipeline(self, workspace_id: str, team_id: str, body: ReleasePipelineUpdate) -> ReleasePipelineRead:
        """Replace a team's release stages; team admins only."""
        path = f"/api/workspaces/{workspace_id}/teams/{team_id}/release-pipeline"
        return cast(ReleasePipelineRead, self._request("PUT", path, json=body))

    def backfill_releases(self, workspace_id: str, team_id: str, body: ReleaseBackfill) -> ReleaseBackfillRead:
        """Rebuild one batch of a team's releases from past GitHub deployments; team admins only."""
        path = f"/api/workspaces/{workspace_id}/teams/{team_id}/release-backfill"
        return cast(ReleaseBackfillRead, self._request("POST", path, json=body))

    def list_releases(
        self, workspace_id: str, team_id: str, limit: int | None = None, show_included: bool = False
    ) -> list[ReleaseRead]:
        """A team's releases, newest first, leaving out those a promotion carried unless `show_included`."""
        path = f"/api/workspaces/{workspace_id}/teams/{team_id}/releases"
        params = {"show_included": "true"} if show_included else {}
        return list(self._pages(path, "releases", params, limit))

    def get_release(self, workspace_id: str, team_id: str, release_id: str) -> ReleaseDetailRead:
        """One release with its issues and notes."""
        path = f"/api/workspaces/{workspace_id}/teams/{team_id}/releases/{release_id}"
        return cast(ReleaseDetailRead, self._request("GET", path))

    def create_release(self, workspace_id: str, team_id: str, body: ReleaseCreate) -> ReleaseDetailRead:
        """Record a release; a sha that already has one advances that release instead."""
        path = f"/api/workspaces/{workspace_id}/teams/{team_id}/releases"
        return cast(ReleaseDetailRead, self._request("POST", path, json=body))

    def advance_release(
        self, workspace_id: str, team_id: str, release_id: str, body: ReleaseStageAdvance
    ) -> ReleaseDetailRead:
        """Mark a release as having reached a stage."""
        path = f"/api/workspaces/{workspace_id}/teams/{team_id}/releases/{release_id}/stages"
        return cast(ReleaseDetailRead, self._request("POST", path, json=body))

    def add_release_issues(
        self, workspace_id: str, team_id: str, release_id: str, body: ReleaseIssuesAdd
    ) -> ReleaseDetailRead:
        """Attach issues to a release by key or id."""
        path = f"/api/workspaces/{workspace_id}/teams/{team_id}/releases/{release_id}/issues"
        return cast(ReleaseDetailRead, self._request("POST", path, json=body))


def download(url: str, target: Any) -> int:
    """Stream a presigned link to an open binary file, answering the bytes written.

    A plain request rather than a client method: the link carries its own
    signature, so the bearer token is never sent to the storage host.
    """
    written = 0
    try:
        with httpx.stream("GET", url, timeout=httpx.Timeout(60.0), follow_redirects=False) as response:
            if response.status_code >= 400:
                raise ApiError(response.status_code, "The download link was refused; it may have expired.")
            for chunk in response.iter_bytes():
                target.write(chunk)
                written += len(chunk)
    except httpx.HTTPError as exc:
        raise ApiError(0, f"Could not download the export: {exc}") from exc
    return written
