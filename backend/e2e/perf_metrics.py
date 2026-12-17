"""Structural page-load metrics computed from the API calls one navigation made.

A page that feels slow while every endpoint answers quickly is usually loading its data
in a chain: one request has to finish before the next can start. This module turns the
API calls the browser recorded during one navigation into the numbers that describe that
shape, so a performance budget can gate on them without depending on timing jitter.

- `request_count`: how many API calls the navigation made.
- `critical_path`: the longest chain of calls in which each one started within
  `DEPENDENCY_GAP_MS` of an earlier one finishing, which is how a dependent fetch looks
  from the outside.
- `duplicates`: extra calls to an identical method and URL.
- `fan_outs`: templated paths called for three or more distinct ids, the N+1 shape.

Paths are templated before they are compared or reported, replacing ULIDs, UUIDs, issue
keys, long hex ids and numbers with `{id}` and keeping only query parameter names, so a
report carries no identifier and no query value.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from statistics import median
from typing import TYPE_CHECKING, Final
from urllib.parse import parse_qsl, urlsplit

if TYPE_CHECKING:
    from collections.abc import Sequence

DEPENDENCY_GAP_MS: Final = 150.0
"""How soon after one call ends another must start to count as waiting on it."""

FAN_OUT_MIN_CALLS: Final = 3
"""The fewest distinct ids on one templated path that counts as a per-entity fan-out."""

_ID_PATTERNS: Final = (
    re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$"),
    re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE),
    re.compile(r"^\d+$"),
    re.compile(r"^[A-Z][A-Z0-9]{1,9}-\d+$"),
    re.compile(r"^[0-9a-f]{16,}$", re.IGNORECASE),
    re.compile(r"^auto-\d+$"),
)


def templated_path(url: str) -> str:
    """The URL's path with every id segment replaced by `{id}` and only query names kept.

    Args:
        url: An absolute or path-only URL.

    Returns:
        The templated path, followed by `?` and the sorted, de-duplicated query parameter
        names when the URL had a query.
    """
    parts = urlsplit(url)
    segments = ["{id}" if any(p.match(s) for p in _ID_PATTERNS) else s for s in parts.path.split("/")]
    names = sorted({name for name, _ in parse_qsl(parts.query, keep_blank_values=True)})
    path = "/".join(segments)
    return f"{path}?{'&'.join(names)}" if names else path


@dataclass(frozen=True)
class ApiCall:
    """One API call the browser made, reduced to what the metrics need.

    Attributes:
        method: The HTTP method.
        url: The full URL. Used for duplicate detection and never reported as is.
        start_ms: When the request started, in milliseconds on any monotonic clock.
        end_ms: When the response finished, on the same clock.
        status: The HTTP status, or 0 when the request failed.
        wait_ms: Time to first byte as the browser measured it, or -1 when unknown.
    """

    method: str
    url: str
    start_ms: float
    end_ms: float
    status: int
    wait_ms: float = -1.0

    @property
    def template(self) -> str:
        """The method and templated path, the key every aggregate groups by."""
        return f"{self.method} {templated_path(self.url)}"


def critical_path(calls: list[ApiCall], gap_ms: float = DEPENDENCY_GAP_MS) -> list[ApiCall]:
    """The longest chain of calls where each started within `gap_ms` of the previous ending.

    Ties on chain length go to the chain that finishes last, since that is the one the
    page waits on.

    Args:
        calls: The calls one navigation made, in any order.
        gap_ms: The largest idle gap that still reads as one call waiting on another.

    Returns:
        The chain in start order, empty when there were no calls.
    """
    ordered = sorted(calls, key=lambda call: call.start_ms)
    depth = [1] * len(ordered)
    parent = [-1] * len(ordered)
    for index, call in enumerate(ordered):
        for earlier in range(index):
            before = ordered[earlier]
            waited = call.start_ms - before.end_ms
            if 0 <= waited <= gap_ms and depth[earlier] + 1 > depth[index]:
                depth[index] = depth[earlier] + 1
                parent[index] = earlier
    if not ordered:
        return []
    tail = max(range(len(ordered)), key=lambda index: (depth[index], ordered[index].end_ms))
    chain: list[ApiCall] = []
    cursor = tail
    while cursor >= 0:
        chain.append(ordered[cursor])
        cursor = parent[cursor]
    chain.reverse()
    return chain


def duplicates(calls: list[ApiCall]) -> dict[str, int]:
    """Extra calls to an identical method and URL, keyed by template.

    Args:
        calls: The calls one navigation made.

    Returns:
        For each template with a repeated URL, how many calls beyond the first there were.
    """
    repeats = Counter((call.method, call.url) for call in calls)
    extra: Counter[str] = Counter()
    for (method, url), count in repeats.items():
        if count > 1:
            extra[f"{method} {templated_path(url)}"] += count - 1
    return dict(extra)


def fan_outs(calls: list[ApiCall], min_calls: int = FAN_OUT_MIN_CALLS) -> dict[str, int]:
    """Templates that were called for at least `min_calls` distinct URLs.

    Distinct URLs on one template differ only in an id segment or a query value, such as
    one `teams/{id}/labels` call per team or one `cycles?team_id` call per team, which is
    the per-entity shape a batched or workspace-wide endpoint replaces. Repeats of one URL
    are duplicates, not fan-out, and are not counted here.

    Args:
        calls: The calls one navigation made.
        min_calls: The fewest distinct URLs that counts as a fan-out.

    Returns:
        Each qualifying template mapped to its number of distinct URLs.
    """
    distinct: dict[str, set[str]] = {}
    for call in calls:
        distinct.setdefault(call.template, set()).add(call.url)
    return {template: len(urls) for template, urls in distinct.items() if len(urls) >= min_calls}


@dataclass(frozen=True)
class PageLoadReport:
    """The structural and timing numbers for one navigation.

    Attributes:
        page: The page's name in the report.
        browser: The browser name and exact version the numbers were measured on.
        network: The network profile the browser was throttled to.
        request_count: How many API calls the navigation made.
        waterfall_depth: The number of calls on the critical path.
        duplicates: Extra identical calls by template.
        fan_outs: Per-entity fan-outs by template.
        time_to_usable_ms: From navigation start to the page's usable-content marker.
        last_api_response_ms: From navigation start to the last API response.
        critical_path: The templates on the critical path, in order.
        server_wait_ms: The summed time to first byte of every call.
        critical_wait_ms: The summed time to first byte of the critical-path calls.
        lcp_ms: The page's largest contentful paint from navigation start, when the
            browser reported one.
    """

    page: str
    browser: str
    network: str
    request_count: int
    waterfall_depth: int
    duplicates: dict[str, int]
    fan_outs: dict[str, int]
    time_to_usable_ms: float
    last_api_response_ms: float
    critical_path: list[str] = field(default_factory=list)
    server_wait_ms: float = 0.0
    critical_wait_ms: float = 0.0
    lcp_ms: float | None = None


def summarize(
    page: str,
    calls: list[ApiCall],
    *,
    navigation_start_ms: float,
    usable_ms: float,
    browser: str,
    network: str,
    lcp_ms: float | None = None,
) -> PageLoadReport:
    """Build one navigation's report from the calls it made.

    Args:
        page: The page's name in the report.
        calls: The API calls made from navigation start until the page settled.
        navigation_start_ms: When the navigation started, on the calls' clock.
        usable_ms: When the usable-content marker appeared, on the same clock.
        browser: The browser name and exact version.
        network: The network profile in force.
        lcp_ms: The largest contentful paint from navigation start, when reported.

    Returns:
        The report for this navigation.
    """
    chain = critical_path(calls)
    last = max((call.end_ms for call in calls), default=navigation_start_ms)
    return PageLoadReport(
        page=page,
        browser=browser,
        network=network,
        request_count=len(calls),
        waterfall_depth=len(chain),
        duplicates=duplicates(calls),
        fan_outs=fan_outs(calls),
        time_to_usable_ms=round(usable_ms - navigation_start_ms, 1),
        last_api_response_ms=round(last - navigation_start_ms, 1),
        critical_path=[call.template for call in chain],
        server_wait_ms=round(sum(max(call.wait_ms, 0.0) for call in calls), 1),
        critical_wait_ms=round(sum(max(call.wait_ms, 0.0) for call in chain), 1),
        lcp_ms=None if lcp_ms is None else round(lcp_ms, 1),
    )


@dataclass(frozen=True)
class PageBudget:
    """The structural ceilings one page's load may not exceed.

    Only structure is budgeted. Timings vary with the runner and the network, so they are
    reported as trend data and never fail a run.

    Attributes:
        max_requests: The most API requests the page may make before it settles.
        max_depth: The deepest critical-path waterfall the page may build.
    """

    max_requests: int
    max_depth: int


def budget_breaches(report: PageLoadReport, budget: PageBudget) -> list[str]:
    """Each way the report exceeds its budget, as a sentence naming the page and the numbers.

    Args:
        report: One page's measured load.
        budget: That page's ceilings.

    Returns:
        One message per exceeded ceiling; empty when the page is within budget.
    """
    breaches: list[str] = []
    if report.request_count > budget.max_requests:
        breaches.append(
            f"{report.page} made {report.request_count} API requests, over its budget of {budget.max_requests}"
        )
    if report.waterfall_depth > budget.max_depth:
        chain = " > ".join(report.critical_path)
        breaches.append(
            f"{report.page} built a waterfall {report.waterfall_depth} deep, over its budget of "
            f"{budget.max_depth}: {chain}"
        )
    return breaches


def trend_row(report: PageLoadReport) -> str:
    """One Markdown table row of the report's structure and timings, for a run summary.

    Args:
        report: One page's measured load.

    Returns:
        The row, without a trailing newline.
    """
    return (
        f"| {report.page} | {report.request_count} | {report.waterfall_depth} | "
        f"{sum(report.duplicates.values())} | {report.time_to_usable_ms:.0f} | "
        f"{report.last_api_response_ms:.0f} | {report.critical_wait_ms:.0f} | {report.network} | {report.browser} |"
    )


@dataclass(frozen=True)
class TimeBudget:
    """How long a user may wait for one page, the ceilings a timed load is gated on.

    Attributes:
        max_ready_ms: The longest the page may take to show its usable content.
        max_lcp_ms: The latest its largest contentful paint may land.
    """

    max_ready_ms: float
    max_lcp_ms: float


@dataclass(frozen=True)
class TimedLoad:
    """The median timings of several cold loads of one page.

    Attributes:
        page: The page's name in the report.
        runs: How many loads the medians cover.
        ready_ms: The median time from navigation start to usable content.
        lcp_ms: The median largest contentful paint over the loads that reported one, or
            None when none did.
    """

    page: str
    runs: int
    ready_ms: float
    lcp_ms: float | None


def median_load(reports: Sequence[PageLoadReport]) -> TimedLoad:
    """The median ready time and LCP of several loads of the same page.

    Args:
        reports: One report per cold load, all of the same page.

    Returns:
        The page's median timings.

    Raises:
        ValueError: When there are no reports, or they are not all of one page.
    """
    if not reports:
        msg = "median_load needs at least one report"
        raise ValueError(msg)
    pages = {report.page for report in reports}
    if len(pages) != 1:
        msg = f"median_load needs reports of one page, got {sorted(pages)}"
        raise ValueError(msg)
    paints = [report.lcp_ms for report in reports if report.lcp_ms is not None]
    return TimedLoad(
        page=reports[0].page,
        runs=len(reports),
        ready_ms=round(median(report.time_to_usable_ms for report in reports), 1),
        lcp_ms=round(median(paints), 1) if paints else None,
    )


def time_breaches(load: TimedLoad, budget: TimeBudget) -> list[str]:
    """Each way the page's median timings exceed its time budget, as a sentence.

    A load whose browser never reported an LCP breaches, since the gate cannot vouch for
    what the user saw.

    Args:
        load: The page's median timings.
        budget: That page's ceilings.

    Returns:
        One message per exceeded ceiling; empty when the page is within budget.
    """
    breaches: list[str] = []
    if load.ready_ms > budget.max_ready_ms:
        breaches.append(
            f"{load.page} was usable after a median {load.ready_ms:.0f} ms over {load.runs} loads, "
            f"over its budget of {budget.max_ready_ms:.0f} ms"
        )
    if load.lcp_ms is None:
        breaches.append(f"{load.page} reported no largest contentful paint in {load.runs} loads")
    elif load.lcp_ms > budget.max_lcp_ms:
        breaches.append(
            f"{load.page} painted its largest content after a median {load.lcp_ms:.0f} ms over "
            f"{load.runs} loads, over its budget of {budget.max_lcp_ms:.0f} ms"
        )
    return breaches


def time_row(load: TimedLoad, budget: TimeBudget, profile: str) -> str:
    """One Markdown table row of a page's median timings against its budget.

    Args:
        load: The page's median timings.
        budget: That page's ceilings.
        profile: The throttling profile the loads ran under.

    Returns:
        The row, without a trailing newline.
    """
    lcp = "none" if load.lcp_ms is None else f"{load.lcp_ms:.0f}"
    verdict = "over" if time_breaches(load, budget) else "ok"
    return (
        f"| {load.page} | {load.ready_ms:.0f} / {budget.max_ready_ms:.0f} | {lcp} / {budget.max_lcp_ms:.0f} | "
        f"{load.runs} | {profile} | {verdict} |"
    )
