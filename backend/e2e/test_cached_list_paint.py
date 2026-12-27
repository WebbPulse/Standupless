"""A repeat visit to an issue list paints its rows from the IndexedDB query cache first.

STUP-1145 made the frontend persist its issue lists to IndexedDB, through the shared
polled query persister, so a reload paints the last rows before the network answers.
The persister and its build-versioned cache are unit tested; this case proves the warm
path in a real browser against the deployed build.

The first visit renders the team's list from the network and waits until the persister
has written that list to the `webbpulse-query-cache` database. Every read of the
workspace's issue list is then held at the route level, unanswered, and the page is
reloaded. The rows must be visible while the list request is still held, which only the
persisted cache can explain; then the request is released. The case asserts ordering
only, with no timing thresholds.

This covers the query cache path, with the `local_store` flag off as it is by default.
The local store path gets its own case under the local store work.

The workspace, its team and its issues are created through the product's own routes and
scheduled for deletion afterwards.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final
from urllib.parse import urlparse

import pytest
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from webbpulse.e2e.browser import sign_in
from webbpulse.e2e.gate import GateCookies
from webbpulse.e2e.xdist import worker_id

if TYPE_CHECKING:
    from playwright._impl._api_structures import SetCookieParam
    from playwright.sync_api import Browser, BrowserContext, Page, Request, Route

pytestmark = [pytest.mark.e2e_writes]

TEAM_KEY: Final = "CP"
"""The key prefix of the team whose list is visited twice."""

ISSUE_COUNT: Final = 3
"""How many issues the team holds."""

POLL_INTERVAL_MS: Final = 250
"""How often the page re-reads IndexedDB while waiting for the persister's write."""

PERSISTED_LIST_SCRIPT: Final = """
async ([workspaceId, title]) => {
  const database = await new Promise((resolve, reject) => {
    const request = indexedDB.open('webbpulse-query-cache');
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
  try {
    if (!database.objectStoreNames.contains('queries')) return false;
    const records = await new Promise((resolve, reject) => {
      const request = database.transaction('queries', 'readonly').objectStore('queries').getAll();
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    return records.some((record) =>
      typeof record.namespace === 'string' &&
      record.namespace.endsWith(':' + workspaceId) &&
      typeof record.key === 'string' &&
      record.key.includes('"issue-collection"') &&
      JSON.stringify(record).includes(title)
    );
  } finally {
    database.close();
  }
}
"""
"""True once IndexedDB holds an issue collection of the workspace that carries the title."""

PERSISTED_LIST_WAIT_SCRIPT: Final = f"""
(arg) => {{
  const check = {PERSISTED_LIST_SCRIPT.strip()};
  const state = (globalThis.__cachedListPaint ??= {{ busy: false, found: false }});
  if (!state.busy && !state.found) {{
    state.busy = true;
    check(arg)
      .then((found) => {{ state.found = found; }})
      .catch(() => undefined)
      .finally(() => {{ state.busy = false; }});
  }}
  return state.found;
}}
"""
"""The synchronous predicate `wait_for_function` polls: one IndexedDB check at a time, answering the last result.

`wait_for_function` takes the predicate's return value as is, and a pending promise is truthy, so the async check
cannot be polled directly.
"""

PERSISTED_SUMMARY_SCRIPT: Final = """
async () => {
  const database = await new Promise((resolve, reject) => {
    const request = indexedDB.open('webbpulse-query-cache');
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
  try {
    if (!database.objectStoreNames.contains('queries')) return 'no queries store';
    const records = await new Promise((resolve, reject) => {
      const request = database.transaction('queries', 'readonly').objectStore('queries').getAll();
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    const namespaces = [...new Set(records.map((record) => String(record.namespace)))];
    const collections = records
      .filter((record) => String(record.key).includes('"issue-collection"'))
      .map((record) => `${String(record.key).slice(0, 120)} v=${record.version} at=${record.fetchedAt}`);
    const held = `namespaces=${JSON.stringify(namespaces)} collections=${JSON.stringify(collections)}`;
    return `records=${records.length} ${held}`;
  } finally {
    database.close();
  }
}
"""
"""A one line summary of what the query cache database holds, for failure messages."""


@dataclass(frozen=True)
class CachedListWorkspace:
    """What the seed created for the cached paint case.

    Attributes:
        workspace_id: The workspace's id, which namespaces its persisted reads.
        slug: The workspace's slug, the `/w/:slug` route segment.
        issue_ids: The team's issues' ids, in creation order.
        issue_titles: Those issues' titles.
    """

    workspace_id: str
    slug: str
    issue_ids: tuple[str, ...]
    issue_titles: tuple[str, ...]


