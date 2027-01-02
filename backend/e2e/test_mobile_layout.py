"""The rendered phone layout of the mobile app shell, checked in a real browser.

STUP-764, STUP-767, STUP-769 and STUP-771 fixed how the app lays out inside the iOS and
Android shells. Their unit and guard tests pin the CSS rules and class names, but none of
them renders the result at phone size, so a change that keeps the class and breaks the
layout would pass them. These cases render it. STUP-1308 adds the issue list row, whose
title a parent key and a run of chips used to cover. STUP-1440 and STUP-1441 add the page
header, whose buttons used to cover the page's name and each other, and the inbox row, whose
buttons used to leave its title a letter or two.

Each case runs in a phone context: a 390x844 viewport with `is_mobile` and `has_touch`,
which makes Chromium match `(pointer: coarse)` the way a touch screen does. The shell's
own marker and insets are injected before the app boots, the way the Android shell does
it: `html[data-mobile-shell]` plus `--safe-area-inset-top` and `--safe-area-inset-bottom`
on the root element. The layout rules read those variables ahead of `env()`, so the
browser lays the page out as the app would on a notched phone.

The workspace, its team, a parent issue whose sub-issues have keys of different lengths,
enough issues to make the list scroll, and a project document are created through the
product's own routes and scheduled for deletion afterwards.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

import pytest
from playwright.sync_api import Error as PlaywrightError
from webbpulse.e2e.browser import sign_in
from webbpulse.e2e.gate import GateCookies
from webbpulse.e2e.xdist import worker_id

if TYPE_CHECKING:
    from playwright._impl._api_structures import SetCookieParam
    from playwright.sync_api import Browser, BrowserContext, Locator, Page, Route

pytestmark = [pytest.mark.e2e_writes]

PHONE_WIDTH: Final = 390
"""The phone viewport's width in CSS pixels, an iPhone 14 or 15."""

PHONE_HEIGHT: Final = 844
"""The phone viewport's height in CSS pixels."""

TOP_INSET: Final = 47
"""The status bar inset injected as `--safe-area-inset-top`, in pixels."""

BOTTOM_INSET: Final = 34
"""The home indicator inset injected as `--safe-area-inset-bottom`, in pixels."""

TOLERANCE: Final = 1.0
"""How far two measured positions may differ and still count as equal, in pixels."""

TEAM_KEY: Final = "PH"
"""The key prefix of the team the phone cases file issues in."""

LIST_ISSUES: Final = 30
"""How many issues the team holds in total, enough that its list scrolls on a phone."""

FIRST_CHILD: Final = 2
"""The sequence number of the parent's first sub-issue, whose key is one digit long."""

SECOND_CHILD: Final = 10
"""The sequence number of the parent's second sub-issue, whose key is two digits long."""

MOBILE_SHELL_SCRIPT: Final = f"""
(() => {{
  const apply = () => {{
    const root = document.documentElement;
    if (root === null) return false;
    root.setAttribute('data-mobile-shell', '');
    root.style.setProperty('--safe-area-inset-top', '{TOP_INSET}px');
    root.style.setProperty('--safe-area-inset-bottom', '{BOTTOM_INSET}px');
    return true;
  }};
  if (!apply()) {{
    new MutationObserver((_, observer) => {{
      if (apply()) observer.disconnect();
    }}).observe(document, {{ childList: true }});
  }}
}})();
"""
"""Marks the page as the mobile shell and sets its insets before any app script runs.

An init script runs before the parser has created the root element, so it waits for it.
"""

SHELL_STATE_SCRIPT: Final = """
() => [
  document.documentElement.hasAttribute('data-mobile-shell'),
  getComputedStyle(document.documentElement).getPropertyValue('--safe-area-inset-top').trim(),
  getComputedStyle(document.documentElement).getPropertyValue('--safe-area-inset-bottom').trim(),
]
"""
"""The mobile shell marker and the two injected insets, as the page sees them."""

SCROLL_TO_END_SCRIPT: Final = """
(panel) => {
  const rows = panel.querySelectorAll('[data-row-id]');
  const last = rows[rows.length - 1];
  if (last === undefined) return 0;
  let scrolled = 0;
  for (let node = last.parentElement; node !== null; node = node.parentElement) {
    if (node.scrollHeight > node.clientHeight + 1) {
      node.scrollTop = node.scrollHeight;
      scrolled += 1;
    }
  }
  return scrolled;
}
"""
"""Scrolls every scrollable ancestor of the panel's last row to its end, counting them."""

LAST_ROW_BOTTOM_SCRIPT: Final = """
(panel) => {
  const rows = panel.querySelectorAll('[data-row-id]');
  const last = rows[rows.length - 1];
  return last === undefined ? null : last.getBoundingClientRect().bottom;
}
"""
"""The bottom edge of the last issue row the panel renders, or null when it has none."""

