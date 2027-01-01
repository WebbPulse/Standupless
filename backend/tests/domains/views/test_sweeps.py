"""The resumable passes of the notify sweeps: a pass out of time is carried on, never lost or restarted."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterator

import pytest
from webbpulse.identity.email import RecordingEmailSender

from app.common.db.dynamo.leased_markers import CLAIM_LEASE
from app.common.email import reset_email_sender
from app.common.stream_deadline import Deadline
from app.domains.views.consumers import pulse_digest as pulse_module
from app.domains.views.consumers.due_reminders import run_due_reminders
from app.domains.views.consumers.project_reminders import run_reminders
from app.domains.views.consumers.pulse_digest import run_pulse_digests
from app.domains.views.consumers.standups import run_standups
from app.domains.views.consumers.sweeps import SweepWalk, run_pass
from tests.domains.helpers import ADMIN, MEMBER
from tests.domains.views import test_due_reminders as due_cases
from tests.domains.views import test_project_reminders as project_cases
from tests.domains.views import test_pulse_digest as pulse_cases
from tests.domains.views import test_standup_delivery as standup_cases

HOUR = datetime(2026, 9, 1, 12, 0, tzinfo=timezone.utc)

INTERVAL = timedelta(minutes=15)

UNITS = ["a", "b", "c", "d"]


class Killed(BaseException):
    """Stands in for Lambda ending the process, which no `except Exception` cleanup sees."""


class Budget:
    """A deadline that expires after it has allowed a number of checks."""

    def __init__(self, checks: int) -> None:
        """Allow `checks` checks before expiring."""
        self._left = checks

    def expired(self) -> bool:
        """Spend one check, answering whether none was left."""
        self._left -= 1
        return self._left < 0


@pytest.fixture
def recorder() -> Iterator[RecordingEmailSender]:
    """A recording sender installed as the process-wide one for one test."""
    sender = RecordingEmailSender()
    reset_email_sender(sender)
    yield sender
    reset_email_sender(None)


def _walker(seen: list[str], units: list[str] | None = None) -> Callable[[SweepWalk], None]:
    """A sweep body that records each unit it is handed."""

    def body(walk: SweepWalk) -> None:
        """Walk the units of one workspace."""
        seen.extend(walk.units("W1", units or UNITS, lambda item: item))

    return body


def test_a_pass_out_of_time_is_carried_on_by_the_next_tick(repositories: Any) -> None:
    """Each unit is walked once across the two ticks, and the window is then done."""
    seen: list[str] = []
    assert run_pass(repositories, "s", INTERVAL, HOUR, _walker(seen), Budget(3))
    assert seen == ["a", "b"]

    minute = timedelta(minutes=1)
    assert run_pass(repositories, "s", INTERVAL, HOUR + minute, _walker(seen), Deadline(20))
    assert seen == UNITS
    assert not run_pass(repositories, "s", INTERVAL, HOUR + 2 * minute, _walker(seen), Deadline(20))


def test_an_unfinished_pass_is_finished_before_a_new_one_starts(repositories: Any) -> None:
    """A later window does not restart the walk, so the last units are always reached."""
    seen: list[str] = []
    run_pass(repositories, "s", INTERVAL, HOUR, _walker(seen), Budget(3))

    later = HOUR + INTERVAL
    run_pass(repositories, "s", INTERVAL, later, _walker(seen), Deadline(20))
    assert seen == UNITS
    assert run_pass(repositories, "s", INTERVAL, later + timedelta(minutes=1), _walker(seen), Deadline(20))
    assert seen == [*UNITS, *UNITS]


def test_a_tick_with_no_time_left_claims_nothing(repositories: Any) -> None:
    """The pass is still owed to the next tick in the window."""
    seen: list[str] = []
    assert not run_pass(repositories, "s", INTERVAL, HOUR, _walker(seen), Deadline(0))
    assert run_pass(repositories, "s", INTERVAL, HOUR + timedelta(minutes=1), _walker(seen), Deadline(20))
    assert seen == UNITS


def test_a_killed_pass_is_taken_over_once_its_claim_runs_out(repositories: Any) -> None:
    """The claim holds off other ticks for the lease alone, and the same window is then run."""

    def kill(walk: SweepWalk) -> None:
        """Stand in for a sweep the function timeout interrupts."""
        raise Killed

    seen: list[str] = []
    with pytest.raises(Killed):
        run_pass(repositories, "s", INTERVAL, HOUR, kill, Deadline(20))

    assert not run_pass(repositories, "s", INTERVAL, HOUR + timedelta(minutes=1), _walker(seen), Deadline(20))
    assert run_pass(repositories, "s", INTERVAL, HOUR + CLAIM_LEASE, _walker(seen), Deadline(20))
    assert seen == UNITS


def test_a_pass_that_lost_its_claim_cannot_finish_the_new_holders(repositories: Any) -> None:
    """A slow holder's cleanup leaves the row to whoever took the pass over."""
    first = repositories.inbox.claim_sweep("s", 0, HOUR)
    second = repositories.inbox.claim_sweep("s", 0, HOUR + CLAIM_LEASE)
    repositories.inbox.finish_sweep(first)
    repositories.inbox.pause_sweep(second, "W1#b")

    third = repositories.inbox.claim_sweep("s", 0, HOUR + CLAIM_LEASE)
    assert third.position == "W1#b"


