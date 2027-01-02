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
import time
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

import pytest
from webbpulse.e2e.browser import sign_in
from webbpulse.e2e.gate import GateCookies

if TYPE_CHECKING:
    from playwright._impl._api_structures import SetCookieParam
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

PERSON_FILTERS: Final = ("assignee_id", "creator_id", "subscriber_id")
"""The filters that each name the caller as one person whose issues are listed."""

LISTED_TIMEOUT_SECONDS: Final = 30.0
"""How long the indexes behind a person's lists may take to hold every new issue."""

LISTED_POLL_SECONDS: Final = 0.5
"""How long to wait between two reads of a list that is still missing issues."""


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


def _wait_until_listed(api: Any, base: str, person: str, issue_ids: frozenset[str]) -> None:
    """Wait until one of the caller's lists holds every filed issue.

    A person's list is read from an index that can trail the writes. The wait reads
    the list ungrouped, so a fault in the grouped read still fails the tests, and any
    answer but a 200 fails at once.

    Args:
        api: The signed-in API client.
        base: The workspace's API path.
        person: The filter that names the caller.
        issue_ids: Every issue the list should hold.
    """
    deadline = time.monotonic() + LISTED_TIMEOUT_SECONDS
    while True:
        response = api.get(f"{base}/issues", params={person: "me", "limit": len(issue_ids)})
        assert response.status_code == 200, response.text[:400]
        missing = issue_ids - {str(row["id"]) for row in response.json()["issues"]}
        if not missing:
            return
        if time.monotonic() >= deadline:
            pytest.fail(f"the {person} list still missed {len(missing)} issues after {LISTED_TIMEOUT_SECONDS:.0f}s")
        time.sleep(LISTED_POLL_SECONDS)


@pytest.fixture(scope="module")
def two_team_workspace(
    api: Any, e2e_env: Any, schedule_workspace_deletion: Callable[[str], None]
) -> Iterator[TwoTeamWorkspace]:
    """A workspace with issues in two teams and two statuses, all filed by and assigned to the caller.

    The teams take turns, so neither the order of filing nor the team puts the
    rows in group order by chance. The tests start once every list holds them all.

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
        for person in PERSON_FILTERS:
            _wait_until_listed(api, base, person, frozenset(issue.issue_id for issue in issues))
        yield TwoTeamWorkspace(workspace_id=workspace_id, slug=str(workspace["slug"]), issues=tuple(issues))
    finally:
        schedule_workspace_deletion(workspace_id)


@pytest.mark.parametrize("person", PERSON_FILTERS)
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


def _gate_cookie_params(gate_cookies: GateCookies) -> list[SetCookieParam]:
    """The staging web gate cookies, typed as the parameters `BrowserContext.add_cookies` takes.

    Args:
        gate_cookies: The gate cookies the plugin minted.

    Returns:
        One cookie parameter per gate cookie, scoped to the gate's domain and the root path.
    """
    params: list[SetCookieParam] = []
    for cookie in gate_cookies.as_playwright_cookies():
        param: SetCookieParam = {
            "name": str(cookie["name"]),
            "value": str(cookie["value"]),
            "domain": str(cookie["domain"]),
            "path": str(cookie["path"]),
            "expires": float(cookie["expires"]),
            "httpOnly": True,
            "secure": True,
            "sameSite": "Lax",
        }
        params.append(param)
    return params


def test_my_issues_grouped_by_status_shows_rows_from_both_teams(
    browser: Browser,
    e2e_env: Any,
    gate_cookies: GateCookies | None,
    login_form: Any,
    credentials: Any,
    two_team_workspace: TwoTeamWorkspace,
) -> None:
    """My issues draws one group per status, holding both teams' issues.

    Args:
        browser: The run's browser.
        e2e_env: The run's environment.
        gate_cookies: The staging web gate cookies, or None where there is no gate.
        login_form: The product's login form locators.
        credentials: The run user's credentials.
        two_team_workspace: The seeded workspace.
    """
    context = browser.new_context(base_url=e2e_env.web_base_url, service_workers="block")
    context.set_default_timeout(e2e_env.browser_timeout_ms)
    if gate_cookies is not None:
        context.add_cookies(_gate_cookie_params(gate_cookies))
    try:
        page = context.new_page()
        sign_in(page, login_form, e2e_env, credentials)
        page.goto(f"/w/{two_team_workspace.slug}/issues?group=status")
        for issue in two_team_workspace.issues:
            group = page.locator(f'section[aria-label="{issue.group}"]')
            group.locator(f'li[data-row-id="{issue.issue_id}"]').wait_for(state="visible")
    finally:
        context.close()
