"""A long issue list keeps its place while it is scrolled fast and while groups grow above the reader.

The list draws only the rows near the viewport and holds the rest open (STUP-1177), and it
keeps its own scroll anchor because WebKit has no `overflow-anchor`. The unit tests mock the
layout both depend on, so these cases drive a real one.

The first case opens the list with a lower group read before the long one above it, and the
list must stay at its top.

The second flicks past a status group of three pages in the run's own browser, then
returns to the group's end. The reader's rows must stay put while the pages passed over
land, nothing blank may be left in view, every issue must be accounted for, and the page
must still hold only a window of them.

The third crosses the group in one jump, which lands where no row is drawn yet, and the
fourth in shorter steps in WebKit. An exact count reserves a group's full height, so nothing
moves and the anchor has nothing to do. The group's count is therefore answered as a floor,
its second page is held until the reader is past it, and it then grows above them by
thousands of pixels.

The last walks a board down its long column. Cards differ in height, so a column measures the
ones it has drawn and estimates the rest; no stretch of it may be left blank and no card missed.

All need hundreds of issues, and some need the WebKit build only the local stack's CI job
installs, so they run on the local stack.
"""

from __future__ import annotations

import secrets
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final
from urllib.parse import parse_qs, urlparse

import pytest
from webbpulse.e2e.browser import browser_is_available, sign_in

if TYPE_CHECKING:
    from playwright.sync_api import Browser, Page, Playwright, Request, Route

pytestmark = [pytest.mark.e2e_writes]

TEAM_KEY: Final = "LW"
"""The key prefix of the team whose list is scrolled."""

LONG_GROUP: Final = "Todo"
"""The status whose group spans several pages, drawn first."""

NEXT_GROUP: Final = "In Progress"
"""The status whose group follows the long one, where the reader lands."""

PAGE_SIZE: Final = 100
"""How many issues the list reads per page of a group."""

LONG_GROUP_ISSUES: Final = 240
"""Three pages of the long group."""

NEXT_GROUP_ISSUES: Final = 60
"""Enough rows below the long group to scroll it out of view."""

MAX_DRAWN_ROWS: Final = 150
"""More rows than the windows of both groups draw at this viewport, and far fewer than the list holds."""

VIEWPORT_HEIGHT: Final = 720
"""The browser viewport's height in pixels."""

FLICK_PX: Final = 500
"""How far one flick of the wheel scrolls, less than the list is tall so no flick jumps over a group's end."""

BOARD_STEP_PX: Final = 300
"""How far one step down the board scrolls, less than its height so every card comes into view."""

MAX_BOARD_STEPS: Final = 150
"""More steps than the long column takes to cross."""

MAX_DRAWN_CARDS: Final = 80
"""More cards than one column's window draws at this viewport, and far fewer than the column holds."""

MAX_FLICKS: Final = 20
"""More flicks than the whole list takes to cross."""

JUMP_PX: Final = 4_880
"""A jump from the top of the list past one page of the long group, into the group below."""

ANCHOR_TOLERANCE_PX: Final = 2.0
"""How far a row may drift from where the reader left it, for sub-pixel rounding."""

LIST_FUNCTIONS: Final = """
  const scroller = () => {
    let at = document.querySelector('li[data-row-id]')?.parentElement ?? null;
    while (at !== null && !['auto', 'scroll'].includes(getComputedStyle(at).overflowY)) at = at.parentElement;
    return at ?? document.documentElement;
  };
  const inView = (element) => {
    const box = element.getBoundingClientRect();
    const view = scroller().getBoundingClientRect();
    return box.height > 0 && box.bottom > view.top + 1 && box.top < Math.min(view.bottom, innerHeight) - 1;
  };
  const section = (label) => document.querySelector(`section[aria-label="${label}"]`);
"""
"""The page functions the scripts below share."""

SETTLED_SCRIPT: Final = f"""
() => {{
  {LIST_FUNCTIONS}
  const rows = [...document.querySelectorAll('li[data-row-id]')];
  const blanks = [...document.querySelectorAll('[data-window-gap], [data-reserved-rows]')];
  return rows.some(inView) && !blanks.some(inView);
}}
"""
"""True once rows are in view and no gap or reserved space is."""

