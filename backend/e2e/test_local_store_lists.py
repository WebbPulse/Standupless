"""The local store groups and sorts a large issue list as the server does, without asking it.

The reader is unit tested; these cases prove it in a real browser over a large workspace
(STUP-1149):

- regrouping and resorting a large team's list sends no issue list request, and the time
  from the change to the last row in view being drawn is measured;
- a whole team's list holds the same issue ids in the same order as the server's list for
  the same filter and sort;
- the top of a large team's list does too, for the orders the server reads from an index.

The workspace is the power-user one on staging and the one `local_store_profile` seeds on
the local stack. Both belong to the durable e2e user, and nothing here writes to them.
"""

from __future__ import annotations

import json
import os
import statistics
import subprocess
import sys
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal
from urllib.parse import urlencode

import pytest
from local_store_profile import LARGE_TEAM_KEY, ORDERED_TEAM_KEY
from seeded_workspace import HUGE_TEAM_KEY, WORKSPACE_SLUG
from test_local_store import BACKEND_DIRECTORY, SETUP_SCRIPT, HeldRequests, _gate_cookie_params, _json_object
from webbpulse.e2e import Credentials, E2EEnvironment
from webbpulse.e2e.browser import sign_in
from webbpulse.e2e.client import E2EClient
from webbpulse.e2e.gate import GateCookies
from webbpulse.e2e.identity import login

from app.common.core.config import settings

if TYPE_CHECKING:
    from playwright.sync_api import Browser, Page

pytestmark = [pytest.mark.e2e_writes, pytest.mark.xdist_group("local-store-lists")]

LOCAL_SLUG: Final = "seed-local-store"
"""The slug of the workspace `local_store_profile` seeds."""

STAGING_ORDERED_TEAM_KEY: Final = "XJOB"
"""The power-user team whose whole list is compared: under the server's 2,000 issue scan."""

SEED_TIMEOUT_SECONDS: Final = 600
"""How long the local seed may take."""

SYNC_TIMEOUT_SECONDS: Final = 180
"""How long a fresh browser may take to copy the workspace and one team's closed work."""

SYNC_POLL_MS: Final = 250
"""How often the store's progress is read."""

RENDER_TARGET_MS: Final = 50
"""The ticket's target for a regroup or resort, written beside the timings."""

RESORT_CEILING_MS: Final = 250
"""What a resort's median must stay under: room for a busy runner over the target, and far
below the second or more that drawing every row of the large list takes."""

RENDER_ROUNDS: Final = 5
"""How many times each switch is timed; the medians are compared."""

SORT_CHANGE_MS: Final = 1_000
"""How long an untimed sort waits for a change, which two orders that agree never make."""

QUIET_MS: Final = 300
"""How long the rows in view must stay the same before a switch counts as drawn."""

FIRST_CHANGE_MS: Final = 5_000
"""How long a timed switch may take to change any row before it counts as changing none."""

PAGE_LIMIT: Final = 100
"""The page size the server's list is read in."""

PREFIX_ROWS: Final = 150
"""How many rows from the top of a large team's list are compared."""

COLLECT_TIMEOUT_MS: Final = 60_000
"""How long scrolling through one list may take."""

COMPLETENESS_SCRIPT: Final = """
async ([workspaceId, teamId]) => {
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
    if (!database.objectStoreNames.contains('meta')) return null;
    const meta = await new Promise((resolve, reject) => {
      const request = database.transaction('meta', 'readonly').objectStore('meta').getAll();
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    return meta.find((record) => record.key === 'team:' + teamId)?.value.completeness ?? null;
  } finally {
    database.close();
  }
}
"""
"""How much of a team the store holds: `active`, `full`, or null before its open work landed."""

