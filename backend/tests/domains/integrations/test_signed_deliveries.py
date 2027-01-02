"""Signed GitHub deliveries pass the rate limiter uncounted, and everything else is still counted."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.types import Message, Receive, Scope, Send
from webbpulse.ratelimit import RateLimitDecision

from app.common.api.middleware import SignedDeliveryMiddleware, rate_limiter
from app.common.api.middleware.signed_deliveries import is_signed_delivery
from tests.domains.integrations.conftest import WEBHOOK_SECRET
from tests.domains.integrations.test_webhook_receiver import PATH, delivery, pull_request_payload, signature


class _CountingLimiter:
    """An in-memory stand-in for `RateLimiter.check`, counting per identity."""

    def __init__(self) -> None:
        """Start with no counts."""
        self.counts: dict[str, int] = {}

    def check(self, identity: str, *, limit: int, window_seconds: int) -> RateLimitDecision:
        """Count one request and allow it while the identity is within `limit`."""
        count = self.counts.get(identity, 0) + 1
        self.counts[identity] = count
        return RateLimitDecision(
            allowed=count <= limit,
            limit=limit,
            remaining=max(limit - count, 0),
            reset_after=window_seconds,
            window_seconds=window_seconds,
        )


@pytest.fixture
def counter(monkeypatch: pytest.MonkeyPatch) -> Iterator[_CountingLimiter]:
    """Rate limiting switched on with an allowance of one request, and its counter."""
    from app.common.core.config import settings

    monkeypatch.setattr(rate_limiter, "rate_limiting_enabled", lambda: True)
    monkeypatch.setattr(settings, "RATE_LIMIT_REQUESTS_PER_MINUTE", 1)
    limiter = _CountingLimiter()
    limiters = {limit_class.name: limiter for limit_class in rate_limiter.limit_classes()}
    monkeypatch.setattr(
        rate_limiter, "_middleware", rate_limiter.build_rate_limit_middleware(limiters=limiters, tiers=None)
    )
    yield limiter


def _send(client: TestClient, name: str, *, signed: bool = True) -> httpx.Response:
    """Post one distinct `pull_request` delivery, signed with the right secret or a wrong one."""
    body = delivery({**pull_request_payload(), "sequence": name})
    return client.post(
        PATH,
        content=body,
        headers={
            "X-Hub-Signature-256": signature(body, WEBHOOK_SECRET if signed else "not-the-secret"),
            "X-GitHub-Event": "pull_request",
            "X-GitHub-Delivery": name,
            "Content-Type": "application/json",
        },
    )


def test_signed_deliveries_are_never_counted(
    client: TestClient, counter: _CountingLimiter, enqueued: list[tuple[str, Any]]
) -> None:
    """Every signed delivery is accepted past the allowance, and none writes a count."""
    answers = [_send(client, f"signed-{index}").status_code for index in range(3)]

    assert answers == [202, 202, 202]
    assert counter.counts == {}
    assert len(enqueued) == 3


def test_forged_deliveries_are_counted_and_then_limited(
    client: TestClient, counter: _CountingLimiter, enqueued: list[tuple[str, Any]]
) -> None:
    """A forged delivery is refused by the gate, and by the limiter once the address spends its allowance."""
    answers = [_send(client, f"forged-{index}", signed=False).status_code for index in range(2)]

    assert answers == [401, 429]
    assert list(counter.counts.values()) == [2]
    assert enqueued == []


def test_an_address_past_its_allowance_still_gets_a_signed_delivery_through(
    client: TestClient, counter: _CountingLimiter, enqueued: list[tuple[str, Any]]
) -> None:
    """Forged requests from GitHub's shared addresses cannot shut real deliveries out."""
    for index in range(3):
        _send(client, f"forged-{index}", signed=False)

    assert _send(client, "signed").status_code == 202
    assert len(enqueued) == 1


def test_a_client_header_cannot_claim_the_mark(client: TestClient, counter: _CountingLimiter) -> None:
    """Naming the mark in a header leaves an unsigned request counted."""
    response = client.post(PATH, content=b"{}", headers={"standupless.signed_github_delivery": "true"})

    assert response.status_code == 401
    assert list(counter.counts.values()) == [1]


