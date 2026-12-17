"""The issue view's properties panel, rendered in a real browser against the deployed backend.

STUP-1133: release #1246 published the production frontend before the backend that serves
its new `/workspaces/{id}/teams/config` read. That read answered 404, so the panel had no
statuses or people to resolve the issue's ids against, and every issue showed the "Status"
placeholder and an "Unknown" assignee. Every API case still passed, because each one reads
the backend alone, and no browser case opened an issue.

This case opens a seeded issue whose status and assignee are both set, and requires the
panel to name them. The seed is deterministic and the wait is bounded by the browser
timeout, so a pass means the frontend and the backend it was deployed against agree.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

import pytest
from webbpulse.e2e.browser import sign_in
from webbpulse.e2e.gate import GateCookies
from webbpulse.e2e.xdist import worker_id

if TYPE_CHECKING:
    from playwright._impl._api_structures import SetCookieParam
    from playwright.sync_api import Browser, BrowserContext, Locator, Page

pytestmark = [pytest.mark.e2e_writes]

TEAM_KEY: Final = "PP"
"""The key prefix of the team the seeded issue is filed in."""

SEEDED_CATEGORY: Final = "started"
"""The category of the status the issue is moved to, so it is never the team's default."""

STATUS_PLACEHOLDER: Final = "Status"
"""What the status picker shows when it cannot resolve the issue's status id."""

UNKNOWN_PERSON: Final = "Unknown"
"""What the assignee picker shows when it cannot resolve the issue's assignee id."""

NAMES_SCRIPT: Final = """
(panel) => Array.from(panel.querySelectorAll('button[aria-label]'))
  .map((button) => button.getAttribute('aria-label'))
"""
"""Every labelled button in the panel, read for the failure message when a property never resolves."""


@dataclass(frozen=True)
class SeededIssue:
    """What the seed created for the properties case.

    Attributes:
        slug: The workspace's slug, the `/w/:slug` route segment.
        key: The issue's key, the `/issues/:key` route segment.
        status_name: The name of the status the issue was filed in.
        assignee_labels: Every label the panel may show for the assignee: full name, display name, email.
    """

    slug: str
    key: str
    status_name: str
    assignee_labels: frozenset[str]


def _created(response: Any, what: str) -> dict[str, Any]:
    """The JSON body of a create or read call, failing the run with the status when it did not succeed.

    Args:
        response: The httpx response.
        what: What was being created or read, for the failure message.

    Returns:
        The decoded body.
    """
    if response.status_code not in (200, 201, 202):
        pytest.fail(f"seeding {what} answered {response.status_code}: {response.text[:300]}")
    body = response.json()
    if not isinstance(body, dict):
        pytest.fail(f"seeding {what} answered a non-object body")
    return dict(body)


def _identifier(body: dict[str, Any], *names: str) -> str:
    """The first of `names` present in `body`, as a string.

    Args:
        body: A created resource.
        names: Candidate identifier keys, most specific first.

    Returns:
        The identifier.
    """
    for name in names:
        value = body.get(name)
        if isinstance(value, str) and value:
            return value
    pytest.fail(f"no identifier among {names} in keys {sorted(body)}")


def _started_status(statuses: dict[str, Any]) -> dict[str, Any]:
    """The first status in the started category from a team's status list.

    Args:
        statuses: The body the team statuses route answered.

    Returns:
        The status, with at least `id` and `name`.
    """
    raw = statuses.get("statuses", statuses.get("items", []))
    if isinstance(raw, list):
        for status in raw:
            if isinstance(status, dict) and status.get("category") == SEEDED_CATEGORY:
                return dict(status)
    pytest.fail(f"the seeded team has no {SEEDED_CATEGORY} status to file the issue in")


def _person_labels(profile: dict[str, Any]) -> frozenset[str]:
    """Every non-empty name the panel may render for a person, whichever the viewer prefers.

    Args:
        profile: The body `GET /api/users/me` answered.

    Returns:
        The person's full name, display name and email, as present.
    """
    candidates = (profile.get("full_name"), profile.get("display_name"), profile.get("email"))
    return frozenset(value.strip() for value in candidates if isinstance(value, str) and value.strip())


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


@pytest.fixture(scope="module")
def seeded_issue(
    api: Any,
    e2e_env: Any,
    request: pytest.FixtureRequest,
    schedule_workspace_deletion: Callable[[str], None],
) -> Iterator[SeededIssue]:
    """A workspace holding one issue filed in a started status and assigned to the run's user.

    Args:
        api: The signed-in API client.
        e2e_env: The run's environment.
        request: The pytest request, for the worker id.
        schedule_workspace_deletion: Schedules the workspace's deletion at teardown.

    Yields:
        The seeded issue.
    """
    profile = _created(api.get("/api/users/me"), "the run user's profile")
    user_id = _identifier(profile, "id", "user_id")
    worker = worker_id(request.config)
    prefix = e2e_env.resource_prefix if worker == "master" else f"{e2e_env.resource_prefix}{worker}-"
    name = f"{prefix}props{int(time.time()) % 1_000_000}"
    slug = name.replace("_", "-")[-40:].strip("-")
    workspace = _created(api.post("/api/workspaces", json={"name": name, "slug": slug}), "workspace")
    workspace_id = _identifier(workspace, "id", "workspace_id")
    base = f"/api/workspaces/{workspace_id}"
    try:
        team = _created(api.post(f"{base}/teams", json={"name": f"{prefix}props", "key_prefix": TEAM_KEY}), "team")
        team_id = _identifier(team, "id", "team_id")
        status = _started_status(_created(api.get(f"{base}/teams/{team_id}/statuses"), "the team's statuses"))
        issue = _created(
            api.post(
                f"{base}/issues",
                json={
                    "team_id": team_id,
                    "title": "Properties panel check",
                    "status_id": _identifier(status, "id", "status_id"),
                    "assignee_id": user_id,
                },
            ),
            "issue",
        )
        yield SeededIssue(
            slug=str(workspace.get("slug") or slug),
            key=str(issue["key"]),
            status_name=str(status["name"]),
            assignee_labels=_person_labels(profile),
        )
    finally:
        schedule_workspace_deletion(workspace_id)


