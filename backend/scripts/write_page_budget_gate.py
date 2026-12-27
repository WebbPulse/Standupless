"""Write the page-load budget file the shared e2e gate reads, with report-only pages ungated.

`page-budget.json` is the source of truth: each page's `max_*_ms` ceilings, and an optional
`report_only` flag for a page whose ceilings are not yet calibrated against the workspace it
runs on. The shared e2e workflow fails a page whose median is over a ceiling, and treats a page
with no timing ceiling as report only. This script copies the budget and drops the timing
ceilings of every `report_only` page, so the gate keeps measuring it and prints its row as
report only, while every other page still fails when it is over budget. The ceilings stay in
`page-budget.json`, where the ratchet check still holds them, and are printed as a notice.

Usage:
    python -I scripts/write_page_budget_gate.py SOURCE_FILE GATE_FILE
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Final

REPORT_ONLY_KEY: Final = "report_only"
"""The page entry key that marks a page as measured and reported but never failed."""

TIMING_KEYS: Final = ("max_ready_ms", "max_lcp_ms", "max_inp_ms")
"""The ceilings the shared gate fails a page on."""

ARGUMENT_COUNT: Final = 2
"""The command takes the source budget path and the gate file path."""


@dataclass(frozen=True)
class GateBudget:
    """The budget document for the shared gate and the pages it reports without gating.

    Attributes:
        document: The budget document to write for the gate.
        report_only: Each report-only page with the timing ceilings it is not held to.
    """

    document: dict[str, object]
    report_only: dict[str, dict[str, object]]


def gate_budget(source: object) -> GateBudget:
    """Build the gate's budget from `page-budget.json`, ungating every report-only page.

    Args:
        source: The parsed `page-budget.json`.

    Returns:
        The gate document and the report-only pages' ceilings.

    Raises:
        ValueError: The source has no `pages` object, a page is not an object, or a
            `report_only` value is not a boolean.
    """
    if not isinstance(source, dict):
        raise ValueError("the page budget must be an object")
    pages: object = source.get("pages")
    if not isinstance(pages, dict):
        raise ValueError("the page budget has no pages object")
    gated_pages: dict[str, object] = {}
    report_only: dict[str, dict[str, object]] = {}
    for page, entry in pages.items():
        if not isinstance(entry, dict):
            raise ValueError(f"page {page!r} must be an object")
        flag: object = entry.get(REPORT_ONLY_KEY, False)
        if not isinstance(flag, bool):
            raise ValueError(f"page {page!r} {REPORT_ONLY_KEY} must be true or false, not {flag!r}")
        kept = {key: value for key, value in entry.items() if key != REPORT_ONLY_KEY}
        if flag:
            report_only[str(page)] = {key: value for key, value in kept.items() if key in TIMING_KEYS}
            kept = {key: value for key, value in kept.items() if key not in TIMING_KEYS}
        gated_pages[str(page)] = kept
    document = {str(key): value for key, value in source.items()}
    document["pages"] = gated_pages
    return GateBudget(document=document, report_only=report_only)


def main(argv: list[str]) -> int:
    """Write the gate's budget file and print a notice for each report-only page.

    Args:
        argv: The source budget path and the gate file path.

    Returns:
        0 when the gate file was written, 1 when the source is malformed, 2 on bad usage.
    """
    if len(argv) != ARGUMENT_COUNT:
        sys.stderr.write("usage: write_page_budget_gate SOURCE_FILE GATE_FILE\n")
        return 2
    source_path, gate_path = Path(argv[0]), Path(argv[1])
    try:
        budget = gate_budget(json.loads(source_path.read_text()))
    except ValueError as error:
        sys.stderr.write(f"::error::{source_path}: {error}\n")
        return 1
    gate_path.write_text(json.dumps(budget.document, indent=2) + "\n")
    for page, ceilings in budget.report_only.items():
        sys.stdout.write(
            f"::notice::Page-load budget: {page} is report-only until calibrated; "
            f"its ceilings {ceilings} do not fail the run.\n"
        )
    sys.stdout.write(f"Wrote {gate_path} with {len(budget.report_only)} report-only page(s).\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
