"""The local store keeps a tab current, private and editable in a real browser.

The `local_store` flag is off by default, so every page here turns it on before any of
the app's own code runs. The store itself is unit tested; these cases prove the parts
that need a browser, IndexedDB and the deployed API together:

- a change made in another session reaches IndexedDB within two seconds while the
  realtime socket is up (STUP-1151);
- losing access to a private team purges its rows on the next pull (STUP-1151);
- a status changed in a list shows while its PATCH is still unanswered (STUP-1152).

The realtime case skips on a stage without a WebSocket API, such as the local stack. The
access case runs only on the local stack, because private teams need the Business plan and
only there does the comp grant script reach the stage's table.

Each case creates its own workspace through the product's routes and schedules it for
deletion afterwards. In the access case an agent takes over the private team, because a
team's only admin cannot leave it.
"""

from __future__ import annotations

import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median
from typing import TYPE_CHECKING, Any, Final
from urllib.parse import urlparse

import pytest
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from webbpulse.e2e.browser import sign_in
from webbpulse.e2e.gate import GateCookies
from webbpulse.e2e.xdist import worker_id

if TYPE_CHECKING:
    from playwright._impl._api_structures import SetCookieParam
    from playwright.sync_api import Browser, BrowserContext, Locator, Page, Request, Response, Route

pytestmark = [pytest.mark.e2e_writes]

BACKEND_DIRECTORY: Final = Path(__file__).resolve().parents[1]
"""Where the comp grant script is run from."""

TEAM_KEY: Final = "LS"
"""The key prefix of the team whose list each page shows."""

PRIVATE_TEAM_KEY: Final = "LP"
"""The key prefix of the private team the run user leaves."""

STARTED_CATEGORY: Final = "started"
"""The status category an issue is moved into from the list."""

POLL_INTERVAL_MS: Final = 100
"""How often the page re-reads IndexedDB while waiting for the store."""

REALTIME_BUDGET_SECONDS: Final = 2.0
"""How long another session's change may take, by the median rename, to reach the store."""

TIMED_RENAMES: Final = 5
"""How many renames are timed, an odd number so one slow start does not decide the median."""

SETUP_SCRIPT: Final = """
(() => {
  localStorage.setItem('standupless.flags.local_store', 'on');
  const NativeWebSocket = globalThis.WebSocket;
  globalThis.__openSockets = 0;
  globalThis.WebSocket = class extends NativeWebSocket {
    constructor(...args) {
      super(...args);
      this.addEventListener('open', () => {
        globalThis.__openSockets += 1;
        this.addEventListener('close', () => { globalThis.__openSockets -= 1; });
      });
    }
  };
})();
"""
"""Turns the local store on and counts the page's open sockets, before the app loads."""

SOCKET_OPEN_SCRIPT: Final = "() => globalThis.__openSockets > 0"
"""True while the page holds an open socket."""

STORE_SNAPSHOT_SCRIPT: Final = """
async (workspaceId) => {
  const known = await indexedDB.databases();
  const name = known
    .map((database) => database.name ?? '')
    .find((candidate) =>
      candidate.startsWith('standupless-store:') && candidate.includes(':' + workspaceId + ':'));
  if (name === undefined) return null;
  const database = await new Promise((resolve, reject) => {
    const request = indexedDB.open(name);
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
  try {
    if (!database.objectStoreNames.contains('issues') || !database.objectStoreNames.contains('meta')) return null;
    const transaction = database.transaction(['issues', 'meta'], 'readonly');
    const all = (store) => new Promise((resolve, reject) => {
      const request = transaction.objectStore(store).getAll();
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    const [issues, meta] = await Promise.all([all('issues'), all('meta')]);
    const store = meta.find((record) => record.key === 'store')?.value;
    return {
      bootstrapped: store?.last_bootstrap_at != null,
      access: store?.access ?? [],
      synced: meta
        .filter((record) => record.key.startsWith('team:') && record.value.cursor != null)
        .map((record) => record.key.slice('team:'.length)),
      teams: meta
        .filter((record) => record.key.startsWith('team:'))
        .map((record) => record.key.slice('team:'.length)),
      issues: issues.map((issue) => ({ id: issue.id, team_id: issue.team_id, title: issue.title })),
    };
  } finally {
    database.close();
  }
}
"""
"""What the workspace's local store holds in IndexedDB, or null before it exists."""