GROUP_SCRIPT: Final = f"""
(label) => {{
  {LIST_FUNCTIONS}
  const group = section(label);
  const ids = [...group.querySelectorAll('li[data-row-id]')].map((row) => row.dataset.rowId);
  const sum = (name) => [...group.querySelectorAll(`[data-${{name}}]`)]
    .reduce((total, element) => total + Number(element.getAttribute(`data-${{name}}`)), 0);
  return {{
    drawn: ids.length,
    distinct: new Set(ids).size,
    gaps: sum('window-gap'),
    reserved: sum('reserved-rows'),
    height: group.getBoundingClientRect().height,
  }};
}}
"""
"""How a group's rows are held: drawn, in window gaps, and reserved for pages not read yet."""

HELD_ROWS_SCRIPT: Final = f"""
([label, count]) => {{
  {LIST_FUNCTIONS}
  const group = section(label);
  const gaps = [...group.querySelectorAll('[data-window-gap]')]
    .reduce((total, gap) => total + Number(gap.dataset.windowGap), 0);
  return group.querySelectorAll('li[data-row-id]').length + gaps >= count;
}}
"""
"""True once a group has read at least `count` rows, drawn or held in gaps."""

FIRST_IN_VIEW_SCRIPT: Final = f"""
(label) => {{
  {LIST_FUNCTIONS}
  const row = [...section(label).querySelectorAll('li[data-row-id]')].find(inView);
  return row === undefined ? null : {{ id: row.dataset.rowId, top: row.getBoundingClientRect().top }};
}}
"""
"""The first row of a group in view, and where its top sits, or null when the group is out of view."""

SCROLLED_SCRIPT: Final = f"() => {{ {LIST_FUNCTIONS} return scroller().scrollTop; }}"
"""How far down the list is scrolled."""

SCROLL_TO_SCRIPT: Final = f"(top) => {{ {LIST_FUNCTIONS} scroller().scrollTop = top; }}"
"""Scrolls the list to `top` pixels in one jump."""

ROW_TOP_SCRIPT: Final = """
(id) => document.querySelector(`li[data-row-id="${id}"]`)?.getBoundingClientRect().top ?? null
"""
"""Where a row's top sits, or null when it is not drawn."""

GROUP_END_SCRIPT: Final = f"""
([label, offset]) => {{
  {LIST_FUNCTIONS}
  const view = scroller();
  view.scrollBy(0, section(label).getBoundingClientRect().bottom - view.getBoundingClientRect().top + offset);
}}
"""
"""Scrolls a group's end to `offset` pixels above the list's top edge, or below it when negative."""

CARDS_IN_VIEW_SCRIPT: Final = f"""
(label) => {{
  {LIST_FUNCTIONS}
  const column = document.querySelector(`ul[aria-label="${{label}}"]`);
  const view = scroller();
  return {{
    seen: [...column.querySelectorAll('li[data-row-id]')].filter(inView).map((card) => card.dataset.rowId),
    drawn: column.querySelectorAll('li[data-row-id]').length,
    atEnd: view.scrollTop + view.clientHeight >= view.scrollHeight - 1,
  }};
}}
"""
"""The cards of a column in view, how many it draws, and whether the board is scrolled to its end."""

SCROLL_BY_SCRIPT: Final = f"(by) => {{ {LIST_FUNCTIONS} scroller().scrollBy(0, by); }}"
"""Scrolls the list or board by `by` pixels."""

NEXT_FRAMES_SCRIPT: Final = """
() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))))
"""
"""Lets the frame that measures a scroll run, and the one that draws it."""


@dataclass(frozen=True)
class LongListWorkspace:
    """What the seed created for the long list cases.

    Attributes:
        workspace_id: The workspace's id.
        slug: The workspace's slug, the `/w/:slug` route segment.
        long_status_id: The status the long group lists.
    """

    workspace_id: str
    slug: str
    long_status_id: str


@dataclass(frozen=True)
class RowPlace:
    """A row the reader can see.

    Attributes:
        row_id: The issue's id.
        top: Where the row's top sits against the viewport.
    """

    row_id: str
    top: float


@dataclass(frozen=True)
class GroupRows:
    """How one group's rows are held in the page.

    Attributes:
        drawn: Rows in the document.
        distinct: How many different issues those rows are.
        gaps: Rows read but held open by the window.
        reserved: Rows counted but not read yet.
        height: The group's height in pixels.
    """

    drawn: int
    distinct: int
    gaps: int
    reserved: int
    height: float


