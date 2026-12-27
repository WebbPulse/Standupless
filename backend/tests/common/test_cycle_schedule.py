"""The automatic cycle generator: which cycles a team is missing, and creating them once.

The properties worth holding are that cycles land on the start weekday with the
chosen length and cooldown, that a team always ends up with a current cycle and
`upcoming_count` cycles ahead, that the chain never overlaps a cycle the team
already has, and that a second run creates nothing. A changed length,
cooldown or start day moves the upcoming automatic cycles while the current
one keeps its dates.
"""

from __future__ import annotations

from datetime import date
from time import perf_counter
from typing import Any, Callable

import pytest

from app.common.cycle_schedule import (
    active_cycle,
    align_back,
    align_forward,
    auto_cycle_id,
    ensure_cycles,
    following_cycle,
    gaps_before,
    next_number,
    plan_cycles,
    reschedule_upcoming,
    schedule_changed,
    surplus_upcoming,
    trailing_number,
    trim_upcoming,
    untouched_automatic,
)
from app.common.db.dynamo.planning import Cycle, cycle_key
from app.common.db.dynamo.team_config import CycleSettings

WORKSPACE = "01JB00000000000000000000WS"

TEAM = "01JB000000000000000000PRJ1"

TUESDAY = date(2026, 3, 10)


def _settings(**overrides: Any) -> CycleSettings:
    """Enabled settings for TEAM, with any field overridden."""
    values: "dict[str, Any]" = {
        "workspace_id": WORKSPACE,
        "config_key": f"team#{TEAM}#cycles",
        "team_id": TEAM,
        "enabled": True,
    }
    values.update(overrides)
    return CycleSettings(**values)


def _cycle(start: str, end: str, *, cancelled: bool = False, number: int | None = None, cid: str = "c1") -> Cycle:
    """One cycle of TEAM between two dates."""
    return Cycle(
        workspace_id=WORKSPACE,
        planning_key=cycle_key(TEAM, cid),
        cycle_id=cid,
        team_id=TEAM,
        name="Manual",
        start_date=start,
        end_date=end,
        cancelled=cancelled,
        number=number,
        created_by="someone",
    )


def test_alignment_lands_on_the_weekday() -> None:
    """Forward and back alignment both stop on the start weekday, and on it when already there."""
    assert align_forward(TUESDAY, 0) == date(2026, 3, 16)
    assert align_back(TUESDAY, 0) == date(2026, 3, 9)
    assert align_forward(date(2026, 3, 9), 0) == date(2026, 3, 9)
    assert align_back(TUESDAY, 1) == TUESDAY


def test_a_fresh_team_gets_a_current_cycle_and_its_upcoming_ones() -> None:
    """Two week cycles from Monday: the current one holds today, two follow back to back."""
    planned = plan_cycles(_settings(), [], TUESDAY)

    assert planned == [
        (date(2026, 3, 9), date(2026, 3, 22)),
        (date(2026, 3, 23), date(2026, 4, 5)),
        (date(2026, 4, 6), date(2026, 4, 19)),
    ]


def test_a_cooldown_leaves_a_gap_and_the_length_is_honoured() -> None:
    """One week cycles on Wednesday with a one week cooldown between them."""
    planned = plan_cycles(_settings(duration_weeks=1, cooldown_weeks=1, start_weekday=2, upcoming_count=2), [], TUESDAY)

    assert planned == [
        (date(2026, 3, 4), date(2026, 3, 10)),
        (date(2026, 3, 18), date(2026, 3, 24)),
        (date(2026, 4, 1), date(2026, 4, 7)),
    ]


def test_the_chain_continues_after_existing_cycles() -> None:
    """A hand made current cycle is kept and the upcoming ones start after it."""
    existing = [_cycle("2026-03-01", "2026-03-15")]

    planned = plan_cycles(_settings(upcoming_count=1), existing, TUESDAY)

    assert planned == [(date(2026, 3, 16), date(2026, 3, 29))]


def test_a_stocked_team_is_missing_nothing() -> None:
    """Enough upcoming cycles means nothing is planned."""
    existing = [
        _cycle("2026-03-09", "2026-03-22", cid="a"),
        _cycle("2026-03-23", "2026-04-05", cid="b"),
        _cycle("2026-04-06", "2026-04-19", cid="c"),
    ]

    assert plan_cycles(_settings(), existing, TUESDAY) == []