def test_another_route_is_counted_even_with_a_valid_signature(client: TestClient, counter: _CountingLimiter) -> None:
    """The signature buys nothing away from the webhook route."""
    body = delivery(pull_request_payload())
    client.post("/api/github/other", content=body, headers={"X-Hub-Signature-256": signature(body)})

    assert list(counter.counts.values()) == [1]


async def _run(
    messages: list[Message], headers: list[tuple[bytes, bytes]], *, secret: str = WEBHOOK_SECRET
) -> tuple[bool, list[Message], int]:
    """Send `messages` through the middleware with a ten byte cap.

    Args:
        messages: What the server's receive channel answers, in order.
        headers: The request headers.
        secret: The configured webhook secret.

    Returns:
        Whether the request was marked, what the application received, and how many
        messages the middleware had read before calling it.
    """
    source: AsyncIterator[Message] = _stream(messages)
    read = 0
    read_before = 0
    marked = False
    received: list[Message] = []

    async def receive() -> Message:
        """The next message from the server."""
        nonlocal read
        read += 1
        return await anext(source)

    async def send(message: Message) -> None:
        """Drop whatever is answered."""

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        """Record the mark and every message the request holds."""
        nonlocal marked, read_before
        marked = is_signed_delivery(scope)
        read_before = read
        for _ in messages:
            received.append(await receive())

    middleware = SignedDeliveryMiddleware(app, path=PATH, secret=lambda: secret, max_body_bytes=10)
    scope: Scope = {"type": "http", "method": "POST", "path": PATH, "headers": headers}
    await middleware(scope, receive, send)
    return marked, received, read_before


async def _stream(messages: list[Message]) -> AsyncIterator[Message]:
    """Answer each message in turn."""
    for message in messages:
        yield message


def _part(body: bytes, *, more: bool) -> Message:
    """One ASGI body message."""
    return {"type": "http.request", "body": body, "more_body": more}


def test_a_body_in_parts_is_verified_whole_and_replayed_unchanged() -> None:
    """The signature covers every part, and the application receives the same parts."""
    messages = [_part(b"hello", more=True), _part(b"world", more=False)]
    signed = [(b"x-hub-signature-256", signature(b"helloworld").encode())]

    assert asyncio.run(_run(messages, signed)) == (True, messages, 2)


def test_a_declared_length_over_the_cap_is_not_read() -> None:
    """An oversized request goes on unread and unmarked, even when its signature would verify."""
    messages = [_part(b"x" * 11, more=False)]
    headers = [(b"content-length", b"11"), (b"x-hub-signature-256", signature(b"x" * 11).encode())]

    assert asyncio.run(_run(messages, headers)) == (False, messages, 0)


def test_a_declared_length_too_long_to_read_counts_as_over_the_cap() -> None:
    """A length with thousands of digits is treated as oversized instead of raising."""
    messages = [_part(b"hi", more=False)]
    headers = [(b"content-length", b"9" * 5000), (b"x-hub-signature-256", signature(b"hi").encode())]

    assert asyncio.run(_run(messages, headers)) == (False, messages, 0)


def test_a_declared_length_that_is_not_a_number_is_ignored() -> None:
    """A superscript digit is no length, so the body is read up to the cap and verified."""
    messages = [_part(b"hi", more=False)]
    headers = [(b"content-length", b"\xb2"), (b"x-hub-signature-256", signature(b"hi").encode())]

    assert asyncio.run(_run(messages, headers)) == (True, messages, 1)


def test_reading_stops_when_a_streamed_body_crosses_the_cap() -> None:
    """A body with no declared length is read only until it is over the cap, and is unmarked."""
    messages = [_part(b"x" * 6, more=True), _part(b"x" * 6, more=True), _part(b"x", more=False)]
    headers = [(b"x-hub-signature-256", signature(b"x" * 13).encode())]

    assert asyncio.run(_run(messages, headers)) == (False, messages, 2)


def test_nothing_is_marked_while_no_secret_is_configured() -> None:
    """A signature made with an empty secret proves nothing."""
    messages = [_part(b"hi", more=False)]
    headers = [(b"x-hub-signature-256", signature(b"hi", "").encode())]

    assert asyncio.run(_run(messages, headers, secret="")) == (False, messages, 0)