OUTER_SCROLLER_SCRIPT: Final = """
(panel) => {
  const rows = panel.querySelectorAll('[data-row-id]');
  const last = rows[rows.length - 1];
  if (last === undefined) return null;
  let outer = null;
  for (let node = last.parentElement; node !== null && panel.contains(node); node = node.parentElement) {
    if (node.scrollHeight > node.clientHeight + 1) outer = node;
  }
  if (outer === null) return null;
  return [outer.getBoundingClientRect().bottom, parseFloat(getComputedStyle(outer, '::after').height) || 0];
}
"""
"""The bottom edge of the outermost scroller holding the panel's rows, and its end spacer's height."""

ROW_WIDTHS: Final = (360, 375, 390, 430)
"""The phone widths a crowded issue row is measured at, in CSS pixels."""

MIN_TITLE_WIDTH: Final = 80
"""The narrowest a row's title may be drawn and still read, in pixels."""

CROWDED_TITLE: Final = "Keep issue titles readable in narrow list rows on phones"
"""The title of the crowded rows, long enough to need every pixel a phone gives it."""

EVERY_PROPERTY: Final = (
    "id,status,priority,assignee,labels,sub_issues,project,links,estimate,"
    "start_date,due_date,sla,created_at,updated_at,time_in_status"
)
"""The `props` parameter that turns on every row property the seed fills."""

BREACHED_SLA: Final = {
    "sla_status": "breached",
    "sla_started_at": "2026-01-01T00:00:00+00:00",
    "sla_breaches_at": "2026-01-02T00:00:00+00:00",
}
"""The fields an issue past its SLA deadline carries, which draw the widest SLA chip."""

ROW_LAYOUT_SCRIPT: Final = """
(row) => {
  const bounds = row.getBoundingClientRect();
  const title = row.querySelector("a[data-hover='parent']");
  const drawn = (element) => {
    const box = element.getBoundingClientRect();
    let [left, top, right, bottom] = [box.left, box.top, box.right, box.bottom];
    for (let node = element.parentElement; node !== null && node !== row; node = node.parentElement) {
      if (getComputedStyle(node).overflowX === 'visible') continue;
      const clip = node.getBoundingClientRect();
      left = Math.max(left, clip.left);
      top = Math.max(top, clip.top);
      right = Math.min(right, clip.right);
      bottom = Math.min(bottom, clip.bottom);
    }
    return { left, right, seen: right - left > 0.5 && bottom - top > 0.5 };
  };
  const titleBox = drawn(title);
  const others = [...row.querySelectorAll('*')]
    .filter((element) => !title.contains(element) && !element.contains(title))
    .filter((element) => element.closest('.sr-only, [data-slot="tree"]') === null)
    .map((element) => ({ name: element.textContent || element.tagName, box: drawn(element) }))
    .filter(({ box }) => box.seen);
  const covers = (box) => Math.min(box.right, titleBox.right) - Math.max(box.left, titleBox.left) > 1;
  return {
    titleWidth: titleBox.right - titleBox.left,
    covering: others.filter(({ box }) => covers(box)).map(({ name }) => name),
    outside: others.filter(({ box }) => box.right > bounds.right + 1).map(({ name }) => name),
    overflow: row.scrollWidth - row.clientWidth,
  };
}
"""
"""How wide a row draws its title, and what else in the row covers it or leaves the row."""

HEADER_WIDTHS: Final = (360, 402, 440)
"""The phone widths a page header is measured at, in CSS pixels."""

HEADER_LAYOUT_SCRIPT: Final = """
(heading) => {
  const bar = heading.closest('header').firstElementChild;
  const box = (element) => {
    const { left, top, right, bottom } = element.getBoundingClientRect();
    return { left, top, right, bottom };
  };
  const shared = (one, other) => ({
    left: Math.max(one.left, other.left),
    top: Math.max(one.top, other.top),
    right: Math.min(one.right, other.right),
    bottom: Math.min(one.bottom, other.bottom),
  });
  const seen = ({ left, top, right, bottom }) => right - left > 1 && bottom - top > 1;
  const name = (element) => element.getAttribute('aria-label') || element.textContent;
  const walker = document.createTreeWalker(heading, NodeFilter.SHOW_TEXT);
  let text = walker.nextNode();
  for (let node = text; node !== null; node = walker.nextNode()) {
    if (node.data.length > text.data.length) text = node;
  }
  const range = document.createRange();
  range.selectNodeContents(text);
  const full = box(range);
  let drawn = full;
  for (let node = text.parentElement; node !== bar; node = node.parentElement) {
    if (getComputedStyle(node).overflowX !== 'visible') drawn = shared(drawn, box(node));
  }
  const controls = [...bar.querySelectorAll('a, button')].filter((element) => seen(box(element)));
  const pairs = controls.flatMap((one, index) => controls.slice(index + 1).map((other) => [one, other]));
  return {
    title: text.data,
    fullWidth: full.right - full.left,
    drawnWidth: drawn.right - drawn.left,
    controls: controls.length,
    overTitle: controls
      .filter((element) => !element.contains(text) && seen(shared(box(element), drawn)))
      .map(name),
    overlapping: pairs
      .filter(([one, other]) => !one.contains(other) && !other.contains(one))
      .filter(([one, other]) => seen(shared(box(one), box(other))))
      .map(([one, other]) => `${name(one)} and ${name(other)}`),
    outside: controls
      .filter((element) => box(element).right > window.innerWidth + 1 || box(element).left < -1)
      .map(name),
  };
}
"""
"""How much of a page's name its header draws, and which controls cover it, each other or the edge."""

