"""Mail the provider turns away for now goes out on a later try, and nothing else is ever sent again."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Iterator

import pytest
from botocore.exceptions import ClientError, ReadTimeoutError
from webbpulse.identity.email import EmailMessage, EmailSendFailed, RecordingEmailSender

from app.common.db.dynamo.leased_markers import CLAIM_LEASE, MAX_ATTEMPTS, RETRY_DELAYS
from app.common.db.dynamo.notify_digests import DIGEST_WINDOW
from app.common.email import attempt_delivery, deliver, reset_email_sender
from app.domains.views.consumers.digest import FLUSH_GRACE, flush_due, send_immediately
from app.domains.views.consumers.pulse_digest import run_pulse_digests
from app.domains.views.consumers.standups import run_standups
from app.domains.views.email import render_digest
from tests.domains.helpers import ADMIN, MEMBER
from tests.domains.views.conftest import TEAM
from tests.domains.views.test_notify_digests import _entry
from tests.domains.views.test_pulse_digest import LED, TUESDAY_SEND, _event, _opt_in, _project
from tests.domains.views.test_standup_delivery import AFTER_SEND, TUESDAY, enable, note, standup_rows


class RefusingSender(RecordingEmailSender):
    """A recording sender that fails with `failure` while one is set, counting every try."""

    def __init__(self) -> None:
        """Start out accepting everything."""
        super().__init__()
        self.failure: Exception | None = None
        self.tries = 0

    def send(self, message: EmailMessage) -> str:
        """Record one message, or fail the way the SES sender does."""
        self.tries += 1
        if self.failure is not None:
            raise EmailSendFailed("refused") from self.failure
        return super().send(message)


def _client_error(code: str) -> ClientError:
    """What boto3 raises for one SES error code."""
    return ClientError({"Error": {"Code": code, "Message": "member@example.com"}}, "SendEmail")


THROTTLED = _client_error("TooManyRequestsException")

FINAL = [
    _client_error("MessageRejected"),
    _client_error("InternalFailure"),
    ReadTimeoutError(endpoint_url="https://email.invalid"),
]
"""A refusal a repeat cannot change, and two failures after which SES may have taken the message."""


@pytest.fixture
def sender() -> Iterator[RefusingSender]:
    """A sender the test can make fail, installed as the process-wide one."""
    refusing = RefusingSender()
    reset_email_sender(refusing)
    yield refusing
    reset_email_sender(None)


def _message() -> EmailMessage:
    """Any one email."""
    return render_digest([_entry(1)], to="member@example.com", workspace_slug="acme")


def test_only_a_certain_refusal_is_worth_another_try(sender: RefusingSender) -> None:
    """Throttling is refused for now; a rejection, a server error and a lost answer are dropped."""
    sender.failure = THROTTLED
    assert attempt_delivery(_message(), event="test") == "refused_for_now"
    assert deliver(_message(), event="test") is False
    for failure in FINAL:
        sender.failure = failure
        assert attempt_delivery(_message(), event="test") == "dropped"
    sender.failure = None
    assert attempt_delivery(_message(), event="test") == "sent"


def test_a_throttled_digest_goes_out_once_on_a_later_tick(
    repositories: Any, workspace: str, sender: RefusingSender
) -> None:
    """The window keeps its entries until the provider takes the email, then is done."""
    now = datetime.now(timezone.utc)
    repositories.inbox.digests.add(_entry(1, workspace_id=workspace), now=now - timedelta(hours=1))
    sender.failure = THROTTLED
    assert flush_due(repositories, now).failed == 1
    sender.failure = None

    later = now + CLAIM_LEASE + timedelta(seconds=1)
    assert flush_due(repositories, later).sent == 1
    assert flush_due(repositories, later + timedelta(hours=3)).windows == 0
    assert [message.subject for message in sender.sent] == ["[ENG-1] Issue 1"]


def test_a_digest_throttled_for_good_stops_at_the_limit(
    repositories: Any, workspace: str, sender: RefusingSender
) -> None:
    """A provider that never recovers is asked `MAX_ATTEMPTS` times and no more."""
    moment = datetime.now(timezone.utc)
    repositories.inbox.digests.add(_entry(1, workspace_id=workspace), now=moment - timedelta(hours=1))
    sender.failure = THROTTLED
    for _ in range(MAX_ATTEMPTS + 3):
        flush_due(repositories, moment)
        moment += RETRY_DELAYS[-1] + timedelta(seconds=1)

    assert sender.tries == MAX_ATTEMPTS


@pytest.mark.parametrize("failure", FINAL)
def test_a_digest_that_may_have_gone_is_never_sent_again(
    repositories: Any, workspace: str, sender: RefusingSender, failure: Exception
) -> None:
    """One try is all a rejected email, or one whose answer was lost, gets."""
    now = datetime.now(timezone.utc)
    repositories.inbox.digests.add(_entry(1, workspace_id=workspace), now=now - timedelta(hours=1))
    sender.failure = failure
    flush_due(repositories, now)
    sender.failure = None

    assert flush_due(repositories, now + timedelta(hours=3)).windows == 0
    assert sender.tries == 1


def test_a_throttled_immediate_email_waits_for_the_digest(
    repositories: Any, workspace: str, sender: RefusingSender
) -> None:
    """It joins the person's window and goes out once, while a rejected one does not."""
    sender.failure = THROTTLED
    assert send_immediately(repositories, _entry(1, workspace_id=workspace)) is False
    sender.failure = FINAL[0]
    assert send_immediately(repositories, _entry(2, workspace_id=workspace)) is False
    sender.failure = None

    later = datetime.now(timezone.utc) + DIGEST_WINDOW + FLUSH_GRACE
    assert flush_due(repositories, later).sent == 1
    assert flush_due(repositories, later + timedelta(hours=3)).windows == 0
    assert [message.subject for message in sender.sent] == ["[ENG-1] Issue 1"]