SWITCH_SCRIPT: Final = """
async ({ selector, value, quietMs, firstChangeMs }) => {
  const inView = (node) => {
    const rect = node.getBoundingClientRect();
    return rect.height > 0 && rect.bottom > 0 && rect.top < innerHeight;
  };
  const signature = () => JSON.stringify([
    [...document.querySelectorAll('section[aria-label]')].filter(inView).map((node) => node.ariaLabel),
    [...document.querySelectorAll('[data-row-id]')].filter(inView).map((node) => node.dataset.rowId),
  ]);
  const control = document.querySelector(selector);
  const before = signature();
  let shown = before;
  let drawnAt = null;
  const observer = new MutationObserver(() => {
    const next = signature();
    if (next === shown) return;
    shown = next;
    drawnAt = performance.now();
  });
  observer.observe(document.body, { subtree: true, childList: true, attributes: true });
  const startedAt = performance.now();
  if (value === null) {
    control.click();
  } else {
    control.value = value;
    control.dispatchEvent(new Event('change', { bubbles: true }));
  }
  while (drawnAt === null
    ? performance.now() - startedAt < firstChangeMs
    : performance.now() - drawnAt < quietMs) {
    await new Promise((resolve) => setTimeout(resolve, 20));
  }
  observer.disconnect();
  return shown === before || drawnAt === null ? null : drawnAt - startedAt;
}
"""
"""Changes a display control and answers the milliseconds until the rows in view stopped
changing, layout included, or null when they never changed."""

COLLECT_SCRIPT: Final = """
async ({ expected, whole, timeoutMs }) => {
  const frames = () => new Promise((resolve) => {
    requestAnimationFrame(() => requestAnimationFrame(resolve));
  });
  const deadline = performance.now() + timeoutMs;
  while (document.querySelector('[data-row-id]') === null) {
    if (performance.now() > deadline) return [];
    await frames();
  }
  let scroller = document.querySelector('[data-row-id]').parentElement;
  while (scroller !== null && !['auto', 'scroll'].includes(getComputedStyle(scroller).overflowY)) {
    scroller = scroller.parentElement;
  }
  scroller ??= document.scrollingElement;
  scroller.scrollTop = 0;
  await frames();
  const undrawn = () =>
    [...document.querySelectorAll('[data-window-gap], [data-reserved-rows]')].some((node) => {
      const rect = node.getBoundingClientRect();
      return rect.height > 0 && rect.bottom > 0 && rect.top < innerHeight;
    });
  const ids = new Set();
  while (performance.now() < deadline) {
    if (undrawn()) {
      await frames();
      continue;
    }
    for (const row of document.querySelectorAll('[data-row-id]')) ids.add(row.dataset.rowId);
    if (!whole && ids.size >= expected) break;
    const atEnd = scroller.scrollTop + scroller.clientHeight >= scroller.scrollHeight - 1;
    if (atEnd && ids.size >= expected) break;
    if (!atEnd) scroller.scrollTop += scroller.clientHeight * 0.8;
    await frames();
  }
  scroller.scrollTop = 0;
  await frames();
  return whole ? [...ids] : [...ids].slice(0, expected);
}
"""
"""Scrolls the windowed list from the top and answers its row ids in order."""

type Ordering = Literal[
    "status_asc", "priority_desc", "updated_desc", "created_desc", "completed_desc", "due_asc", "key_asc"
]
"""An order both the Display menu and the list route know by the same name."""


@dataclass(frozen=True)
class SeededTeam:
    """A seeded team.

    Attributes:
        team_id: The team's id.
        key: Its key prefix, the `/team/:key` route segment.
    """

    team_id: str
    key: str


@dataclass(frozen=True)
class ListWorkspace:
    """The seeded workspace the cases read.

    Attributes:
        client: An API client signed in as its owner.
        workspace_id: The workspace's id.
        slug: The `/w/:slug` route segment.
        large: The team whose list is regrouped and resorted.
        ordered: The team whose whole list is compared.
    """

    client: E2EClient
    workspace_id: str
    slug: str
    large: SeededTeam
    ordered: SeededTeam

    @property
    def base(self) -> str:
        """The API path every resource of the workspace is under."""
        return f"/api/workspaces/{self.workspace_id}"


@dataclass(frozen=True)
class ListOrder:
    """One order of a list.

    Attributes:
        ordering: The order's name.
        reverse: Whether it runs backwards.
    """

    ordering: Ordering
    reverse: bool = False


