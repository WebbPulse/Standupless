"""A staging workspace shaped like the largest production workspace, for page-load budgets.

The shape is counts only, taken on 2026-12-11 from the production workspace whose home
page took 18 seconds to load: fifteen teams of the sizes in `TEAM_SIZES` (1,980 issues in
all), the status mix in `STATUS_MIX`, about 400 started issues assigned to the one human
member, sixty projects with four issues each, thirty labels, automatic cycles on every
team, and triage turned on in fourteen teams with about a dozen issues waiting. Every
name and title here is synthetic; nothing is copied from the production workspace.

The workspace is seeded through the product's API only, by the staging e2e suite signed in
as the durable e2e user, and lives under its own slug so no other run sees it or deletes it. `ensure_workspace` is
idempotent: it finds what already exists by slug, team key and project name, and creates
only what is missing, so a second run is a cheap no-op and an interrupted run resumes.

Production holds the same shape under a viewer-only durable e2e user that cannot seed it.
There `find_workspace` reads the workspace and sends no write, and raises when any part of
the shape is missing rather than creating it.
"""

from __future__ import annotations

import csv
import io
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, Protocol

WORKSPACE_SLUG: Final = "e2e-prod-scale"
WORKSPACE_NAME: Final = "Production-scale load fixture"

TEAM_SIZES: Final[tuple[int, ...]] = (360, 328, 326, 306, 127, 91, 83, 70, 63, 57, 54, 40, 37, 32, 6)
STATUS_MIX: Final[tuple[tuple[str, int], ...]] = (
    ("Done", 47),
    ("Backlog", 26),
    ("In Progress", 20),
    ("Cancelled", 5),
    ("Todo", 2),
)
STARTED_STATUS: Final = "In Progress"
LABEL_COUNT: Final = 30
PROJECT_COUNT: Final = 60
ISSUES_PER_PROJECT: Final = 4
TRIAGE_TEAMS: Final = 14
TRIAGE_ISSUES: Final = 12
IMPORT_TIMEOUT_S: Final = 900.0
PAGE_LIMIT: Final = 100


class SeedError(RuntimeError):
    """The seed could not create or find something it needs."""


class Response(Protocol):
    """The parts of an HTTP response the seed reads."""

    @property
    def status_code(self) -> int:
        """The HTTP status."""
        ...

    @property
    def text(self) -> str:
        """The body as text."""
        ...

    def json(self) -> object:
        """The body decoded as JSON."""
        ...


class Client(Protocol):
    """The signed-in API client the seed drives, as the e2e plugin's client provides."""

    def get(self, path: str, /, *, params: Mapping[str, str | int] | None = None) -> Response:
        """Send a GET."""
        ...

    def post(self, path: str, /, *, json: object = None) -> Response:
        """Send a POST with a JSON body."""
        ...

    def patch(self, path: str, /, *, json: object = None) -> Response:
        """Send a PATCH with a JSON body."""
        ...


@dataclass(frozen=True)
class ProdScaleWorkspace:
    """The seeded workspace and what each page's usable-content marker looks for.

    Attributes:
        workspace_id: The workspace's id.
        slug: The workspace's slug, the `/w/:slug` route segment.
        team_keys: Each team's key prefix, largest team first.
        first_title: The title of the first issue in the largest team.
        project_id: The first project's id.
        project_name: The first project's name.
        triage_enabled: Whether the workspace's plan let triage be turned on.
        issue_count: How many issues the shape holds, project and triage issues included.
    """

    workspace_id: str
    slug: str
    team_keys: list[str]
    first_title: str
    project_id: str
    project_name: str
    triage_enabled: bool
    issue_count: int


def team_key(index: int) -> str:
    """The key prefix of the team at `index`: SA, SB and on.

    Args:
        index: The team's position in `TEAM_SIZES`.

    Returns:
        The key prefix.
    """
    return f"S{chr(ord('A') + index)}"


def status_for(index: int) -> str:
    """The status of the issue at `index`, spreading `STATUS_MIX` evenly over every hundred rows.

    Args:
        index: The issue's row number within its team.

    Returns:
        The status name.
    """
    slot = (index * 37) % 100
    for name, weight in STATUS_MIX:
        if slot < weight:
            return name
        slot -= weight
    return STATUS_MIX[-1][0]


def issue_title(key: str, index: int) -> str:
    """The synthetic title of one imported issue.

    Args:
        key: The team's key prefix.
        index: The issue's row number within its team.

    Returns:
        The title.
    """
    return f"Scale {key} issue {index:04d}"


def label_names() -> list[str]:
    """The synthetic label names the import spreads across issues.

    Returns:
        `LABEL_COUNT` names.
    """
    return [f"scale-label-{index:02d}" for index in range(LABEL_COUNT)]


