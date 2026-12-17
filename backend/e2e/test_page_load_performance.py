"""Page-load measurements for the main Standupless pages against a large seeded workspace.

Each case signs in through the real login form, opens one page with a cold in-memory
cache, and records every API call the page makes until it settles. `perf_metrics` turns
those calls into the structural numbers a budget can gate on (request count, critical-path
waterfall depth, duplicates, per-entity fan-outs) and the timings that are kept as trend
data only (time to usable content, time to the last API response, server wait).

The browser is Playwright's bundled Chrome for Testing in new headless mode (channel
`chromium`), never the headless shell, so a local run and CI measure the same build of
the same browser. The exact version goes into every report.

The workspace is seeded once per run through the product's own CSV import and issue
routes. Its size is set by `PERF_TEAMS`, `PERF_ISSUES_PER_TEAM`, `PERF_LABELS`,
`PERF_PROJECTS` and `PERF_PROJECT_ISSUES`. `PERF_NETWORK` picks the
throttling profile (`none` or `fast4g`), and `PERF_RESULTS_PATH`, when set, receives one
JSON line per page.

The production-scale cases gate on time, not on requests: each page is loaded cold
`GATE_RUNS` times under the fixed `GATE_NETWORK` and `GATE_CPU_SLOWDOWN` profile, and the
median time to usable content and median largest contentful paint must stay within the
page's `TIME_BUDGETS` entry. Request counts and depth are reported, never gated.
"""

from __future__ import annotations

import csv
import io
import json
import os
import time
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass
from typing import Any, Final, Literal
from urllib.parse import urlsplit

import pytest
from perf_metrics import (
    ApiCall,
    PageLoadReport,
    TimeBudget,
    TimedLoad,
    median_load,
    summarize,
    time_breaches,
    time_row,
    trend_row,
)
from prod_scale import WORKSPACE_SLUG, ensure_workspace, issue_title
from webbpulse.e2e import Credentials, E2EEnvironment
from webbpulse.e2e.browser import sign_in
from webbpulse.e2e.client import E2EClient
from webbpulse.e2e.gate import GateCookies
from webbpulse.e2e.identity import login
from webbpulse.e2e.xdist import worker_id

pytestmark = [pytest.mark.e2e_writes]

NetworkProfile = Literal["none", "fast4g"]

NETWORK_CONDITIONS: Final[dict[str, dict[str, float | bool]]] = {
    "fast4g": {
        "offline": False,
        "latency": 60.0,
        "downloadThroughput": 9_000_000 / 8,
        "uploadThroughput": 1_500_000 / 8,
    },
}
"""Chrome DevTools network conditions per profile; `none` applies no throttling."""

PINNED_BROWSER_VERSION: Final = "153.0.8010.12"
"""The Chrome for Testing build Playwright 1.63.0 bundles, which the budgets were measured on.

Playwright is pinned in the e2e dependency group and locked in `uv.lock`, and each
Playwright release bundles exactly one Chrome for Testing build, so CI and a local run
launch the same browser. A Playwright bump fails here until the budgets are re-measured
on the new build and this constant moves with them.
"""

GATE_NETWORK: Final[NetworkProfile] = "fast4g"
"""The network the time gate loads every page over: 60 ms latency, 9 Mbps down, 1.5 Mbps up."""

GATE_CPU_SLOWDOWN: Final = 2.0
"""How many times slower than the runner the time gate runs the page's main thread.

A GitHub-hosted runner is about as fast as a current developer laptop; halving it stands in
for the older or busier machine a customer opens Standupless on.
"""

GATE_PROFILE: Final = f"{GATE_NETWORK}+cpu{GATE_CPU_SLOWDOWN:g}x"
"""The time gate's throttling profile as it appears in reports."""

GATE_RUNS: Final = 5
"""How many cold loads of each page the time gate takes the median of."""

GATE_SETTLE_CAP_MS: Final = 5000.0
"""How long a timed load is watched after its content shows, long enough for LCP to settle."""

DEFAULT_TIME_BUDGET: Final = TimeBudget(max_ready_ms=2000.0, max_lcp_ms=2500.0)
"""The wait a user accepts when they open any main page cold from a link.

About two seconds to usable content keeps a person on task rather than switching away while
the page loads, and 2.5 seconds is the Core Web Vitals threshold for a good LCP.
"""

TIME_BUDGETS: Final[dict[str, TimeBudget]] = {
    "home": DEFAULT_TIME_BUDGET,
    "issue_list": DEFAULT_TIME_BUDGET,
    "issue_detail": DEFAULT_TIME_BUDGET,
    "board": DEFAULT_TIME_BUDGET,
    "project": DEFAULT_TIME_BUDGET,
}
"""Per-page time ceilings at production scale, set from what the user waits for.

Every gated page is a place people land on cold, from a notification, a pasted link or a
bookmark, so each gets the same two-second budget; none is allowed more because it does more.
"""