@dataclass
class LaterPages:
    """The long group's reads, its later pages held until released.

    Attributes:
        workspace: The seeded workspace.
        floor_total: True to answer the group's count as a floor, False to answer it as exact.
        lands_last: True to hold the first page until the group below is drawn.
        held: The later page reads held so far.
        released: True once later pages pass at once.
    """

    workspace: LongListWorkspace
    floor_total: bool
    lands_last: bool = False
    held: list[Route] = field(default_factory=list)
    released: bool = False

    def handle(self, route: Route, request: Request) -> None:
        """Hold a later page of the long group, count its first page, and pass every other request.

        The stream that maintains the counts does not run on the local stack, which answers
        zero for them, so page one is given the count a deployed stage would answer.

        Args:
            route: The intercepted route.
            request: Its request.
        """
        url = urlparse(request.url)
        query = parse_qs(url.query)
        reads_group = (
            request.method == "GET"
            and url.path.rstrip("/").endswith(f"/workspaces/{self.workspace.workspace_id}/issues")
            and query.get("status_id") == [self.workspace.long_status_id]
            and "updated_since" not in query
        )
        if not reads_group:
            route.fallback()
        elif "cursor" not in query:
            if self.lands_last:
                request.frame.locator(f'section[aria-label="{NEXT_GROUP}"] li[data-row-id]').first.wait_for()
            answer = route.fetch()
            counted = {"total": LONG_GROUP_ISSUES, "total_is_lower_bound": self.floor_total}
            route.fulfill(response=answer, json={**answer.json(), **counted})
        elif self.released:
            route.fallback()
        else:
            self.held.append(route)

    def release(self) -> None:
        """Let every held page through, and every later one at once."""
        self.released = True
        for route in self.held:
            route.fallback()
        self.held.clear()


def _created(response: Any, what: str) -> dict[str, Any]:
    """The JSON body of a create call, failing the run with the status when it did not succeed.

    Args:
        response: The httpx response.
        what: What was being created, for the failure message.

    Returns:
        The decoded body.
    """
    if response.status_code not in (200, 201):
        pytest.fail(f"seeding {what} answered {response.status_code}: {response.text[:300]}")
    return dict(response.json())


@pytest.fixture(scope="module")
def long_list_workspace(
    api: Any,
    e2e_env: Any,
    schedule_workspace_deletion: Callable[[str], None],
) -> Iterator[LongListWorkspace]:
    """A workspace whose one team has a group of three pages above a shorter group.

    Args:
        api: The signed-in API client.
        e2e_env: The run's environment.
        schedule_workspace_deletion: Schedules the workspace's deletion at teardown.

    Yields:
        The seeded workspace.
    """
    if e2e_env.environment != "local" or e2e_env.read_only:
        pytest.skip("the long list needs hundreds of issues, which only the local stack seeds")
    slug = f"{e2e_env.resource_prefix}window-{secrets.token_hex(4)}".replace("_", "-")[-40:].strip("-")
    workspace = _created(api.post("/api/workspaces", json={"name": slug, "slug": slug}), "workspace")
    workspace_id = str(workspace["id"])
    base = f"/api/workspaces/{workspace_id}"
    try:
        team = _created(api.post(f"{base}/teams", json={"name": "Windowing", "key_prefix": TEAM_KEY}), "team")
        listed = api.get(f"{base}/teams/{team['id']}/statuses")
        assert listed.status_code == 200, f"reading the statuses answered {listed.status_code}"
        body = listed.json()
        statuses = body if isinstance(body, list) else body.get("statuses", body.get("items", []))
        status_ids = {str(status["name"]): str(status["id"]) for status in statuses}
        for name, count in ((LONG_GROUP, LONG_GROUP_ISSUES), (NEXT_GROUP, NEXT_GROUP_ISSUES)):
            for number in range(1, count + 1):
                issue = {"team_id": team["id"], "title": f"{name} {number:03d}", "status_id": status_ids[name]}
                _created(api.post(f"{base}/issues", json=issue), "issue")
        yield LongListWorkspace(
            workspace_id=workspace_id,
            slug=str(workspace["slug"]),
            long_status_id=status_ids[LONG_GROUP],
        )
    finally:
        schedule_workspace_deletion(workspace_id)