INBOX_SCREENS: Final = {"phone": (402, 874), "tablet": (1032, 1376)}
"""The touch screens an inbox row is measured on, as width and height in CSS pixels."""

MIN_INBOX_TITLE_WIDTH: Final = 120
"""The narrowest an inbox row's title may be drawn, in pixels, about twenty characters."""

INBOX_TITLE_SCRIPT: Final = """
(row) => row.querySelector("button[data-hover='parent'] .truncate").getBoundingClientRect().width
"""
"""The width an inbox row gives its title, in pixels."""

HAS_FOCUS_SCRIPT: Final = "(element) => element.contains(document.activeElement)"
"""True when the element or something inside it holds the document's focus."""


@dataclass(frozen=True)
class PhoneWorkspace:
    """What the seed created for the phone cases.

    Attributes:
        workspace_id: The workspace's id.
        slug: The workspace's slug, the `/w/:slug` route segment.
        parent_id: The parent issue's id.
        parent_key: The parent issue's key.
        child_ids: The parent's sub-issues' ids, in creation order.
        child_keys: Those sub-issues' keys.
        document_id: The project document the document editor case opens.
    """

    workspace_id: str
    slug: str
    parent_id: str
    parent_key: str
    child_ids: tuple[str, ...]
    child_keys: tuple[str, ...]
    document_id: str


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
def phone_workspace(
    api: Any,
    e2e_env: Any,
    request: pytest.FixtureRequest,
    schedule_workspace_deletion: Callable[[str], None],
) -> Iterator[PhoneWorkspace]:
    """A workspace with a nested sub-issue tree, a list long enough to scroll, and a document.

    Issue keys run in creation order, so the parent is created first and its sub-issues
    are the second and tenth issues: their keys differ in length by one digit, which is
    what used to push one child's tree guides to the right of the other's on a phone.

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
    name = f"{prefix}phone{int(time.time()) % 1_000_000}"
    slug = name.replace("_", "-")[-40:].strip("-")
    workspace = _created(api.post("/api/workspaces", json={"name": name, "slug": slug}), "workspace")
    workspace_id = _identifier(workspace, "id", "workspace_id")
    base = f"/api/workspaces/{workspace_id}"
    try:
        team = _created(api.post(f"{base}/teams", json={"name": f"{prefix}phone", "key_prefix": TEAM_KEY}), "team")
        team_id = _identifier(team, "id", "team_id")
        parent = _created(
            api.post(
                f"{base}/issues",
                json={"team_id": team_id, "title": "Phone parent", "description": "Phone layout check."},
            ),
            "parent issue",
        )
        parent_id = _identifier(parent, "id", "issue_id")
        child_ids: list[str] = []
        child_keys: list[str] = []
        for number in range(2, LIST_ISSUES + 1):
            body: dict[str, Any] = {"team_id": team_id, "title": f"Phone issue {number:02d}"}
            if number in (FIRST_CHILD, SECOND_CHILD):
                body["parent_id"] = parent_id
            issue = _created(api.post(f"{base}/issues", json=body), "issue")
            if number in (FIRST_CHILD, SECOND_CHILD):
                child_ids.append(_identifier(issue, "id", "issue_id"))
                child_keys.append(str(issue["key"]))
        project = _created(
            api.post(f"{base}/projects", json={"name": "Phone project", "team_ids": [team_id]}),
            "project",
        )
        project_id = _identifier(project, "project_id", "id")
        document = _created(
            api.post(
                f"{base}/projects/{project_id}/documents",
                json={"title": "Phone document", "body": "Phone layout check."},
            ),
            "document",
        )
        yield PhoneWorkspace(
            workspace_id=workspace_id,
            slug=str(workspace.get("slug") or slug),
            parent_id=parent_id,
            parent_key=str(parent["key"]),
            child_ids=tuple(child_ids),
            child_keys=tuple(child_keys),
            document_id=_identifier(document, "id", "document_id"),
        )
    finally:
        schedule_workspace_deletion(workspace_id)


@pytest.fixture(scope="module")
def phone_context(
    browser: Browser,
    e2e_env: Any,
    gate_cookies: GateCookies | None,
    login_form: Any,
    credentials: Any,
    phone_workspace: PhoneWorkspace,
) -> Iterator[BrowserContext]:
    """A phone-sized browser context that reads as the mobile shell, signed in once.

    Args:
        browser: The run's browser.
        e2e_env: The run's environment.
        gate_cookies: The staging web gate cookies, or None where there is no gate.
        login_form: The product's login form locators.
        credentials: The run user's credentials.
        phone_workspace: The workspace, requested so it exists before sign-in.

    Yields:
        The signed-in phone context.
    """
    del phone_workspace
    if e2e_env.browser_name == "firefox":
        pytest.skip("Firefox has no mobile emulation, so it cannot render the phone layout")
    context = browser.new_context(
        base_url=e2e_env.web_base_url,
        viewport={"width": PHONE_WIDTH, "height": PHONE_HEIGHT},
        device_scale_factor=3,
        is_mobile=True,
        has_touch=True,
    )
    context.set_default_timeout(e2e_env.browser_timeout_ms)
    if gate_cookies is not None:
        context.add_cookies(_gate_cookie_params(gate_cookies))
    context.add_init_script(MOBILE_SHELL_SCRIPT)
    page = context.new_page()
    sign_in(page, login_form, e2e_env, credentials)
    coarse = page.evaluate("matchMedia('(pointer: coarse)').matches")
    page.close()
    if coarse is not True:
        context.close()
        pytest.fail("the phone context does not match (pointer: coarse), so it cannot stand in for a touch screen")
    try:
        yield context
    finally:
        context.close()


@pytest.fixture
def phone_page(phone_context: BrowserContext) -> Iterator[Page]:
    """A fresh page in the phone context.

    Args:
        phone_context: The signed-in phone context.

    Yields:
        The page.
    """
    page = phone_context.new_page()
    try:
        yield page
    finally:
        page.close()


def _assert_mobile_shell(page: Page) -> None:
    """Fail unless the page carries the mobile shell marker and both injected insets.

    Without them every layout assertion below would measure the browser layout and could
    pass for the wrong reason, so each case checks this before measuring anything.

    Args:
        page: The phone page, after navigation.
    """
    marked, top, bottom = page.evaluate(SHELL_STATE_SCRIPT)
    assert (marked, top, bottom) == (True, f"{TOP_INSET}px", f"{BOTTOM_INSET}px"), (
        f"the page reads as marker={marked}, top inset {top!r}, bottom inset {bottom!r}, not the injected mobile shell"
    )


def _open_team_list(page: Page, workspace: PhoneWorkspace) -> Locator:
    """Open the team's issue list and wait for the parent's sub-issues to render under it.

    Args:
        page: The phone page.
        workspace: The seeded workspace.

    Returns:
        The content panel the list renders in.
    """
    page.goto(f"/w/{workspace.slug}/team/{TEAM_KEY}")
    _assert_mobile_shell(page)
    page.locator(f"[data-row-id='{workspace.parent_id}']").wait_for(state="visible")
    for child_id in workspace.child_ids:
        page.locator(f"[data-row-id='{child_id}']").wait_for(state="visible")
    return page.get_by_test_id("content-panel")


def _box(locator: Locator, what: str) -> dict[str, float]:
    """The locator's bounding box in viewport pixels, failing when it is not rendered.

    Args:
        locator: The element.
        what: What the element is, for the failure message.

    Returns:
        The box, with `x`, `y`, `width` and `height`.
    """
    box = locator.bounding_box()
    if box is None:
        pytest.fail(f"{what} has no bounding box, so it is not rendered")
    return {"x": box["x"], "y": box["y"], "width": box["width"], "height": box["height"]}


def test_navigation_drawer_clears_the_status_bar_and_reaches_the_bottom_edge(
    phone_page: Page, phone_workspace: PhoneWorkspace
) -> None:
    """STUP-764: the open drawer pads the top inset, its close button sits below it, and it paints to the bottom.

    Args:
        phone_page: The phone page.
        phone_workspace: The seeded workspace.
    """
    _open_team_list(phone_page, phone_workspace)
    phone_page.get_by_role("button", name="Open navigation").click()
    panel = phone_page.get_by_test_id("navigation-drawer-panel")
    panel.wait_for(state="visible")
    phone_page.wait_for_timeout(400)

    padding_top = panel.evaluate("(element) => parseFloat(getComputedStyle(element).paddingTop)")
    assert abs(padding_top - TOP_INSET) <= TOLERANCE, (
        f"the drawer panel pads {padding_top}px at the top, not the {TOP_INSET}px status bar inset"
    )

    close = phone_page.get_by_role("button", name="Close navigation")
    close_box = _box(close, "the drawer's close button")
    assert close_box["y"] >= TOP_INSET - TOLERANCE, (
        f"the drawer's close button starts at y={close_box['y']}, under the {TOP_INSET}px status bar"
    )

    background = panel.evaluate("(element) => getComputedStyle(element).backgroundColor")
    assert background not in ("transparent", "rgba(0, 0, 0, 0)"), (
        "the drawer panel paints no background of its own, so its inset strips show the backdrop"
    )
    panel_box = _box(panel, "the drawer panel")
    panel_bottom = panel_box["y"] + panel_box["height"]
    assert abs(panel_bottom - PHONE_HEIGHT) <= TOLERANCE, (
        f"the drawer panel ends at y={panel_bottom}, not at the {PHONE_HEIGHT}px bottom edge"
    )


def test_pages_reach_the_bottom_edge_and_scroll_clear_of_the_home_indicator(
    phone_page: Page, phone_workspace: PhoneWorkspace
) -> None:
    """STUP-769: the app shell runs to the bottom edge, and the last row scrolls above the home indicator.

    Args:
        phone_page: The phone page.
        phone_workspace: The seeded workspace.
    """
    panel = _open_team_list(phone_page, phone_workspace)

    shell_box = _box(phone_page.locator("[data-app-shell]"), "the app shell")
    shell_bottom = shell_box["y"] + shell_box["height"]
    assert abs(shell_bottom - PHONE_HEIGHT) <= TOLERANCE, (
        f"the app shell ends at y={shell_bottom}, short of the {PHONE_HEIGHT}px bottom edge"
    )

    scrolled = 0
    for _ in range(5):
        scrolled = max(scrolled, int(panel.evaluate(SCROLL_TO_END_SCRIPT)))
        phone_page.wait_for_timeout(300)
    assert scrolled > 0, f"the {LIST_ISSUES} issue list does not scroll on a phone, so its end cannot be checked"

    outer = panel.evaluate(OUTER_SCROLLER_SCRIPT)
    assert isinstance(outer, list) and len(outer) == 2, "the issue list has no scroll container around its rows"
    scroller_bottom, spacer = float(outer[0]), float(outer[1])
    assert abs(scroller_bottom - PHONE_HEIGHT) <= TOLERANCE, (
        f"the list's scroll container ends at y={scroller_bottom}, short of the {PHONE_HEIGHT}px bottom edge"
    )
    assert abs(spacer - BOTTOM_INSET) <= TOLERANCE, (
        f"the list's scroll container ends with a {spacer}px spacer, not the {BOTTOM_INSET}px home indicator inset"
    )

    last_bottom = panel.evaluate(LAST_ROW_BOTTOM_SCRIPT)
    assert isinstance(last_bottom, (int, float)), "the issue list rendered no rows after scrolling to its end"
    limit = PHONE_HEIGHT - BOTTOM_INSET
    assert last_bottom <= limit + TOLERANCE, (
        f"scrolled to the end, the last row ends at y={last_bottom}, under the home indicator below y={limit}"
    )


@dataclass(frozen=True)
class EditorCase:
    """One rich markdown editor to focus.

    Attributes:
        path: Builds the route the editor is on from the seeded workspace.
        label: The editor's accessible name, which TipTap puts on its contenteditable root.
    """

    path: Callable[[PhoneWorkspace], str]
    label: str


EDITORS: Final = {
    "description": EditorCase(lambda ws: f"/w/{ws.slug}/issues/{ws.parent_key}", "Description"),
    "comment": EditorCase(lambda ws: f"/w/{ws.slug}/issues/{ws.parent_key}", "Write a comment"),
    "document": EditorCase(lambda ws: f"/w/{ws.slug}/documents/{ws.document_id}", "Document"),
}
"""The editors STUP-767 names: the issue description, the comment composer and a document body."""


@pytest.mark.parametrize("editor_name", sorted(EDITORS))
def test_focused_editor_is_large_enough_that_ios_does_not_zoom(
    phone_page: Page, phone_workspace: PhoneWorkspace, editor_name: str
) -> None:
    """STUP-767: a focused rich markdown editor computes at least 16px, below which iOS zooms in.

    Args:
        phone_page: The phone page.
        phone_workspace: The seeded workspace.
        editor_name: Which editor in `EDITORS` to focus.
    """
    case = EDITORS[editor_name]
    phone_page.goto(case.path(phone_workspace))
    _assert_mobile_shell(phone_page)
    editor = phone_page.locator(f".rich-markdown[contenteditable='true'][aria-label='{case.label}']").first
    editor.wait_for(state="visible")
    editor.click()
    assert editor.evaluate(HAS_FOCUS_SCRIPT) is True, f"tapping the {editor_name} editor did not focus it"

    font_size = editor.evaluate("(element) => parseFloat(getComputedStyle(element).fontSize)")
    assert font_size >= 16, f"the focused {editor_name} editor computes {font_size}px, so iOS zooms the page on focus"


def test_sub_issue_tree_guides_line_up_across_rows(phone_page: Page, phone_workspace: PhoneWorkspace) -> None:
    """STUP-771: at phone width the tree guides of a parent and its sub-issues share one x position.

    Args:
        phone_page: The phone page.
        phone_workspace: The seeded workspace.
    """
    keys = phone_workspace.child_keys
    assert len({len(key) for key in keys}) > 1, f"the sub-issue keys {keys} have one length, so they prove nothing"
    _open_team_list(phone_page, phone_workspace)

    parent_row = phone_page.locator(f"[data-row-id='{phone_workspace.parent_id}']")
    parent_slot = _box(parent_row.locator("[data-slot='tree']"), f"{phone_workspace.parent_key}'s tree slot")
    stub = _box(parent_row.locator("[data-guide='stub']"), f"{phone_workspace.parent_key}'s stub")

    for child_id, key in zip(phone_workspace.child_ids, keys, strict=True):
        child_row = phone_page.locator(f"[data-row-id='{child_id}']")
        child_slot = _box(child_row.locator("[data-slot='tree']"), f"{key}'s tree slot")
        assert abs(child_slot["x"] - parent_slot["x"]) <= TOLERANCE, (
            f"{key}'s tree guides start at x={child_slot['x']}, "
            f"but {phone_workspace.parent_key}'s start at x={parent_slot['x']}"
        )
        elbow = _box(child_row.locator("[data-guide='elbow']"), f"{key}'s elbow")
        assert abs(elbow["x"] - stub["x"]) <= TOLERANCE, (
            f"{key}'s elbow sits at x={elbow['x']}, off {phone_workspace.parent_key}'s stub at x={stub['x']}"
        )


@dataclass(frozen=True)
class CrowdedRows:
    """The issues whose rows carry more than a phone has room for.

    Attributes:
        team_key: The key prefix of the team that holds them.
        issue_ids: The issues' ids by what crowds their row.
    """

    team_key: str
    issue_ids: dict[str, str]


@pytest.fixture(scope="module")
def crowded_rows(api: Any, phone_workspace: PhoneWorkspace) -> CrowdedRows:
    """A second team whose issues have a parent, labels, relations and dates.

    The parent sits in another status group than all but one of its sub-issues, so those rows
    list apart from it and name it themselves, while the last one nests under it.
    SLAs need a paid plan, so `breached_page` adds them to the list the page reads instead.

    Args:
        api: The signed-in API client.
        phone_workspace: The seeded workspace.

    Returns:
        The crowded issues.
    """
    base = f"/api/workspaces/{phone_workspace.workspace_id}"
    team_key = "PHROW"
    team = _created(api.post(f"{base}/teams", json={"name": "Phone rows", "key_prefix": team_key}), "team")
    team_id = _identifier(team, "id", "team_id")
    label_ids = [
        _identifier(
            _created(api.post(f"{base}/labels", json={"name": name, "color": "#5e6ad2"}), "label"), "id", "label_id"
        )
        for name in ("phone-dogfooding", "phone-frontend", "phone-accessibility", "phone-polish")
    ]
    project = _created(api.post(f"{base}/projects", json={"name": "Phone rows", "team_ids": [team_id]}), "project")
    statuses = _created(api.get(f"{base}/teams/{team_id}/statuses"), "status list")["statuses"]
    started = next(status for status in statuses if status["category"] == "started")
    started_id = _identifier(started, "id", "status_id")
    parent_issue = _created(
        api.post(
            f"{base}/issues",
            json={"team_id": team_id, "title": CROWDED_TITLE, "status_id": started_id, "label_ids": label_ids},
        ),
        "parent issue",
    )
    parent_id = _identifier(parent_issue, "id", "issue_id")
    parent: dict[str, Any] = {"parent_id": parent_id}
    nested: dict[str, Any] = {**parent, "status_id": started_id, "label_ids": label_ids}
    every: dict[str, Any] = {
        **parent,
        "label_ids": label_ids,
        "project_id": _identifier(project, "project_id", "id"),
        "start_date": "2026-01-05",
        "due_date": "2026-01-09",
    }
    issue_ids: dict[str, str] = {"sub-issues": parent_id}
    for name, fields in (("parent", parent), ("nested", nested), ("sla", {}), ("every chip", every)):
        body = {"team_id": team_id, "title": CROWDED_TITLE, **fields}
        issue_ids[name] = _identifier(_created(api.post(f"{base}/issues", json=body), "issue"), "id", "issue_id")
    crowded = issue_ids["every chip"]
    for link_type, target in zip(("blocked_by", "blocks"), phone_workspace.child_ids, strict=True):
        _created(
            api.post(f"{base}/issues/{crowded}/links", json={"type": link_type, "target_issue_id": target}), "link"
        )
    return CrowdedRows(team_key=team_key, issue_ids=issue_ids)


def _with_breached_sla(value: Any, issue_ids: frozenset[str]) -> Any:
    """A decoded API answer with a breached SLA on every issue named, at any depth.

    Args:
        value: The decoded JSON.
        issue_ids: The issues to put past their deadline.

    Returns:
        The same JSON with those issues' SLA fields filled in.
    """
    if isinstance(value, list):
        return [_with_breached_sla(item, issue_ids) for item in value]
    if not isinstance(value, dict):
        return value
    filled = {key: _with_breached_sla(item, issue_ids) for key, item in value.items()}
    if "title" in filled and (filled.get("id") in issue_ids or filled.get("issue_id") in issue_ids):
        filled.update(BREACHED_SLA)
    return filled


@pytest.fixture
def breached_page(phone_page: Page, crowded_rows: CrowdedRows) -> Iterator[Page]:
    """The phone page, with its issue reads answered as if every crowded row had breached its SLA.

    Teardown runs before `phone_page` closes the page. It removes the route and ignores errors from
    the handlers still running, because a `route.fetch()` that outlives its page is disposed under
    the handler and would fail whichever Playwright call the worker makes next, in another test.
    Waiting for them instead fails when several reads are in flight: removing the last route
    releases the held requests, so a later handler finds its own already handled.

    Args:
        phone_page: The phone page, before navigation.
        crowded_rows: The crowded issues; all but the parent get the SLA.

    Yields:
        The page, routed.
    """
    issue_ids = frozenset(crowded_rows.issue_ids.values()) - {crowded_rows.issue_ids["parent"]}

    def answer(route: Route) -> None:
        """Fill the SLA fields into a read's JSON, and pass on a write or a read that cannot be fetched."""
        if route.request.method != "GET":
            route.continue_()
            return
        try:
            response = route.fetch()
            is_json = response.ok and "json" in response.headers.get("content-type", "")
            body = _with_breached_sla(response.json(), issue_ids) if is_json else None
        except PlaywrightError:
            route.continue_()
            return
        if is_json:
            route.fulfill(response=response, json=body)
        else:
            route.fulfill(response=response)

    phone_page.route(re.compile(r"/api/workspaces/[^/]+/issues(\?|$)"), answer)
    try:
        yield phone_page
    finally:
        phone_page.unroute_all(behavior="ignoreErrors")