def test_a_cancelled_upcoming_cycle_is_not_counted_or_recreated() -> None:
    """The chain steps past a cancelled cycle rather than filling its slot again."""
    existing = [
        _cycle("2026-03-09", "2026-03-22", cid="a"),
        _cycle("2026-03-23", "2026-04-05", cid="b", cancelled=True),
    ]

    planned = plan_cycles(_settings(upcoming_count=1), existing, TUESDAY)

    assert planned == [(date(2026, 4, 6), date(2026, 4, 19))]


def test_a_lapsed_chain_restarts_without_overlapping() -> None:
    """When every cycle has ended, the new current cycle starts after the last one."""
    existing = [_cycle("2026-02-23", "2026-03-10")]

    planned = plan_cycles(_settings(upcoming_count=1), existing, date(2026, 3, 11))

    assert planned[0] == (date(2026, 3, 11), date(2026, 3, 22))
    assert planned[1] == (date(2026, 3, 23), date(2026, 4, 5))


def test_numbering_continues_past_manual_and_numbered_cycles() -> None:
    """The next number beats both the count of cycles and the highest stored number."""
    assert next_number([]) == 1
    assert next_number([_cycle("2026-01-01", "2026-01-14", cid="a")]) == 2
    assert next_number([_cycle("2026-01-01", "2026-01-14", number=7, cid="a")]) == 8


def test_numbering_continues_from_the_latest_numbered_cycle() -> None:
    """A renumbered cycle restarts the sequence, counting hand-made cycles after it."""
    chain = [
        _cycle("2026-01-01", "2026-01-14", number=9, cid="a"),
        _cycle("2026-01-15", "2026-01-28", number=3, cid="b"),
        _cycle("2026-01-29", "2026-02-11", cid="c"),
    ]

    assert next_number(chain) == 5


def test_a_trailing_number_is_read_off_a_name() -> None:
    """Only a number at the end of the name counts."""
    assert trailing_number("Sprint 40") == 40
    assert trailing_number("Q3 planning") is None
    assert trailing_number("Cycle 7 ") == 7
    assert trailing_number("2026 Sprint 0040") == 40
    assert trailing_number("Sprint12") == 12
    assert trailing_number("12") == 12
    assert trailing_number("12 13") == 13
    assert trailing_number("Sprint 12b") is None
    assert trailing_number("") is None


def _best_time(call: Callable[[str], object], text: str) -> float:
    """The fastest of five runs, or the first run alone when it is already far too slow.

    Args:
        call: The parser to time.
        text: The input to give it.

    Returns:
        Seconds taken.
    """
    best = float("inf")
    for _ in range(5):
        started = perf_counter()
        call(text)
        best = min(best, perf_counter() - started)
        if best > 0.5:
            break
    return best


