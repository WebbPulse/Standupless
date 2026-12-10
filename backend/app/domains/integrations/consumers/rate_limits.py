"""Holding a rate-limited github-events message back until GitHub's budget returns.

A record that GitHub rate limits still fails, so the event source mapping keeps it
and counts the receive, but before it fails its message is hidden for as long as
GitHub asked. Left alone the message would come back after the queue's visibility
timeout, minutes before the installation's budget resets, and spend a receive
calling into the same limit; enough of those and a perfectly good delivery lands
in the dead letter queue.
"""

from __future__ import annotations

import logging
import math
from typing import Any, Mapping

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from webbpulse.integrations.github import GitHubRateLimited

from app.domains.integrations.github_issues import SECONDARY_RATE_LIMIT_SECONDS

_log = logging.getLogger(__name__)

VISIBILITY_MAX_SECONDS = 43_200
"""The longest SQS lets a received message stay hidden, twelve hours."""

VISIBILITY_MIN_SECONDS = 1
"""The shortest hold, so a reset that has just passed still gives GitHub a moment."""


def retry_delay(error: BaseException) -> float | None:
    """How long GitHub asked to wait, when `error` or anything that caused it is a rate limit.

    A rate limit that named no delay waits the minute GitHub documents for a
    secondary limit. Anything else answers `None`.
    """
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, GitHubRateLimited):
            asked = current.retry_after
            return asked if asked is not None and asked >= 0 else SECONDARY_RATE_LIMIT_SECONDS
        current = current.__cause__ or current.__context__
    return None


def visibility_seconds(delay: float) -> int:
    """A delay rounded up to whole seconds and held inside what SQS accepts."""
    return max(VISIBILITY_MIN_SECONDS, min(VISIBILITY_MAX_SECONDS, math.ceil(delay)))


def _queue(arn: str) -> tuple[str, str] | None:
    """The region and URL of the queue an SQS ARN names, or `None` for anything else."""
    parts = arn.split(":")
    if len(parts) != 6 or parts[:3] != ["arn", "aws", "sqs"] or not all(parts[3:]):
        return None
    region, account, name = parts[3], parts[4], parts[5]
    return region, f"https://sqs.{region}.amazonaws.com/{account}/{name}"


def defer(record: Mapping[str, Any], delay: float, *, client: Any | None = None) -> bool:
    """Hide one received SQS message for `delay` seconds, answering whether SQS took it.

    A record that is not a received SQS message, or a change SQS refuses, is logged
    and left to the queue's own visibility timeout, so the failure being reported
    is never replaced by this one.

    Args:
        record: The Lambda SQS record, carrying `receiptHandle` and `eventSourceARN`.
        delay: Seconds GitHub asked to wait.
        client: An SQS client, built for the queue's region when not given.

    Returns:
        Whether the message's visibility was changed.
    """
    receipt = record.get("receiptHandle")
    arn = record.get("eventSourceARN")
    queue = _queue(arn) if isinstance(arn, str) else None
    if not isinstance(receipt, str) or not receipt or queue is None:
        return False
    region, url = queue
    seconds = visibility_seconds(delay)
    sqs = client if client is not None else boto3.client("sqs", region_name=region)
    try:
        sqs.change_message_visibility(QueueUrl=url, ReceiptHandle=receipt, VisibilityTimeout=seconds)
    except (BotoCoreError, ClientError):
        _log.warning(
            "Could not hold back a rate-limited GitHub event; the queue's timeout applies.",
            extra={"event": "integrations.events.rate_limit_defer_failed", "seconds": seconds},
        )
        return False
    _log.info(
        "Held back a rate-limited GitHub event until GitHub's budget returns.",
        extra={"event": "integrations.events.rate_limit_deferred", "seconds": seconds},
    )
    return True