@pytest.mark.parametrize("width", ROW_WIDTHS)
def test_crowded_issue_rows_keep_a_readable_title(
    breached_page: Page, phone_workspace: PhoneWorkspace, crowded_rows: CrowdedRows, width: int
) -> None:
    """STUP-1308: a parent key, an SLA and every chip leave a row's title readable, uncovered and in the row.

    Args:
        breached_page: The phone page, reading breached SLAs.
        phone_workspace: The seeded workspace.
        crowded_rows: The crowded issues.
        width: The phone width to measure at.
    """
    breached_page.set_viewport_size({"width": width, "height": PHONE_HEIGHT})
    breached_page.goto(f"/w/{phone_workspace.slug}/team/{crowded_rows.team_key}?props={EVERY_PROPERTY}")
    _assert_mobile_shell(breached_page)
    problems: list[str] = []
    for name, issue_id in crowded_rows.issue_ids.items():
        row = breached_page.locator(f"[data-row-id='{issue_id}']")
        row.wait_for(state="visible")
        if name != "parent":
            row.locator("[data-sla-status='breached']").wait_for(state="attached")
        layout = row.evaluate(ROW_LAYOUT_SCRIPT)
        if layout["titleWidth"] < MIN_TITLE_WIDTH:
            problems.append(f"{name}: the title is {layout['titleWidth']}px wide")
        if layout["covering"]:
            problems.append(f"{name}: {layout['covering']} cover the title")
        if layout["outside"] or layout["overflow"] > TOLERANCE:
            problems.append(f"{name}: {layout['outside']} leave the row, which overflows by {layout['overflow']}px")
    assert not problems, f"at {width}px wide: " + "; ".join(problems)


