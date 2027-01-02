"""One person's issues grouped by status, when they span more than one team.

My issues reads the workspace's issue list with `totals_by=status` and no team, and
the server orders the rows by status group across every team the person can see. The
unit tests hold that order in process. This module proves it against the running
stack: the read answers, pages without a gap or a repeat, and the page draws rows
from both teams.

Two teams fit the Free plan, so the cases run on every stage that accepts writes.
"""

from __future__ import annotations

import secrets
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

import pytest
from webbpulse.e2e.browser import sign_in

if TYPE_CHECKING:
    from playwright.sync_api import Browser

pytestmark = [pytest.mark.e2e_writes]

TEAM_KEYS: Final = ("SGA", "SGB")
"""The key prefixes of the two teams the issues are split between."""

GROUPS: Final = ("Todo", "In Progress")
"""The statuses the issues are in, in the order their groups are drawn."""

ISSUES_PER_TEAM_AND_GROUP: Final = 2
"""How many issues each team files in each status."""

PAGE_SIZE: Final = 3
"""Fewer rows than one group holds, so a page ends inside a group and another spans two."""

MAX_PAGES: Final = 10
"""More pages than the list takes, so a cursor that never ends fails."""


@dataclass(frozen=True)
class FiledIssue:
    """One issue the workspace holds.

    Attributes:
        issue_id: The issue's id.
        team_id: The team it is in.
        status_id: The status it is in.
        group: That status's name.
    """

    issue_id: str
    team_id: str
    status_id: str
    group: str


@dataclass(frozen=True)
class TwoTeamWorkspace:
    """A workspace whose issues span two teams and two statuses.

    Attributes:
        workspace_id: The workspace's id.
        slug: The workspace's slug.
        issues: Every issue it holds.
    """

    workspace_id: str
    slug: str
    issues: tuple[FiledIssue, ...]


def _created(response: Any, what: str) -> dict[str, Any]:
    """The created resource's body, failing with the status when the create did not take.

    Args:
        response: The create's response.
        what: What was created, for the failure.

    Returns:
        The body.
    """
    if response.status_code not in (200, 201):
        pytest.fail(f"creating the {what} answered {response.status_code}: {response.text[:400]}")
    return dict(response.json())


def _status_ids(api: Any, base: str, team_id: str) -> dict[str, str]:
    """One team's status ids by name.

    Args:
        api: The signed-in API client.
        base: The workspace's API path.
        team_id: The team.

    Returns:
        Each status's id under its name.
    """
    listed = api.get(f"{base}/teams/{team_id}/statuses")
    assert listed.status_code == 200, listed.text[:400]
    body = listed.json()
    rows = body if isinstance(body, list) else body.get("statuses", body.get("items", []))
    return {str(row["name"]): str(row["id"]) for row in rows}


@pytest.fixture(scope="module")
def two_team_workspace(
    api: Any, e2e_env: Any, schedule_workspace_deletion: Callable[[str], None]
) -> Iterator[TwoTeamWorkspace]:
    """A workspace with issues in two teams and two statuses, all filed by and assigned to the caller.

    The teams take turns, so neither the order of filing nor the team puts the
    rows in group order by chance.

    Args:
        api: The signed-in API client.
        e2e_env: The run's environment.
        schedule_workspace_deletion: Schedules the workspace's deletion at teardown.

    Yields:
        The seeded workspace.
    """
    slug = f"{e2e_env.resource_prefix}groups-{secrets.token_hex(4)}".replace("_", "-")[-40:].strip("-")
    workspace = _created(api.post("/api/workspaces", json={"name": slug, "slug": slug}), "workspace")
    workspace_id = str(workspace["id"])
    base = f"/api/workspaces/{workspace_id}"
    try:
        teams: dict[str, dict[str, str]] = {}
        for key in TEAM_KEYS:
            team = _created(api.post(f"{base}/teams", json={"name": f"Groups {key}", "key_prefix": key}), "team")
            team_id = str(team["id"])
            teams[team_id] = _status_ids(api, base, team_id)
        issues: list[FiledIssue] = []
        for number in range(ISSUES_PER_TEAM_AND_GROUP):
            for group in reversed(GROUPS):
                for team_id, status_ids in teams.items():
                    body = {
                        "team_id": team_id,
                        "title": f"{group} {number}",
                        "status_id": status_ids[group],
                        "assignee_id": "me",
                    }
                    issue = _created(api.post(f"{base}/issues", json=body), "issue")
                    issues.append(FiledIssue(str(issue["id"]), team_id, status_ids[group], group))
        yield TwoTeamWorkspace(workspace_id=workspace_id, slug=str(workspace["slug"]), issues=tuple(issues))
    finally:
        schedule_workspace_deletion(workspace_id)


@pytest.mark.parametrize("person", ["assignee_id", "creator_id", "subscriber_id"])
def test_a_persons_list_pages_by_status_group_across_teams(
    api: Any, two_team_workspace: TwoTeamWorkspace, person: str
) -> None:
    """Every issue is read once, in group order, with exact counts on the first page.

    Args:
        api: The signed-in API client.
        two_team_workspace: The seeded workspace.
        person: The filter that names the caller.
    """
    path = f"/api/workspaces/{two_team_workspace.workspace_id}/issues"
    params: dict[str, str | int] = {person: "me", "totals_by": "status", "limit": PAGE_SIZE}
    pages: list[dict[str, Any]] = []
    for _ in range(MAX_PAGES):
        response = api.get(path, params=params)
        assert response.status_code == 200, response.text[:400]
        pages.append(response.json())
        cursor = pages[-1]["next_cursor"]
        if cursor is None:
            break
        params["cursor"] = cursor
    else:
        pytest.fail(f"the list had not ended after {MAX_PAGES} pages")

    filed = {issue.issue_id: issue for issue in two_team_workspace.issues}
    read = [str(row["id"]) for page in pages for row in page["issues"]]
    assert Counter(read) == Counter(filed.keys())
    groups = [filed[issue_id].group for issue_id in read]
    assert groups == sorted(groups, key=GROUPS.index)
    for group in GROUPS:
        assert {filed[issue_id].team_id for issue_id in read if filed[issue_id].group == group} == {
            issue.team_id for issue in two_team_workspace.issues
        }

    assert pages[0]["total"] == len(filed)
    assert pages[0]["total_is_lower_bound"] is False
    counts = {status_id: count for status_id, count in pages[0]["status_totals"].items() if count}
    assert counts == Counter(issue.status_id for issue in two_team_workspace.issues)


def test_my_issues_grouped_by_status_shows_rows_from_both_teams(
    browser: Browser, e2e_env: Any, login_form: Any, credentials: Any, two_team_workspace: TwoTeamWorkspace
) -> None:
    """My issues draws one group per status, holding both teams' issues.

    Args:
        browser: The run's browser.
        e2e_env: The run's environment.
        login_form: The product's login form locators.
        credentials: The run user's credentials.
        two_team_workspace: The seeded workspace.
    """
    context = browser.new_context(base_url=e2e_env.web_base_url, service_workers="block")
    context.set_default_timeout(e2e_env.browser_timeout_ms)
    try:
        page = context.new_page()
        sign_in(page, login_form, e2e_env, credentials)
        page.goto(f"/w/{two_team_workspace.slug}/issues?group=status")
        for issue in two_team_workspace.issues:
            group = page.locator(f'section[aria-label="{issue.group}"]')
            group.locator(f'li[data-row-id="{issue.issue_id}"]').wait_for(state="visible")
    finally:
        context.close()
