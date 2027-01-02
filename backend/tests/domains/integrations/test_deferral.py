"""Which errors send a job back to its queue to wait, and which are failures."""

from __future__ import annotations

import pytest
from webbpulse.events import RetryLater
from webbpulse.integrations.github import GitHubError, GitHubNotFound, GitHubRateLimited, GitHubUnavailable

from app.domains.integrations.claims import PENDING_STALE, ClaimHeld
from app.domains.integrations.consumers.deferral import deferring_waits, retry_later


@pytest.mark.parametrize(
    ("error", "after"),
    [
        (GitHubRateLimited("slow down", retry_after=1800.0), 1800.0),
        (GitHubRateLimited("slow down"), 60.0),
        (GitHubUnavailable("did not answer"), None),
        (ClaimHeld("held"), PENDING_STALE.total_seconds()),
    ],
)
def test_an_error_that_only_means_waiting_is_deferred(error: Exception, after: float | None) -> None:
    """Each wait lasts as long as its cause says, or backs off when it does not say."""
    with pytest.raises(RetryLater) as raised, deferring_waits():
        raise error

    assert raised.value.after == after
    assert raised.value.__cause__ is error


@pytest.mark.parametrize("error", [RuntimeError("boom"), GitHubNotFound("gone"), GitHubError("refused")])
def test_a_failure_is_raised_unchanged(error: Exception) -> None:
    """Waiting would not fix it, so the queue counts it."""
    with pytest.raises(type(error)) as raised, deferring_waits():
        raise error

    assert raised.value is error


def test_a_wait_a_job_asked_for_itself_keeps_its_length() -> None:
    """A job that raises `RetryLater` on its own is not given another wait."""
    asked = RetryLater("not yet", after=5.0)

    with pytest.raises(RetryLater) as raised, deferring_waits():
        raise asked

    assert raised.value is asked


def test_only_an_explicit_cause_makes_an_error_a_wait() -> None:
    """An error raised from a rate limit waits; one that broke while handling it is a failure."""
    limit = GitHubRateLimited("slow down", retry_after=30.0)
    wrapped = RuntimeError("could not sync")
    wrapped.__cause__ = limit
    broken = RuntimeError("bug")
    broken.__context__ = limit

    later = retry_later(wrapped)

    assert later is not None
    assert later.after == 30.0
    assert retry_later(broken) is None