HOLDS_ISSUES_CHECK: Final = """
(snapshot, { teamIds, titles }) =>
  snapshot.bootstrapped &&
  teamIds.every((id) => snapshot.access.includes(id) && snapshot.synced.includes(id)) &&
  Object.entries(titles).every(([id, title]) =>
    snapshot.issues.some((issue) => issue.id === id && issue.title === title))
"""
"""True once the store finished its bootstrap, follows the teams and holds the issues by title."""

TEAM_PURGED_CHECK: Final = """
(snapshot, { teamId }) =>
  !snapshot.access.includes(teamId) &&
  !snapshot.teams.includes(teamId) &&
  snapshot.issues.every((issue) => issue.team_id !== teamId)
"""
"""True once the store holds nothing of the team: no row, no cursor and no access."""


@dataclass(frozen=True)
class SeededIssue:
    """An issue the seed created.

    Attributes:
        issue_id: The issue's id.
        title: Its title.
    """

    issue_id: str
    title: str


@dataclass(frozen=True)
class SeededWorkspace:
    """A workspace with one public team holding one issue.

    Attributes:
        workspace_id: The workspace's id.
        slug: The `/w/:slug` route segment.
        prefix: The resource prefix its names start with.
        team_id: The public team's id.
        issue: The public team's issue.
    """

    workspace_id: str
    slug: str
    prefix: str
    team_id: str
    issue: SeededIssue

    @property
    def base(self) -> str:
        """The API path every resource of the workspace is under."""
        return f"/api/workspaces/{self.workspace_id}"

    @property
    def list_path(self) -> str:
        """The web path of the public team's issue list."""
        return f"/w/{self.slug}/team/{TEAM_KEY}"


@dataclass
class HeldRequests:
    """Requests of one method and path held unanswered until release.

    Attributes:
        method: The HTTP method held.
        path_suffix: What the held request's path ends with.
        held: The routes held so far.
        released: True once the held requests were let through; later ones pass at once.
    """

    method: str
    path_suffix: str
    held: list[Route] = field(default_factory=list)
    released: bool = False

    def matches(self, request: Request) -> bool:
        """Whether a request is one to hold.

        Args:
            request: A request the page made.

        Returns:
            True for the method and path, with any query string.
        """
        path = urlparse(request.url).path.rstrip("/")
        return request.method == self.method and path.endswith(self.path_suffix)

    def handle(self, route: Route, request: Request) -> None:
        """Hold a matching request, and hand every other one on.

        Args:
            route: The intercepted route.
            request: Its request.
        """
        if self.released or not self.matches(request):
            route.fallback()
            return
        self.held.append(route)

    def release(self) -> None:
        """Let every held request through, and every later one at once."""
        self.released = True
        for route in self.held:
            route.continue_()


def _json_object(response: Any, what: str) -> dict[str, Any]:
    """The JSON object a call answered, failing with the status when it did not succeed.

    Args:
        response: The httpx response.
        what: What the call was for, for the failure message.

    Returns:
        The decoded body.
    """
    if response.status_code not in (200, 201, 202):
        pytest.fail(f"{what} answered {response.status_code}: {response.text[:300]}")
    body = response.json()
    if not isinstance(body, dict):
        pytest.fail(f"{what} answered a non-object body")
    return dict(body)