@dataclass(frozen=True)
class Switch:
    """One change in the Display menu that is timed.

    Attributes:
        selector: The control.
        value: The option picked.
    """

    selector: str
    value: str


@dataclass(frozen=True)
class SwitchTiming:
    """How long one switch took.

    Attributes:
        control: The control's selector.
        value: The option picked.
        median_ms: The median round.
        rounds_ms: Every round, in order.
    """

    control: str
    value: str
    median_ms: float
    rounds_ms: list[float]


GROUP_CONTROL: Final = "#display-group"
"""The Display menu's grouping select."""

ORDER_CONTROL: Final = "#display-order"
"""The Display menu's ordering select."""

SWITCHES: Final = (
    Switch(GROUP_CONTROL, "priority"),
    Switch(ORDER_CONTROL, "key_asc"),
    Switch(GROUP_CONTROL, "assignee"),
    Switch(ORDER_CONTROL, "updated_desc"),
    Switch(GROUP_CONTROL, "project"),
    Switch(ORDER_CONTROL, "status_asc"),
    Switch(GROUP_CONTROL, "status"),
    Switch(ORDER_CONTROL, "priority_desc"),
    Switch(GROUP_CONTROL, "none"),
    Switch(ORDER_CONTROL, "updated_desc"),
)
"""One round of switches, which ends in the grouping and order it starts from.

Each changes the rows at the top of the seeded list. Created order is left out because the
seed's newest issues are also its most recently updated, so that switch redraws nothing."""

WHOLE_LIST_ORDERS: Final = (
    ListOrder("updated_desc"),
    ListOrder("updated_desc", reverse=True),
    ListOrder("created_desc"),
    ListOrder("key_asc", reverse=True),
    ListOrder("priority_desc"),
    ListOrder("priority_desc", reverse=True),
    ListOrder("status_asc"),
    ListOrder("completed_desc"),
    ListOrder("due_asc"),
)
"""The orders a whole list is compared in. No seeded issue has a due date, so that one is all ties."""

TOP_ORDERS: Final = (
    ListOrder("updated_desc"),
    ListOrder("created_desc"),
    ListOrder("priority_desc"),
    ListOrder("due_asc"),
)
"""The orders the server reads from an index for one status, so its first rows are the true top."""


def _run_locally(*arguments: str) -> None:
    """Run one of the backend's Python commands against the local stack.

    Args:
        arguments: The arguments after the interpreter.
    """
    environment = {**os.environ, "ENVIRONMENT": "local", "PYTHONPATH": f"{BACKEND_DIRECTORY}{os.pathsep}e2e"}
    result = subprocess.run(
        [sys.executable, *arguments],
        cwd=BACKEND_DIRECTORY,
        env=environment,
        capture_output=True,
        text=True,
        timeout=SEED_TIMEOUT_SECONDS,
        check=False,
    )
    assert result.returncode == 0, f"{arguments} failed: {result.stdout[-400:]} {result.stderr[-400:]}"


def _seed_local_workspace() -> None:
    """Write the local workspace, then turn on the status sort indexes a deployed stack reads.

    The seed writes nothing when this stack already holds the workspace. Without the marker the
    backfill writes, the server sorts only the newest 2,000 issues of a team, so the top of the
    large team's list would not be the true top.
    """
    _run_locally("-m", "webbpulse.seed", "--profile", "local_store_profile:JOB")
    stage = settings.dynamodb_table_prefix.removeprefix("standupless-")
    _run_locally("scripts/backfill_status_sort_indexes.py", "--stage", stage)


@pytest.fixture(scope="module")
def owner_credentials(e2e_env: E2EEnvironment) -> Credentials:
    """The durable e2e user, who owns the seeded workspace.

    Args:
        e2e_env: The run's environment.

    Returns:
        The credentials.
    """
    if not e2e_env.user_password:
        pytest.skip("the seeded workspace belongs to the durable e2e user, which this run has no password for")
    return Credentials(email=e2e_env.user_email, password=e2e_env.user_password)


