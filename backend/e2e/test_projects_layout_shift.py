"""The Projects page keeps its sections still while later pages of projects arrive.

The page lists projects grouped by status, and reads them a page at a time in target date
order, so each later page holds rows for every section. STUP-1415 was those rows pushing the
sections below them down the screen about a second after the page appeared.

The projects are real rows served by the real route. The test only makes the pages small, by
lowering the `limit` the browser asks for, so a few projects fill several pages. The second
page is held unanswered until the first rows are on screen, which also proves that the first
rows wait for one page alone. Then it is released, the rest load, and the browser's own
layout shift entries are summed.

The workspace, its team and its projects are created through the product's own routes and
scheduled for deletion afterwards.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

import pytest
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from webbpulse.e2e.browser import sign_in
from webbpulse.e2e.gate import GateCookies
from webbpulse.e2e.xdist import worker_id

if TYPE_CHECKING:
    from playwright._impl._api_structures import SetCookieParam
    from playwright.sync_api import Browser, BrowserContext, Page, Request, Route

pytestmark = [pytest.mark.e2e_writes]

MAX_LAYOUT_SHIFT: Final = 0.1
"""The largest total layout shift the page may score, the usual limit for a good page."""

PAGE_SIZE: Final = 6
"""How many projects each page carries once the test has lowered the limit."""

PROJECT_COUNT: Final = 24
"""How many projects the workspace holds, which is four pages."""

LATER_PAGES: Final = PROJECT_COUNT // PAGE_SIZE - 1
"""How many reads follow the first one before the whole list is in."""

REPEATED_LOADS: Final = 20
"""How many times the repeated test loads the page."""

LIST_END_TIMEOUT_MS: Final = 1000
"""How long a failing run waits to read the state of the list's end."""

STATUSES: Final = ("in_progress", "planned", "backlog")
"""The statuses the projects cycle through, so every page adds rows to every section."""

SECTION_LABELS: Final = ("In progress", "Planned", "Backlog")
"""The sections those statuses are listed under, in the order the page draws them."""

LAYOUT_SHIFT_RECORDER: Final = """
window.__layoutShifts = [];
new PerformanceObserver((list) => {
  for (const entry of list.getEntries()) {
    window.__layoutShifts.push({
      value: entry.value,
      at: Math.round(entry.startTime),
      moved: entry.sources.map((source) => {
        const element = source.node instanceof Element ? source.node : source.node?.parentElement;
        const label = element?.closest('section')?.getAttribute('aria-label') ?? element?.tagName ?? 'removed';
        return `${label}: ${Math.round(source.previousRect.y)} to ${Math.round(source.currentRect.y)}`;
      }),
    });
  }
}).observe({ type: 'layout-shift', buffered: true });
"""
"""Records every layout shift from the start of the document, with what moved and how far."""


@dataclass(frozen=True)
class ProjectsWorkspace:
    """What the seed created for the layout shift case.

    Attributes:
        workspace_id: The workspace's id, which its project reads carry.
        slug: The workspace's slug, the `/w/:slug` route segment.
        names: The projects' names, in the order the server lists them.
    """

    workspace_id: str
    slug: str
    names: tuple[str, ...]