def _grant_business(slug: str) -> None:
    """Hold a local workspace on the Business plan through the comp grant script.

    Args:
        slug: The workspace's slug.
    """
    command = [sys.executable, "scripts/grant_comp_plan.py", "--stage", "e2e-local", "--workspace", slug]
    result = subprocess.run(
        [*command, "--plan", "business", "--reason", "Local store e2e"],
        cwd=BACKEND_DIRECTORY,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, f"the comp grant failed: {result.stdout[-400:]} {result.stderr[-400:]}"


def _create_team(api: Any, base: str, name: str, key_prefix: str, *, private: bool) -> str:
    """Create a team.

    Args:
        api: The signed-in API client.
        base: The workspace's API path.
        name: The team's name.
        key_prefix: The team's issue key prefix.
        private: Whether only its members see the team.

    Returns:
        The team's id.
    """
    payload = {"name": name, "key_prefix": key_prefix, "private": private}
    return str(_json_object(api.post(f"{base}/teams", json=payload), "creating a team")["id"])


def _create_issue(api: Any, base: str, team_id: str, title: str) -> SeededIssue:
    """Create an issue.

    Args:
        api: The signed-in API client.
        base: The workspace's API path.
        team_id: The team it belongs to.
        title: Its title.

    Returns:
        The issue.
    """
    body = _json_object(api.post(f"{base}/issues", json={"team_id": team_id, "title": title}), "creating an issue")
    return SeededIssue(issue_id=str(body["id"]), title=title)


def _started_status(api: Any, workspace: SeededWorkspace) -> dict[str, Any]:
    """The public team's first started status.

    Args:
        api: The signed-in API client.
        workspace: The seeded workspace.

    Returns:
        The status, with its `id` and `name`.
    """
    path = f"{workspace.base}/teams/{workspace.team_id}/statuses"
    body = _json_object(api.get(path), "the team's statuses")
    for status in body.get("statuses", body.get("items", [])):
        if status.get("category") == STARTED_CATEGORY:
            return dict(status)
    pytest.fail(f"the seeded team has no {STARTED_CATEGORY} status to move the issue to")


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


@pytest.fixture
def workspace(
    api: Any,
    e2e_env: Any,
    request: pytest.FixtureRequest,
    schedule_workspace_deletion: Callable[[str], None],
) -> Iterator[SeededWorkspace]:
    """A workspace of the case's own, with one public team holding one issue.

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
    name = f"{prefix}store{time.time_ns() // 1_000_000 % 100_000_000}"
    slug = name.replace("_", "-")[-40:].strip("-")
    created = _json_object(api.post("/api/workspaces", json={"name": name, "slug": slug}), "creating the workspace")
    workspace_id = str(created["id"])
    base = f"/api/workspaces/{workspace_id}"
    try:
        team_id = _create_team(api, base, f"{prefix}store", TEAM_KEY, private=False)
        yield SeededWorkspace(
            workspace_id=workspace_id,
            slug=str(created.get("slug") or slug),
            prefix=prefix,
            team_id=team_id,
            issue=_create_issue(api, base, team_id, "Stored row"),
        )
    finally:
        schedule_workspace_deletion(workspace_id)


@pytest.fixture
def store_page(
    browser: Browser,
    e2e_env: Any,
    gate_cookies: GateCookies | None,
    login_form: Any,
    credentials: Any,
    workspace: SeededWorkspace,
) -> Iterator[Page]:
    """A signed-in page with the local store on, in a fresh context so IndexedDB starts empty.

    Every read of the workspace's issue list route is held for the page's whole life, from
    before sign-in, so a row it shows can only have come from the local store. Service
    workers are blocked so every request passes through the page's routes.

    Args:
        browser: The run's browser.
        e2e_env: The run's environment.
        gate_cookies: The staging web gate cookies, or None where there is no gate.
        login_form: The product's login form locators.
        credentials: The run user's credentials.
        workspace: The workspace whose list reads are held.

    Yields:
        The signed-in page.
    """
    context: BrowserContext = browser.new_context(base_url=e2e_env.web_base_url, service_workers="block")
    context.set_default_timeout(e2e_env.browser_timeout_ms)
    context.add_init_script(SETUP_SCRIPT)
    if gate_cookies is not None:
        context.add_cookies(_gate_cookie_params(gate_cookies))
    try:
        page = context.new_page()
        list_reads = HeldRequests(method="GET", path_suffix=f"/workspaces/{workspace.workspace_id}/issues")
        page.route("**/*", list_reads.handle)
        try:
            sign_in(page, login_form, e2e_env, credentials)
            yield page
        finally:
            page.unroute_all(behavior="ignoreErrors")
    finally:
        context.close()


def _wait_for_store(page: Page, workspace_id: str, check: str, arg: object) -> None:
    """Wait until the workspace's store in IndexedDB passes a check.

    `wait_for_function` takes a pending promise as truthy, so the polled predicate is
    synchronous: it runs one read at a time and answers the last result.

    Args:
        page: The page whose origin holds the store.
        workspace_id: The workspace.
        check: A JavaScript function of the store's snapshot and `arg`.
        arg: The check's argument.
    """
    predicate = f"""
    ([key, workspaceId, arg]) => {{
      const states = (globalThis.__storeChecks ??= {{}});
      const state = (states[key] ??= {{ busy: false, passed: false }});
      if (!state.busy && !state.passed) {{
        state.busy = true;
        ({STORE_SNAPSHOT_SCRIPT.strip()})(workspaceId)
          .then((snapshot) => {{ state.passed = snapshot !== null && ({check.strip()})(snapshot, arg); }})
          .catch(() => undefined)
          .finally(() => {{ state.busy = false; }});
      }}
      return state.passed;
    }}
    """
    key = str(time.monotonic_ns())
    page.wait_for_function(predicate, arg=[key, workspace_id, arg], polling=POLL_INTERVAL_MS)


def _row(page: Page, issue: SeededIssue) -> Locator:
    """An issue's row in the list.

    Args:
        page: The page on the list.
        issue: The issue.

    Returns:
        The row's locator.
    """
    return page.locator(f"[data-row-id='{issue.issue_id}']")


def _open_list(page: Page, workspace: SeededWorkspace, team_ids: list[str], issues: list[SeededIssue]) -> None:
    """Open the public team's list and wait until the store is synced and paints it.

    Args:
        page: The signed-in page.
        workspace: The seeded workspace.
        team_ids: The teams the store must follow.
        issues: The issues it must hold.
    """
    page.goto(workspace.list_path)
    held = {"teamIds": team_ids, "titles": {issue.issue_id: issue.title for issue in issues}}
    _wait_for_store(page, workspace.workspace_id, HOLDS_ISSUES_CHECK, held)
    _row(page, workspace.issue).get_by_text(workspace.issue.title, exact=True).wait_for(state="visible")


def _rename(api: Any, workspace: SeededWorkspace, title: str) -> dict[str, object]:
    """Rename the seeded issue from the API session, which is not the page's.

    Args:
        api: The signed-in API client.
        workspace: The seeded workspace.
        title: The new title.

    Returns:
        The argument of the store check that holds once the new title is stored.
    """
    path = f"{workspace.base}/issues/{workspace.issue.issue_id}"
    _json_object(api.patch(path, json={"title": title}), "renaming the issue")
    return {"teamIds": [workspace.team_id], "titles": {workspace.issue.issue_id: title}}


def _wait_for_rename(
    page: Page, workspace: SeededWorkspace, renamed: dict[str, object], label: str, samples: list[float]
) -> None:
    """Wait until a rename is stored, or fail saying which one was lost and what came before it.

    Args:
        page: The page whose origin holds the store.
        workspace: The seeded workspace.
        renamed: The store check's argument, from `_rename`.
        label: What to call the rename in the failure.
        samples: The seconds each earlier timed rename took.
    """
    try:
        _wait_for_store(page, workspace.workspace_id, HOLDS_ISSUES_CHECK, renamed)
    except PlaywrightTimeoutError:
        socket = "open" if page.evaluate(SOCKET_OPEN_SCRIPT) else "closed"
        pytest.fail(f"{label} never reached the store; the realtime socket is {socket}; earlier seconds: {samples}")


def test_another_sessions_change_reaches_the_store_within_two_seconds(
    api: Any,
    e2e_env: Any,
    store_page: Page,
    workspace: SeededWorkspace,
) -> None:
    """Renames made in another session reach IndexedDB within two seconds by the median.

    A first rename only warms the path, because the store also pulls when the socket
    connects. The timed renames are the proof: each is timed from its answered PATCH until
    the store holds the new title.

    Args:
        api: The signed-in API client, a session other than the page's.
        e2e_env: The run's environment.
        store_page: The signed-in page.
        workspace: The seeded workspace.
    """
    if not str(e2e_env.api_base_url).startswith("https://api."):
        pytest.skip("this stage's web build has no WebSocket API to connect to")
    page = store_page
    _open_list(page, workspace, [workspace.team_id], [workspace.issue])
    page.wait_for_function(SOCKET_OPEN_SCRIPT)
    samples: list[float] = []
    _wait_for_rename(page, workspace, _rename(api, workspace, "Renamed to warm up"), "the warm-up rename", samples)

    for number in range(1, TIMED_RENAMES + 1):
        assert page.evaluate(SOCKET_OPEN_SCRIPT), f"the realtime socket closed before rename {number}: {samples}"
        renamed = _rename(api, workspace, f"Renamed {number}")
        answered = time.monotonic()
        _wait_for_rename(page, workspace, renamed, f"rename {number} of {TIMED_RENAMES}", samples)
        samples.append(round(time.monotonic() - answered, 2))

    _row(page, workspace.issue).get_by_text(f"Renamed {TIMED_RENAMES}", exact=True).wait_for(state="visible")
    assert median(samples) <= REALTIME_BUDGET_SECONDS, f"seconds from each rename to the store: {samples}"


def test_losing_a_private_team_purges_its_rows_on_the_next_pull(
    api: Any,
    e2e_env: Any,
    store_page: Page,
    workspace: SeededWorkspace,
) -> None:
    """Leaving a private team removes its rows from IndexedDB, and leaves the other team's.

    A reload makes the store pull at once, so the case does not wait on a poll or a socket.

    Args:
        api: The signed-in API client.
        e2e_env: The run's environment.
        store_page: The signed-in page.
        workspace: The seeded workspace.
    """
    if e2e_env.environment != "local":
        pytest.skip("private teams need the Business plan, which only the local stack can grant without Stripe")
    _grant_business(workspace.slug)
    base = workspace.base
    private_id = _create_team(api, base, f"{workspace.prefix}private", PRIVATE_TEAM_KEY, private=True)
    private_issue = _create_issue(api, base, private_id, "Private row")
    agent = _json_object(api.post(f"{base}/agents", json={"name": "store-keeper"}), "creating an agent")
    member = f"{base}/teams/{private_id}/members/{agent['id']}"
    _json_object(api.put(member, json={"role": "admin"}), "making the agent a team admin")

    page = store_page
    _open_list(page, workspace, [workspace.team_id, private_id], [workspace.issue, private_issue])

    left = api.post(f"{base}/teams/{private_id}/leave")
    assert left.status_code == 204, f"leaving the private team answered {left.status_code}: {left.text[:300]}"

    def is_pull(response: Response) -> bool:
        """Whether a response answers a pull of the workspace's change feed.

        Args:
            response: A response the page received.

        Returns:
            True for an answered pull.
        """
        path = urlparse(response.url).path
        return response.request.method == "POST" and path.endswith(f"{base}/sync/changes") and response.ok

    with page.expect_response(is_pull):
        page.reload(wait_until="commit")
    _wait_for_store(page, workspace.workspace_id, TEAM_PURGED_CHECK, {"teamId": private_id})
    kept = {"teamIds": [workspace.team_id], "titles": {workspace.issue.issue_id: workspace.issue.title}}
    _wait_for_store(page, workspace.workspace_id, HOLDS_ISSUES_CHECK, kept)


def test_a_status_change_shows_before_its_patch_is_answered(
    api: Any,
    store_page: Page,
    workspace: SeededWorkspace,
) -> None:
    """A status picked in the list shows on the row while the PATCH is held, then is saved.

    Args:
        api: The signed-in API client.
        store_page: The signed-in page.
        workspace: The seeded workspace.
    """
    page = store_page
    status = _started_status(api, workspace)
    issue_path = f"{workspace.base}/issues/{workspace.issue.issue_id}"
    _open_list(page, workspace, [workspace.team_id], [workspace.issue])

    row = _row(page, workspace.issue)
    changed = row.get_by_role("button", name=f"Status: {status['name']}", exact=True)
    assert changed.count() == 0, "the issue already has the status the case changes it to"

    patches = HeldRequests(method="PATCH", path_suffix=issue_path)
    page.route("**/*", patches.handle)
    row.get_by_role("button", name="Status: ").click()
    with page.expect_request(patches.matches):
        page.get_by_role("option").filter(has=page.get_by_text(str(status["name"]), exact=True)).click()
    changed.wait_for(state="visible")
    assert patches.held, "the new status showed, but its PATCH was not held"
    stored = _json_object(api.get(issue_path), "reading the issue while its PATCH is held")
    assert stored["status_id"] != status["id"], "the server had the new status before the PATCH was released"

    with page.expect_response(lambda response: patches.matches(response.request)) as answered:
        patches.release()
    assert answered.value.ok, f"the released PATCH answered {answered.value.status}"
    saved = _json_object(api.get(issue_path), "reading the issue after its PATCH")
    assert saved["status_id"] == status["id"], "the released PATCH did not save the new status"
    changed.wait_for(state="visible")
