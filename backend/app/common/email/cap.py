"""The per-recipient send cap every outbound email passes through.

The cap is `webbpulse.email_cap.EmailSendCap` on the shared `<prefix>-rate-limits`
table the rate limiting middleware already writes to, so it needs no table of its
own. One conditional `UpdateItem` counts a send against a clock-aligned hourly
window per recipient address, and a send past the limit is skipped and logged by
the package with `event="email.capped"`.

Mail falls into two categories with separate counters. Account mail a person
cannot do without, such as verification, password reset and workspace invites,
is `transactional`; everything else, notifications and digests among them, is
`standard`. Because the counters are separate, no volume of notifications can use
up the allowance an invite or a reset needs.
"""

from __future__ import annotations

from typing import Final

from webbpulse.email_cap import EmailCapLimits, EmailCapPolicy, EmailSendCap
from webbpulse.identity.email import TRANSACTIONAL_PURPOSES, CappedEmailSender, EmailSender

from app.common.core.config import settings

EMAIL_CAP_WINDOW_SECONDS: Final = 3_600
"""The length of one per-recipient counting window."""

STANDARD_PER_RECIPIENT: Final = 100
"""Notification and digest sends one address may receive per window.

A digest goes out at most once per five minute window, twelve an hour, so the
limit sits well above that and leaves room for people on immediate email while
still stopping a runaway loop within the hour.
"""

TRANSACTIONAL_PER_RECIPIENT: Final = 100
"""Account mail sends one address may receive per window, counted apart from notifications.

The package requires it to be at least the standard limit. The identity routes rate
limit their own requests, so this is a ceiling on a loop, not the abuse control.
"""

PRODUCT_TRANSACTIONAL_PURPOSES: Final[frozenset[str]] = TRANSACTIONAL_PURPOSES | frozenset(
    {"workspace_invite", "account_deleted", "workspace_deletion_scheduled", "workspace_deletion_cancelled"}
)
"""The `purpose` tags counted as account mail: the package's identity set plus this product's."""

EMAIL_CAP_POLICY: Final = EmailCapPolicy(
    standard=EmailCapLimits(
        per_recipient=STANDARD_PER_RECIPIENT,
        per_recipient_window_seconds=EMAIL_CAP_WINDOW_SECONDS,
    ),
    transactional=EmailCapLimits(
        per_recipient=TRANSACTIONAL_PER_RECIPIENT,
        per_recipient_window_seconds=EMAIL_CAP_WINDOW_SECONDS,
    ),
)
"""The limits every Standupless send is checked against."""


def build_email_cap(policy: EmailCapPolicy = EMAIL_CAP_POLICY) -> EmailSendCap:
    """The send cap over this environment's `rate-limits` table.

    Args:
        policy: The limits to enforce, the product's own unless a test passes others.

    Returns:
        An `EmailSendCap` bound to this environment's table prefix and endpoint.
    """
    return EmailSendCap(
        policy,
        prefix=settings.dynamodb_table_prefix,
        endpoint_url=settings.DYNAMODB_ENDPOINT_URL or None,
    )


def capped(sender: EmailSender, cap: EmailSendCap | None = None) -> CappedEmailSender:
    """Put `sender` behind the per-recipient cap, classifying mail by its `purpose` tag.

    Args:
        sender: The sender that actually delivers a message.
        cap: The cap to count against, built from settings when omitted.

    Returns:
        A `CappedEmailSender` that skips a send once its recipient is at the limit.
    """
    return CappedEmailSender(
        sender,
        cap if cap is not None else build_email_cap(),
        transactional_purposes=PRODUCT_TRANSACTIONAL_PURPOSES,
    )