def project_name(index: int) -> str:
    """The synthetic name of the project at `index`.

    Args:
        index: The project's position.

    Returns:
        The name.
    """
    return f"Scale project {index:02d}"


def issue_csv(key: str, count: int, assignee_email: str) -> str:
    """A generic-preset CSV of one team's issues in the production status mix.

    Started issues are assigned to the seeding user, as they are to the one human member
    in production, so the home page's focus spans every team.

    Args:
        key: The team's key prefix.
        count: How many rows to write.
        assignee_email: The seeding user's email.

    Returns:
        The CSV text.
    """
    labels = label_names()
    priorities = ("urgent", "high", "medium", "low", "none")
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["Title", "Description", "Status", "Priority", "Labels", "Assignee Email", "Estimate"])
    for index in range(count):
        status = status_for(index)
        writer.writerow(
            [
                issue_title(key, index),
                f"Synthetic issue {index} for production-scale load measurement.",
                status,
                priorities[index % len(priorities)],
                f"{labels[index % len(labels)]},{labels[(index * 7 + 3) % len(labels)]}",
                assignee_email if status == STARTED_STATUS else "",
                str((index % 5) + 1),
            ]
        )
    return buffer.getvalue()


def total_issue_count(*, triage_enabled: bool) -> int:
    """How many issues the full shape holds.

    Args:
        triage_enabled: Whether the triage issues are part of it.

    Returns:
        The count.
    """
    return sum(TEAM_SIZES) + PROJECT_COUNT * ISSUES_PER_PROJECT + (TRIAGE_ISSUES if triage_enabled else 0)


def _body(response: Response, what: str, *, ok: tuple[int, ...] = (200, 201, 202)) -> dict[str, object]:
    """The JSON object a call answered, raising when the status or the shape is wrong.

    Args:
        response: The response.
        what: What the call did, for the error.
        ok: The statuses that count as success.

    Returns:
        The decoded body.

    Raises:
        SeedError: When the status is not in `ok` or the body is not an object.
    """
    if response.status_code not in ok:
        msg = f"{what} answered {response.status_code}: {response.text[:300]}"
        raise SeedError(msg)
    body = response.json()
    if not isinstance(body, dict):
        msg = f"{what} answered a non-object body"
        raise SeedError(msg)
    return {str(key): value for key, value in body.items()}


def _rows(body: Mapping[str, object], *keys: str) -> list[dict[str, object]]:
    """The list of objects under the first of `keys` present in `body`.

    Args:
        body: A list response.
        keys: Candidate list keys.

    Returns:
        The rows that are objects.
    """
    for key in keys:
        value = body.get(key)
        if isinstance(value, list):
            return [{str(k): v for k, v in row.items()} for row in value if isinstance(row, dict)]
    return []


def _text(row: Mapping[str, object], *keys: str) -> str:
    """The first non-empty string among `keys` in `row`.

    Args:
        row: A resource.
        keys: Candidate field names.

    Returns:
        The value.

    Raises:
        SeedError: When none of the fields holds a string.
    """
    for key in keys:
        value = row.get(key)
        if isinstance(value, str) and value:
            return value
    msg = f"no field among {keys} in {sorted(row)}"
    raise SeedError(msg)


def _workspace(client: Client, slug: str) -> dict[str, object]:
    """The seeded workspace, created when the user has none under `slug`.

    Args:
        client: The signed-in client.
        slug: The workspace's slug.

    Returns:
        The workspace.
    """
    listed = _body(client.get("/api/workspaces"), "listing workspaces")
    for row in _rows(listed, "workspaces"):
        if row.get("slug") == slug:
            return row
    return _body(
        client.post("/api/workspaces", json={"name": WORKSPACE_NAME, "slug": slug}),
        "creating the workspace",
    )


def _existing_teams(client: Client, base: str) -> dict[str, str]:
    """Each team the workspace already holds, id by key prefix.

    Args:
        client: The signed-in client.
        base: The workspace's API path.

    Returns:
        Team ids keyed by key prefix.
    """
    return {
        _text(row, "key_prefix"): _text(row, "id", "team_id")
        for row in _rows(_body(client.get(f"{base}/teams"), "listing teams"), "teams")
    }


def _existing_projects(client: Client, base: str) -> dict[str, str]:
    """Each project the workspace already holds, id by name, read across every page.

    Args:
        client: The signed-in client.
        base: The workspace's API path.

    Returns:
        Project ids keyed by name.
    """
    existing: dict[str, str] = {}
    cursor = ""
    while True:
        params: dict[str, str | int] = {"limit": PAGE_LIMIT}
        if cursor:
            params["cursor"] = cursor
        page = _body(client.get(f"{base}/projects", params=params), "listing projects")
        for row in _rows(page, "projects", "items"):
            existing[_text(row, "name")] = _text(row, "project_id", "id")
        next_cursor = page.get("next_cursor")
        if not isinstance(next_cursor, str) or not next_cursor:
            return existing
        cursor = next_cursor


