"""The rendered phone layout of the mobile app shell, checked in a real browser.

STUP-764, STUP-767, STUP-769 and STUP-771 fixed how the app lays out inside the iOS and
Android shells. Their unit and guard tests pin the CSS rules and class names, but none of
them renders the result at phone size, so a change that keeps the class and breaks the
layout would pass them. These cases render it.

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

HAS_FOCUS_SCRIPT: Final = "(element) => element.contains(document.activeElement)"
"""True when the element or something inside it holds the document's focus."""


@dataclass(frozen=True)
class PhoneWorkspace:
    """What the seed created for the phone cases.

    Attributes:
        slug: The workspace's slug, the `/w/:slug` route segment.
        parent_id: The parent issue's id.
        parent_key: The parent issue's key.
        child_ids: The parent's sub-issues' ids, in creation order.
        child_keys: Those sub-issues' keys.
        document_id: The project document the document editor case opens.
    """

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