LCP_OBSERVER: Final = """
window.__stupLcp = null;
new PerformanceObserver((list) => {
  const entries = list.getEntries();
  if (entries.length) window.__stupLcp = entries[entries.length - 1].startTime;
}).observe({ type: "largest-contentful-paint", buffered: true });
"""
"""Records the latest largest-contentful-paint candidate on the page before any script runs."""

SETTLE_QUIET_MS: Final = 2000.0
"""How long the page must make no new API call after its content shows to count as settled."""

SETTLE_CAP_MS: Final = 20000.0
"""The longest a page is watched after its content shows, so a polling page still ends."""

IMPORT_TIMEOUT_S: Final = 600.0
"""How long one CSV import may take before the seed fails."""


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


def _network_profile() -> NetworkProfile:
    """The throttling profile `PERF_NETWORK` names, `none` by default.

    Returns:
        The profile.

    Raises:
        ValueError: When the variable names a profile that does not exist.
    """
    raw = os.environ.get("PERF_NETWORK", "none").strip().lower() or "none"
    if raw == "none":
        return "none"
    if raw == "fast4g":
        return "fast4g"
    msg = f"PERF_NETWORK is {raw!r}; use none or fast4g"
    raise ValueError(msg)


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
    PageCase("home", lambda ws: f"/w/{ws.slug}", lambda ws: "Shipped this week"),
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


class _Recorder:
    """Collects the API calls one page makes, with browser-measured timings."""

    def __init__(self, api_host: str) -> None:
        """Watch for calls to `api_host` only.

        Args:
            api_host: The API's hostname.
        """
        self._api_host = api_host
        self.calls: list[ApiCall] = []
        self.last_seen_ms = 0.0

    def on_finished(self, request: Any) -> None:
        """Record a finished request when it went to the API host.

        Args:
            request: The Playwright request.
        """
        self._record(request, failed=False)

    def on_failed(self, request: Any) -> None:
        """Record a failed request when it went to the API host.

        Args:
            request: The Playwright request.
        """
        self._record(request, failed=True)

    def _record(self, request: Any, *, failed: bool) -> None:
        """Turn a Playwright request into an `ApiCall`.

        Args:
            request: The Playwright request.
            failed: Whether the request failed rather than finished.
        """
        if urlsplit(request.url).hostname != self._api_host or request.method == "OPTIONS":
            return
        timing = request.timing
        start = float(timing["startTime"])
        end_offset = float(timing.get("responseEnd", -1))
        end = start + end_offset if end_offset >= 0 else time.time() * 1000
        request_start = float(timing.get("requestStart", -1))
        response_start = float(timing.get("responseStart", -1))
        wait = response_start - request_start if request_start >= 0 and response_start >= 0 else -1.0
        status = 0
        if not failed:
            response = request.response()
            status = int(response.status) if response is not None else 0
        self.calls.append(ApiCall(request.method, request.url, start, end, status, wait))
        self.last_seen_ms = time.time() * 1000


def _browser_label(browser: Any) -> str:
    """The browser and its exact version, as the report records it.

    Args:
        browser: The launched browser.

    Returns:
        A label such as `Chrome for Testing 141.0.7390.37 (Playwright chromium channel)`.
    """
    return f"Chrome for Testing {browser.version} (Playwright chromium channel, new headless)"


