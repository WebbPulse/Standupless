"""Unit tests for the gate file that leaves report-only pages measured but never failed."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from webbpulse.e2e.page_budget import cpu_throttle_rate, load_budget_file

from scripts.write_page_budget_gate import gate_budget, main

SOURCE: dict[str, object] = {
    "runs": 5,
    "pages": {
        "home": {"max_ready_ms": 3652, "max_lcp_ms": 3639, "report_only": True},
        "issue_detail": {"max_ready_ms": 2946, "max_lcp_ms": 2477},
        "project": {"max_ready_ms": 3042, "max_lcp_ms": 2649, "report_only": False},
    },
    "baseline": {"run_id": 1, "runner": "ubuntu-latest", "date": "2026-12-17", "pages": {}},
}


def _over_threshold(thresholds: dict[str, int], medians: dict[str, float]) -> list[str]:
    """The shared gate's rule: a page fails when a timing median is over a present ceiling.

    Args:
        thresholds: The page's entry in the gate file.
        medians: The page's measured medians keyed by ceiling name.

    Returns:
        The ceilings the page is over.
    """
    return [key for key, ceiling in thresholds.items() if key.startswith("max_") and medians[key] > ceiling]


def _gate_pages(tmp_path: Path) -> dict[str, dict[str, int]]:
    """Run the command on `SOURCE` and read back the gate file's pages.

    Args:
        tmp_path: A scratch directory.

    Returns:
        The gate file's pages.
    """
    source, gate = tmp_path / "page-budget.json", tmp_path / "page-budget.gate.json"
    source.write_text(json.dumps(SOURCE))
    assert main([str(source), str(gate)]) == 0
    document = json.loads(gate.read_text())
    pages = document["pages"]
    assert isinstance(pages, dict)
    return pages


def test_a_report_only_page_over_budget_does_not_fail(tmp_path: Path) -> None:
    """A report-only page over its ceilings is kept in the gate file but has nothing to fail on."""
    pages = _gate_pages(tmp_path)

    assert _over_threshold(pages["home"], {"max_ready_ms": 7802, "max_lcp_ms": 7380}) == []
    assert "home" in pages


def test_a_blocking_page_over_budget_still_fails(tmp_path: Path) -> None:
    """A page without report_only, or with it false, still fails when over budget."""
    pages = _gate_pages(tmp_path)

    over = _over_threshold(pages["issue_detail"], {"max_ready_ms": 9000, "max_lcp_ms": 9000})
    assert over == ["max_ready_ms", "max_lcp_ms"]
    assert _over_threshold(pages["project"], {"max_ready_ms": 9000, "max_lcp_ms": 100}) == ["max_ready_ms"]


def test_the_gate_file_keeps_runs_baseline_and_blocking_ceilings_unchanged() -> None:
    """Only the report-only pages' timing ceilings change; runs, baseline and other pages carry over."""
    budget = gate_budget(SOURCE)

    assert budget.document["runs"] == 5
    assert budget.document["baseline"] == SOURCE["baseline"]
    assert budget.document["pages"] == {
        "home": {},
        "issue_detail": {"max_ready_ms": 2946, "max_lcp_ms": 2477},
        "project": {"max_ready_ms": 3042, "max_lcp_ms": 2649},
    }
    assert budget.report_only == {"home": {"max_ready_ms": 3652, "max_lcp_ms": 3639}}


def test_the_source_budget_is_not_modified() -> None:
    """Building the gate file leaves the parsed source document as it was."""
    gate_budget(SOURCE)

    pages = SOURCE["pages"]
    assert isinstance(pages, dict)
    assert pages["home"] == {"max_ready_ms": 3652, "max_lcp_ms": 3639, "report_only": True}


def test_a_non_boolean_report_only_is_rejected() -> None:
    """A report_only value that is not a boolean is a configuration error."""
    with pytest.raises(ValueError, match="report_only must be true or false"):
        gate_budget({"pages": {"home": {"max_ready_ms": 1, "report_only": "yes"}}})


def test_a_malformed_source_fails_the_command(tmp_path: Path) -> None:
    """A source with no pages object exits 1."""
    source = tmp_path / "page-budget.json"
    source.write_text(json.dumps({"runs": 5}))

    assert main([str(source), str(tmp_path / "gate.json")]) == 1


def test_wrong_arguments_are_a_usage_error() -> None:
    """Calling the command without two paths exits 2."""
    assert main([]) == 2


def test_the_committed_budget_reports_every_page_without_failing() -> None:
    """Every page in the checked-in budget is report-only, so none fails when over budget."""
    source = json.loads((Path(__file__).resolve().parents[2] / "page-budget.json").read_text())

    budget = gate_budget(source)

    assert sorted(budget.report_only) == ["board", "home", "issue_detail", "issue_list", "project"]
    pages = budget.document["pages"]
    assert isinstance(pages, dict)
    for page, thresholds in pages.items():
        assert _over_threshold(thresholds, {"max_ready_ms": 99999, "max_lcp_ms": 99999}) == [], page


def test_the_committed_budget_emulates_one_device_on_fast_and_slow_runners(tmp_path: Path) -> None:
    """The suite and the gate file read the same CPU target, and a fast runner is slowed to match a slow one."""
    source = Path(__file__).resolve().parents[2] / "page-budget.json"
    gate = tmp_path / "page-budget.gate.json"
    assert main([str(source), str(gate)]) == 0

    target = load_budget_file(source).cpu_benchmark_target_ms

    assert target is not None
    assert json.loads(gate.read_text())["cpu_benchmark_target_ms"] == target
    for benchmark in (27.3, 44.3, 61.3):
        rate = cpu_throttle_rate("slow4g", benchmark, target)
        assert rate is not None
        assert rate * benchmark == pytest.approx(target, rel=0.01)
