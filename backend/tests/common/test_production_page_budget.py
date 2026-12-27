"""Unit tests for which page-budget file each deployed e2e suite reads, and for the production one."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from scripts.check_page_budget_ratchet import baseline_timings, page_ceilings
from scripts.write_page_budget_gate import gate_budget

BACKEND_DIR = Path(__file__).resolve().parents[2]
E2E_WORKFLOW = BACKEND_DIR.parent / ".github" / "workflows" / "e2e.yml"
STAGING_BUDGET = BACKEND_DIR / "page-budget.json"
PRODUCTION_BUDGET = BACKEND_DIR / "page-budget.production.json"
CEILING_MARGIN = 1.10


def _suite_job(name: str) -> str:
    """The text of one job in the e2e workflow.

    Args:
        name: The job's key.

    Returns:
        The job's lines, up to the next job.
    """
    match = re.search(rf"^  {name}:\n((?:    .*\n|\n)+)", E2E_WORKFLOW.read_text(), re.MULTILINE)
    assert match is not None, f"no {name} job in {E2E_WORKFLOW}"
    return match.group(1)


def _suite_input(job: str, key: str) -> str:
    """One input a suite job passes to the shared e2e workflow.

    Args:
        job: The job's key.
        key: The input's name.

    Returns:
        The input's value.
    """
    values = re.findall(rf"^      {re.escape(key)}: (.+)$", _suite_job(job), re.MULTILINE)
    assert len(values) == 1, f"{job} passes {key} {len(values)} times"
    return str(values[0])


def test_production_reads_its_own_budget_and_only_warns() -> None:
    """The production suite is compared with the production file and never fails on it."""
    assert _suite_input("production", "page-budget-config") == PRODUCTION_BUDGET.name
    assert _suite_input("production", "enforce-page-budget") == "false"


def test_staging_keeps_the_staging_budget() -> None:
    """The staging suite's gate file is still written from the staging budget."""
    install = _suite_input("staging", "install-command")
    gate_file = _suite_input("staging", "page-budget-config")

    assert install.endswith(f"scripts/write_page_budget_gate.py {STAGING_BUDGET.name} {gate_file}")
    assert PRODUCTION_BUDGET.name not in _suite_job("staging")


def test_production_budgets_the_same_pages_as_staging() -> None:
    """Both files cover the same pages, so no production page goes unreported."""
    staging = page_ceilings(json.loads(STAGING_BUDGET.read_text()))
    production = page_ceilings(json.loads(PRODUCTION_BUDGET.read_text()))

    assert production.keys() == staging.keys()


def test_every_production_page_is_report_only() -> None:
    """No production page carries a ceiling into a gate file."""
    source = json.loads(PRODUCTION_BUDGET.read_text())

    assert gate_budget(source).report_only.keys() == page_ceilings(source).keys()


def test_production_ceilings_are_the_baseline_plus_ten_percent() -> None:
    """Each production ceiling is its page's recorded production median plus 10%, as on staging."""
    document = json.loads(PRODUCTION_BUDGET.read_text())
    baselines = baseline_timings(document)

    for page, ceilings in page_ceilings(document).items():
        baseline = baselines[f"baseline.{page}"]
        assert ceilings["max_ready_ms"] == pytest.approx(baseline["ready_ms"] * CEILING_MARGIN, abs=0.5), page
        assert ceilings["max_lcp_ms"] == pytest.approx(baseline["lcp_ms"] * CEILING_MARGIN, abs=0.5), page
