"""Unit tests for the page-load metrics the staging performance measurement reports."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest


def _load_perf_metrics() -> ModuleType:
    """Load `e2e/perf_metrics.py` by path, since the e2e suite is not an installed package.

    Returns:
        The loaded module.
    """
    path = Path(__file__).resolve().parents[2] / "e2e" / "perf_metrics.py"
    spec = importlib.util.spec_from_file_location("perf_metrics_under_test", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


pm = _load_perf_metrics()

API = "https://api.example.test/api/workspaces/01HZX3Y4ABCDEFGHJKMNPQRSTV"


def _call(path: str, start: float, end: float, *, method: str = "GET", wait: float = -1.0) -> object:
    """An `ApiCall` against the test workspace.

    Args:
        path: The path after the workspace segment, with any query.
        start: The start offset in milliseconds.
        end: The end offset in milliseconds.
        method: The HTTP method.
        wait: The server wait in milliseconds.

    Returns:
        The call.
    """
    return pm.ApiCall(method, f"{API}{path}", start, end, 200, wait)


def test_templated_path_replaces_ids_and_keeps_only_query_names() -> None:
    """Ids, issue keys and query values never reach the report."""
    url = f"{API}/issues/STUP-12?team_id=01HZX3Y4ABCDEFGHJKMNPQRSTW&limit=50&limit=10"
    assert pm.templated_path(url) == "/api/workspaces/{id}/issues/{id}?limit&team_id"


def test_critical_path_follows_calls_that_start_right_after_another_ends() -> None:
    """A call that starts within the gap after another ends extends that chain."""
    calls = [
        _call("/members", 0, 100),
        _call("/teams", 0, 50),
        _call("/display-defaults", 120, 300),
        _call("/issues", 350, 900),
        _call("/labels", 2000, 2100),
    ]
    chain = pm.critical_path(calls)
    assert [call.url.rsplit("/", 1)[1] for call in chain] == ["members", "display-defaults", "issues"]


def test_critical_path_treats_parallel_calls_as_depth_one() -> None:
    """Calls that all start together form no chain."""
    calls = [_call(f"/teams/{index}/statuses", 0, 100 + index) for index in range(5)]
    assert len(pm.critical_path(calls)) == 1


def test_duplicates_counts_only_identical_requests() -> None:
    """Two reads of the same URL are one duplicate; a different id is not."""
    calls = [
        _call("/inbox/count", 0, 10),
        _call("/inbox/count", 20, 30),
        _call("/inbox/count", 40, 50),
        _call("/inbox/count", 40, 50, method="POST"),
    ]
    assert pm.duplicates(calls) == {"GET /api/workspaces/{id}/inbox/count": 2}


def test_fan_outs_catch_per_entity_reads_in_path_and_query() -> None:
    """Reads repeated per team show up whether the id is in the path or the query."""
    teams = ["01HZX3Y4ABCDEFGHJKMNPQRS0" + suffix for suffix in "ABC"]
    calls = [_call(f"/teams/{team}/labels", 0, 10) for team in teams]
    calls += [_call(f"/cycles?team_id={team}", 0, 10) for team in teams]
    calls += [_call("/projects", 0, 10)]
    assert pm.fan_outs(calls) == {
        "GET /api/workspaces/{id}/teams/{id}/labels": 3,
        "GET /api/workspaces/{id}/cycles?team_id": 3,
    }


def test_summarize_reports_structure_then_timings() -> None:
    """The report carries count and depth plus the timings relative to navigation."""
    calls = [_call("/home", 1000, 1500, wait=400), _call("/projects", 1520, 1700, wait=100)]
    report = pm.summarize(
        "home", calls, navigation_start_ms=900, usable_ms=1800, browser="Chrome for Testing 1", network="none"
    )
    assert (report.request_count, report.waterfall_depth) == (2, 2)
    assert report.time_to_usable_ms == pytest.approx(900)
    assert report.last_api_response_ms == pytest.approx(800)
    assert report.server_wait_ms == pytest.approx(500)
    assert report.critical_wait_ms == pytest.approx(500)


def _home_report() -> object:
    """A two-call home report whose calls chain, for the budget tests.

    Returns:
        The report: two requests, a waterfall two deep.
    """
    calls = [_call("/home", 1000, 1500), _call("/projects", 1520, 1700)]
    return pm.summarize("home", calls, navigation_start_ms=900, usable_ms=1800, browser="CfT", network="none")


def test_budget_breaches_is_empty_at_the_ceiling() -> None:
    """A page exactly at its ceilings is within budget."""
    assert pm.budget_breaches(_home_report(), pm.PageBudget(max_requests=2, max_depth=2)) == []


def test_budget_breaches_names_each_exceeded_ceiling_and_the_chain() -> None:
    """Exceeding both ceilings reports both, with the critical path spelled out."""
    breaches = pm.budget_breaches(_home_report(), pm.PageBudget(max_requests=1, max_depth=1))
    assert len(breaches) == 2
    assert "2 API requests, over its budget of 1" in breaches[0]
    assert "2 deep, over its budget of 1" in breaches[1]
    assert breaches[1].endswith("/home > GET /api/workspaces/{id}/projects")


def test_trend_row_carries_structure_and_timings() -> None:
    """The summary row leads with the page, count and depth and carries the timings."""
    row = pm.trend_row(_home_report())
    assert row.startswith("| home | 2 | 2 | 0 | 900 | 800 |")
    assert row.endswith("| none | CfT |")


def _timed(page: str, ready: float, lcp: float | None) -> object:
    """A one-call report with the given ready time and LCP, for the time-budget tests.

    Args:
        page: The page's name.
        ready: Milliseconds from navigation start to usable content.
        lcp: The largest contentful paint, or None when the browser reported none.

    Returns:
        The report.
    """
    calls = [_call("/home", 1000, 1500)]
    return pm.summarize(
        page, calls, navigation_start_ms=0, usable_ms=ready, browser="CfT", network="fast4g", lcp_ms=lcp
    )


def test_summarize_carries_the_lcp() -> None:
    """The report keeps the LCP it was given, rounded to a tenth of a millisecond."""
    assert _timed("home", 900, 1234.56).lcp_ms == pytest.approx(1234.6)


def test_median_load_takes_the_median_and_skips_missing_paints() -> None:
    """Ready time is the median of every load; LCP the median of loads that reported one."""
    load = pm.median_load(
        [_timed("home", ready, paint) for ready, paint in ((900, 1000), (5000, None), (1100, 1400), (1000, 1200))]
    )
    assert (load.page, load.runs, load.ready_ms, load.lcp_ms) == ("home", 4, 1050, 1200)


def test_median_load_rejects_mixed_or_empty_input() -> None:
    """A median over no loads, or over two pages, is an error rather than a number."""
    with pytest.raises(ValueError, match="at least one"):
        pm.median_load([])
    with pytest.raises(ValueError, match="one page"):
        pm.median_load([_timed("home", 900, 1000), _timed("board", 900, 1000)])


def test_time_breaches_is_empty_at_the_ceiling() -> None:
    """A page exactly at its ceilings is within budget."""
    load = pm.median_load([_timed("home", 2000, 2500)])
    assert pm.time_breaches(load, pm.TimeBudget(max_ready_ms=2000, max_lcp_ms=2500)) == []


def test_time_breaches_names_each_slow_ceiling() -> None:
    """A page over both ceilings gets one message for each, with the median and the budget."""
    load = pm.median_load([_timed("home", 4100, 3000)])
    breaches = pm.time_breaches(load, pm.TimeBudget(max_ready_ms=2000, max_lcp_ms=2500))
    assert len(breaches) == 2
    assert "usable after a median 4100 ms" in breaches[0]
    assert "budget of 2000 ms" in breaches[0]
    assert "median 3000 ms" in breaches[1]


def test_time_breaches_fails_a_load_with_no_lcp() -> None:
    """With no LCP reported the gate cannot vouch for the paint, so it breaches."""
    load = pm.median_load([_timed("home", 900, None)])
    assert pm.time_breaches(load, pm.TimeBudget(max_ready_ms=2000, max_lcp_ms=2500)) == [
        "home reported no largest contentful paint in 1 loads"
    ]


def test_time_row_shows_medians_against_budgets() -> None:
    """The summary row carries each median beside its ceiling, the profile and a verdict."""
    budget = pm.TimeBudget(max_ready_ms=2000, max_lcp_ms=2500)
    assert pm.time_row(pm.median_load([_timed("home", 900, 1000)]), budget, "fast4g+cpu2x") == (
        "| home | 900 / 2000 | 1000 / 2500 | 1 | fast4g+cpu2x | ok |"
    )
    assert pm.time_row(pm.median_load([_timed("home", 900, None)]), budget, "p").endswith(
        "| none / 2500 | 1 | p | over |"
    )
