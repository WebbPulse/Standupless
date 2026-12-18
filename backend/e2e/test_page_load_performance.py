"""Page-load measurements for the main Standupless pages, recorded for the shared page-budget gate.

Each case signs in through the real login form and opens one page cold through the
`page_budget` fixture from `webbpulse.e2e.page_budget`, which throttles the browser to the
fixed `slow4g` profile, waits for the page's usable-content marker, and appends one JSON line
per load to `PERF_RESULTS_PATH` with its ready time, LCP, request count and waterfall depth.

The shared e2e workflow holds the medians to `page-budget.json`: only `max_ready_ms` and
`max_lcp_ms` gate, request count and depth are reported only. The production-scale cases
carry the gated page names; the small seeded workspace records each page once as
`seeded_<page>`, which has no entry and so is report-only.

The browser is Playwright's bundled Chrome for Testing in new headless mode (channel
`chromium`), never the headless shell, so a local run and CI measure the same build of
the same browser. The seeded workspace's size is set by `PERF_TEAMS`,
`PERF_ISSUES_PER_TEAM`, `PERF_LABELS`, `PERF_PROJECTS` and `PERF_PROJECT_ISSUES`.
"""

from __future__ import annotations

import csv
import io
import os
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import pytest
from page_budget_expectation import unrecorded_budget_reason
from perf_trace import capture_page_trace, should_trace, trace_paths
from prod_scale import WORKSPACE_SLUG, ensure_workspace, find_workspace, issue_title
from read_only_session import guard_if_read_only
from webbpulse.e2e import Credentials, E2EEnvironment
from webbpulse.e2e.browser import sign_in
from webbpulse.e2e.client import E2EClient
from webbpulse.e2e.gate import GateCookies
from webbpulse.e2e.identity import login
from webbpulse.e2e.page_budget import PageBudgetHarness, find_budget_file
from webbpulse.e2e.xdist import worker_id

pytestmark = [pytest.mark.e2e_writes]

PINNED_BROWSER_VERSION: Final = "153.0.8010.12"
"""The Chrome for Testing build Playwright 1.63.0 bundles, which the budgets were measured on.

Playwright is pinned in the e2e dependency group and locked in `uv.lock`, and each
Playwright release bundles exactly one Chrome for Testing build, so CI and a local run
launch the same browser. A Playwright bump fails here until the budgets are re-measured
on the new build and this constant moves with them.
"""

IMPORT_TIMEOUT_S: Final = 600.0
"""How long one CSV import may take before the seed fails."""


@pytest.fixture(scope="module", autouse=True)
def budget_is_recorded() -> None:
    """Fail every page-load case when a run that enforces the budget would record nothing.

    Raises:
        pytest.fail.Exception: When `unrecorded_budget_reason` names a missing budget file or
            results path.
    """
    reason = unrecorded_budget_reason(os.environ, find_budget_file(Path(__file__).resolve().parent))
    if reason is not None:
        pytest.fail(f"Page-load budget: {reason}.")


def _env_int(name: str, default: int) -> int:
    """An integer environment setting, or `default` when unset or empty.

    Args:
        name: The environment variable.
        default: The value when the variable is unset.

    Returns:
        The parsed integer.
    """
    raw = os.environ.get(name, "").strip()
    return int(raw) if raw else default


@dataclass(frozen=True)
class SeededWorkspace:
    """What the seed created and what each page's marker looks for.

    Attributes:
        workspace_id: The workspace's id.
        slug: The workspace's slug, the `/w/:slug` route segment.
        team_keys: Each team's key prefix, first team first.
        first_titles: The title of a seeded issue in each team, keyed by key prefix.
        detail_key: The key of the issue the detail page opens.
        detail_title: That issue's title.
        project_id: The project the project page opens.
        project_name: That project's name.
        issue_count: How many issues the seed created in total.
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


def _created(response: Any, what: str) -> dict[str, Any]:
    """The JSON body of a create call, failing the run with the status when it did not succeed.

    Args:
        response: The httpx response.
        what: What was being created, for the failure message.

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


