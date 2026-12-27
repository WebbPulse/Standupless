"""Finds the power-user workspace `seed.job` writes, for the page-load budgets.

The workspace is written straight to DynamoDB by `python -m webbpulse.seed --profile
seed.job:JOB` before the staging suites run, owned by the durable e2e user. This module
only reads it through the API; it never creates anything. The constants mirror
`seed.profile.PROFILE`, which `tests/common/test_seed.py` holds them to.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, Protocol

WORKSPACE_SLUG: Final = "seed-power-user"
"""The seeded workspace's slug."""

HUGE_TEAM_KEY: Final = "XSTUP"
"""The huge team's key prefix: the widest parent, deepest chain and deepest thread live here."""

HUGE_PROJECT_NAME: Final = "XSTUP project 000"
"""The largest project, which holds the pathological issue count."""

ISSUE_COUNT: Final = 34_600
"""How many issues the profile seeds."""

PAGE_LIMIT: Final = 100
"""The page size for listing projects."""


@dataclass(frozen=True)
class WorkspaceShape:
    """Where a seeded workspace keeps what the page cases open.

    Attributes:
        slug: The workspace's slug.
        anchor_team_key: The team whose first issue the list and detail pages open.
        project_name: The project the project page opens.
        issue_count: How many issues the workspace holds in total.
    """

    slug: str
    anchor_team_key: str
    project_name: str
    issue_count: int


POWER_USER_SHAPE: Final = WorkspaceShape(
    slug=WORKSPACE_SLUG, anchor_team_key=HUGE_TEAM_KEY, project_name=HUGE_PROJECT_NAME, issue_count=ISSUE_COUNT
)
"""The power-user workspace `seed.job` writes on staging."""

PRODUCTION_FIXTURE_SHAPE: Final = WorkspaceShape(
    slug="e2e-prod-scale", anchor_team_key="SA", project_name="Scale project 00", issue_count=2_220
)
"""The fixture `scripts/seed_prod_scale_fixture.py` writes in production, which a read-only viewer reads."""


class SeededWorkspaceMissing(RuntimeError):
    """The seeded workspace, or a part of it the pages need, is not there."""


class Response(Protocol):
    """The parts of an HTTP response the lookup reads."""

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
    """The signed-in API client, as the e2e plugin's client provides."""

    def get(self, path: str, /, *, params: Mapping[str, str | int] | None = None) -> Response:
        """Send a GET."""
        ...


@dataclass(frozen=True)
class SeededWorkspace:
    """What the seed wrote and what each page's marker looks for.

    Attributes:
        workspace_id: The workspace's id.
        slug: The workspace's slug, the `/w/:slug` route segment.
        team_keys: Each team's key prefix, the huge team first.
        first_titles: The title of the first issue in the huge team, keyed by its key prefix.
        detail_key: The key of the issue the detail page opens: the widest parent.
        detail_title: That issue's title.
        project_id: The project the project page opens: the largest one.
        project_name: That project's name.
        issue_count: How many issues the seed wrote in total.
    """

    workspace_id: str
    slug: str
    team_keys: list[str]
    first_titles: dict[str, str]
    detail_key: str
    detail_title: str
    project_id: str
    project_name: str
    issue_count: int


def _body(response: Response, what: str) -> dict[str, object]:
    """The JSON object a call answered, raising when the status or the shape is wrong.

    Args:
        response: The response.
        what: What the call did, for the error.

    Returns:
        The decoded body.

    Raises:
        SeededWorkspaceMissing: When the status is not 200 or the body is not an object.
    """
    if response.status_code != 200:
        msg = f"{what} answered {response.status_code}: {response.text[:300]}"
        raise SeededWorkspaceMissing(msg)
    body = response.json()
    if not isinstance(body, dict):
        msg = f"{what} answered a non-object body"
        raise SeededWorkspaceMissing(msg)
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
        SeededWorkspaceMissing: When none of the fields holds a string.
    """
    for key in keys:
        value = row.get(key)
        if isinstance(value, str) and value:
            return value
    msg = f"no field among {keys} in {sorted(row)}"
    raise SeededWorkspaceMissing(msg)


def _project_id(client: Client, base: str, name: str) -> str:
    """The id of the project named `name`, paging until it turns up.

    Args:
        client: The signed-in client.
        base: The workspace's API path.
        name: The project's name.

    Returns:
        The project's id.

    Raises:
        SeededWorkspaceMissing: When no project has that name.
    """
    cursor = ""
    while True:
        params: dict[str, str | int] = {"limit": PAGE_LIMIT}
        if cursor:
            params["cursor"] = cursor
        page = _body(client.get(f"{base}/projects", params=params), "listing projects")
        for row in _rows(page, "projects", "items"):
            if row.get("name") == name:
                return _text(row, "project_id", "id")
        next_cursor = page.get("next_cursor")
        if not isinstance(next_cursor, str) or not next_cursor:
            msg = f"no project named {name!r}; run the seed first"
            raise SeededWorkspaceMissing(msg)
        cursor = next_cursor


def find_seeded_workspace(client: Client, *, shape: WorkspaceShape = POWER_USER_SHAPE) -> SeededWorkspace:
    """The seeded workspace in the shape the page cases read, read without a single write.

    Args:
        client: A client signed in as the workspace's owner, or as a viewer of it.
        shape: Which seeded workspace to read and where its pages' targets live.

    Returns:
        The workspace.

    Raises:
        SeededWorkspaceMissing: When the workspace, the anchor team or its first issue is missing.
    """
    slug = shape.slug
    anchor = shape.anchor_team_key
    listed = _body(client.get("/api/workspaces"), "listing workspaces")
    workspace = next((row for row in _rows(listed, "workspaces") if row.get("slug") == slug), None)
    if workspace is None:
        msg = f"the e2e user has no workspace {slug!r}; run the seed first"
        raise SeededWorkspaceMissing(msg)
    workspace_id = _text(workspace, "id", "workspace_id")
    base = f"/api/workspaces/{workspace_id}"
    teams = {
        _text(row, "key_prefix"): _text(row, "id", "team_id")
        for row in _rows(_body(client.get(f"{base}/teams"), "listing teams"), "teams")
    }
    if anchor not in teams:
        msg = f"workspace {slug!r} has no team {anchor}; run the seed first"
        raise SeededWorkspaceMissing(msg)
    issues = _rows(
        _body(
            client.get(f"{base}/issues", params={"team_id": teams[anchor], "limit": 1, "sort": "key_asc"}),
            "listing the anchor team's issues",
        ),
        "issues",
    )
    if not issues:
        msg = f"team {anchor} has no issues; run the seed first"
        raise SeededWorkspaceMissing(msg)
    first_title = _text(issues[0], "title")
    return SeededWorkspace(
        workspace_id=workspace_id,
        slug=slug,
        team_keys=[anchor, *sorted(key for key in teams if key != anchor)],
        first_titles={anchor: first_title},
        detail_key=_text(issues[0], "key"),
        detail_title=first_title,
        project_id=_project_id(client, base, shape.project_name),
        project_name=shape.project_name,
        issue_count=shape.issue_count,
    )