@dataclass
class SmallProjectPages:
    """Shrinks the pages of projects, and holds the later ones until they are released.

    Attributes:
        workspace_id: The workspace whose project reads are rewritten.
        held: The later page reads held so far, each with the address it goes on to.
        later_reads: How many later pages the browser asked for.
        released: True once the held reads were let through; later reads pass at once.
    """

    workspace_id: str
    held: list[tuple[Route, str]] = field(default_factory=list)
    later_reads: int = 0
    released: bool = False

    def handle(self, route: Route, request: Request) -> None:
        """Lower a project list read's limit, holding it when it asks for a later page.

        Args:
            route: The intercepted route.
            request: Its request.
        """
        parts = urlparse(request.url)
        if request.method != "GET" or not parts.path.rstrip("/").endswith(f"/workspaces/{self.workspace_id}/projects"):
            route.continue_()
            return
        query = parse_qs(parts.query)
        query["limit"] = [str(PAGE_SIZE)]
        url = urlunparse(parts._replace(query=urlencode(query, doseq=True)))
        if "cursor" not in query:
            route.continue_(url=url)
            return
        self.later_reads += 1
        if self.released:
            route.continue_(url=url)
            return
        self.held.append((route, url))

    def release(self) -> None:
        """Let every held read through, and every later one at once."""
        self.released = True
        for route, url in self.held:
            route.continue_(url=url)
        self.held.clear()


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
def projects_workspace(
    api: Any,
    e2e_env: Any,
    request: pytest.FixtureRequest,
    schedule_workspace_deletion: Callable[[str], None],
) -> Iterator[ProjectsWorkspace]:
    """A workspace whose projects fill several small pages, each holding every status.

    Args:
        api: The signed-in API client.
        e2e_env: The run's environment.
        request: The pytest request, for the worker id.
        schedule_workspace_deletion: Schedules the workspace's deletion at teardown.

    Yields:
        The seeded workspace.
    """
    worker = worker_id(request.config)
    prefix = e2e_env.resource_prefix if worker == "master" else f"{e2e_env.resource_prefix}{worker}-"
    name = f"{prefix}shift{int(time.time()) % 1_000_000}"
    slug = name.replace("_", "-")[-40:].strip("-")
    workspace = _created(api.post("/api/workspaces", json={"name": name, "slug": slug}), "workspace")
    workspace_id = _identifier(workspace, "id", "workspace_id")
    base = f"/api/workspaces/{workspace_id}"
    try:
        team = _created(api.post(f"{base}/teams", json={"name": f"{prefix}shift", "key_prefix": "LS"}), "team")
        team_id = _identifier(team, "id", "team_id")
        first_target = date.today() + timedelta(days=30)
        names: list[str] = []
        for number in range(PROJECT_COUNT):
            project_name = f"Steady project {number + 1:02d}"
            _created(
                api.post(
                    f"{base}/projects",
                    json={
                        "name": project_name,
                        "team_ids": [team_id],
                        "status": STATUSES[number % len(STATUSES)],
                        "target_date": (first_target + timedelta(days=number)).isoformat(),
                    },
                ),
                "project",
            )
            names.append(project_name)
        yield ProjectsWorkspace(
            workspace_id=workspace_id,
            slug=str(workspace.get("slug") or slug),
            names=tuple(names),
        )
    finally:
        schedule_workspace_deletion(workspace_id)


@pytest.fixture
def projects_page(
    browser: Browser,
    e2e_env: Any,
    gate_cookies: GateCookies | None,
    login_form: Any,
    credentials: Any,
    projects_workspace: ProjectsWorkspace,
) -> Iterator[Page]:
    """A signed-in desktop page in a fresh context that records its layout shifts.

    Service workers are blocked so every request the page makes passes through its routes.

    Args:
        browser: The run's browser.
        e2e_env: The run's environment.
        gate_cookies: The staging web gate cookies, or None where there is no gate.
        login_form: The product's login form locators.
        credentials: The run user's credentials.
        projects_workspace: The workspace, requested so it exists before sign-in.

    Yields:
        The signed-in page.
    """
    del projects_workspace
    context: BrowserContext = browser.new_context(
        base_url=e2e_env.web_base_url,
        service_workers="block",
        viewport={"width": 1440, "height": 900},
    )
    context.set_default_timeout(e2e_env.browser_timeout_ms)
    if gate_cookies is not None:
        context.add_cookies(_gate_cookie_params(gate_cookies))
    try:
        page = context.new_page()
        sign_in(page, login_form, e2e_env, credentials)
        page.add_init_script(LAYOUT_SHIFT_RECORDER)
        yield page
    finally:
        context.close()