def test_a_throttled_pulse_digest_goes_out_on_the_next_pass(
    repositories: Any, workspace: str, sender: RefusingSender
) -> None:
    """The moment stays unmarked until the provider takes the digest."""
    _project(repositories, workspace, LED, "Launch", lead_id=MEMBER)
    _event(repositories, workspace, LED, TUESDAY_SEND - timedelta(hours=9), ADMIN, "Slipping a week")
    _opt_in(repositories, MEMBER, "daily")
    sender.failure = THROTTLED
    first = run_pulse_digests(repositories, TUESDAY_SEND)
    sender.failure = None
    second = run_pulse_digests(repositories, TUESDAY_SEND + timedelta(hours=1))
    third = run_pulse_digests(repositories, TUESDAY_SEND + timedelta(minutes=90))

    assert (first.sent, first.refused) == (0, 1)
    assert (second.sent, third.due) == (1, 0)
    assert len(sender.sent) == 1


def test_a_throttled_standup_email_follows_in_the_digest(
    repositories: Any, workspace: str, sender: RefusingSender
) -> None:
    """Each member still gets one inbox row, and one email that links to the standup."""
    enable(repositories, workspace)
    note(repositories, workspace)
    sender.failure = THROTTLED
    run_standups(repositories, AFTER_SEND)
    sender.failure = None
    run_standups(repositories, AFTER_SEND + timedelta(minutes=5))
    assert sender.sent == []

    later = datetime.now(timezone.utc) + DIGEST_WINDOW + FLUSH_GRACE
    flush_due(repositories, later)
    flush_due(repositories, later + timedelta(hours=3))

    assert sorted(str(message.to) for message in sender.sent) == [
        "admin@example.com",
        "guest@example.com",
        "member@example.com",
    ]
    assert len(standup_rows(repositories, workspace, MEMBER)) == 1
    for message in sender.sent:
        assert message.subject.startswith("[ABC] Standup for ")
        assert f"/standup?date={TUESDAY.isoformat()}" in message.text


def test_a_held_standup_reads_as_one_among_other_notifications() -> None:
    """In a mixed digest the standup has its own group, its day and its link."""
    standup = _entry(
        2,
        kind="standup_digest",
        issue_id="",
        issue_key="ABC",
        issue_title="Core",
        team_id=TEAM,
        standup_date=TUESDAY.isoformat(),
    )
    message = render_digest([_entry(1), standup], to="member@example.com", workspace_slug="acme")

    assert message.subject.startswith("2 new notifications")
    assert "Standup: Core" in message.text
    assert "is ready." in message.text
    assert f"/w/acme/team/ABC/standup?date={TUESDAY.isoformat()}" in message.text