def _issue_csv(team_key: str, count: int, labels: list[str], assignee_email: str) -> tuple[str, str]:
    """A generic-preset CSV of `count` issues and the title of its first row.

    Every third issue is assigned to the run's user and in progress, so the home page has a
    focus list that spans every team, and
    each row carries two labels so the label set is large.

    Args:
        team_key: The team's key prefix, used in the titles.
        count: How many rows to write.
        labels: The label names to spread across rows.
        assignee_email: The run user's email.

    Returns:
        The CSV text and the first row's title.
    """
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["Title", "Description", "Status", "Priority", "Labels", "Assignee Email", "Estimate"])
    priorities = ["urgent", "high", "medium", "low", "none"]
    for index in range(count):
        writer.writerow(
            [
                f"Perf {team_key} issue {index:04d}",
                f"Seeded issue {index} for page-load measurement.",
                "In Progress" if index % 3 == 0 else "Backlog",
                priorities[index % len(priorities)],
                f"{labels[index % len(labels)]},{labels[(index * 7 + 3) % len(labels)]}",
                assignee_email if index % 3 == 0 else "",
                str((index % 5) + 1),
            ]
        )
    return buffer.getvalue(), f"Perf {team_key} issue 0000"


def _await_import(api: Any, workspace_id: str, import_id: str) -> None:
    """Wait for one CSV import to finish, failing the run if it fails or stalls.

    Args:
        api: The signed-in API client.
        workspace_id: The workspace.
        import_id: The import job.
    """
    deadline = time.monotonic() + IMPORT_TIMEOUT_S
    while time.monotonic() < deadline:
        job = api.get(f"/api/workspaces/{workspace_id}/imports/{import_id}").json()
        status = job.get("status")
        if status == "completed":
            return
        if status in ("failed", "cancelled"):
            pytest.fail(f"the seed import ended {status}: {str(job.get('error'))[:200]}")
        time.sleep(3)
    pytest.fail(f"the seed import did not finish within {IMPORT_TIMEOUT_S:.0f} s")


@pytest.fixture(scope="module")
def seeded_workspace(
    api: Any,
    e2e_env: Any,
    credentials: Any,
    request: pytest.FixtureRequest,
    schedule_workspace_deletion: Callable[[str], None],
) -> Iterator[SeededWorkspace]:
    """A workspace large enough that per-entity loading shows up in the numbers.

    Built through the product's own routes: teams and projects one by one, issues per team
    through the CSV import (which also creates the labels), and project issues
    through the issue route. The workspace is scheduled for deletion afterwards, which the
    hourly sweep purges once the grace period runs out.

    Args:
        api: The signed-in API client.
        e2e_env: The run's environment.
        credentials: The run user's credentials, for the assignee column.
        request: The pytest request, for the worker id.
        schedule_workspace_deletion: Schedules the workspace's deletion at teardown.

    Yields:
        The seeded workspace.
    """
    worker = worker_id(request.config)
    prefix = e2e_env.resource_prefix if worker == "master" else f"{e2e_env.resource_prefix}{worker}-"
    teams = _env_int("PERF_TEAMS", 5)
    per_team = _env_int("PERF_ISSUES_PER_TEAM", 60)
    label_count = _env_int("PERF_LABELS", 24)
    project_count = _env_int("PERF_PROJECTS", 10)
    project_issues = _env_int("PERF_PROJECT_ISSUES", 20)

    name = f"{prefix}perf{int(time.time()) % 1_000_000}"
    slug = name.replace("_", "-")[-40:].strip("-")
    workspace = _created(api.post("/api/workspaces", json={"name": name, "slug": slug}), "workspace")
    workspace_id = _identifier(workspace, "id", "workspace_id")
    base = f"/api/workspaces/{workspace_id}"
    try:
        labels = [f"perf-label-{index:02d}" for index in range(label_count)]
        team_ids: list[str] = []
        team_keys: list[str] = []
        first_titles: dict[str, str] = {}
        for index in range(teams):
            key = f"P{chr(ord('A') + index)}"
            team = _created(api.post(f"{base}/teams", json={"name": f"{prefix}perf {key}", "key_prefix": key}), "team")
            team_ids.append(_identifier(team, "id", "team_id"))
            team_keys.append(key)
        for team_id, key in zip(team_ids, team_keys, strict=True):
            text, first = _issue_csv(key, per_team, labels, credentials.email)
            job = _created(
                api.post(
                    f"{base}/imports",
                    json={"team_id": team_id, "preset": "generic", "csv": text, "file_name": f"perf-{key}.csv"},
                ),
                "import",
            )
            _await_import(api, workspace_id, _identifier(job, "import_id"))
            first_titles[key] = first

        project_ids: list[str] = []
        for index in range(project_count):
            project = _created(
                api.post(f"{base}/projects", json={"name": f"Perf project {index:02d}", "team_ids": [team_ids[0]]}),
                "project",
            )
            project_ids.append(_identifier(project, "project_id", "id"))
        for index in range(project_issues):
            _created(
                api.post(
                    f"{base}/issues",
                    json={
                        "team_id": team_ids[0],
                        "title": f"Perf project issue {index:03d}",
                        "project_id": project_ids[0],
                    },
                ),
                "project issue",
            )
        listed = api.get(f"{base}/issues", params={"team_id": team_ids[0], "limit": 1, "sort": "key_asc"})
        rows = listed.json().get("issues", []) if listed.status_code == 200 else []
        if not rows:
            pytest.fail(f"listing the seeded issues answered {listed.status_code} with no rows")
        detail_key = str(rows[0]["key"])
        detail_title = str(rows[0]["title"])
        yield SeededWorkspace(
            workspace_id=workspace_id,
            slug=str(workspace.get("slug") or slug),
            team_keys=team_keys,
            first_titles=first_titles,
            detail_key=detail_key,
            detail_title=detail_title,
            project_id=project_ids[0],
            project_name="Perf project 00",
            issue_count=teams * per_team + project_issues,
        )
    finally:
        schedule_workspace_deletion(workspace_id)


