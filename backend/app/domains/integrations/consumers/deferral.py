"""Telling a job that must wait for GitHub apart from one that failed.

A queue gives each message a few receives before the dead letter queue takes it.
GitHub's rate limit can outlast all of them, so a job that only has to wait is
turned into the shared `RetryLater`, which sends it back to its queue with a delay
and spends no receive. Every other error is left alone, still counts, and still
reaches the dead letter queue.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from webbpulse.events import RetryLater
from webbpulse.integrations.github import GitHubRateLimited, GitHubUnavailable

from app.domains.integrations.claims import PENDING_STALE, ClaimHeld
from app.domains.integrations.github_issues import SECONDARY_RATE_LIMIT_SECONDS


def retry_later(error: BaseException) -> RetryLater | None:
    """The wait `error` stands for, or `None` when it is a failure.

    The error is read together with the causes it was explicitly raised from. An
    error that merely happened while another was being handled is its own failure.

    Args:
        error: What a job raised.

    Returns:
        A wait as long as GitHub asked for a rate limit, until a held claim can be
        taken over, or the shared backoff when GitHub was down or did not answer.
    """
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, GitHubRateLimited):
            asked = current.retry_after
            after = asked if asked is not None and asked >= 0 else SECONDARY_RATE_LIMIT_SECONDS
            return RetryLater("GitHub rate limited the call", after=after)
        if isinstance(current, GitHubUnavailable):
            return RetryLater("GitHub was unavailable")
        if isinstance(current, ClaimHeld):
            return RetryLater("another attempt holds the claim", after=PENDING_STALE.total_seconds())
        current = current.__cause__
    return None


@contextmanager
def deferring_waits() -> Iterator[None]:
    """Raise `RetryLater` in place of an error that only means the job must wait.

    Raises:
        RetryLater: The block raised an error `retry_later` reads as a wait.
    """
    try:
        yield
    except Exception as error:
        later = retry_later(error)
        if later is None:
            raise
        raise later from error