@pytest.fixture(scope="module")
def header_paths(api: Any, phone_workspace: PhoneWorkspace) -> dict[str, str]:
    """The pages whose headers crowd a phone: a team's list and board, a saved view and a cycle.

    Args:
        api: The signed-in API client.
        phone_workspace: The seeded workspace.

    Returns:
        Each page's route by what it is.
    """
    base = f"/api/workspaces/{phone_workspace.workspace_id}"
    team_key = "PHHDR"
    team = _created(api.post(f"{base}/teams", json={"name": "Phone headers", "key_prefix": team_key}), "team")
    team_id = _identifier(team, "id", "team_id")
    view = _created(
        api.post(f"{base}/views", json={"name": "Phone header view", "team_id": team_id, "shared": True}), "view"
    )
    settings = {"enabled": True, "duration_weeks": 1, "cooldown_weeks": 0, "upcoming_count": 2}
    _created(api.patch(f"{base}/teams/{team_id}/cycle-settings", json=settings), "cycle settings")
    cycles = _created(api.get(f"{base}/cycles", params={"team_id": team_id}), "cycle list")["cycles"]
    active = next(cycle for cycle in cycles if cycle["status"] == "active")
    root = f"/w/{phone_workspace.slug}"
    return {
        "team list": f"{root}/team/{team_key}",
        "team board": f"{root}/team/{team_key}/board",
        "saved view": f"{root}/views/{_identifier(view, 'view_id', 'id')}",
        "cycle": f"{root}/team/{team_key}/cycles/{_identifier(active, 'cycle_id', 'id')}",
    }


