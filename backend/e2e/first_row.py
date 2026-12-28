"""Waits for the first issue row a team's list or board paints, as a page-budget ready marker.

The list and board open in whatever order and grouping the team's display defaults give
them, and render only the rows in view. Over a workspace of tens of thousands of issues no
title picked from the API is sure to be on the first screen, so these pages count as ready
when the first real row or card, with its title link, is visible. Both the list row and the
board card are an `li[data-row-id]` holding a link to the issue, and nothing renders that
element before the issue itself has loaded.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Final, Literal, Protocol

from webbpulse.e2e.page_budget import READY_TIMEOUT_MS

ROW_SELECTOR: Final = "li[data-row-id]"
"""The element a list row and a board card both render as, carrying the issue's id."""


class RowLocator(Protocol):
    """The parts of a Playwright locator the wait uses."""

    @property
    def first(self) -> RowLocator:
        """The first element the locator matches."""
        ...

    def wait_for(
        self,
        *,
        timeout: float | None = None,
        state: Literal["attached", "detached", "hidden", "visible"] | None = None,
    ) -> None:
        """Wait until the element reaches `state`."""
        ...


class RowPage(Protocol):
    """The parts of a Playwright page the wait uses."""

    def locator(self, selector: str) -> RowLocator:
        """Locate elements by selector."""
        ...


def _css_string(value: str) -> str:
    """Quote `value` as a CSS string literal.

    Args:
        value: The raw text.

    Returns:
        The text in double quotes, with backslashes and quotes escaped.
    """
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def first_row_selector(slug: str, team_key: str) -> str:
    """The selector for a painted row or card title of one of `team_key`'s issues.

    Args:
        slug: The workspace's slug, the `/w/:slug` route segment.
        team_key: The team's key prefix, which every one of its issue keys starts with.

    Returns:
        A selector matching a non-empty issue title link inside a row or card.
    """
    prefix = _css_string(f"/w/{slug}/issues/{team_key}-")
    return f"{ROW_SELECTOR} a[href^={prefix}]:not(:empty)"


def wait_for_first_row(slug: str, team_key: str) -> Callable[[RowPage], None]:
    """A ready marker that returns once the page shows a real issue row of `team_key`.

    Args:
        slug: The workspace's slug.
        team_key: The team whose list or board is open.

    Returns:
        A callable that waits, up to the harness's own ready timeout, for the first row or card.
    """
    selector = first_row_selector(slug, team_key)

    def wait(page: RowPage) -> None:
        """Wait for the first issue row or card on `page` to be visible.

        Args:
            page: The page being measured.
        """
        page.locator(selector).first.wait_for(state="visible", timeout=READY_TIMEOUT_MS)

    return wait