@pytest.fixture(scope="module")
def lists(anon: E2EClient, e2e_env: E2EEnvironment, owner_credentials: Credentials) -> ListWorkspace:
    """The seeded workspace, seeded first on the local stack.

    Args:
        anon: The anonymous client, which the login signs in.
        e2e_env: The run's environment.
        owner_credentials: The workspace's owner.

    Returns:
        The workspace, named for this run on the local stack, where other modules sign in as its owner.
    """
    if e2e_env.is_local:
        _seed_local_workspace()
    slug = LOCAL_SLUG if e2e_env.is_local else WORKSPACE_SLUG
    large, ordered = (
        (LARGE_TEAM_KEY, ORDERED_TEAM_KEY) if e2e_env.is_local else (HUGE_TEAM_KEY, STAGING_ORDERED_TEAM_KEY)
    )
    client = login(anon, owner_credentials.email, owner_credentials.password).client
    listed = _json_object(client.get("/api/workspaces"), "listing workspaces")
    workspace_id = next((str(row["id"]) for row in listed["workspaces"] if row["slug"] == slug), None)
    if workspace_id is None:
        pytest.fail(f"the durable e2e user has no workspace {slug}; run the seed first")
    if e2e_env.is_local:
        name = f"{e2e_env.resource_prefix}local-store"
        _json_object(client.patch(f"/api/workspaces/{workspace_id}", json={"name": name}), "naming the workspace")
    teams = _json_object(client.get(f"/api/workspaces/{workspace_id}/teams"), "listing teams")["teams"]
    ids = {str(team["key_prefix"]): str(team["id"]) for team in teams}
    return ListWorkspace(
        client=client,
        workspace_id=workspace_id,
        slug=slug,
        large=SeededTeam(team_id=ids[large], key=large),
        ordered=SeededTeam(team_id=ids[ordered], key=ordered),
    )


@pytest.fixture(scope="module")
def list_reads(lists: ListWorkspace) -> HeldRequests:
    """Every read of the issue list route the page makes, held for the page's whole life.

    Args:
        lists: The seeded workspace.

    Returns:
        The held reads, so a row the page shows can only have come from the local store.
    """
    return HeldRequests(method="GET", path_suffix=f"/workspaces/{lists.workspace_id}/issues")


@pytest.fixture(scope="module")
def list_page(
    browser: Browser,
    e2e_env: E2EEnvironment,
    gate_cookies: GateCookies | None,
    login_form: Any,
    owner_credentials: Credentials,
    list_reads: HeldRequests,
) -> Iterator[Page]:
    """One signed-in page with the local store on, shared so the workspace is copied once.

    Args:
        browser: The run's browser.
        e2e_env: The run's environment.
        gate_cookies: The staging web gate cookies, or None where there is no gate.
        login_form: The product's login form locators.
        owner_credentials: The workspace's owner.
        list_reads: Holds the issue list reads.

    Yields:
        The page.
    """
    context = browser.new_context(
        base_url=e2e_env.web_base_url, service_workers="block", viewport={"width": 1440, "height": 900}
    )
    context.set_default_timeout(e2e_env.browser_timeout_ms)
    context.add_init_script(SETUP_SCRIPT)
    if gate_cookies is not None:
        context.add_cookies(_gate_cookie_params(gate_cookies))
    try:
        page = context.new_page()
        page.route("**/*", list_reads.handle)
        try:
            sign_in(page, login_form, e2e_env, owner_credentials)
            yield page
        finally:
            page.unroute_all(behavior="ignoreErrors")
    finally:
        context.close()


