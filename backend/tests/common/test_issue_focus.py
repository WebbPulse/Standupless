"""The Focus section rules and the order within a section, held to the client's `focusGrouping.ts`."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Optional

import pytest

from app.common.db.dynamo.issues import Issue
from app.common.issue_filters import build_issue_filter
from app.common.issue_focus import focus_rank, focus_section_of
from app.common.issue_person_pages import person_scoped

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)

USER = "01JB0000000000000000000USR"


def _issue(number: int = 1, **fields: Any) -> Issue:
    """A bare open issue of one team, with `fields` set on top."""
    base: dict[str, Any] = {
        "workspace_id": "01JB00000000000000000000WS",
        "team_id": "TEAM",
        "key": f"ABC-{number}",
        "number": number,
        "title": f"Issue {number}",
        "status_id": "s",
        "created_by": USER,
    }
    base.update(fields)
    return Issue(**base)


NO_CYCLES: frozenset[tuple[str, str]] = frozenset()


@pytest.mark.parametrize(
    ("fields", "category", "expected"),
    [
        ({}, "completed", "completed"),
        ({"priority": "urgent"}, "cancelled", "completed"),
        ({"priority": "urgent"}, "started", "urgent"),
        ({"priority": "urgent", "in_triage": True}, None, "triage"),
        ({"blocking_count": 2}, "unstarted", "blockers"),
        ({"cycle_id": "C1"}, "unstarted", "cycle"),
        ({"cycle_id": "OLD"}, "unstarted", "active"),
        ({"in_triage": True}, None, "triage"),
        ({}, "backlog", "backlog"),
        ({}, "started", "active"),
        ({}, "unstarted", "active"),
        ({}, None, "active"),
    ],
)
def test_each_issue_lands_in_the_first_section_it_qualifies_for(
    fields: dict[str, Any], category: Optional[str], expected: str
) -> None:
    """Closed beats everything, urgent outside triage beats SLA, and so down the section order."""
    current = frozenset({("TEAM", "C1")})

    assert focus_section_of(_issue(**fields), category, current, NOW) == expected


def test_a_cycle_of_another_team_is_not_current_work() -> None:
    """A current cycle is matched through its team, as the cycle is read through it."""
    issue = _issue(team_id="OTHER", cycle_id="C1")

    assert focus_section_of(issue, "unstarted", frozenset({("TEAM", "C1")}), NOW) == "active"


def test_a_running_or_failing_timer_is_sla_work_and_a_paused_on_track_one_is_not() -> None:
    """At risk and breached always count, on track only while the timer runs."""
    running = _issue(sla_started_at=NOW - timedelta(hours=1), sla_breaches_at=NOW + timedelta(days=3))
    paused = running.model_copy(update={"sla_paused_at": NOW - timedelta(minutes=30)})
    breached = _issue(sla_started_at=NOW - timedelta(days=2), sla_breaches_at=NOW - timedelta(hours=1))
    breached_paused = breached.model_copy(update={"sla_paused_at": NOW - timedelta(minutes=5)})

    assert focus_section_of(running, "unstarted", NO_CYCLES, NOW) == "sla"
    assert focus_section_of(paused, "unstarted", NO_CYCLES, NOW) == "active"
    assert focus_section_of(breached, "unstarted", NO_CYCLES, NOW) == "sla"
    assert focus_section_of(breached_paused, "unstarted", NO_CYCLES, NOW) == "sla"


def test_sla_outranks_blocking_and_cycle_work() -> None:
    """An issue both blocking and on a live timer is SLA work."""
    issue = _issue(
        blocking_count=1,
        cycle_id="C1",
        sla_started_at=NOW - timedelta(hours=1),
        sla_breaches_at=NOW + timedelta(hours=2),
    )

    assert focus_section_of(issue, "started", frozenset({("TEAM", "C1")}), NOW) == "sla"


def test_order_puts_sections_first_then_started_then_priority_then_the_incoming_order() -> None:
    """Within a section started comes first, then urgent to none, and the list's own order breaks ties."""
    backlog = _issue(1, priority="urgent")
    low_unstarted = _issue(2, priority="low")
    high_unstarted_late = _issue(3, priority="high")
    high_unstarted_early = _issue(4, priority="high")
    none_started = _issue(5, priority="none")
    sections = {backlog.issue_id: "backlog"}
    started = {none_started.issue_id}
    incoming = [backlog, low_unstarted, high_unstarted_early, high_unstarted_late, none_started]

    ordered = sorted(
        incoming,
        key=lambda issue: focus_rank(
            issue,
            "backlog" if issue.issue_id in sections else "active",
            "started" if issue.issue_id in started else "unstarted",
        ),
    )

    assert [issue.number for issue in ordered] == [5, 4, 3, 2, 1]


def test_only_a_list_keyed_on_one_person_can_be_read_in_focus_order() -> None:
    """One assignee, one creator or the caller's subscriptions; anything wider fans out and is refused."""
    assert person_scoped(build_issue_filter(user_id=USER, assignee_id=["me"]), subscribed=False)
    assert person_scoped(build_issue_filter(user_id=USER, creator_id=[USER]), subscribed=False)
    assert person_scoped(build_issue_filter(user_id=USER), subscribed=True)
    assert not person_scoped(build_issue_filter(user_id=USER), subscribed=False)
    assert not person_scoped(build_issue_filter(user_id=USER, assignee_id=["me", "other"]), subscribed=False)
    assert not person_scoped(build_issue_filter(user_id=USER, assignee_id=["me"], match="any"), subscribed=False)