def _wait_for_every_project(
    page: Page, workspace: ProjectsWorkspace, pages: SmallProjectPages, artifacts_dir: Path, load: int = 1
) -> None:
    """Wait until every section and every project is on the page, keeping a screenshot when they are not.

    Args:
        page: The signed-in page.
        workspace: The seeded workspace.
        pages: The page reads, whose count tells a list that stopped asking from one that was not answered.
        artifacts_dir: Where the screenshot of a failing page goes.
        load: Which load of the page this is, counted from one.
    """
    try:
        for label in SECTION_LABELS:
            page.get_by_role("region", name=label, exact=True).wait_for(state="visible")
        for name in workspace.names:
            page.get_by_role("link", name=name, exact=True).wait_for(state="attached")
    except PlaywrightTimeoutError as error:
        page.screenshot(path=artifacts_dir / "projects-layout-shift.png")
        list_end = page.locator("[data-list-end]")
        busy = list_end.get_attribute("aria-busy", timeout=LIST_END_TIMEOUT_MS) if list_end.count() else "absent"
        pytest.fail(
            f"load {load}: the list never finished: the browser asked for {pages.later_reads} later pages of the "
            f"{LATER_PAGES} it needs, and the list end's busy state is {busy}. {error}"
        )


def test_sections_stay_still_while_later_pages_of_projects_arrive(
    projects_page: Page,
    projects_workspace: ProjectsWorkspace,
    published_artifacts_dir: Path,
) -> None:
    """The first rows show after one page, and the pages after it move nothing on screen.

    Args:
        projects_page: The signed-in page.
        projects_workspace: The seeded workspace.
        published_artifacts_dir: The directory the workflow uploads.
    """
    page = projects_page
    workspace = projects_workspace
    pages = SmallProjectPages(workspace_id=workspace.workspace_id)
    page.route("**/*", pages.handle)
    try:
        page.goto(f"/w/{workspace.slug}/projects")
        first_row = page.get_by_role("link", name=workspace.names[0], exact=True)
        first_row.wait_for(state="visible")
        before = first_row.bounding_box()
        assert not pages.released, "the first rows waited for a later page"

        pages.release()
        _wait_for_every_project(page, workspace, pages, published_artifacts_dir)
        page.evaluate("() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)))")
    finally:
        pages.release()
        page.unroute("**/*", pages.handle)

    assert pages.later_reads >= LATER_PAGES, "the projects did not arrive over several pages"
    assert first_row.bounding_box() == before, "the first row moved"
    shifts: list[dict[str, Any]] = page.evaluate("() => window.__layoutShifts")
    total = sum(float(shift["value"]) for shift in shifts)
    assert total <= MAX_LAYOUT_SHIFT, f"layout shift {total:.3f} is over {MAX_LAYOUT_SHIFT}: {shifts}"


def test_every_page_of_projects_arrives_on_each_of_many_loads(
    projects_page: Page,
    projects_workspace: ProjectsWorkspace,
    published_artifacts_dir: Path,
) -> None:
    """The list reads on to its last page every time the page is loaded, not only most times.

    Args:
        projects_page: The signed-in page.
        projects_workspace: The seeded workspace.
        published_artifacts_dir: The directory the workflow uploads.
    """
    page = projects_page
    workspace = projects_workspace
    for load in range(1, REPEATED_LOADS + 1):
        pages = SmallProjectPages(workspace_id=workspace.workspace_id)
        page.route("**/*", pages.handle)
        try:
            page.goto(f"/w/{workspace.slug}/projects")
            page.get_by_role("link", name=workspace.names[0], exact=True).wait_for(state="visible")
            pages.release()
            _wait_for_every_project(page, workspace, pages, published_artifacts_dir, load)
        finally:
            pages.release()
            page.unroute("**/*", pages.handle)
        assert pages.later_reads == LATER_PAGES, f"load {load} asked for {pages.later_reads} later pages"
