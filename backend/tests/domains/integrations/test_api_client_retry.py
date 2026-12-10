"""The importers' API clients retry through the shared `send_with_retry` with their own policies.

Each client is driven against an in-process `httpx.MockTransport` with a recording
sleep, so no request leaves the test and no wait is real. What these tests watch:
a 429 waits out its `Retry-After` and retries, a server's wait is capped at
`MAX_WAIT_SECONDS`, a rate limit that never lifts gives up after `MAX_ATTEMPTS`
with the client's own rate-limit error, a dropped connection backs off and ends as
`unreachable`, and an answer that is not retryable is never sent twice.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

import httpx
import pytest

from app.common import linear_api
from app.common.linear_api import LinearClient, LinearError, LinearRateLimited
from app.domains.integrations import asana_api, jira_api, shortcut_api
from app.domains.integrations.asana_api import AsanaClient, AsanaError, AsanaRateLimited
from app.domains.integrations.jira_api import JiraClient, JiraError, JiraRateLimited
from app.domains.integrations.shortcut_api import ShortcutClient, ShortcutError, ShortcutRateLimited

Handler = Callable[[httpx.Request], httpx.Response]
Call = Callable[[httpx.BaseTransport, Callable[[float], None]], Any]

OK_BODY = {"data": {"ok": True}}


@dataclass(frozen=True)
class Case:
    """One API client: how to call it, its retry budget and the errors it maps failures onto."""

    name: str
    call: Call
    max_attempts: int
    max_wait: float
    error: type[Exception]
    rate_limited: type[Exception]


def _jira(transport: httpx.BaseTransport, sleep: Callable[[float], None]) -> Any:
    """One Jira GET through a mocked transport."""
    return JiraClient(url="https://acme.atlassian.net", email="a@b.c", token="t", transport=transport, sleep=sleep).get(
        "/rest/api/3/myself"
    )


def _asana(transport: httpx.BaseTransport, sleep: Callable[[float], None]) -> Any:
    """One Asana GET through a mocked transport."""
    return AsanaClient(token="t", url="https://asana.test/api/1.0", transport=transport, sleep=sleep).get("/users/me")


def _shortcut(transport: httpx.BaseTransport, sleep: Callable[[float], None]) -> Any:
    """One Shortcut GET through a mocked transport."""
    return ShortcutClient(token="t", url="https://shortcut.test/api/v3", transport=transport, sleep=sleep).get(
        "/member"
    )


def _linear(transport: httpx.BaseTransport, sleep: Callable[[float], None]) -> Any:
    """One Linear query through a mocked transport."""
    return LinearClient(api_key="k", url="https://linear.test/graphql", transport=transport, sleep=sleep).query(
        "{ viewer { id } }"
    )


CASES = [
    Case("jira", _jira, jira_api.MAX_ATTEMPTS, jira_api.MAX_WAIT_SECONDS, JiraError, JiraRateLimited),
    Case("asana", _asana, asana_api.MAX_ATTEMPTS, asana_api.MAX_WAIT_SECONDS, AsanaError, AsanaRateLimited),
    Case(
        "shortcut",
        _shortcut,
        shortcut_api.MAX_ATTEMPTS,
        shortcut_api.MAX_WAIT_SECONDS,
        ShortcutError,
        ShortcutRateLimited,
    ),
    Case("linear", _linear, linear_api.MAX_ATTEMPTS, linear_api.MAX_WAIT_SECONDS, LinearError, LinearRateLimited),
]


class Recorder:
    """A scripted transport handler that counts requests and answers from a list, repeating the last."""

    def __init__(self, answers: list[Callable[[httpx.Request], httpx.Response]]) -> None:
        """Hold the answers to give, in order."""
        self.answers = answers
        self.requests = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        """Answer the next scripted response, or the last one once the script runs out."""
        answer = self.answers[min(self.requests, len(self.answers) - 1)]
        self.requests += 1
        return answer(request)


def _status(status: int, headers: dict[str, str] | None = None) -> Callable[[httpx.Request], httpx.Response]:
    """An answer with a status, optional headers and a small JSON body."""

    def answer(request: httpx.Request) -> httpx.Response:
        """Build the response."""
        return httpx.Response(status, headers=headers, json=OK_BODY if status == 200 else {}, request=request)

    return answer


def _drop(request: httpx.Request) -> httpx.Response:
    """Fail the request as a dropped connection.

    Raises:
        httpx.ConnectError: Always.
    """
    raise httpx.ConnectError("connection refused", request=request)


@pytest.fixture
def sleeps() -> list[float]:
    """Every pause a client asked for, in order."""
    return []


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
def test_a_429_with_retry_after_waits_that_long_and_retries(case: Case, sleeps: list[float]) -> None:
    """A 429 carrying `Retry-After: 7` pauses seven seconds, then the retry's answer is returned."""
    recorder = Recorder([_status(429, {"Retry-After": "7"}), _status(200)])

    result = case.call(httpx.MockTransport(recorder), sleeps.append)

    assert recorder.requests == 2
    assert sleeps == [7.0]
    assert result is not None


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
def test_a_long_retry_after_is_capped(case: Case, sleeps: list[float]) -> None:
    """A server asking for a day's wait is held to the client's longest pause."""
    recorder = Recorder([_status(429, {"Retry-After": "86400"}), _status(200)])

    case.call(httpx.MockTransport(recorder), sleeps.append)

    assert sleeps == [case.max_wait]


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
def test_a_rate_limit_that_never_lifts_gives_up_after_max_attempts(case: Case, sleeps: list[float]) -> None:
    """Every attempt is spent, then the client's own rate-limit error is raised."""
    recorder = Recorder([_status(429, {"Retry-After": "1"})])

    with pytest.raises(case.rate_limited):
        case.call(httpx.MockTransport(recorder), sleeps.append)

    assert recorder.requests == case.max_attempts
    assert len(sleeps) == case.max_attempts - 1


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
def test_a_server_error_that_persists_is_unavailable(case: Case, sleeps: list[float]) -> None:
    """A 503 is retried with a doubling pause and ends as `unavailable` once the attempts run out."""
    recorder = Recorder([_status(503)])

    with pytest.raises(case.error) as raised:
        case.call(httpx.MockTransport(recorder), sleeps.append)

    assert getattr(raised.value, "code") == "unavailable"
    assert recorder.requests == case.max_attempts
    assert sleeps == [2.0, 4.0, 8.0, 16.0]


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
def test_a_dropped_connection_backs_off_and_ends_unreachable(case: Case, sleeps: list[float]) -> None:
    """A connection that never comes up is retried with backoff, then reported as `unreachable`."""
    recorder = Recorder([_drop])

    with pytest.raises(case.error) as raised:
        case.call(httpx.MockTransport(recorder), sleeps.append)

    assert getattr(raised.value, "code") == "unreachable"
    assert recorder.requests == case.max_attempts
    assert sleeps == [2.0, 4.0, 8.0, 16.0]


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
@pytest.mark.parametrize("status", [400, 404])
def test_a_non_retryable_status_is_sent_once(case: Case, status: int, sleeps: list[float]) -> None:
    """A refusal that another attempt cannot fix is raised at once, without a pause."""
    recorder = Recorder([_status(status, {"Retry-After": "1"})])

    with pytest.raises(case.error) as raised:
        case.call(httpx.MockTransport(recorder), sleeps.append)

    assert not isinstance(raised.value, case.rate_limited)
    assert recorder.requests == 1
    assert sleeps == []