def test_a_failed_sweep_is_logged_and_tried_again(repositories: Any) -> None:
    """A sweep that raises does not stop the tick, and its pass is carried on."""

    def fail(walk: SweepWalk) -> None:
        """Stand in for a listing that cannot be read."""
        raise RuntimeError("no listing")

    seen: list[str] = []
    assert run_pass(repositories, "s", INTERVAL, HOUR, fail, Deadline(20))
    assert run_pass(repositories, "s", INTERVAL, HOUR + timedelta(minutes=1), _walker(seen), Deadline(20))
    assert seen == UNITS


def test_a_standup_stopped_between_members_reaches_the_rest(
    repositories: Any, workspace: str, recorder: RecordingEmailSender
) -> None:
    """The members already mailed are not mailed again, and the others get theirs."""
    standup_cases.enable(repositories, workspace)
    standup_cases.note(repositories, workspace)

    walk = SweepWalk(Budget(2))
    run_standups(repositories, standup_cases.AFTER_SEND, walk=walk)
    assert walk.stopped
    assert len(recorder.sent) == 1

    run_standups(repositories, standup_cases.AFTER_SEND, walk=SweepWalk(Deadline(20), after=walk.position))
    assert sorted(str(message.to) for message in recorder.sent) == [
        "admin@example.com",
        "guest@example.com",
        "member@example.com",
    ]


def test_a_pulse_digest_killed_before_its_email_is_sent_by_the_next_pass(
    repositories: Any, workspace: str, recorder: RecordingEmailSender, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The digest is marked only once it has gone, so a kill in between does not lose it."""

    def kill(*_: Any, **__: Any) -> None:
        """Stand in for a send the function timeout interrupts."""
        raise Killed

    pulse_cases._project(repositories, workspace, pulse_cases.LED, "Launch", lead_id=MEMBER)
    pulse_cases._event(
        repositories, workspace, pulse_cases.LED, pulse_cases.TUESDAY_SEND - timedelta(hours=1), ADMIN, "News"
    )
    pulse_cases._opt_in(repositories, MEMBER, "daily")
    with monkeypatch.context() as patch:
        patch.setattr(pulse_module, "deliver", kill)
        with pytest.raises(Killed):
            run_pulse_digests(repositories, pulse_cases.TUESDAY_SEND)

    assert run_pulse_digests(repositories, pulse_cases.TUESDAY_SEND).sent == 1
    assert run_pulse_digests(repositories, pulse_cases.TUESDAY_SEND).sent == 0
    assert len(recorder.sent) == 1


def test_one_failing_project_does_not_hold_up_the_rest(
    repositories: Any, workspace: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A project whose reminder raises is logged, and the next pass tries it again."""
    from app.domains.views.consumers import project_reminders

    project_cases._project(repositories, workspace)
    remind = project_reminders.remind_project
    monkeypatch.setattr(project_reminders, "remind_project", lambda *args: 1 / 0)
    assert run_reminders(repositories, project_cases.DUE + timedelta(hours=1)).due == 0

    monkeypatch.setattr(project_reminders, "remind_project", remind)
    assert run_reminders(repositories, project_cases.DUE + timedelta(hours=1)).notified == 1


def test_due_reminders_out_of_time_go_out_on_the_next_tick(
    issues_client: Any, repositories: Any, workspace: str, statuses: Any
) -> None:
    """A team stopped part way is gone through again from its start."""
    due_cases._due_issue(issues_client, workspace, due_date="2026-09-10")
    walk = SweepWalk(Budget(1))
    assert run_due_reminders(repositories, due_cases.DAY_BEFORE, walk=walk).sent == 0
    assert walk.stopped

    again = SweepWalk(Deadline(20), after=walk.position)
    assert run_due_reminders(repositories, due_cases.DAY_BEFORE, walk=again).due_soon == 1
