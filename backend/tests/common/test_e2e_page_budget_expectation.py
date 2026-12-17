"""Unit tests for the e2e guard that fails a budget-enforcing run which records no page loads."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

E2E_DIR = Path(__file__).resolve().parents[2] / "e2e"
BUDGET_FILE = Path(__file__).resolve().parents[2] / "page-budget.json"


def _load_expectation() -> ModuleType:
    """Load `e2e/page_budget_expectation.py` by path, since `e2e/` is not a package on the test path.

    Returns:
        The loaded module.
    """
    path = E2E_DIR / "page_budget_expectation.py"
    spec = importlib.util.spec_from_file_location("page_budget_expectation_under_test", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


pbe = _load_expectation()


def test_staging_without_results_path_is_named_as_unrecorded() -> None:
    """A staging run whose workflow skipped the budget, leaving PERF_RESULTS_PATH unset, fails."""
    reason = pbe.unrecorded_budget_reason({"E2E_ENVIRONMENT": "staging"}, BUDGET_FILE)
    assert reason is not None
    assert "PERF_RESULTS_PATH is unset" in reason


def test_staging_with_an_empty_results_path_is_named_as_unrecorded() -> None:
    """An empty PERF_RESULTS_PATH counts as unset."""
    environ = {"E2E_ENVIRONMENT": "staging", "PERF_RESULTS_PATH": "  "}
    assert pbe.unrecorded_budget_reason(environ, BUDGET_FILE) is not None


def test_staging_without_a_budget_file_is_named_as_unrecorded() -> None:
    """A staging run that cannot find page-budget.json fails rather than running ungated."""
    environ = {"E2E_ENVIRONMENT": "staging", "PERF_RESULTS_PATH": "/tmp/results.jsonl"}
    reason = pbe.unrecorded_budget_reason(environ, None)
    assert reason is not None
    assert "no page-budget.json" in reason


def test_staging_recording_for_the_gate_passes() -> None:
    """A staging run with a budget file and a results path is recording for the gate."""
    environ = {"E2E_ENVIRONMENT": "staging", "PERF_RESULTS_PATH": "/tmp/results.jsonl"}
    assert pbe.unrecorded_budget_reason(environ, BUDGET_FILE) is None


def test_environments_that_do_not_enforce_the_budget_pass() -> None:
    """Production, local and unset environments never enforce the budget, so they never fail here."""
    for environment in ("production", "local", ""):
        assert pbe.unrecorded_budget_reason({"E2E_ENVIRONMENT": environment}, None) is None
    assert pbe.unrecorded_budget_reason({}, None) is None


def test_the_committed_budget_file_gates_every_measured_page() -> None:
    """The budget the staging run must find sits where the suite looks and covers the gated pages."""
    assert BUDGET_FILE.is_file()
    pages = json.loads(BUDGET_FILE.read_text())["pages"]
    assert {"home", "issue_list", "issue_detail", "board", "project"} <= set(pages)
    for thresholds in pages.values():
        assert "max_ready_ms" in thresholds
        assert "max_lcp_ms" in thresholds