@pytest.fixture(scope="module")
def cft_browser(playwright: Any) -> Iterator[Any]:
    """Playwright's bundled Chrome for Testing in new headless mode.

    Args:
        playwright: The run's Playwright driver.

    Yields:
        The launched browser.
    """
    instance = playwright.chromium.launch(channel="chromium", headless=True)
    try:
        yield instance
    finally:
        instance.close()


@pytest.fixture(scope="module")
def signed_in_context(
    cft_browser: Any,
    e2e_env: Any,
    gate_cookies: GateCookies | None,
    login_form: Any,
    credentials: Any,
    seeded_workspace: SeededWorkspace,
) -> Iterator[Any]:
    """One browser context signed in as the run user, shared by every page case.

    Signing in once keeps the measured navigations free of the login flow. Each case
    still opens a fresh page with a full navigation, so the app boots with an empty
    in-memory query cache every time.

    Args:
        cft_browser: The Chrome for Testing browser.
        e2e_env: The run's environment.
        gate_cookies: The staging web gate cookies, or None where there is no gate.
        login_form: The product's login form locators.
        credentials: The run user's credentials.
        seeded_workspace: The workspace, requested so it exists before sign-in.

    Yields:
        The signed-in context.
    """
    del seeded_workspace
    context = cft_browser.new_context(base_url=e2e_env.web_base_url, viewport={"width": 1440, "height": 900})
    if gate_cookies is not None:
        context.add_cookies(gate_cookies.as_playwright_cookies())
    page = context.new_page()
    sign_in(page, login_form, e2e_env, credentials)
    page.close()
    try:
        yield context
    finally:
        context.close()


@dataclass(frozen=True)
class PageCase:
    """One page to measure.

    Attributes:
        name: The page's name in the report.
        path: Builds the route from the seeded workspace.
        marker: Builds the text whose appearance means the page is usable.
    """

    name: str
    path: Callable[[SeededWorkspace], str]
    marker: Callable[[SeededWorkspace], str]


PAGES: Final = (
    PageCase("home", lambda ws: f"/w/{ws.slug}", lambda ws: "Your focus"),
    PageCase(
        "issue_list",
        lambda ws: f"/w/{ws.slug}/team/{ws.team_keys[0]}",
        lambda ws: ws.first_titles[ws.team_keys[0]],
    ),
    PageCase("issue_detail", lambda ws: f"/w/{ws.slug}/issues/{ws.detail_key}", lambda ws: ws.detail_title),
    PageCase(
        "board",
        lambda ws: f"/w/{ws.slug}/team/{ws.team_keys[0]}/board",
        lambda ws: ws.first_titles[ws.team_keys[0]],
    ),
    PageCase("project", lambda ws: f"/w/{ws.slug}/projects/{ws.project_id}", lambda ws: ws.project_name),
    PageCase(
        "triage", lambda ws: f"/w/{ws.slug}/team/{ws.team_keys[0]}/triage", lambda ws: "Nothing waiting for triage."
    ),
)