def measure_page(
    context: Any,
    case: PageCase,
    workspace: SeededWorkspace,
    e2e_env: Any,
    *,
    network: NetworkProfile | None = None,
    cpu_slowdown: float = 1.0,
    settle_cap_ms: float = SETTLE_CAP_MS,
) -> PageLoadReport:
    """Open one page cold and report its API calls, timings and largest contentful paint.

    Args:
        context: The signed-in browser context.
        case: The page to open.
        workspace: The seeded workspace.
        e2e_env: The run's environment.
        network: The network profile; `PERF_NETWORK` decides when None.
        cpu_slowdown: How many times slower to run the page's main thread; 1 runs it unthrottled.
        settle_cap_ms: The longest the page is watched after its content shows.

    Returns:
        The page's report.
    """
    network = _network_profile() if network is None else network
    page = context.new_page()
    page.add_init_script(LCP_OBSERVER)
    recorder = _Recorder(urlsplit(e2e_env.api_base_url).hostname or "")
    try:
        if network != "none" or cpu_slowdown != 1.0:
            session = context.new_cdp_session(page)
            if network != "none":
                session.send("Network.enable")
                session.send("Network.emulateNetworkConditions", NETWORK_CONDITIONS[network])
            if cpu_slowdown != 1.0:
                session.send("Emulation.setCPUThrottlingRate", {"rate": cpu_slowdown})
        page.on("requestfinished", recorder.on_finished)
        page.on("requestfailed", recorder.on_failed)
        started = time.time() * 1000
        page.goto(case.path(workspace), wait_until="commit")
        page.get_by_text(case.marker(workspace), exact=True).first.wait_for(state="visible", timeout=60000)
        usable = time.time() * 1000
        while True:
            now = time.time() * 1000
            quiet_since = max(recorder.last_seen_ms, usable)
            if now - quiet_since >= SETTLE_QUIET_MS or now - usable >= settle_cap_ms:
                break
            page.wait_for_timeout(250)
        paint = page.evaluate("() => window.__stupLcp")
        calls = [call for call in recorder.calls if call.start_ms >= started]
        return summarize(
            case.name,
            calls,
            navigation_start_ms=started,
            usable_ms=usable,
            browser=_browser_label(context.browser),
            network=network if cpu_slowdown == 1.0 else f"{network}+cpu{cpu_slowdown:g}x",
            lcp_ms=float(paint) if isinstance(paint, int | float) else None,
        )
    finally:
        page.close()


def _write_summary(report: PageLoadReport, heading: str = "Page-load budget (STUP-1009)") -> None:
    """Append the report as a row of the GitHub job summary, when the run has one.

    Args:
        report: The page's report.
        heading: The table's heading, written before the first page's row.
    """
    target = os.environ.get("GITHUB_STEP_SUMMARY", "").strip()
    if not target:
        return
    with open(target, "a", encoding="utf-8") as handle:
        if report.page == PAGES[0].name:
            handle.write(
                f"\n### {heading}\n\n"
                "| Page | Requests | Depth | Duplicates | Usable ms | Last API ms | Critical wait ms "
                "| Network | Browser |\n|---|---|---|---|---|---|---|---|---|\n"
            )
        handle.write(trend_row(report) + "\n")


def _write_time_summary(load: TimedLoad, budget: TimeBudget) -> None:
    """Append a page's median timings against its budget to the GitHub job summary, when there is one.

    Args:
        load: The page's median timings.
        budget: That page's ceilings.
    """
    target = os.environ.get("GITHUB_STEP_SUMMARY", "").strip()
    if not target:
        return
    with open(target, "a", encoding="utf-8") as handle:
        if load.page == PROD_SCALE_PAGES[0].name:
            handle.write(
                "\n### Page-load time budget at production scale (STUP-1009)\n\n"
                "| Page | Usable ms (median / budget) | LCP ms (median / budget) | Loads | Profile | Verdict |"
                "\n|---|---|---|---|---|---|\n"
            )
        handle.write(time_row(load, budget, GATE_PROFILE) + "\n")


def _write_result(
    report: PageLoadReport, workspace: SeededWorkspace, extra: dict[str, float | int | str | None] | None = None
) -> None:
    """Append the report to `PERF_RESULTS_PATH` as one JSON line, when that is set.

    Args:
        report: The page's report.
        workspace: The seeded workspace, for its size.
        extra: More fields for the line, such as the time gate's medians.
    """
    target = os.environ.get("PERF_RESULTS_PATH", "").strip()
    if not target:
        return
    line = {
        **asdict(report),
        "workspace_issue_count": workspace.issue_count,
        "teams": len(workspace.team_keys),
        **(extra or {}),
    }
    with open(target, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(line) + "\n")


@pytest.mark.parametrize("case", PAGES, ids=[case.name for case in PAGES])
def test_page_load_is_measured(
    case: PageCase,
    signed_in_context: Any,
    seeded_workspace: SeededWorkspace,
    e2e_env: Any,
) -> None:
    """Each main page reaches usable content, and its load is reported.

    The request count, waterfall depth and timings go to the job summary and the results
    file and never fail the run: page-load budgets gate on what the user waits for, not on
    how many requests it takes (STUP-1009, 2026-12-16).

    Args:
        case: The page to open.
        signed_in_context: The signed-in browser context.
        seeded_workspace: The seeded workspace.
        e2e_env: The run's environment.
    """
    version = signed_in_context.browser.version
    assert version == PINNED_BROWSER_VERSION, (
        f"the budget was measured on Chrome for Testing {PINNED_BROWSER_VERSION}, but this run launched "
        f"{version}; re-measure the budgets on the new build and move PINNED_BROWSER_VERSION with them"
    )
    report = measure_page(signed_in_context, case, seeded_workspace, e2e_env)
    _write_result(report, seeded_workspace)
    _write_summary(report)
    print(trend_row(report))
    assert report.request_count > 0, f"{case.name} made no API call, so the recorder saw nothing"


