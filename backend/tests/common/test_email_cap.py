"""The per-recipient send cap every outbound email passes through.

A recipient past the limit within a window is skipped and logged, other recipients
keep receiving, and account mail counts apart from notifications, so a flood of
notifications never blocks an invite or a password reset.
"""

from __future__ import annotations

import logging
from typing import Any, Iterator

import pytest
from webbpulse.email_cap import EmailCapLimits, EmailCapPolicy
from webbpulse.identity.email import CappedEmailSender, EmailMessage, RecordingEmailSender

from app.common.email import deliver, reset_email_sender
from app.common.email.cap import (
    EMAIL_CAP_POLICY,
    STANDARD_PER_RECIPIENT,
    TRANSACTIONAL_PER_RECIPIENT,
    build_email_cap,
    capped,
)

LIMIT = 3

TEST_POLICY = EmailCapPolicy(
    standard=EmailCapLimits(per_recipient=LIMIT, per_recipient_window_seconds=3_600),
    transactional=EmailCapLimits(per_recipient=LIMIT, per_recipient_window_seconds=3_600),
)


@pytest.fixture
def recorder(dynamo_tables: None) -> Iterator[RecordingEmailSender]:
    """A recorder behind a three-per-hour cap on a moto `rate-limits` table, installed process-wide."""
    from app.common.db.dynamo.client import get_client, table_name
    from app.common.db.dynamo.tables import RATE_LIMITS

    get_client().create_table(**RATE_LIMITS.create_table_request(table_name(RATE_LIMITS)))
    inner = RecordingEmailSender()
    reset_email_sender(capped(inner, build_email_cap(TEST_POLICY)))
    yield inner
    reset_email_sender(None)


def message(to: str, purpose: str = "notification") -> EmailMessage:
    """One trivial message to `to`, tagged with the purpose that picks its category."""
    return EmailMessage(to=to, subject="Subject", text="Text", html="<p>Text</p>", tags={"purpose": purpose})


def capped_records(caplog: pytest.LogCaptureFixture) -> list[Any]:
    """The package's WARNING lines for sends the cap refused."""
    return [item for item in caplog.records if getattr(item, "event", "") == "email.capped"]


def test_the_send_past_the_limit_is_refused_and_logged(
    recorder: RecordingEmailSender, caplog: pytest.LogCaptureFixture
) -> None:
    """The first `LIMIT` sends go, the next is skipped, and both the cap and `deliver` log it."""
    results = [deliver(message("flooded@example.com"), event="tests.email") for _ in range(LIMIT)]
    assert results == [True] * LIMIT

    with caplog.at_level(logging.INFO):
        assert deliver(message("flooded@example.com"), event="tests.email") is False

    assert len(recorder.sent) == LIMIT
    [warning] = capped_records(caplog)
    assert warning.levelno == logging.WARNING
    assert warning.email_cap_scopes == ["recipient"]
    assert warning.email_category == "standard"
    record = next(item for item in caplog.records if getattr(item, "event", "") == "tests.email")
    assert record.reason == "capped"
    assert "flooded@example.com" not in caplog.text


def test_other_recipients_are_unaffected(recorder: RecordingEmailSender, caplog: pytest.LogCaptureFixture) -> None:
    """One address at its limit leaves every other address its own full allowance."""
    for _ in range(LIMIT + 1):
        deliver(message("flooded@example.com"), event="tests.email")
    caplog.clear()

    with caplog.at_level(logging.INFO):
        results = [deliver(message("quiet@example.com"), event="tests.email") for _ in range(LIMIT)]

    assert results == [True] * LIMIT
    assert capped_records(caplog) == []
    assert [item.to for item in recorder.sent].count("quiet@example.com") == LIMIT


def test_the_cap_ignores_address_case(recorder: RecordingEmailSender) -> None:
    """Varying the case of an address does not buy it a fresh allowance."""
    for address in ("Flooded@example.com", "FLOODED@example.com", "flooded@EXAMPLE.com"):
        deliver(message(address), event="tests.email")

    assert deliver(message("flooded@example.com"), event="tests.email") is False


@pytest.mark.parametrize("purpose", ["verify_email", "reset_password", "workspace_invite"])
def test_notifications_never_starve_account_mail(recorder: RecordingEmailSender, purpose: str) -> None:
    """With notifications at the limit, verification, reset and invites still go."""
    for _ in range(LIMIT + 1):
        deliver(message("busy@example.com"), event="tests.email")

    assert deliver(message("busy@example.com", purpose=purpose), event="tests.email") is True
    assert recorder.sent[-1].tags["purpose"] == purpose


def test_account_mail_has_a_cap_of_its_own(recorder: RecordingEmailSender) -> None:
    """A loop resending an invite is still stopped, on the transactional counter."""
    results = [
        deliver(message("invited@example.com", purpose="workspace_invite"), event="tests.email")
        for _ in range(LIMIT + 1)
    ]

    assert results == [True] * LIMIT + [False]
    assert deliver(message("invited@example.com"), event="tests.email") is True


@pytest.mark.parametrize(
    ("purpose", "category"),
    [
        ("verify_email", "transactional"),
        ("reset_password", "transactional"),
        ("mfa_code", "transactional"),
        ("workspace_invite", "transactional"),
        ("account_deleted", "transactional"),
        ("workspace_deletion_scheduled", "transactional"),
        ("notification", "standard"),
        ("app_approval_requested", "standard"),
    ],
)
def test_mail_is_classified_by_purpose(purpose: str, category: str) -> None:
    """Account mail a person cannot do without is transactional; the rest is standard."""
    sender: CappedEmailSender = capped(RecordingEmailSender(), build_email_cap())

    assert sender.category_of(message("someone@example.com", purpose=purpose)) == category


def test_the_product_policy_caps_both_categories_per_recipient() -> None:
    """Both categories are capped per recipient, and nothing else is counted."""
    assert EMAIL_CAP_POLICY.standard.per_recipient == STANDARD_PER_RECIPIENT
    assert EMAIL_CAP_POLICY.transactional.per_recipient == TRANSACTIONAL_PER_RECIPIENT
    assert EMAIL_CAP_POLICY.standard.per_tenant is None
    assert EMAIL_CAP_POLICY.standard.daily is None
    assert TRANSACTIONAL_PER_RECIPIENT >= STANDARD_PER_RECIPIENT
