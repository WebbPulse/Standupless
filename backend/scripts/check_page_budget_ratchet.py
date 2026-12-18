"""Fail a pull request that raises a page-load ceiling or baseline without a recorded decision.

`page-budget.json` holds the ready and LCP ceilings the staging e2e gate enforces, and the CI
runner `baseline` medians that switch enforcement on. Both only ratchet down: lowering a
value, adding a page or removing one is free, but raising any `max_*_ms` ceiling or any
`baseline` page timing needs a `Decision (page budget` marker in the pull request body, the
same `**Decision (page budget, YYYY-MM-DD):**` line the owner audits on the ticket.

Usage:
    python -m scripts.check_page_budget_ratchet BASE_FILE HEAD_FILE

The pull request body is read from the `PR_BODY` environment variable. A missing base file
means the budget is new on this branch, so nothing can have been raised.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Final

DECISION_MARKER: Final = "Decision (page budget"
"""The text a pull request body carries when the owner decided to raise a ceiling."""

CEILING_SUFFIX: Final = "_ms"
"""Every ceiling key is a `max_..._ms` value in milliseconds."""

CEILING_PREFIX: Final = "max_"
"""Every ceiling key starts with `max_`."""

BASELINE_PREFIX: Final = "baseline."
"""Baseline timings are reported under `baseline.<page>` so they read apart from ceilings."""

ARGUMENT_COUNT: Final = 2
"""The command takes the base file path and the head file path."""


@dataclass(frozen=True)
class RaisedCeiling:
    """One ceiling or baseline timing that is higher on the head branch than on the base.

    Attributes:
        page: The page name in `page-budget.json`, or `baseline.<page>` for a baseline timing.
        metric: The key, for example `max_ready_ms` or `ready_ms`.
        base: The base branch's value.
        head: The head branch's value.
    """

    page: str
    metric: str
    base: float
    head: float

    def describe(self) -> str:
        """A one-line account of the raise.

        Returns:
            The page, metric and both values.
        """
        return f"{self.page}.{self.metric} rises from {self.base:g} to {self.head:g}"


def _numeric_timings(entry: dict[object, object], prefix: str) -> dict[str, float]:
    """The numeric millisecond values of one page entry whose keys carry `prefix`.

    Args:
        entry: One page's object.
        prefix: The prefix a key must start with; empty accepts every `_ms` key.

    Returns:
        The values keyed by metric.
    """
    return {
        str(metric): float(value)
        for metric, value in entry.items()
        if str(metric).startswith(prefix)
        and str(metric).endswith(CEILING_SUFFIX)
        and isinstance(value, int | float)
        and not isinstance(value, bool)
    }


def page_ceilings(document: object) -> dict[str, dict[str, float]]:
    """The numeric `max_*_ms` ceilings of every page in a parsed budget document.

    Args:
        document: The parsed `page-budget.json`.

    Returns:
        The ceilings keyed by page, then by metric.

    Raises:
        ValueError: The document has no `pages` object, or a page is not an object.
    """
    if not isinstance(document, dict):
        raise ValueError("the page budget is not a JSON object")
    pages: object = document.get("pages")
    if not isinstance(pages, dict):
        raise ValueError("the page budget has no pages object")
    ceilings: dict[str, dict[str, float]] = {}
    for page, entry in pages.items():
        if not isinstance(entry, dict):
            raise ValueError(f"the page budget entry for {page} is not an object")
        ceilings[str(page)] = _numeric_timings(entry, CEILING_PREFIX)
    return ceilings


def baseline_timings(document: object) -> dict[str, dict[str, float]]:
    """The numeric `*_ms` medians of every page in the document's CI runner baseline.

    Args:
        document: The parsed `page-budget.json`.

    Returns:
        The medians keyed by `baseline.<page>`, then by metric; empty when there is no baseline.

    Raises:
        ValueError: The baseline is not an object, or its pages or a page are not objects.
    """
    if not isinstance(document, dict):
        raise ValueError("the page budget is not a JSON object")
    baseline: object = document.get("baseline")
    if baseline is None:
        return {}
    if not isinstance(baseline, dict):
        raise ValueError("the page budget baseline is not an object")
    pages: object = baseline.get("pages")
    if not isinstance(pages, dict):
        raise ValueError("the page budget baseline has no pages object")
    timings: dict[str, dict[str, float]] = {}
    for page, entry in pages.items():
        if not isinstance(entry, dict):
            raise ValueError(f"the baseline entry for {page} is not an object")
        timings[f"{BASELINE_PREFIX}{page}"] = _numeric_timings(entry, "")
    return timings


def raised_ceilings(base: object, head: object) -> list[RaisedCeiling]:
    """Every ceiling and baseline timing the head budget sets higher than the base budget.

    A page or metric only the head has is new, not raised, and so is a baseline the base did
    not record. One only the base has was removed, which also counts as no raise.

    Args:
        base: The parsed base branch budget.
        head: The parsed head branch budget.

    Returns:
        The raised values, in page key then metric order.
    """
    base_ceilings = page_ceilings(base) | baseline_timings(base)
    head_ceilings = page_ceilings(head) | baseline_timings(head)
    raised: list[RaisedCeiling] = []
    for page in sorted(head_ceilings):
        before = base_ceilings.get(page, {})
        for metric in sorted(head_ceilings[page]):
            if metric in before and head_ceilings[page][metric] > before[metric]:
                raised.append(RaisedCeiling(page, metric, before[metric], head_ceilings[page][metric]))
    return raised


def carries_decision(body: str) -> bool:
    """Whether a pull request body records the owner's decision to raise a ceiling.

    Args:
        body: The pull request body.

    Returns:
        True when the body carries the `Decision (page budget` marker.
    """
    return DECISION_MARKER in body


def ratchet_failure(base: object, head: object, body: str) -> str | None:
    """Why this pull request may not merge, or None when its budget change is allowed.

    Args:
        base: The parsed base branch budget, or None when the base has no budget file.
        head: The parsed head branch budget.
        body: The pull request body.

    Returns:
        The failure message, or None.
    """
    if base is None:
        return None
    raised = raised_ceilings(base, head)
    if not raised or carries_decision(body):
        return None
    lines = "\n".join(f"  - {ceiling.describe()}" for ceiling in raised)
    return (
        "page-budget.json raises a ceiling or baseline, and both only ratchet down:\n"
        f"{lines}\n"
        f"Lower it, or record the decision in the pull request body as a "
        f"`**{DECISION_MARKER}, YYYY-MM-DD):** ...` line."
    )


def main(argv: list[str]) -> int:
    """Compare the base and head budget files and print why the change fails, if it does.

    Args:
        argv: The base file path and the head file path.

    Returns:
        0 when the change is allowed, 1 when it raises a ceiling with no decision, 2 on bad usage.
    """
    if len(argv) != ARGUMENT_COUNT:
        sys.stderr.write("usage: check_page_budget_ratchet BASE_FILE HEAD_FILE\n")
        return 2
    base_path, head_path = Path(argv[0]), Path(argv[1])
    base: object = json.loads(base_path.read_text()) if base_path.is_file() else None
    head: object = json.loads(head_path.read_text())
    failure = ratchet_failure(base, head, os.environ.get("PR_BODY", ""))
    if failure is not None:
        sys.stderr.write(failure + "\n")
        return 1
    sys.stdout.write("No page-load ceiling rises without a recorded decision.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