@pytest.mark.parametrize("filler", ["1", "1 ", " "])
def test_a_long_near_miss_name_is_read_in_linear_time(filler: str) -> None:
    """Digits or spaces followed by a letter cost time in proportion to their length."""
    short = _best_time(trailing_number, "1" + filler * (4096 // len(filler)) + "x")
    long = _best_time(trailing_number, "1" + filler * (16384 // len(filler)) + "x")
    ratio = long / max(short, 0.001)

    assert long < 0.5 and ratio < 8, f"{long:.3f}s at 16 KB, {ratio:.1f}x the time at 4 KB"


def test_the_following_cycle_skips_cancelled_ones() -> None:
    """The next live cycle by start date follows, a cancelled one in between does not."""
    current = _cycle("2026-01-01", "2026-01-14", cid="a")
    cancelled = _cycle("2026-01-15", "2026-01-28", cid="b", cancelled=True)
    later = _cycle("2026-01-29", "2026-02-11", cid="c")

    assert following_cycle([later, cancelled, current], current) == later
    assert following_cycle([current], current) is None


def test_gaps_count_the_days_between_live_cycles() -> None:
    """The first cycle and a cancelled one read none, touching cycles 0, a pause its days."""
    chain = [
        _cycle("2026-01-01", "2026-01-10", cid="a"),
        _cycle("2026-01-11", "2026-01-20", cid="b"),
        _cycle("2026-01-22", "2026-01-30", cid="gone", cancelled=True),
        _cycle("2026-01-26", "2026-02-08", cid="c"),
    ]

    assert gaps_before(chain) == {"a": None, "b": 0, "gone": None, "c": 5}


def test_active_cycle_skips_cancelled_ones() -> None:
    """The active cycle is the live one holding today."""
    live = _cycle("2026-03-09", "2026-03-22", cid="live")
    cancelled = _cycle("2026-03-01", "2026-03-20", cid="gone", cancelled=True)

    assert active_cycle([cancelled, live], TUESDAY) == live
    assert active_cycle([cancelled], TUESDAY) is None


def test_ensure_cycles_creates_numbered_cycles_once(repositories: Any) -> None:
    """The first run creates three numbered cycles; a second run creates none."""
    first = ensure_cycles(repositories.planning, _settings(), TUESDAY)
    second = ensure_cycles(repositories.planning, _settings(), TUESDAY)

    assert [c.name for c in first.created] == ["Cycle 1", "Cycle 2", "Cycle 3"]
    assert [c.cycle_id for c in first.created] == ["auto-20260309", "auto-20260323", "auto-20260406"]
    assert second.created == []
    stored = repositories.planning.list_for_roadmap(WORKSPACE, TEAM)
    assert [(c.number, c.created_by) for c in stored] == [(1, "system"), (2, "system"), (3, "system")]


def test_a_taken_key_counts_as_created_by_someone_else(repositories: Any) -> None:
    """A concurrent run's row is left alone and not reported as this run's."""
    racing = _cycle("2026-04-06", "2026-04-19", cid=auto_cycle_id(date(2026, 4, 6)))
    original_list = repositories.planning.list_for_roadmap

    repositories.planning.create_cycle(racing)
    repositories.planning.list_for_roadmap = lambda *_args, **_kwargs: []
    try:
        result = ensure_cycles(repositories.planning, _settings(), TUESDAY)
    finally:
        repositories.planning.list_for_roadmap = original_list

    assert [c.cycle_id for c in result.created] == ["auto-20260309", "auto-20260323"]
    assert len(repositories.planning.list_for_roadmap(WORKSPACE, TEAM)) == 3


def test_disabled_settings_create_nothing(repositories: Any) -> None:
    """Cycles off means the generator is a no-op."""
    assert ensure_cycles(repositories.planning, _settings(enabled=False), TUESDAY).created == []
    assert repositories.planning.list_for_roadmap(WORKSPACE, TEAM) == []


def _dates(repositories: Any) -> "list[tuple[str, str, str, str]]":
    """Every stored cycle of TEAM as id, name, start and end, in start order."""
    stored = repositories.planning.list_for_roadmap(WORKSPACE, TEAM)
    return [(c.cycle_id, c.name, c.start_date, c.end_date) for c in sorted(stored, key=lambda c: c.start_date)]


def test_only_length_cooldown_and_start_day_change_the_schedule() -> None:
    """The upcoming count and the auto-add switches leave dates alone."""
    assert schedule_changed(_settings(), _settings(duration_weeks=1))
    assert schedule_changed(_settings(), _settings(cooldown_weeks=1))
    assert schedule_changed(_settings(), _settings(start_weekday=2))
    assert not schedule_changed(_settings(), _settings(upcoming_count=4, move_unfinished=False))


def test_a_shorter_length_moves_the_upcoming_cycles_and_keeps_the_current_one(repositories: Any) -> None:
    """One week cycles pull the upcoming two in behind the current cycle, ids and names kept."""
    ensure_cycles(repositories.planning, _settings(), TUESDAY)

    result = reschedule_upcoming(repositories.planning, _settings(duration_weeks=1), TUESDAY)

    assert [c.cycle_id for c in result.moved] == ["auto-20260323", "auto-20260406"]
    assert result.created == []
    assert _dates(repositories) == [
        ("auto-20260309", "Cycle 1", "2026-03-09", "2026-03-22"),
        ("auto-20260323", "Cycle 2", "2026-03-23", "2026-03-29"),
        ("auto-20260406", "Cycle 3", "2026-03-30", "2026-04-05"),
    ]


def test_a_new_start_day_and_cooldown_move_the_upcoming_cycles(repositories: Any) -> None:
    """Wednesday starts with a week of cooldown between each upcoming cycle."""
    ensure_cycles(repositories.planning, _settings(), TUESDAY)

    reschedule_upcoming(repositories.planning, _settings(start_weekday=2, cooldown_weeks=1), TUESDAY)

    assert [row[2:] for row in _dates(repositories)] == [
        ("2026-03-09", "2026-03-22"),
        ("2026-04-01", "2026-04-14"),
        ("2026-04-22", "2026-05-05"),
    ]


def test_a_new_cycle_on_a_moved_cycles_old_date_takes_a_suffixed_id(repositories: Any) -> None:
    """The id a moved cycle still holds is not mistaken for the new cycle already existing."""
    ensure_cycles(repositories.planning, _settings(), TUESDAY)
    reschedule_upcoming(repositories.planning, _settings(duration_weeks=1), TUESDAY)

    result = ensure_cycles(repositories.planning, _settings(duration_weeks=1, upcoming_count=3), TUESDAY)

    assert [(c.cycle_id, c.name, c.start_date) for c in result.created] == [
        ("auto-20260406-2", "Cycle 4", "2026-04-06")
    ]


def test_an_upcoming_cycle_made_by_hand_keeps_the_chain_as_it_is(repositories: Any) -> None:
    """A planner who shaped the upcoming chain keeps it; nothing moves."""
    ensure_cycles(repositories.planning, _settings(), TUESDAY)
    repositories.planning.create_cycle(_cycle("2026-04-20", "2026-04-26", cid="manual"))
    before = _dates(repositories)

    result = reschedule_upcoming(repositories.planning, _settings(duration_weeks=1), TUESDAY)

    assert result.moved == []
    assert _dates(repositories) == before


def test_surplus_is_the_latest_live_upcoming_cycles_beyond_the_count() -> None:
    """The current and cancelled cycles are never surplus; the latest upcoming ones are, latest first."""
    current = _cycle("2026-03-09", "2026-03-22", cid="now")
    first = _cycle("2026-03-23", "2026-04-05", cid="a")
    second = _cycle("2026-04-06", "2026-04-19", cid="b")
    gone = _cycle("2026-04-20", "2026-05-03", cid="x", cancelled=True)

    surplus = surplus_upcoming(_settings(upcoming_count=1), [current, first, second, gone], TUESDAY)

    assert [c.cycle_id for c in surplus] == ["b"]
    assert surplus_upcoming(_settings(upcoming_count=2), [current, first, second], TUESDAY) == []


def test_only_an_untouched_automatic_cycle_counts_as_removable(repositories: Any) -> None:
    """A renamed, goal-carrying or hand made cycle is a planner's and stays."""
    created = ensure_cycles(repositories.planning, _settings(), TUESDAY).created
    latest = created[-1]

    assert untouched_automatic(latest)
    assert not untouched_automatic(latest.model_copy(update={"name": "Launch"}))
    assert not untouched_automatic(latest.model_copy(update={"goal": "Ship"}))
    assert not untouched_automatic(_cycle("2026-04-06", "2026-04-19", number=3))


def test_trimming_removes_the_empty_surplus_and_keeps_the_current_cycle(repositories: Any) -> None:
    """From four upcoming cycles to one, the latest three go and the current and next stay."""
    ensure_cycles(repositories.planning, _settings(upcoming_count=4), TUESDAY)

    result = trim_upcoming(repositories.planning, repositories.issues, _settings(upcoming_count=1), TUESDAY)

    assert [c.cycle_id for c in result.removed] == ["auto-20260504", "auto-20260420", "auto-20260406"]
    assert result.kept == 0
    stored = repositories.planning.list_for_roadmap(WORKSPACE, TEAM)
    assert sorted(c.cycle_id for c in stored) == ["auto-20260309", "auto-20260323"]


def test_trimming_with_cycles_off_does_nothing(repositories: Any) -> None:
    """Off means no cycle is removed."""
    ensure_cycles(repositories.planning, _settings(upcoming_count=3), TUESDAY)

    result = trim_upcoming(repositories.planning, repositories.issues, _settings(enabled=False), TUESDAY)

    assert result.removed == []
    assert len(repositories.planning.list_for_roadmap(WORKSPACE, TEAM)) == 4