def _open_flat_list(
    page: Page, lists: ListWorkspace, team: SeededTeam, clauses: tuple[str, ...] = (), *, whole: bool = True
) -> None:
    """Open a team's ungrouped list and wait until the store holds the team and draws it.

    Args:
        page: The signed-in page.
        lists: The seeded workspace.
        team: The team.
        clauses: The URL's filter clauses.
        whole: False when the clauses leave closed work out, so the store need not hold it.
    """
    shown = {"layout": "list", "group": "none", "sub": "none", "order": "updated_desc", "rev": "0"}
    fixed = {"recency": "0", "done": "1", "archived": "0"}
    query = urlencode([*shown.items(), *fixed.items(), *(("f", clause) for clause in clauses)])
    page.goto(f"/w/{lists.slug}/team/{team.key}?{query}")
    deadline = time.monotonic() + SYNC_TIMEOUT_SECONDS
    held = page.evaluate(COMPLETENESS_SCRIPT, [lists.workspace_id, team.team_id])
    while held != "full" and (whole or held is None):
        if time.monotonic() > deadline:
            pytest.fail(f"the store held {held or 'nothing'} of {team.key} after {SYNC_TIMEOUT_SECONDS} seconds")
        page.wait_for_timeout(SYNC_POLL_MS)
        held = page.evaluate(COMPLETENESS_SCRIPT, [lists.workspace_id, team.team_id])
    page.locator("[data-row-id]").first.wait_for(state="visible")
    page.get_by_role("button", name="Display", exact=True).click()
    page.locator(GROUP_CONTROL).wait_for(state="visible")


def _switch(page: Page, selector: str, value: str | None, *, first_change_ms: int) -> float | None:
    """Change one display control and wait until the rows in view settle.

    Args:
        page: The page, with the Display menu open.
        selector: The control.
        value: The option to pick, or None to press a button.
        first_change_ms: How long to wait for any row to change.

    Returns:
        The milliseconds until the last row in view was drawn, or None when none changed.
    """
    arguments = {"selector": selector, "value": value, "quietMs": QUIET_MS, "firstChangeMs": first_change_ms}
    drawn = page.evaluate(SWITCH_SCRIPT, arguments)
    return None if drawn is None else float(drawn)


def _sort_by(page: Page, order: ListOrder) -> None:
    """Put the open list in one order through the Display menu.

    Args:
        page: The page, with the Display menu open.
        order: The order.
    """
    _switch(page, ORDER_CONTROL, order.ordering, first_change_ms=SORT_CHANGE_MS)
    reverse = page.get_by_role("button", name="Reverse ordering", exact=True)
    if (reverse.get_attribute("aria-pressed") == "true") != order.reverse:
        _switch(page, "button[aria-label='Reverse ordering']", None, first_change_ms=SORT_CHANGE_MS)
    assert reverse.get_attribute("aria-pressed") == str(order.reverse).lower()


def _server_ids(
    lists: ListWorkspace, team: SeededTeam, order: ListOrder, filters: Mapping[str, str], limit: int | None
) -> list[str]:
    """The ids the server lists for one filter and order.

    Args:
        lists: The seeded workspace.
        team: The team.
        order: The order.
        filters: The list route's filter parameters.
        limit: How many ids to read, or None for the whole list.

    Returns:
        The ids, in the server's order.
    """
    params: dict[str, str | int] = {
        **filters,
        "team_id": team.team_id,
        "sort": order.ordering,
        "reverse": str(order.reverse).lower(),
        "limit": PAGE_LIMIT,
    }
    ids: list[str] = []
    while True:
        body = _json_object(lists.client.get(f"{lists.base}/issues", params=params), "the server's list")
        ids.extend(str(row["id"]) for row in body["issues"])
        if limit is not None and len(ids) >= limit:
            return ids[:limit]
        if not body.get("next_cursor"):
            return ids
        params["cursor"] = str(body["next_cursor"])


def _shown_ids(page: Page, expected: int, *, whole: bool) -> list[str]:
    """The ids the open list shows, read by scrolling it from the top.

    Args:
        page: The page on the list.
        expected: How many rows the server listed.
        whole: False to stop after that many rows.

    Returns:
        The ids, in the order shown.
    """
    arguments = {"expected": expected, "whole": whole, "timeoutMs": COLLECT_TIMEOUT_MS}
    return [str(value) for value in page.evaluate(COLLECT_SCRIPT, arguments)]


def _first_difference(shown: list[str], listed: list[str]) -> str:
    """Where two id lists part, for a failure message.

    Args:
        shown: The ids the page shows.
        listed: The ids the server lists.

    Returns:
        The position and the ids there.
    """
    for index, (mine, theirs) in enumerate(zip(shown, listed, strict=False)):
        if mine != theirs:
            return f"row {index} shows {mine}, the server lists {theirs}"
    return f"the page shows {len(shown)} rows, the server lists {len(listed)}"


