"""Turning what people type into the ids the API wants.

Nobody remembers a team id. Commands accept a team's key prefix or name, a status's
name or category, a label's name, `me`, an email, `current` for the active cycle, and
a project's name, and this module looks each one up once per invocation.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from standupless_cli._generated.models import (
    CycleRead,
    InitiativeRead,
    LabelRead,
    MemberRead,
    ProjectRead,
    StatusRead,
    TeamRead,
    WorkspaceRead,
)
from standupless_cli.client import ApiError, Issue, StanduplessClient
from standupless_cli.config import Settings

STATUS_CATEGORIES = ("backlog", "unstarted", "started", "completed", "cancelled")
CATEGORY_ALIASES = {"canceled": "cancelled", "todo": "unstarted", "in_progress": "started", "done": "completed"}
OPEN_CATEGORIES = ("backlog", "unstarted", "started")
TRIAGE_STATUS_ID = "triage"
TRIAGE_STATUS_NAME = "Triage"
ID_LENGTH = 26
MISSING_ID_STATUSES = (400, 404, 422)


class ResolveError(Exception):
    """A name matched nothing, or matched more than one thing where one was needed."""


def _norm(value: str) -> str:
    """Case and surrounding space never change which thing a name means."""
    return value.strip().casefold()


def looks_like_id(value: str) -> bool:
    """Whether a reference has the shape of a server id, so a direct read is worth trying first.

    Args:
        value: What was typed.

    Returns:
        True for a 26 character alphanumeric reference, the shape of every project and initiative id.
    """
    return len(value) == ID_LENGTH and value.isalnum()


def shown_status_id(issue: Mapping[str, Any]) -> str:
    """The status id an issue shows under: the synthetic triage one while it waits in triage."""
    return TRIAGE_STATUS_ID if issue.get("in_triage") else str(issue["status_id"])


def _label_matches(ref: str, label: LabelRead, labels: Iterable[LabelRead]) -> bool:
    """Whether a reference names a label by id, by name or by its `Group/Label` path."""
    if ref == label["id"] or _norm(ref) == _norm(label["name"]):
        return True
    parent_id = label.get("parent_id")
    group = next((row for row in labels if row["id"] == parent_id), None) if parent_id else None
    return group is not None and _norm(ref) == _norm(f"{group['name']}/{label['name']}")


def category_of(value: str) -> str | None:
    """The status category a word names, accepting common spellings, or None."""
    lowered = _norm(value).replace(" ", "_").replace("-", "_")
    lowered = CATEGORY_ALIASES.get(lowered, lowered)
    return lowered if lowered in STATUS_CATEGORIES else None


def key_prefix_of(issue_key: str) -> str:
    """`ENG` from `ENG-12`, rejecting anything that is not a key."""
    prefix, sep, number = issue_key.rpartition("-")
    if not sep or not prefix or not number.isdigit():
        raise ResolveError(f"{issue_key!r} is not an issue key such as ENG-12.")
    return prefix


class Context:
    """One invocation's view of a workspace, caching every lookup it makes."""

    def __init__(self, settings: Settings, client: StanduplessClient):
        self.settings = settings
        self.client = client
        self._workspace: WorkspaceRead | None = None
        self._teams: list[TeamRead] | None = None
        self._statuses: dict[str, list[StatusRead]] = {}
        self._labels: dict[str, list[LabelRead]] = {}
        self._members: list[MemberRead] | None = None
        self._projects: list[ProjectRead] | None = None
        self._initiatives: list[InitiativeRead] | None = None
        self._project_reads: dict[str, ProjectRead] = {}
        self._initiative_reads: dict[str, InitiativeRead] = {}
        self._cycle_reads: dict[str, CycleRead | None] = {}
        self._me: str | None = settings.host.get("user_id")

    def bound_workspace(self) -> WorkspaceRead:
        """The workspace this key works in.

        The server lists only a personal key's bound workspace, so one row is the
        answer. A server from before that change lists all of the key's user's
        workspaces, so with several to choose from, the one whose teams answer is
        the one the key belongs to.

        Returns:
            The workspace the key is bound to.

        Raises:
            ResolveError: When the key can read none of the listed workspaces.
        """
        workspaces = self.client.list_workspaces()
        if len(workspaces) == 1:
            return workspaces[0]
        for workspace in workspaces:
            try:
                self.client.list_teams(workspace["id"])
            except ApiError as exc:
                if exc.status in (403, 404):
                    continue
                raise
            return workspace
        raise ResolveError("This key cannot read any of your workspaces. Check its scopes include teams:read.")

    def use_workspace(self, workspace: WorkspaceRead) -> None:
        """Pin the workspace, once login has found the one the key is bound to."""
        self._workspace = workspace

    @property
    def workspace(self) -> WorkspaceRead:
        """The workspace named by `--workspace`, the env or config, else the key's own.

        A slug the workspace retired still matches it, so a config written before
        a slug change keeps working.
        """
        if self._workspace is None:
            wanted = self.settings.workspace
            if not wanted:
                self._workspace = self.bound_workspace()
            else:
                matches = [
                    ws
                    for ws in self.client.list_workspaces()
                    if wanted in (ws["id"], ws["slug"])
                    or _norm(ws["name"]) == _norm(wanted)
                    or wanted in (ws.get("retired_slugs") or [])
                ]
                if not matches:
                    raise ResolveError(f"No workspace matches {wanted!r}.")
                self._workspace = matches[0]
        return self._workspace

    @property
    def workspace_id(self) -> str:
        """The workspace id every path is built on."""
        return self.workspace["id"]

    def teams(self) -> list[TeamRead]:
        """The workspace's teams, fetched once."""
        if self._teams is None:
            self._teams = self.client.list_teams(self.workspace_id)
        return self._teams

    def team(self, ref: str) -> TeamRead:
        """A team by id, key prefix (current or retired) or name."""
        wanted = _norm(ref)
        for team in self.teams():
            prefixes = [team["key_prefix"], *team.get("retired_key_prefixes", [])]
            if ref == team["id"] or wanted in (_norm(p) for p in prefixes) or wanted == _norm(team["name"]):
                return team
        known = ", ".join(t["key_prefix"] for t in self.teams()) or "none"
        raise ResolveError(f"No team matches {ref!r}. Teams: {known}.")

    def team_for_key(self, issue_key: str) -> TeamRead:
        """The team an issue key belongs to, by its prefix."""
        return self.team(key_prefix_of(issue_key))

    def scoped_teams(self, team_ref: str | None) -> list[TeamRead]:
        """One named team, or every team when none is named."""
        return [self.team(team_ref)] if team_ref else self.teams()

    def statuses(self, team_id: str) -> list[StatusRead]:
        """A team's statuses in board order, fetched once."""
        if team_id not in self._statuses:
            found = self.client.list_statuses(self.workspace_id, team_id)
            self._statuses[team_id] = sorted(found, key=lambda status: status["position"])
        return self._statuses[team_id]

    def status_names(self, team_id: str) -> dict[str, str]:
        """Status id to name for a team, for rendering, with the synthetic triage status."""
        names = {status["id"]: status["name"] for status in self.statuses(team_id)}
        return {TRIAGE_STATUS_ID: TRIAGE_STATUS_NAME, **names}

    def status_id(self, team_id: str, ref: str) -> str:
        """One status in one team, by id, name or category (the first in board order), or the triage status."""
        if _norm(ref) == TRIAGE_STATUS_ID:
            return TRIAGE_STATUS_ID
        statuses = self.statuses(team_id)
        for status in statuses:
            if ref == status["id"] or _norm(ref) == _norm(status["name"]):
                return status["id"]
        category = category_of(ref)
        if category:
            for status in statuses:
                if status["category"] == category:
                    return status["id"]
        names = ", ".join(status["name"] for status in statuses)
        raise ResolveError(f"No status matches {ref!r}. Statuses: {names}.")

    def status_filter(self, teams: Iterable[TeamRead], refs: Iterable[str]) -> tuple[list[str], list[str]]:
        """Split status refs into status ids and categories; a status's own name wins over a category word."""
        categories: list[str] = []
        ids: list[str] = []
        teams = list(teams)
        for ref in refs:
            if _norm(ref) == TRIAGE_STATUS_ID:
                ids.append(TRIAGE_STATUS_ID)
                continue
            matched = [
                status["id"]
                for team in teams
                for status in self.statuses(team["id"])
                if ref == status["id"] or _norm(ref) == _norm(status["name"])
            ]
            category = category_of(ref)
            if matched:
                ids.extend(matched)
            elif category:
                categories.append(category)
            else:
                raise ResolveError(f"No status matches {ref!r}.")
        return categories, ids

    def labels(self, team_id: str) -> list[LabelRead]:
        """A team's labels, fetched once."""
        if team_id not in self._labels:
            self._labels[team_id] = self.client.list_labels(self.workspace_id, team_id)
        return self._labels[team_id]

    def label_ids(self, teams: Iterable[TeamRead], refs: Iterable[str]) -> list[str]:
        """Label ids by id, `Group/Label` path or name, across the given teams; a group never matches."""
        ids: list[str] = []
        teams = list(teams)
        for ref in refs:
            if _norm(ref) == TRIAGE_STATUS_ID:
                ids.append(TRIAGE_STATUS_ID)
                continue
            matched = [
                label["id"]
                for team in teams
                for label in self.labels(team["id"])
                if not label.get("is_group") and _label_matches(ref, label, self.labels(team["id"]))
            ]
            if not matched:
                raise ResolveError(f"No label matches {ref!r}.")
            ids.extend(matched)
        return ids

    def members(self) -> list[MemberRead]:
        """The workspace's members, fetched once."""
        if self._members is None:
            self._members = self.client.list_members(self.workspace_id)
        return self._members

    def member_names(self) -> dict[str, str]:
        """User id to display name, for rendering; empty when the list is not readable."""
        try:
            return {member["user_id"]: member["display_name"] or member["email"] for member in self.members()}
        except ApiError:
            return {}

    def user_filter(self, ref: str) -> str:
        """A user for a list filter, where the server itself understands `me` and `none`."""
        if _norm(ref) in ("me", "none"):
            return _norm(ref)
        return self.user_id(ref)

    def user_id(self, ref: str) -> str:
        """A concrete user id from `me`, an id, an email or a display name."""
        if _norm(ref) == "me":
            return self.my_user_id()
        for member in self.members():
            if ref == member["user_id"] or _norm(ref) in (_norm(member["email"]), _norm(member["display_name"])):
                return member["user_id"]
        raise ResolveError(f"No workspace member matches {ref!r}.")

    def my_user_id(self) -> str:
        """The key's user id, from config or from `/api/users/me`.

        A workspace key acts as the workspace rather than as a person, so the server
        refuses it with `WORKSPACE_KEY_HAS_NO_USER` and `me` names nobody.
        """
        if self._me:
            return self._me
        try:
            self._me = self.client.get_me()["id"]
        except ApiError as error:
            if error.error_code == "WORKSPACE_KEY_HAS_NO_USER":
                raise ResolveError("A workspace key acts as the workspace, so `me` names nobody.") from error
            raise
        return self._me

    def cycles(self, team_id: str, status: str | None = None) -> list[CycleRead]:
        """A team's cycles, optionally one status only."""
        return self.client.list_cycles(self.workspace_id, team_id, status=status)

    def current_cycle(self, team_id: str) -> CycleRead | None:
        """A team's active cycle, if it has one."""
        active = self.cycles(team_id, status="active")
        return active[0] if active else None

    def cycle_ids(self, teams: Iterable[TeamRead], ref: str) -> list[str]:
        """Cycle ids for `current`, `none`, an id or a name, across the given teams."""
        if _norm(ref) == "none":
            return ["none"]
        team_list = list(teams)
        if _norm(ref) != "current" and looks_like_id(ref):
            found = self.read_cycle(ref)
            if found is not None and any(team["id"] == found["team_id"] for team in team_list):
                return [found["cycle_id"]]
        ids: list[str] = []
        for team in team_list:
            if _norm(ref) == "current":
                cycle = self.current_cycle(team["id"])
                if cycle:
                    ids.append(cycle["cycle_id"])
                continue
            ids.extend(
                cycle["cycle_id"]
                for cycle in self.cycles(team["id"])
                if ref == cycle["cycle_id"] or _norm(ref) == _norm(cycle["name"])
            )
        if not ids:
            raise ResolveError(f"No cycle matches {ref!r}.")
        return ids

    def read_cycle(self, cycle_id: str) -> CycleRead | None:
        """One cycle by id in a single request, or None when the server has no such cycle.

        Args:
            cycle_id: The id to read.

        Returns:
            The cycle, or None when the id names nothing.

        Raises:
            ApiError: When the read fails for any reason other than a missing cycle.
        """
        if cycle_id not in self._cycle_reads:
            try:
                self._cycle_reads[cycle_id] = self.client.get_cycle(self.workspace_id, cycle_id)
            except ApiError as error:
                if error.status in MISSING_ID_STATUSES:
                    self._cycle_reads[cycle_id] = None
                else:
                    raise
        return self._cycle_reads[cycle_id]

    def cycle_id(self, team_id: str, ref: str) -> str:
        """One cycle in one team, for setting on an issue."""
        return self.cycle_ids([self.team(team_id)], ref)[0]

    def projects(self) -> list[ProjectRead]:
        """The workspace's projects, fetched once."""
        if self._projects is None:
            self._projects = self.client.list_projects(self.workspace_id)
        return self._projects

    def project(self, ref: str) -> ProjectRead:
        """A project by id or name, reading it directly when the reference looks like an id.

        Args:
            ref: The project's id or name.

        Returns:
            The project.

        Raises:
            ResolveError: When no project has that id or name.
        """
        if self._projects is None and looks_like_id(ref):
            found = self._read_project(ref)
            if found is not None:
                return found
        for project in self.projects():
            if ref == project["project_id"] or _norm(ref) == _norm(project["name"]):
                return project
        raise ResolveError(f"No project matches {ref!r}.")

    def project_detail(self, ref: str) -> ProjectRead:
        """A project's full record, reusing the direct read the lookup already made.

        Args:
            ref: The project's id or name.

        Returns:
            The project as its own endpoint answers it.

        Raises:
            ResolveError: When no project has that id or name.
        """
        project_id = self.project(ref)["project_id"]
        return self._project_reads.get(project_id) or self.client.get_project(self.workspace_id, project_id)

    def project_name(self, project_id: str) -> str:
        """A project's name for display, or its id when it cannot be read.

        Args:
            project_id: The project's id.

        Returns:
            The project's name, or the id itself.
        """
        if self._projects is not None:
            listed = next((p for p in self._projects if p["project_id"] == project_id), None)
            return listed["name"] if listed else project_id
        found = self._read_project(project_id)
        return found["name"] if found else project_id

    def _read_project(self, project_id: str) -> ProjectRead | None:
        """One project by id in a single request, or None when the server has no such project.

        Args:
            project_id: The id to read.

        Returns:
            The project, or None when the id names nothing.

        Raises:
            ApiError: When the read fails for any reason other than a missing project.
        """
        if project_id not in self._project_reads:
            try:
                self._project_reads[project_id] = self.client.get_project(self.workspace_id, project_id)
            except ApiError as error:
                if error.status in MISSING_ID_STATUSES:
                    return None
                raise
        return self._project_reads[project_id]

    def project_filter(self, ref: str) -> str:
        """A project for a list filter, where `none` means issues outside any project."""
        return "none" if _norm(ref) == "none" else self.project(ref)["project_id"]

    def initiatives(self) -> list[InitiativeRead]:
        """The workspace's initiatives, fetched once."""
        if self._initiatives is None:
            self._initiatives = self.client.list_initiatives(self.workspace_id)
        return self._initiatives

    def initiative(self, ref: str) -> InitiativeRead:
        """An initiative by id or name, reading it directly when the reference looks like an id.

        Args:
            ref: The initiative's id or name.

        Returns:
            The initiative.

        Raises:
            ResolveError: When no initiative has that id or name.
        """
        if self._initiatives is None and looks_like_id(ref):
            found = self._read_initiative(ref)
            if found is not None:
                return found
        for initiative in self.initiatives():
            if ref == initiative["initiative_id"] or _norm(ref) == _norm(initiative["name"]):
                return initiative
        raise ResolveError(f"No initiative matches {ref!r}.")

    def initiative_detail(self, ref: str) -> InitiativeRead:
        """An initiative's full record, reusing the direct read the lookup already made.

        Args:
            ref: The initiative's id or name.

        Returns:
            The initiative as its own endpoint answers it.

        Raises:
            ResolveError: When no initiative has that id or name.
        """
        initiative_id = self.initiative(ref)["initiative_id"]
        cached = self._initiative_reads.get(initiative_id)
        return cached or self.client.get_initiative(self.workspace_id, initiative_id)

    def _read_initiative(self, initiative_id: str) -> InitiativeRead | None:
        """One initiative by id in a single request, or None when the server has no such initiative.

        Args:
            initiative_id: The id to read.

        Returns:
            The initiative, or None when the id names nothing.

        Raises:
            ApiError: When the read fails for any reason other than a missing initiative.
        """
        if initiative_id not in self._initiative_reads:
            try:
                self._initiative_reads[initiative_id] = self.client.get_initiative(self.workspace_id, initiative_id)
            except ApiError as error:
                if error.status in MISSING_ID_STATUSES:
                    return None
                raise
        return self._initiative_reads[initiative_id]

    def issue(self, issue_key: str) -> Issue:
        """One issue by key, uppercased so `eng-12` works too."""
        key_prefix_of(issue_key)
        return self.client.get_issue_by_key(self.workspace_id, issue_key.upper())

    def team_by_id(self, team_id: str) -> TeamRead | None:
        """A team from the cached list by id."""
        return next((team for team in self.teams() if team["id"] == team_id), None)

    def issue_url(self, issue_key: str) -> str:
        """The issue's page in the web app."""
        return f"{self.settings.web_url}/w/{self.workspace['slug']}/issues/{issue_key.upper()}"

    def team_url(self, key_prefix: str) -> str:
        """The web page of one team."""
        return f"{self.settings.web_url}/w/{self.workspace['slug']}/team/{key_prefix}"

    def project_url(self, project_id: str) -> str:
        """The project's page in the web app."""
        return f"{self.settings.web_url}/w/{self.workspace['slug']}/projects/{project_id}"

    def initiative_url(self, initiative_id: str) -> str:
        """The initiative's page in the web app."""
        return f"{self.settings.web_url}/w/{self.workspace['slug']}/initiatives/{initiative_id}"

    def document_url(self, document_id: str) -> str:
        """The document's page in the web app."""
        return f"{self.settings.web_url}/w/{self.workspace['slug']}/documents/{document_id}"

    def release_url(self, team: TeamRead, release_id: str) -> str:
        """The release's page in the web app, under its team."""
        slug = self.workspace["slug"]
        return f"{self.settings.web_url}/w/{slug}/team/{team['key_prefix']}/releases/{release_id}"

    def release_id(self, team: TeamRead, ref: str) -> str:
        """A release id from its id or its name among the team's newest releases."""
        releases = self.client.list_releases(self.workspace_id, team["id"], limit=100, show_included=True)
        for release in releases:
            if release["release_id"] == ref:
                return ref
        wanted = _norm(ref)
        matches = [release for release in releases if _norm(release["name"]) == wanted]
        if len(matches) == 1:
            return matches[0]["release_id"]
        if matches:
            raise ResolveError(f"More than one release in {team['key_prefix']} is named {ref!r}; use its id.")
        if len(ref) == 26 and ref.isalnum():
            return ref
        raise ResolveError(f"No release named {ref!r} in {team['key_prefix']}.")


def compact(body: dict[str, Any]) -> dict[str, Any]:
    """Drop the keys a command left unset, so a patch touches only what was asked."""
    return {key: value for key, value in body.items() if value is not None}