PROD_SCALE_PAGES: Final = tuple(case for case in PAGES if case.name != "triage")
"""Every budgeted page but triage, which needs a paid plan the staging fixture does not have."""


def prod_scale_seeded(client: E2EClient, assignee_email: str, *, slug: str = WORKSPACE_SLUG) -> SeededWorkspace:
    """The production-scale workspace in the shape the page cases read, seeding what is missing.

    Args:
        client: A client signed in as the workspace's owner.
        assignee_email: The owner's email, for the started issues.
        slug: The workspace's slug.

    Returns:
        The workspace.
    """
    seeded = ensure_workspace(client, assignee_email, slug=slug)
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
def prod_scale_workspace(anon: E2EClient, prod_scale_credentials: Credentials) -> SeededWorkspace:
    """The production-scale workspace, signed in as its owner through the API.

    Args:
        anon: The anonymous client, which the login signs in.
        prod_scale_credentials: The durable e2e user.

    Returns:
        The workspace.
    """
    client = login(anon, prod_scale_credentials.email, prod_scale_credentials.password).client
    return prod_scale_seeded(client, prod_scale_credentials.email)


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
    page = context.new_page()
    sign_in(page, login_form, e2e_env, prod_scale_credentials)
    page.close()
    try:
        yield context
    finally:
        context.close()


KNOWN_SLOW: Final[dict[str, str]] = {
    "home": (
        "STUP-1009 F2/F4: home is usable after about 4.7 s at production scale, waiting on the "
        "per-team config fetches (#1163) and the serial home view build (#1147)"
    ),
}
"""Pages over their time budget at production scale today, with the fix that closes each.

Each is a non-strict known failure: these cases run only after a deploy, so the PR that
speeds a page up cannot see its own pass, and a strict entry would turn `e2e (staging)` red
right after that fix merges. Remove an entry once a staging run shows the page within budget.
"""


def _prod_scale_param(case: PageCase) -> Any:
    """The case as a pytest parameter, a non-strict known failure while the page is known slow.

    Args:
        case: The page.

    Returns:
        The parameter.
    """
    reason = KNOWN_SLOW.get(case.name)
    marks = [pytest.mark.xfail(reason=reason, raises=AssertionError, strict=False)] if reason else []
    return pytest.param(case, id=case.name, marks=marks)


@pytest.mark.xdist_group("prod-scale")
@pytest.mark.parametrize("case", [_prod_scale_param(case) for case in PROD_SCALE_PAGES])
def test_page_load_at_production_scale(
    case: PageCase,
    prod_scale_context: Any,
    prod_scale_workspace: SeededWorkspace,
    e2e_env: E2EEnvironment,
) -> None:
    """Each page is usable, and paints its largest content, within its time budget at production scale.

    The page is loaded cold `GATE_RUNS` times under the `GATE_PROFILE` throttling, and the
    medians are gated against `TIME_BUDGETS`. The first load's request count, waterfall depth
    and timings go to the job summary and the results file as report-only trend data.

    Args:
        case: The page to open.
        prod_scale_context: The browser context signed in as the durable e2e user.
        prod_scale_workspace: The production-scale workspace.
        e2e_env: The run's environment.
    """
    budget = TIME_BUDGETS[case.name]
    reports = [
        measure_page(
            prod_scale_context,
            case,
            prod_scale_workspace,
            e2e_env,
            network=GATE_NETWORK,
            cpu_slowdown=GATE_CPU_SLOWDOWN,
            settle_cap_ms=SETTLE_CAP_MS if run == 0 else GATE_SETTLE_CAP_MS,
        )
        for run in range(GATE_RUNS)
    ]
    load = median_load(reports)
    _write_result(
        reports[0],
        prod_scale_workspace,
        {
            "gate_profile": GATE_PROFILE,
            "gate_runs": load.runs,
            "ready_ms": load.ready_ms,
            "lcp_ms_median": load.lcp_ms,
            "max_ready_ms": budget.max_ready_ms,
            "max_lcp_ms": budget.max_lcp_ms,
        },
    )
    _write_summary(reports[0], heading="Page loads at production scale (STUP-1009)")
    _write_time_summary(load, budget)
    print(trend_row(reports[0]))
    print(time_row(load, budget, GATE_PROFILE))
    assert reports[0].request_count > 0, f"{case.name} made no API call, so the recorder saw nothing"
    breaches = time_breaches(load, budget)
    assert not breaches, "; ".join(breaches)