@pytest.fixture(scope="module")
def webkit(playwright: Playwright, e2e_env: Any) -> Iterator[Browser]:
    """A WebKit browser beside the run's own, skipping where that build is not installed.

    Args:
        playwright: The run's Playwright driver.
        e2e_env: The run's environment.

    Yields:
        The browser.
    """
    unavailable = browser_is_available("webkit", headless=e2e_env.headless)
    if unavailable:
        pytest.skip(unavailable)
    instance = playwright.webkit.launch(headless=e2e_env.headless)
    try:
        yield instance
    finally:
        instance.close()


@contextmanager
def _list_page(
    browser: Browser,
    e2e_env: Any,
    login_form: Any,
    credentials: Any,
    pages: LaterPages,
) -> Iterator[Page]:
    """Open the team's list, signed in, in a fresh context whose group reads go through `pages`.

    Args:
        browser: The browser to open it in.
        e2e_env: The run's environment.
        login_form: The product's login form locators.
        credentials: The run user's credentials.
        pages: Handles the long group's reads.

    Yields:
        The page, its first rows in view.
    """
    context = browser.new_context(
        base_url=e2e_env.web_base_url,
        viewport={"width": 1280, "height": VIEWPORT_HEIGHT},
        service_workers="block",
    )
    context.set_default_timeout(e2e_env.browser_timeout_ms)
    try:
        page = context.new_page()
        sign_in(page, login_form, e2e_env, credentials)
        page.route("**/*", pages.handle)
        page.goto(f"/w/{pages.workspace.slug}/team/{TEAM_KEY}")
        for label, count in ((LONG_GROUP, PAGE_SIZE), (NEXT_GROUP, NEXT_GROUP_ISSUES)):
            page.locator(f'section[aria-label="{label}"]').wait_for(state="attached")
            page.wait_for_function(HELD_ROWS_SCRIPT, arg=[label, count])
        page.wait_for_function(SETTLED_SCRIPT)
        yield page
    finally:
        context.close()


def _group(page: Page, label: str) -> GroupRows:
    """How a group's rows are held now.

    Args:
        page: The page on the list.
        label: The group's name.

    Returns:
        The group's counts and height.
    """
    return GroupRows(**page.evaluate(GROUP_SCRIPT, label))


def _first_in_view(page: Page, label: str) -> RowPlace | None:
    """The first row of a group the reader can see.

    Args:
        page: The page on the list.
        label: The group's name.

    Returns:
        The row and its place, or None when the group is out of view.
    """
    found = page.evaluate(FIRST_IN_VIEW_SCRIPT, label)
    return None if found is None else RowPlace(row_id=str(found["id"]), top=float(found["top"]))


def _wait_for_held_page(page: Page, pages: LaterPages) -> None:
    """Wait until the list has asked for a later page of the long group.

    Args:
        page: The page on the list.
        pages: The long group's reads.
    """
    for _ in range(100):
        if pages.held:
            return
        page.wait_for_timeout(100)
    pytest.fail(f"passing the end of {LONG_GROUP} asked for no later page")


def _assert_unmoved(page: Page, before: RowPlace) -> None:
    """The row the reader was on is still where they left it.

    Args:
        page: The page on the list.
        before: The row and where it was.
    """
    page.evaluate(NEXT_FRAMES_SCRIPT)
    top = page.evaluate(ROW_TOP_SCRIPT, before.row_id)
    assert top is not None, "the row the reader was on is no longer drawn"
    assert abs(float(top) - before.top) <= ANCHOR_TOLERANCE_PX, (
        f"the row the reader was on moved from {before.top} to {top} as {LONG_GROUP} loaded above it"
    )