def _teams(client: Client, base: str) -> dict[str, str]:
    """Each shape team's id by key prefix, creating the missing ones.

    Args:
        client: The signed-in client.
        base: The workspace's API path.

    Returns:
        Team ids keyed by key prefix.
    """
    existing = _existing_teams(client, base)
    for index in range(len(TEAM_SIZES)):
        key = team_key(index)
        if key in existing:
            continue
        created = _body(
            client.post(f"{base}/teams", json={"name": f"Scale team {key}", "key_prefix": key}),
            f"creating team {key}",
        )
        existing[key] = _text(created, "id", "team_id")
    return existing


def _has_issues(client: Client, base: str, team_id: str) -> bool:
    """Whether the team already holds an issue, which marks its import as done.

    Args:
        client: The signed-in client.
        base: The workspace's API path.
        team_id: The team.

    Returns:
        True when at least one issue exists.
    """
    listed = _body(client.get(f"{base}/issues", params={"team_id": team_id, "limit": 1}), "listing issues")
    return bool(_rows(listed, "issues"))


def _import(client: Client, base: str, team_id: str, key: str, count: int, assignee_email: str) -> None:
    """Import one team's issues through the CSV import and wait for it to finish.

    Args:
        client: The signed-in client.
        base: The workspace's API path.
        team_id: The team.
        key: The team's key prefix.
        count: How many issues.
        assignee_email: The seeding user's email.

    Raises:
        SeedError: When the import fails, is cancelled or stalls.
    """
    job = _body(
        client.post(
            f"{base}/imports",
            json={
                "team_id": team_id,
                "preset": "generic",
                "csv": issue_csv(key, count, assignee_email),
                "file_name": f"scale-{key}.csv",
            },
        ),
        f"importing team {key}",
    )
    import_id = _text(job, "import_id", "id")
    deadline = time.monotonic() + IMPORT_TIMEOUT_S
    while time.monotonic() < deadline:
        state = _body(client.get(f"{base}/imports/{import_id}"), "reading the import")
        status = state.get("status")
        if status == "completed":
            return
        if status in ("failed", "cancelled"):
            msg = f"the import of team {key} ended {status}"
            raise SeedError(msg)
        time.sleep(3)
    msg = f"the import of team {key} did not finish within {IMPORT_TIMEOUT_S:.0f} s"
    raise SeedError(msg)


def _projects(client: Client, base: str, team_ids: list[str]) -> dict[str, str]:
    """Each shape project's id by name, creating the missing ones with their issues.

    Projects are spread across the teams in turn, and each new one gets
    `ISSUES_PER_PROJECT` issues in its team.

    Args:
        client: The signed-in client.
        base: The workspace's API path.
        team_ids: The team ids, largest team first.

    Returns:
        Project ids keyed by name.
    """
    existing = _existing_projects(client, base)
    for index in range(PROJECT_COUNT):
        name = project_name(index)
        if name in existing:
            continue
        team_id = team_ids[index % len(team_ids)]
        created = _body(client.post(f"{base}/projects", json={"name": name, "team_ids": [team_id]}), name)
        project_id = _text(created, "project_id", "id")
        existing[name] = project_id
        for issue in range(ISSUES_PER_PROJECT):
            _body(
                client.post(
                    f"{base}/issues",
                    json={"team_id": team_id, "title": f"{name} issue {issue}", "project_id": project_id},
                ),
                f"an issue in {name}",
            )
    return existing


def _enable_cycles(client: Client, base: str, team_ids: list[str]) -> None:
    """Turn automatic two-week cycles on in every team, as production runs them.

    Args:
        client: The signed-in client.
        base: The workspace's API path.
        team_ids: The team ids.
    """
    for team_id in team_ids:
        _body(
            client.patch(f"{base}/teams/{team_id}/cycle-settings", json={"enabled": True, "duration_weeks": 2}),
            "turning cycles on",
        )