@pytest.fixture(scope="module")
def desktop_context(
    browser: Browser,
    e2e_env: Any,
    gate_cookies: GateCookies | None,
    login_form: Any,
    credentials: Any,
    seeded_issue: SeededIssue,
) -> Iterator[BrowserContext]:
    """A desktop browser context, signed in once as the run's user.

    Args:
        browser: The run's browser.
        e2e_env: The run's environment.
        gate_cookies: The staging web gate cookies, or None where there is no gate.
        login_form: The product's login form locators.
        credentials: The run user's credentials.
        seeded_issue: The seeded issue, requested so it exists before sign-in.

    Yields:
        The signed-in context.
    """
    del seeded_issue
    context = browser.new_context(base_url=e2e_env.web_base_url, viewport={"width": 1440, "height": 900})
    context.set_default_timeout(e2e_env.browser_timeout_ms)
    if gate_cookies is not None:
        context.add_cookies(_gate_cookie_params(gate_cookies))
    page = context.new_page()
    sign_in(page, login_form, e2e_env, credentials)
    page.close()
    try:
        yield context
    finally:
        context.close()


@pytest.fixture
def desktop_page(desktop_context: BrowserContext) -> Iterator[Page]:
    """A fresh page in the signed-in desktop context.

    Args:
        desktop_context: The signed-in context.

    Yields:
        The page.
    """
    page = desktop_context.new_page()
    try:
        yield page
    finally:
        page.close()


def _wait_for_property(panel: Locator, field: str, expected: frozenset[str], timeout_ms: float) -> None:
    """Wait until the panel's picker for `field` names one of `expected`, failing with what it showed.

    Args:
        panel: The properties panel.
        field: The picker's field, which leads its accessible name as `Field: value`.
        expected: The values the picker may name.
        timeout_ms: How long to wait, in milliseconds.
    """
    deadline = time.monotonic() + timeout_ms / 1000
    wanted = {f"{field}: {value}" for value in expected}
    shown: list[str] = []
    while True:
        names = panel.evaluate(NAMES_SCRIPT)
        shown = [name for name in names if isinstance(name, str) and name.startswith(f"{field}: ")]
        if any(name in wanted for name in shown):
            return
        if time.monotonic() >= deadline:
            break
        panel.page.wait_for_timeout(250)
    pytest.fail(
        f"the properties panel shows {shown or 'no ' + field + ' picker'}, not {sorted(wanted)}. "
        "A placeholder here means the frontend could not resolve the issue's ids against the "
        "team configuration it read, which is what a frontend deployed ahead of its backend shows."
    )


def test_the_issue_view_names_its_status_and_assignee(
    desktop_page: Page, seeded_issue: SeededIssue, e2e_env: Any
) -> None:
    """STUP-1133: the panel names the issue's status and assignee, never the placeholder or "Unknown".

    Args:
        desktop_page: The signed-in page.
        seeded_issue: The seeded issue.
        e2e_env: The run's environment, for the browser timeout.
    """
    assert seeded_issue.status_name != STATUS_PLACEHOLDER, "the seeded status shares the placeholder's name"
    assert UNKNOWN_PERSON not in seeded_issue.assignee_labels, "the run user is named like the unknown placeholder"
    assert seeded_issue.assignee_labels, "the run user's profile has no name or email to render"

    desktop_page.goto(f"/w/{seeded_issue.slug}/issues/{seeded_issue.key}")
    panel = desktop_page.get_by_role("complementary", name="Properties")
    panel.wait_for(state="visible")

    timeout_ms = float(e2e_env.browser_timeout_ms)
    _wait_for_property(panel, "Status", frozenset({seeded_issue.status_name}), timeout_ms)
    _wait_for_property(panel, "Assignee", seeded_issue.assignee_labels, timeout_ms)

    status = panel.get_by_role("button", name=f"Status: {STATUS_PLACEHOLDER}", exact=True)
    assignee = panel.get_by_role("button", name=f"Assignee: {UNKNOWN_PERSON}", exact=True)
    assert status.count() == 0, "the status picker still shows the placeholder beside the resolved status"
    assert assignee.count() == 0, "the assignee picker still shows an unknown person beside the resolved one"
