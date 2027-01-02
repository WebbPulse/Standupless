"""The recipient gate and the delivery swallow.

Two properties carry this module. An address this environment cannot reach is
dropped before SES is called, and nothing `deliver` can meet ever raises, because
every caller has already done its real work by the time a message is rendered.
"""

from __future__ import annotations

import logging
from typing import Iterator, Self

import pytest
from botocore.config import Config
from webbpulse.identity.email import SES_READ_TIMEOUT, EmailMessage, RecordingEmailSender

from app.common.core.config import settings
from app.common.email import allowed_recipient, deliver, reset_email_sender


@pytest.fixture
def recorder() -> Iterator[RecordingEmailSender]:
    """A recording sender installed as the process-wide one for one test."""
    sender = RecordingEmailSender()
    reset_email_sender(sender)
    yield sender
    reset_email_sender(None)


@pytest.fixture
def verified(monkeypatch: pytest.MonkeyPatch) -> None:
    """Restrict this environment to one verified address, as the sandbox does."""
    monkeypatch.setattr(settings, "EMAIL_VERIFIED_RECIPIENTS", "allowed@example.com")


def message(to: str = "allowed@example.com") -> EmailMessage:
    """One trivial message addressed wherever the test needs it."""
    return EmailMessage(to=to, subject="Subject", text="Text", html="<p>Text</p>")


def test_an_empty_list_admits_every_address() -> None:
    """Unrestricted is the production state, so it needs no code change to reach."""
    assert settings.EMAIL_VERIFIED_RECIPIENTS == ""
    assert allowed_recipient("anyone@example.com") is True


def test_only_a_verified_address_is_admitted(verified: None) -> None:
    """In the sandbox the list is the whole set of reachable mailboxes."""
    assert allowed_recipient("allowed@example.com") is True
    assert allowed_recipient("ALLOWED@Example.com") is True
    assert allowed_recipient("someone@example.com") is False
    assert allowed_recipient("") is False


def test_a_blocked_recipient_is_never_sent_to(
    recorder: RecordingEmailSender, verified: None, caplog: pytest.LogCaptureFixture
) -> None:
    """The send is skipped, the reason is logged, and the caller is told nothing went."""
    with caplog.at_level(logging.INFO):
        sent = deliver(message("someone@example.com"), event="tests.email")

    assert sent is False
    assert recorder.sent == []
    record = next(item for item in caplog.records if getattr(item, "event", "") == "tests.email")
    assert record.reason == "recipient_not_verified"


def test_a_blocked_recipient_is_not_named_in_the_log(
    recorder: RecordingEmailSender, verified: None, caplog: pytest.LogCaptureFixture
) -> None:
    """A skipped send is attributable without a mailbox landing in the logs."""
    with caplog.at_level(logging.INFO):
        deliver(message("someone@example.com"), event="tests.email")

    assert "someone@example.com" not in caplog.text


def test_a_verified_recipient_is_sent_to(recorder: RecordingEmailSender, verified: None) -> None:
    """The gate is a filter, not a switch: an admitted address still goes."""
    assert deliver(message(), event="tests.email") is True
    assert [item.to for item in recorder.sent] == ["allowed@example.com"]


def test_a_refused_send_is_swallowed(caplog: pytest.LogCaptureFixture) -> None:
    """SES being down answers false rather than raising into the caller."""
    reset_email_sender(RecordingEmailSender(fail=True))
    try:
        with caplog.at_level(logging.INFO):
            sent = deliver(message(), event="tests.email")
    finally:
        reset_email_sender(None)

    assert sent is False
    record = next(item for item in caplog.records if getattr(item, "event", "") == "tests.email")
    assert record.reason == "send_failed"


def test_no_configured_sender_sends_nothing() -> None:
    """A local run and the test suite have no SES identity, which is not an error."""
    reset_email_sender(None)
    assert deliver(message(), event="tests.email") is False


class _RefusingSesClient:
    """An SES client stand-in whose refusal message quotes the recipient, as SES can."""

    def send_email(self, **request: object) -> dict[str, str]:
        """Raise the `ClientError` SES answers for an address it will not send to."""
        from botocore.exceptions import ClientError

        raise ClientError(
            {"Error": {"Code": "MessageRejected", "Message": "Email address is not verified: allowed@example.com"}},
            "SendEmail",
        )


def test_a_refused_send_logs_the_error_code_and_never_the_address(caplog: pytest.LogCaptureFixture) -> None:
    """A provider message can carry the recipient, so only its error code is logged."""
    from webbpulse.identity.email import SesV2EmailSender

    reset_email_sender(SesV2EmailSender(_RefusingSesClient(), from_address="from@example.com"))  # type: ignore[arg-type]
    try:
        with caplog.at_level(logging.DEBUG):
            sent = deliver(message(), event="tests.email")
    finally:
        reset_email_sender(None)

    assert sent is False
    record = next(item for item in caplog.records if getattr(item, "event", "") == "tests.email")
    assert record.error_code == "MessageRejected"
    assert not hasattr(record, "detail")
    assert "allowed@example.com" not in caplog.text


class _RecordingSesClient:
    """An SES client stand-in that keeps each request it is sent."""

    def __init__(self) -> None:
        """Start with no requests."""
        self.requests: list[dict[str, object]] = []
        self.read_timeouts: list[float] = []

    def build(self, service: str, *, region_name: str | None = None, config: Config | None = None) -> Self:
        """Stand in for `boto3.client`, keeping how long the client would wait for an answer."""
        self.read_timeouts.append((config or Config()).read_timeout)
        return self

    def send_email(self, **request: object) -> dict[str, str]:
        """Keep the request and answer as SES does."""
        self.requests.append(request)
        return {"MessageId": "message-1"}


def test_mail_goes_out_under_the_product_name(monkeypatch: pytest.MonkeyPatch) -> None:
    """A mail client shows the product beside the address, not the bare mailbox name."""
    client = _RecordingSesClient()
    monkeypatch.setattr(settings, "EMAIL_ENABLED", True)
    monkeypatch.setattr(settings, "EMAIL_FROM", "no-reply@example.com")
    monkeypatch.setattr("boto3.client", client.build)
    monkeypatch.setattr("app.common.email.delivery.capped", lambda sender: sender)
    reset_email_sender(None)
    try:
        assert deliver(message(), event="tests.email") is True
    finally:
        reset_email_sender(None)

    assert [request["FromEmailAddress"] for request in client.requests] == [
        f"{settings.PROJECT_NAME} <no-reply@example.com>"
    ]
    assert client.read_timeouts == [SES_READ_TIMEOUT]
