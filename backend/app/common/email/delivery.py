"""Building the sender once per process, and sending without ever raising.

`deliver` is the only entry point the product uses. It swallows every refusal,
because no email this product sends is the thing the caller is doing: an inbox row
is already written and an invite is already stored by the time a message is
rendered, and failing either of those on an SES outage would turn a delivery
problem into a retry storm on a stream shard.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import Optional

from webbpulse.identity.email import (
    CappedEmailSender,
    EmailMessage,
    EmailSender,
    EmailSendFailed,
    SesV2EmailSender,
    build_ses_client,
)

from app.common.core.config import settings
from app.common.email.cap import capped
from app.common.email.gate import RecipientBlocked, check_recipient

_log = logging.getLogger(__name__)


def with_reply_to(message: EmailMessage, reply_to: str) -> EmailMessage:
    """The same message with a reply address, or the message itself when there is none."""
    if not reply_to:
        return message
    return replace(message, reply_to=(reply_to,))


_sender: Optional[EmailSender] = None

_resolved = False


def email_sender() -> EmailSender | None:
    """The process-wide sender, or `None` when this environment sends no mail.

    Built on first use rather than at import, so a function with no SES grant and
    no from address never constructs a client. `None` is an ordinary state: local
    runs and the test suite have no SES identity. The SES sender sits behind the
    per-recipient cap, so every send through `deliver` is counted, and uses the
    package's client, whose time limit is shorter than a stream consumer's run.
    """
    global _sender, _resolved
    if _resolved:
        return _sender

    _resolved = True
    if not settings.EMAIL_ENABLED or not settings.EMAIL_FROM:
        _sender = None
        return None

    _sender = capped(
        SesV2EmailSender(
            build_ses_client(settings.AWS_REGION or None),
            from_address=settings.EMAIL_FROM,
            from_name=settings.PROJECT_NAME,
            configuration_set=settings.SES_CONFIGURATION_SET or None,
        )
    )
    return _sender


def reset_email_sender(sender: EmailSender | None = None) -> None:
    """Replace the process-wide sender, which is how a test injects a recorder.

    Passing `None` puts it back to being resolved from settings on next use.
    """
    global _sender, _resolved
    _sender = sender
    _resolved = sender is not None


def deliver(message: EmailMessage, *, event: str) -> bool:
    """Send one message, answering whether it went, and never raising.

    Four outcomes are all ordinary and all logged at info: no sender configured,
    a recipient this environment may not reach, a recipient at the send cap, and
    a provider refusal. The caller has already done its real work, so none of them
    is an error it can act on. The recipient gate runs first, so a send the
    sandbox would refuse never counts against the cap.
    """
    sender = email_sender()
    if sender is None:
        return False

    try:
        check_recipient(message.to, event=event)
    except RecipientBlocked:
        return False

    try:
        if not _send(sender, message):
            _log.info("An email was not delivered.", extra={"event": event, "reason": "capped"})
            return False
    except EmailSendFailed as exc:
        _log.info(
            "An email was not delivered.",
            extra={"event": event, "reason": "send_failed", "error_code": _error_code(exc)},
        )
        return False
    return True


def _send(sender: EmailSender, message: EmailMessage) -> bool:
    """Hand one message to the sender, answering False when the send cap skipped it.

    A `CappedEmailSender` reports a capped send as a result rather than raising, so
    it is asked through `send_checked`; any other sender, a test's recorder among
    them, sends unconditionally.
    """
    if isinstance(sender, CappedEmailSender):
        return sender.send_checked(message).sent
    sender.send(message)
    return True


def _error_code(exc: EmailSendFailed) -> str:
    """The provider's error code behind a refusal, never its message.

    SES messages can quote the recipient address, so only the `ClientError` code,
    or the underlying exception's type name, reaches the log.
    """
    cause = exc.__cause__
    response = getattr(cause, "response", None)
    if isinstance(response, dict):
        error = response.get("Error")
        if isinstance(error, dict) and error.get("Code"):
            return str(error["Code"])
    return type(cause).__name__ if cause is not None else type(exc).__name__