@dataclass
class HeldListReads:
    """The issue list reads held unanswered, and whether they have been let through.

    Attributes:
        workspace_id: The workspace whose list reads are held.
        held: The routes of the reads held so far.
        released: True once the held reads were let through; later reads pass at once.
    """

    workspace_id: str
    held: list[Route]
    released: bool = False

    def matches(self, request: Request) -> bool:
        """Whether the request reads the workspace's issue list.

        Args:
            request: A request the page made.

        Returns:
            True for a GET of `/workspaces/<id>/issues`, with any query string.
        """
        path = urlparse(request.url).path.rstrip("/")
        return request.method == "GET" and path.endswith(f"/workspaces/{self.workspace_id}/issues")

    def handle(self, route: Route, request: Request) -> None:
        """Hold a list read until release, and pass every other request through.

        Args:
            route: The intercepted route.
            request: Its request.
        """
        if self.released or not self.matches(request):
            route.continue_()
            return
        self.held.append(route)

    def release(self) -> None:
        """Let every held read through, and every later one at once."""
        self.released = True
        for route in self.held:
            route.continue_()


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
def cached_list_workspace(
    api: Any,
    e2e_env: Any,
    request: pytest.FixtureRequest,
    schedule_workspace_deletion: Callable[[str], None],
) -> Iterator[CachedListWorkspace]:
    """A workspace with one team holding a few issues.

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
    name = f"{prefix}cache{int(time.time()) % 1_000_000}"
    slug = name.replace("_", "-")[-40:].strip("-")
    workspace = _created(api.post("/api/workspaces", json={"name": name, "slug": slug}), "workspace")
    workspace_id = _identifier(workspace, "id", "workspace_id")
    base = f"/api/workspaces/{workspace_id}"
    try:
        team = _created(api.post(f"{base}/teams", json={"name": f"{prefix}cache", "key_prefix": TEAM_KEY}), "team")
        team_id = _identifier(team, "id", "team_id")
        issue_ids: list[str] = []
        issue_titles: list[str] = []
        for number in range(1, ISSUE_COUNT + 1):
            title = f"Cached row {number:02d}"
            issue = _created(api.post(f"{base}/issues", json={"team_id": team_id, "title": title}), "issue")
            issue_ids.append(_identifier(issue, "id", "issue_id"))
            issue_titles.append(title)
        yield CachedListWorkspace(
            workspace_id=workspace_id,
            slug=str(workspace.get("slug") or slug),
            issue_ids=tuple(issue_ids),
            issue_titles=tuple(issue_titles),
        )
    finally:
        schedule_workspace_deletion(workspace_id)


@pytest.fixture
def cached_list_page(
    browser: Browser,
    e2e_env: Any,
    gate_cookies: GateCookies | None,
    login_form: Any,
    credentials: Any,
    cached_list_workspace: CachedListWorkspace,
) -> Iterator[Page]:
    """A signed-in page in a fresh context, so IndexedDB starts empty.

    Service workers are blocked so every request the page makes passes through its routes.

    Args:
        browser: The run's browser.
        e2e_env: The run's environment.
        gate_cookies: The staging web gate cookies, or None where there is no gate.
        login_form: The product's login form locators.
        credentials: The run user's credentials.
        cached_list_workspace: The workspace, requested so it exists before sign-in.

    Yields:
        The signed-in page.
    """
    del cached_list_workspace
    context: BrowserContext = browser.new_context(base_url=e2e_env.web_base_url, service_workers="block")
    context.set_default_timeout(e2e_env.browser_timeout_ms)
    if gate_cookies is not None:
        context.add_cookies(_gate_cookie_params(gate_cookies))
    try:
        page = context.new_page()
        sign_in(page, login_form, e2e_env, credentials)
        yield page
    finally:
        context.close()


def _wait_for_rows(page: Page, workspace: CachedListWorkspace) -> None:
    """Wait until every seeded issue's row shows its title.

    Args:
        page: The page on the team's list.
        workspace: The seeded workspace.
    """
    for issue_id, title in zip(workspace.issue_ids, workspace.issue_titles, strict=True):
        row = page.locator(f"[data-row-id='{issue_id}']")
        row.wait_for(state="visible")
        row.get_by_text(title, exact=True).wait_for(state="visible")


def _wait_for_cached_rows(page: Page, workspace: CachedListWorkspace, before: str) -> None:
    """Wait for the rows on the warm visit, failing with what the page holds when they never paint.

    Args:
        page: The reloaded page, its list reads still held.
        workspace: The seeded workspace.
        before: The query cache summary taken just before the reload.
    """
    try:
        _wait_for_rows(page, workspace)
    except PlaywrightTimeoutError:
        persisted = page.evaluate(PERSISTED_LIST_SCRIPT, [workspace.workspace_id, workspace.issue_titles[-1]])
        rows = page.locator("[data-row-id]").count()
        pytest.fail(
            "the reload painted no cached rows while the list read was held: "
            f"IndexedDB still holds the list={persisted}, rows rendered={rows}; "
            f"before the reload: {before}; after: {page.evaluate(PERSISTED_SUMMARY_SCRIPT)}"
        )


def test_repeat_visit_paints_cached_rows_before_the_list_answers(
    cached_list_page: Page,
    cached_list_workspace: CachedListWorkspace,
) -> None:
    """A reload shows the list's rows while every read of that list is still unanswered.

    Args:
        cached_list_page: The signed-in page.
        cached_list_workspace: The seeded workspace.
    """
    page = cached_list_page
    workspace = cached_list_workspace
    page.goto(f"/w/{workspace.slug}/team/{TEAM_KEY}")
    _wait_for_rows(page, workspace)
    page.wait_for_function(
        PERSISTED_LIST_WAIT_SCRIPT,
        arg=[workspace.workspace_id, workspace.issue_titles[-1]],
        polling=POLL_INTERVAL_MS,
    )

    before = str(page.evaluate(PERSISTED_SUMMARY_SCRIPT))
    reads = HeldListReads(workspace_id=workspace.workspace_id, held=[])
    page.route("**/*", reads.handle)
    try:
        with page.expect_request(reads.matches):
            page.reload(wait_until="commit")
        _wait_for_cached_rows(page, workspace, before)
        assert reads.held, "the reload painted the rows, but no read of the issue list was held"
        assert not reads.released, "the list reads were released before the cached rows were checked"
    finally:
        reads.release()
        page.unroute("**/*", reads.handle)

    _wait_for_rows(page, workspace)