@pytest.mark.parametrize("case", PAGES, ids=[case.name for case in PAGES])
def test_page_load_is_measured(
    case: PageCase,
    signed_in_context: Any,
    seeded_workspace: SeededWorkspace,
    page_budget: PageBudgetHarness,
) -> None:
    """Each main page reaches usable content in the seeded workspace, and one load of it is reported.

    The load is recorded as `seeded_<page>`, which has no entry in `page-budget.json`, so its
    timings, request count and depth are trend data and never fail the run.

    Args:
        case: The page to open.
        signed_in_context: The signed-in browser context.
        seeded_workspace: The seeded workspace.
        page_budget: The shared page-load harness.
    """
    version = signed_in_context.browser.version
    assert version == PINNED_BROWSER_VERSION, (
        f"the budget was measured on Chrome for Testing {PINNED_BROWSER_VERSION}, but this run launched "
        f"{version}; re-measure the budgets on the new build and move PINNED_BROWSER_VERSION with them"
    )
    page_budget.record(
        signed_in_context,
        case.path(seeded_workspace),
        case.marker(seeded_workspace),
        name=f"seeded_{case.name}",
        runs=1,
        extra=_workspace_size(seeded_workspace),
    )


def _workspace_size(workspace: SeededWorkspace) -> dict[str, object]:
    """The workspace's size, as extra fields for each result line.

    Args:
        workspace: The measured workspace.

    Returns:
        Its issue and team counts.
    """
    return {"workspace_issue_count": workspace.issue_count, "teams": len(workspace.team_keys)}


PROD_SCALE_PAGES: Final = tuple(case for case in PAGES if case.name != "triage")
"""Every budgeted page but triage, which needs a paid plan the staging fixture does not have."""


def prod_scale_seeded(
    client: E2EClient, assignee_email: str, *, slug: str = WORKSPACE_SLUG, read_only: bool = False
) -> SeededWorkspace:
    """The production-scale workspace in the shape the page cases read, seeding what is missing.

    Args:
        client: A client signed in as the workspace's owner, or as a viewer when `read_only`.
        assignee_email: The owner's email, for the started issues.
        slug: The workspace's slug.
        read_only: Read the workspace without seeding anything, as a signed-in read-only
            production run must.

    Returns:
        The workspace.
    """
    seeded = find_workspace(client, slug=slug) if read_only else ensure_workspace(client, assignee_email, slug=slug)
    first_team = seeded.team_keys[0]
    teams = client.get(f"/api/workspaces/{seeded.workspace_id}/teams").json().get("teams", [])
    team_id = next(str(team["id"]) for team in teams if team.get("key_prefix") == first_team)
    listed = client.get(
        f"/api/workspaces/{seeded.workspace_id}/issues", params={"team_id": team_id, "limit": 1, "sort": "key_asc"}
    )
    rows = listed.json().get("issues", []) if listed.status_code == 200 else []
    if not rows:
        pytest.fail(f"listing the production-scale issues answered {listed.status_code} with no rows")
    return SeededWorkspace(
        workspace_id=seeded.workspace_id,
        slug=seeded.slug,
        team_keys=seeded.team_keys,
        first_titles={key: issue_title(key, 0) for key in seeded.team_keys},
        detail_key=str(rows[0]["key"]),
        detail_title=str(rows[0]["title"]),
        project_id=seeded.project_id,
        project_name=seeded.project_name,
        issue_count=seeded.issue_count,
    )


@pytest.fixture(scope="module")
def prod_scale_credentials(e2e_env: E2EEnvironment) -> Credentials:
    """The durable e2e user, who owns the production-scale workspace.

    Args:
        e2e_env: The run's environment.

    Returns:
        The durable user's credentials.
    """
    if e2e_env.is_local or not e2e_env.user_password:
        pytest.skip("the production-scale workspace belongs to the deployed staging durable e2e user")
    return Credentials(email=e2e_env.user_email, password=e2e_env.user_password)