def test_regrouping_and_resorting_a_large_list_asks_no_server(
    list_page: Page,
    list_reads: HeldRequests,
    lists: ListWorkspace,
    published_artifacts_dir: Path,
    record_property: Callable[[str, object], None],
) -> None:
    """Every regroup and resort of a large list is drawn from the store, and a resort quickly.

    The time runs from the change in the Display menu to the last change of the rows in view,
    layout included. Every switch's rounds and median are written beside the browser artifacts
    with the target, and the medians go in the test report too.
    Only the resorts are held to a ceiling: a regroup still mounts every row of the list before
    it windows them, whatever the rows were read from.

    Args:
        list_page: The signed-in page.
        list_reads: The issue list reads the page made.
        lists: The seeded workspace.
        published_artifacts_dir: Where the timings are written.
        record_property: Adds a median to the test report.
    """
    _open_flat_list(list_page, lists, lists.large)
    asked = len(list_reads.held)
    rounds: dict[Switch, list[float]] = {switch: [] for switch in SWITCHES}
    for _ in range(RENDER_ROUNDS):
        for switch in SWITCHES:
            drawn = _switch(list_page, switch.selector, switch.value, first_change_ms=FIRST_CHANGE_MS)
            assert drawn is not None, f"{switch.selector} {switch.value} changed no row in view"
            rounds[switch].append(round(drawn, 1))
    timings = [
        SwitchTiming(
            control=switch.selector,
            value=switch.value,
            median_ms=statistics.median(drawn),
            rounds_ms=drawn,
        )
        for switch, drawn in rounds.items()
    ]
    report = {"target_ms": RENDER_TARGET_MS, "switches": [asdict(timing) for timing in timings]}
    path = published_artifacts_dir / "local-store-render.json"
    path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    for timing in timings:
        record_property(f"{timing.control} {timing.value} median ms", timing.median_ms)

    assert len(list_reads.held) == asked, "regrouping or resorting asked the server for the issue list"
    slow = [timing for timing in timings if timing.control == ORDER_CONTROL and timing.median_ms >= RESORT_CEILING_MS]
    assert not slow, f"resorts over {RESORT_CEILING_MS} ms: {slow}"


def test_a_whole_list_is_ordered_as_the_server_orders_it(list_page: Page, lists: ListWorkspace) -> None:
    """A team's top level issues show in the server's order for every sort compared.

    Args:
        list_page: The signed-in page.
        lists: The seeded workspace.
    """
    _open_flat_list(list_page, lists, lists.ordered, ("parent.is:none",))
    for order in WHOLE_LIST_ORDERS:
        listed = _server_ids(lists, lists.ordered, order, {"parent_id": "none"}, None)
        _sort_by(list_page, order)
        shown = _shown_ids(list_page, len(listed), whole=True)
        assert shown == listed, f"{order}: {_first_difference(shown, listed)}"


def test_the_top_of_a_large_list_is_the_servers(list_page: Page, lists: ListWorkspace) -> None:
    """One status of a large team shows the server's first rows, in its order.

    Above 2,000 issues the server sorts a whole team a stretch at a time, so only the orders
    it reads from an index, for one status, have a true top to compare with.

    Args:
        list_page: The signed-in page.
        lists: The seeded workspace.
    """
    path = f"{lists.base}/teams/{lists.large.team_id}/statuses"
    statuses = _json_object(lists.client.get(path), "the team's statuses")
    backlog = next(
        str(status["id"])
        for status in statuses.get("statuses", statuses.get("items", []))
        if status["category"] == "backlog"
    )
    filters = {"status_id": backlog, "parent_id": "none"}
    _open_flat_list(list_page, lists, lists.large, (f"status.is:{backlog}", "parent.is:none"), whole=False)
    for order in TOP_ORDERS:
        listed = _server_ids(lists, lists.large, order, filters, PREFIX_ROWS)
        _sort_by(list_page, order)
        shown = _shown_ids(list_page, len(listed), whole=False)
        assert shown == listed, f"{order}: {_first_difference(shown, listed)}"