def _seed_triage(client: Client, base: str, team_ids: list[str]) -> bool:
    """Turn triage on where the plan allows, and fill the first team's inbox once.

    Triage is a paid feature. A deployed staging workspace has no plan unless an operator
    grants one, so a 403 is the expected answer there and leaves triage off.

    Args:
        client: The signed-in client.
        base: The workspace's API path.
        team_ids: The team ids, largest team first.

    Returns:
        Whether triage is on.
    """
    first = client.patch(f"{base}/teams/{team_ids[0]}/triage-settings", json={"enabled": True})
    if first.status_code == 403:
        return False
    _body(first, "turning triage on")
    for team_id in team_ids[1:TRIAGE_TEAMS]:
        _body(client.patch(f"{base}/teams/{team_id}/triage-settings", json={"enabled": True}), "turning triage on")
    waiting = _body(
        client.get(f"{base}/issues/triage", params={"team_id": team_ids[0], "limit": 1}),
        "listing triage",
    )
    if _rows(waiting, "issues"):
        return True
    for index in range(TRIAGE_ISSUES):
        _body(
            client.post(
                f"{base}/issues",
                json={"team_id": team_ids[0], "title": f"Scale triage issue {index:02d}", "triage": True},
            ),
            "a triage issue",
        )
    return True


def ensure_workspace(client: Client, assignee_email: str, *, slug: str = WORKSPACE_SLUG) -> ProdScaleWorkspace:
    """Find or finish the production-scale workspace, creating only what is missing.

    Args:
        client: A client signed in as the staging durable e2e user.
        assignee_email: That user's email, for the started issues.
        slug: The workspace's slug; only a one-off measurement under another user changes it,
            since slugs are unique across every user.

    Returns:
        The seeded workspace.
    """
    workspace = _workspace(client, slug)
    workspace_id = _text(workspace, "id", "workspace_id")
    base = f"/api/workspaces/{workspace_id}"
    teams = _teams(client, base)
    keys = [team_key(index) for index in range(len(TEAM_SIZES))]
    team_ids = [teams[key] for key in keys]
    for key, team_id, size in zip(keys, team_ids, TEAM_SIZES, strict=True):
        if not _has_issues(client, base, team_id):
            _import(client, base, team_id, key, size, assignee_email)
    _enable_cycles(client, base, team_ids)
    projects = _projects(client, base, team_ids)
    triage_enabled = _seed_triage(client, base, team_ids)
    first_project = project_name(0)
    return ProdScaleWorkspace(
        workspace_id=workspace_id,
        slug=_text(workspace, "slug"),
        team_keys=keys,
        first_title=issue_title(keys[0], 0),
        project_id=projects[first_project],
        project_name=first_project,
        triage_enabled=triage_enabled,
        issue_count=total_issue_count(triage_enabled=triage_enabled),
    )


def _triage_is_on(client: Client, base: str, team_id: str) -> bool:
    """Whether triage is on in a team, read without changing it.

    Args:
        client: The signed-in client.
        base: The workspace's API path.
        team_id: The team.

    Returns:
        The team's triage setting, or False when the plan refuses triage with a 403.
    """
    response = client.get(f"{base}/teams/{team_id}/triage-settings")
    if response.status_code == 403:
        return False
    return _body(response, "reading triage settings").get("enabled") is True


def find_workspace(client: Client, *, slug: str = WORKSPACE_SLUG) -> ProdScaleWorkspace:
    """Read the production-scale workspace without sending a single write.

    A signed-in read-only run uses this in place of `ensure_workspace`, because its user is
    a viewer that cannot seed and its client refuses every write.

    Args:
        client: A client signed in as a member of the workspace.
        slug: The workspace's slug.

    Returns:
        The workspace.

    Raises:
        SeedError: When the workspace, one of its teams, or its first project is missing.
    """
    listed = _body(client.get("/api/workspaces"), "listing workspaces")
    workspace = next((row for row in _rows(listed, "workspaces") if row.get("slug") == slug), None)
    if workspace is None:
        msg = f"no workspace with slug {slug} is visible to this user; seed it as its owner first"
        raise SeedError(msg)
    workspace_id = _text(workspace, "id", "workspace_id")
    base = f"/api/workspaces/{workspace_id}"
    teams = _existing_teams(client, base)
    keys = [team_key(index) for index in range(len(TEAM_SIZES))]
    missing = [key for key in keys if key not in teams]
    if missing:
        msg = f"the workspace {slug} is missing teams {', '.join(missing)}; seed it as its owner first"
        raise SeedError(msg)
    first_project = project_name(0)
    projects = _existing_projects(client, base)
    if first_project not in projects:
        msg = f"the workspace {slug} has no project named {first_project}; seed it as its owner first"
        raise SeedError(msg)
    triage_enabled = _triage_is_on(client, base, teams[keys[0]])
    return ProdScaleWorkspace(
        workspace_id=workspace_id,
        slug=_text(workspace, "slug"),
        team_keys=keys,
        first_title=issue_title(keys[0], 0),
        project_id=projects[first_project],
        project_name=first_project,
        triage_enabled=triage_enabled,
        issue_count=total_issue_count(triage_enabled=triage_enabled),
    )