@pytest.mark.parametrize("engine", ["browser", "webkit"])
def test_a_list_opens_at_its_top_when_a_lower_group_lands_first(
    engine: str,
    request: pytest.FixtureRequest,
    e2e_env: Any,
    login_form: Any,
    credentials: Any,
    long_list_workspace: LongListWorkspace,
) -> None:
    """A list nobody has scrolled stays at its top when a long group lands above one already drawn.

    Args:
        engine: The fixture that supplies the browser.
        request: Reads that fixture.
        e2e_env: The run's environment.
        login_form: The product's login form locators.
        credentials: The run user's credentials.
        long_list_workspace: The seeded workspace.
    """
    browser: Browser = request.getfixturevalue(engine)
    pages = LaterPages(workspace=long_list_workspace, floor_total=True, lands_last=True)
    with _list_page(browser, e2e_env, login_form, credentials, pages) as page:
        page.evaluate(NEXT_FRAMES_SCRIPT)
        assert page.evaluate(SCROLLED_SCRIPT) == 0, "the list opened scrolled down"
        assert _first_in_view(page, LONG_GROUP) is not None, f"{LONG_GROUP} is not in view"


def test_a_fast_scroll_past_a_long_group_keeps_its_place(
    browser: Browser,
    e2e_env: Any,
    login_form: Any,
    credentials: Any,
    long_list_workspace: LongListWorkspace,
) -> None:
    """Flicking past a three page group leaves the reader's rows still, with no blanks and no rows lost.

    Args:
        browser: The run's browser.
        e2e_env: The run's environment.
        login_form: The product's login form locators.
        credentials: The run user's credentials.
        long_list_workspace: The seeded workspace.
    """
    pages = LaterPages(workspace=long_list_workspace, floor_total=False)
    with _list_page(browser, e2e_env, login_form, credentials, pages) as page:
        page.locator(f'section[aria-label="{LONG_GROUP}"] li[data-row-id]').first.hover()
        for _ in range(MAX_FLICKS):
            page.mouse.wheel(0, FLICK_PX)
            page.evaluate(NEXT_FRAMES_SCRIPT)
            if _first_in_view(page, LONG_GROUP) is None and _first_in_view(page, NEXT_GROUP) is not None:
                break
        _wait_for_held_page(page, pages)
        page.wait_for_function(SETTLED_SCRIPT)
        reader = _first_in_view(page, NEXT_GROUP)
        assert reader is not None, f"{MAX_FLICKS} flicks did not reach {NEXT_GROUP}"

        pages.release()
        page.wait_for_function(HELD_ROWS_SCRIPT, arg=[LONG_GROUP, 2 * PAGE_SIZE])
        _assert_unmoved(page, reader)

        page.evaluate(GROUP_END_SCRIPT, [LONG_GROUP, -VIEWPORT_HEIGHT / 2])
        page.wait_for_function(HELD_ROWS_SCRIPT, arg=[LONG_GROUP, LONG_GROUP_ISSUES])
        page.wait_for_function(SETTLED_SCRIPT)
        ended = _group(page, LONG_GROUP)
        assert (ended.drawn + ended.gaps, ended.reserved) == (LONG_GROUP_ISSUES, 0)
        assert ended.distinct == ended.drawn, "an issue is drawn twice"
        assert page.locator("li[data-row-id]").count() <= MAX_DRAWN_ROWS


@pytest.mark.parametrize("engine", ["browser", "webkit"])
def test_one_long_jump_past_a_group_keeps_its_place(
    engine: str,
    request: pytest.FixtureRequest,
    e2e_env: Any,
    login_form: Any,
    credentials: Any,
    long_list_workspace: LongListWorkspace,
) -> None:
    """One jump to rows not drawn yet still holds the reader's row as the group above grows.

    Args:
        engine: The fixture that supplies the browser.
        request: Reads that fixture.
        e2e_env: The run's environment.
        login_form: The product's login form locators.
        credentials: The run user's credentials.
        long_list_workspace: The seeded workspace.
    """
    browser: Browser = request.getfixturevalue(engine)
    pages = LaterPages(workspace=long_list_workspace, floor_total=True)
    with _list_page(browser, e2e_env, login_form, credentials, pages) as page:
        page.evaluate(GROUP_END_SCRIPT, [LONG_GROUP, -VIEWPORT_HEIGHT / 2])
        _wait_for_held_page(page, pages)
        page.evaluate(SCROLL_TO_SCRIPT, 0)
        page.evaluate(NEXT_FRAMES_SCRIPT)
        page.wait_for_function(SETTLED_SCRIPT)

        page.evaluate(SCROLL_TO_SCRIPT, JUMP_PX)
        page.evaluate(NEXT_FRAMES_SCRIPT)
        page.wait_for_function(SETTLED_SCRIPT)
        reader = _first_in_view(page, NEXT_GROUP)
        assert reader is not None, f"the jump did not reach {NEXT_GROUP}"
        assert _first_in_view(page, LONG_GROUP) is None, f"{LONG_GROUP} is still in view"

        pages.release()
        page.wait_for_function(HELD_ROWS_SCRIPT, arg=[LONG_GROUP, 2 * PAGE_SIZE])
        _assert_unmoved(page, reader)