@pytest.mark.parametrize("width", HEADER_WIDTHS)
def test_page_headers_keep_the_name_readable_and_the_buttons_apart(
    phone_page: Page, header_paths: dict[str, str], width: int
) -> None:
    """STUP-1440: a phone header draws the page's name, and no button covers it, another button or the edge.

    Args:
        phone_page: The phone page.
        header_paths: The pages to measure.
        width: The phone width to measure at.
    """
    phone_page.set_viewport_size({"width": width, "height": PHONE_HEIGHT})
    problems: list[str] = []
    for name, path in header_paths.items():
        phone_page.goto(path)
        _assert_mobile_shell(phone_page)
        phone_page.get_by_role("button", name="New issue", exact=True).first.wait_for(state="visible")
        layout = phone_page.get_by_role("heading", level=1).first.evaluate(HEADER_LAYOUT_SCRIPT)
        if layout["drawnWidth"] + TOLERANCE < min(MIN_TITLE_WIDTH, layout["fullWidth"]):
            problems.append(f"{name}: {layout['title']!r} is drawn {layout['drawnWidth']}px wide")
        problems.extend(f"{name}: {control} covers the name" for control in layout["overTitle"])
        problems.extend(f"{name}: {pair} overlap" for pair in layout["overlapping"])
        problems.extend(f"{name}: {control} leaves the screen" for control in layout["outside"])
    assert not problems, f"at {width}px wide: " + "; ".join(problems)