@pytest.fixture(scope="module")
def prod_scale_workspace(
    anon: E2EClient, e2e_env: E2EEnvironment, prod_scale_credentials: Credentials
) -> SeededWorkspace:
    """The production-scale workspace, signed in as the durable e2e user through the API.

    On a signed-in read-only run the session's client refuses every write and the workspace
    is only read, never seeded.

    Args:
        anon: The anonymous client, which the login signs in.
        e2e_env: The run's environment.
        prod_scale_credentials: The durable e2e user.

    Returns:
        The workspace.
    """
    read_only = e2e_env.signs_in_read_only
    client = login(anon, prod_scale_credentials.email, prod_scale_credentials.password, read_only=read_only).client
    return prod_scale_seeded(client, prod_scale_credentials.email, read_only=read_only)


@pytest.fixture(scope="module")
def prod_scale_context(
    cft_browser: Any,
    e2e_env: E2EEnvironment,
    gate_cookies: GateCookies | None,
    login_form: Any,
    prod_scale_credentials: Credentials,
    prod_scale_workspace: SeededWorkspace,
) -> Iterator[Any]:
    """One browser context signed in as the durable e2e user, shared by the production-scale cases.

    On a signed-in read-only run the context routes the API through `ReadOnlyRouteGuard`
    before it signs in, so the page can read and never write.

    Args:
        cft_browser: The Chrome for Testing browser.
        e2e_env: The run's environment.
        gate_cookies: The staging web gate cookies, or None where there is no gate.
        login_form: The product's login form locators.
        prod_scale_credentials: The durable e2e user.
        prod_scale_workspace: The workspace, requested so it exists before sign-in.

    Yields:
        The signed-in context.
    """
    del prod_scale_workspace
    context = cft_browser.new_context(base_url=e2e_env.web_base_url, viewport={"width": 1440, "height": 900})
    if gate_cookies is not None:
        context.add_cookies(gate_cookies.as_playwright_cookies())
    guard_if_read_only(context, e2e_env)
    page = context.new_page()
    sign_in(page, login_form, e2e_env, prod_scale_credentials)
    page.close()
    try:
        yield context
    finally:
        context.close()


@pytest.mark.e2e_signed_in_read_only
@pytest.mark.xdist_group("prod-scale")
@pytest.mark.parametrize("case", PROD_SCALE_PAGES, ids=[case.name for case in PROD_SCALE_PAGES])
def test_page_load_at_production_scale(
    case: PageCase,
    prod_scale_context: Any,
    prod_scale_workspace: SeededWorkspace,
    page_budget: PageBudgetHarness,
    browser_artifacts_dir: Path,
    e2e_env: E2EEnvironment,
) -> None:
    """Each page is loaded cold several times in the production-scale workspace and recorded.

    The harness measures the page `page_budget.runs` times under `slow4g` and writes one
    result line per load. The shared e2e workflow gate fails the run when the median ready
    time or LCP is over the page's ceiling in `page-budget.json`. After the measured runs,
    one more load of the page is traced into the browser artifacts and never recorded, so
    the trace cannot move the medians. A signed-in read-only production run records no
    trace, because its context holds a production session.

    Args:
        case: The page to open.
        prod_scale_context: The browser context signed in as the durable e2e user.
        prod_scale_workspace: The production-scale workspace.
        page_budget: The shared page-load harness.
        browser_artifacts_dir: The directory the shared workflow uploads browser artifacts from.
        e2e_env: The run's environment.
    """
    path = case.path(prod_scale_workspace)
    marker = case.marker(prod_scale_workspace)
    page_budget.record(
        prod_scale_context,
        path,
        marker,
        name=case.name,
        extra=_workspace_size(prod_scale_workspace),
    )
    if should_trace(case.name) and not e2e_env.signs_in_read_only:
        capture_page_trace(
            prod_scale_context.browser,
            prod_scale_context,
            lambda: page_budget.measure(prod_scale_context, path, marker, name=f"trace_{case.name}"),
            trace_paths(browser_artifacts_dir, case.name),
            case.name,
            clock=time.time,
        )