def test_webkit_keeps_the_reader_in_place_as_a_group_grows_above(
    webkit: Browser,
    e2e_env: Any,
    login_form: Any,
    credentials: Any,
    long_list_workspace: LongListWorkspace,
) -> None:
    """A group with only a floor for its count grows above the reader without moving their rows.

    Args:
        webkit: The WebKit browser.
        e2e_env: The run's environment.
        login_form: The product's login form locators.
        credentials: The run user's credentials.
        long_list_workspace: The seeded workspace.
    """
    pages = LaterPages(workspace=long_list_workspace, floor_total=True)
    with _list_page(webkit, e2e_env, login_form, credentials, pages) as page:
        assert _group(page, LONG_GROUP).reserved == 0, "a floor count reserved rows, so the group cannot grow"

        page.evaluate(GROUP_END_SCRIPT, [LONG_GROUP, -VIEWPORT_HEIGHT / 2])
        _wait_for_held_page(page, pages)
        page.evaluate(GROUP_END_SCRIPT, [LONG_GROUP, VIEWPORT_HEIGHT / 4])
        page.wait_for_function(SETTLED_SCRIPT)
        page.evaluate(NEXT_FRAMES_SCRIPT)
        reader = _first_in_view(page, NEXT_GROUP)
        assert reader is not None, f"{NEXT_GROUP} is not in view"
        assert _first_in_view(page, LONG_GROUP) is None, f"{LONG_GROUP} is still in view"
        before = _group(page, LONG_GROUP)

        pages.release()
        page.wait_for_function(HELD_ROWS_SCRIPT, arg=[LONG_GROUP, 2 * PAGE_SIZE])
        _assert_unmoved(page, reader)
        grown = _group(page, LONG_GROUP).height - before.height
        assert grown > VIEWPORT_HEIGHT, f"{LONG_GROUP} grew by only {grown}px, so the anchor was not tested"


@pytest.mark.parametrize("engine", ["browser", "webkit"])
def test_walking_down_a_board_shows_every_card_and_no_blanks(
    engine: str,
    request: pytest.FixtureRequest,
    e2e_env: Any,
    login_form: Any,
    credentials: Any,
    long_list_workspace: LongListWorkspace,
) -> None:
    """A long column shows each of its cards on the way down while only a window of them is drawn.

    Args:
        engine: The fixture that supplies the browser.
        request: Reads that fixture.
        e2e_env: The run's environment.
        login_form: The product's login form locators.
        credentials: The run user's credentials.
        long_list_workspace: The seeded workspace.
    """
    browser: Browser = request.getfixturevalue(engine)
    pages = LaterPages(workspace=long_list_workspace, floor_total=False, released=True)
    with _list_page(browser, e2e_env, login_form, credentials, pages) as page:
        page.goto(f"/w/{long_list_workspace.slug}/team/{TEAM_KEY}?layout=board")
        page.locator(f'ul[aria-label="{LONG_GROUP}"] li[data-row-id]').first.wait_for()
        seen: set[str] = set()
        for _ in range(MAX_BOARD_STEPS):
            page.evaluate(NEXT_FRAMES_SCRIPT)
            page.wait_for_function(SETTLED_SCRIPT)
            cards = page.evaluate(CARDS_IN_VIEW_SCRIPT, LONG_GROUP)
            assert cards["drawn"] <= MAX_DRAWN_CARDS, f"the column draws {cards['drawn']} cards"
            seen.update(cards["seen"])
            if cards["atEnd"]:
                break
            page.evaluate(SCROLL_BY_SCRIPT, BOARD_STEP_PX)
        assert len(seen) == LONG_GROUP_ISSUES, f"{len(seen)} of {LONG_GROUP_ISSUES} cards came into view"
