"""The stream deadline: read from the adapter's Lambda context header, short of the function's own."""

from __future__ import annotations

import json
from typing import Any

import pytest

from app.common.stream_deadline import (
    FALLBACK_BUDGET_SECONDS,
    RESERVE_SECONDS,
    Deadline,
    DeadlineReached,
    deadline_from_context,
    handle_records_until,
)

NOW = 1_800_000_000.0


def _header(deadline_ms: Any) -> str:
    """A Lambda context header carrying one deadline."""
    return json.dumps({"request_id": "r", "deadline": deadline_ms})


def test_a_deadline_expires_once_its_budget_is_spent() -> None:
    """The monotonic budget holds until its end and is spent from then on."""
    ticks = iter([0.0, 4.9, 5.0])
    deadline = Deadline(5.0, clock=lambda: next(ticks))

    assert not deadline.expired()
    assert deadline.expired()


def test_the_header_deadline_less_the_reserve_is_the_budget() -> None:
    """Twenty seconds to the function deadline leaves twenty less the reserve."""
    clock = [100.0]

    deadline = deadline_from_context(_header((NOW + 20.0) * 1000), now=lambda: NOW, clock=lambda: clock[0])

    clock[0] = 100.0 + 20.0 - RESERVE_SECONDS - 0.01
    assert not deadline.expired()
    clock[0] = 100.0 + 20.0 - RESERVE_SECONDS
    assert deadline.expired()


def test_a_deadline_inside_the_reserve_is_already_expired() -> None:
    """Less time left than the reserve means no record is started."""
    clock = [0.0]
    deadline = deadline_from_context(
        _header((NOW + RESERVE_SECONDS / 2) * 1000), now=lambda: NOW, clock=lambda: clock[0]
    )

    assert deadline.expired()


@pytest.mark.parametrize("raw", [None, "", "not json", "null", "[]", _header(None), _header(True), _header(-1)])
def test_a_missing_or_unusable_header_falls_back_to_the_fixed_budget(raw: str | None) -> None:
    """Without a usable deadline the batch gets the fallback span from now."""
    clock = [0.0]

    deadline = deadline_from_context(raw, now=lambda: NOW, clock=lambda: clock[0])

    clock[0] = FALLBACK_BUDGET_SECONDS - 0.01
    assert not deadline.expired()
    clock[0] = FALLBACK_BUDGET_SECONDS
    assert deadline.expired()


class _Countdown:
    """A deadline that expires on its `allowed + 1`th check."""

    def __init__(self, allowed: int) -> None:
        """Allow `allowed` checks to pass before every later one reports expired."""
        self._left = allowed

    def expired(self) -> bool:
        """Whether this check is past the allowance."""
        self._left -= 1
        return self._left < 0


def _records(*sequences: str) -> dict[str, Any]:
    """A stream event of records carrying only their sequence numbers."""
    return {"Records": [{"eventName": "MODIFY", "dynamodb": {"SequenceNumber": sequence}} for sequence in sequences]}


def test_a_failed_record_and_the_unstarted_ones_are_both_returned() -> None:
    """A raising record is reported, and so is every record after the deadline, but not the finished ones."""
    handled: list[str] = []

    def handler(record: Any) -> None:
        sequence = record["dynamodb"]["SequenceNumber"]
        if sequence == "2":
            raise RuntimeError("dynamo is unhappy")
        handled.append(sequence)

    envelope = handle_records_until(_records("1", "2", "3", "4", "5"), handler, _Countdown(3), log_event="test.batch")

    assert envelope == {"batchItemFailures": [{"itemIdentifier": item} for item in ("2", "4", "5")]}
    assert handled == ["1", "3"]


def test_a_record_that_runs_out_of_time_is_returned_with_every_later_one() -> None:
    """A handler stopping on the deadline defers its record and the rest, whatever the deadline says next."""
    handled: list[str] = []

    def handler(record: Any) -> None:
        sequence = record["dynamodb"]["SequenceNumber"]
        if sequence == "2":
            raise DeadlineReached
        handled.append(sequence)

    envelope = handle_records_until(_records("1", "2", "3"), handler, _Countdown(10), log_event="test.batch")

    assert envelope == {"batchItemFailures": [{"itemIdentifier": item} for item in ("2", "3")]}
    assert handled == ["1"]
