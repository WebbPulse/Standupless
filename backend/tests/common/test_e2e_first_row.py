"""Unit tests for the first-row ready marker the list and board page-budget cases wait on."""

from __future__ import annotations

import importlib.util
import sys
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Literal

from webbpulse.e2e.page_budget import READY_TIMEOUT_MS


def _load_first_row() -> ModuleType:
    """Load `e2e/first_row.py` by path, since `e2e/` is not a package on the test path.

    Returns:
        The loaded module.
    """
    path = Path(__file__).resolve().parents[2] / "e2e" / "first_row.py"
    spec = importlib.util.spec_from_file_location("first_row_under_test", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


fr = _load_first_row()


@dataclass
class _Locator:
    """A locator that records the waits sent to it."""

    selector: str
    waits: list[tuple[str, str | None, float | None]]
    is_first: bool = False

    @property
    def first(self) -> _Locator:
        """The first match.

        Returns:
            A locator for the same selector, marked as narrowed to its first match.
        """
        return _Locator(self.selector, self.waits, is_first=True)

    def wait_for(
        self,
        *,
        timeout: float | None = None,
        state: Literal["attached", "detached", "hidden", "visible"] | None = None,
    ) -> None:
        """Record the wait.

        Args:
            timeout: The wait's timeout.
            state: The state waited for.
        """
        assert self.is_first
        self.waits.append((self.selector, state, timeout))


@dataclass
class _Page:
    """A page that hands out recording locators."""

    waits: list[tuple[str, str | None, float | None]] = field(default_factory=list)

    def locator(self, selector: str) -> _Locator:
        """Locate by selector.

        Args:
            selector: The selector.

        Returns:
            A recording locator.
        """
        return _Locator(selector, self.waits)


def test_the_selector_matches_a_titled_issue_link_of_the_team_inside_a_row() -> None:
    """The selector needs a row or card element holding a non-empty link to one of the team's issues."""
    assert fr.first_row_selector("seed-power-user", "XSTUP") == (
        'li[data-row-id] a[href^="/w/seed-power-user/issues/XSTUP-"]:not(:empty)'
    )


def test_the_selector_quotes_awkward_characters() -> None:
    """Quotes and backslashes in the route cannot break out of the attribute value."""
    assert fr.first_row_selector('a"b', "K\\") == 'li[data-row-id] a[href^="/w/a\\"b/issues/K\\\\-"]:not(:empty)'


def test_the_marker_waits_for_the_first_row_to_be_visible_within_the_harness_timeout() -> None:
    """The marker waits once, for the first match to be visible, with the harness's own ready timeout."""
    page = _Page()
    fr.wait_for_first_row("seed-power-user", "XSTUP")(page)
    assert page.waits == [
        ('li[data-row-id] a[href^="/w/seed-power-user/issues/XSTUP-"]:not(:empty)', "visible", READY_TIMEOUT_MS)
    ]