@pytest.mark.parametrize("screen", sorted(INBOX_SCREENS))
def test_inbox_rows_keep_a_readable_title_on_touch_screens(
    phone_page: Page, phone_workspace: PhoneWorkspace, screen: str
) -> None:
    """STUP-1441: an inbox row leaves its title readable beside the buttons a touch screen shows.

    The run has one user, and nobody is notified of their own changes, so the inbox read is
    answered with a notification about a seeded issue.

    Args:
        phone_page: The phone page.
        phone_workspace: The seeded workspace.
        screen: Which screen in `INBOX_SCREENS` to measure on.
    """
    notification = {
        "notification_id": "phone-notification",
        "workspace_id": phone_workspace.workspace_id,
        "kind": "mentioned",
        "issue_id": phone_workspace.parent_id,
        "issue_key": phone_workspace.parent_key,
        "issue_title": CROWDED_TITLE,
        "team_id": "phone-team",
        "comment_id": None,
        "actor_id": "phone-actor",
        "actor_name": "Grace",
        "unread": True,
        "created_at": "2026-09-17T00:00:00Z",
        "expires_at": 4102444800,
    }
    phone_page.route(
        re.compile(r"/api/workspaces/[^/]+/inbox(\?|$)"),
        lambda route: route.fulfill(json={"notifications": [notification], "next_cursor": None}),
    )
    width, height = INBOX_SCREENS[screen]
    phone_page.set_viewport_size({"width": width, "height": height})
    phone_page.goto(f"/w/{phone_workspace.slug}/inbox")
    _assert_mobile_shell(phone_page)
    row = phone_page.locator("[data-notification-id='phone-notification']")
    row.wait_for(state="visible")
    title_width = float(row.evaluate(INBOX_TITLE_SCRIPT))
    assert title_width >= MIN_INBOX_TITLE_WIDTH, f"on a {screen} the row's title is {title_width}px wide"

    row.get_by_role("button", name=re.compile("^More actions for ")).click()
    for action in ("Mark as read", "Snooze", "Delete"):
        phone_page.get_by_role("menuitem", name=re.compile(f"^{action}")).wait_for(state="visible")
