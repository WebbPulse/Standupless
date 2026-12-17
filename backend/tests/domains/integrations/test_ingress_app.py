"""The Slack events function: Slack is verified, claimed, queued and acknowledged from a light import set.

Requests are driven through the raw ASGI interface, so nothing here needs a
server. The cold start check runs in a subprocess, since this suite has already
imported FastAPI and every router.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Mapping

import pytest

from app.common.composition.consumers import CONSUMERS
from app.common.core.config import settings
from app.common.core.health import health_body
from app.domains.integrations import entrypoint, slack_events_entrypoint
from app.domains.integrations.ingress_app import (
    ASGIApp,
    Message,
    Scope,
    SlackIngress,
)
from app.domains.integrations.slack import ingress, signature

BACKEND = Path(__file__).resolve().parents[3]

SIGNING_SECRET = "a-test-slack-signing-secret"

QUEUE_URL = "https://sqs.test/webhook-dispatch"

HEAVY_PREFIXES = (
    "fastapi",
    "starlette",
    "opentelemetry",
    "app.domains.integrations.endpoints",
    "app.common.composition.wiring",
    "app.common.composition.domains",
)
"""Modules whose import is the cold start cost the ack path must not pay."""


class FakeClaims:
    """An in-memory stand-in for the `idempotency` table's claims."""

    def __init__(self) -> None:
        """Start with nothing claimed."""
        self.held: set[str] = set()
        self.released: list[str] = []

    def claim(self, workspace_id: str, scope: str, key: str, *, ttl_seconds: float = 0.0) -> bool:
        """Claim a key once.

        Args:
            workspace_id: The workspace slot.
            scope: The claim scope.
            key: The key.
            ttl_seconds: Unused.

        Returns:
            True on the first claim of the key.
        """
        del ttl_seconds
        name = f"{workspace_id}#{scope}#{key}"
        if name in self.held:
            return False
        self.held.add(name)
        return True

    def release(self, workspace_id: str, scope: str, key: str) -> None:
        """Drop a claim.

        Args:
            workspace_id: The workspace slot.
            scope: The claim scope.
            key: The key.
        """
        name = f"{workspace_id}#{scope}#{key}"
        self.held.discard(name)
        self.released.append(name)


class Harness:
    """A `SlackIngress` with recorded claims and queue."""

    def __init__(self, *, fail_enqueue: bool = False) -> None:
        """Build the ingress under test.

        Args:
            fail_enqueue: Whether the queue raises on every send.
        """
        self.claims = FakeClaims()
        self.queued: list[Mapping[str, Any]] = []
        self.fail_enqueue = fail_enqueue
        self.ingress = SlackIngress(claims=lambda: self.claims, enqueue=self._enqueue)

    def _enqueue(self, envelope: Mapping[str, Any]) -> bool:
        """Record one queued envelope, or fail.

        Args:
            envelope: The envelope queued.

        Returns:
            True once recorded.

        Raises:
            RuntimeError: When the harness was built to fail the queue.
        """
        if self.fail_enqueue:
            raise RuntimeError("queue unavailable")
        self.queued.append(envelope)
        return True


def _request(
    application: ASGIApp, method: str, path: str, body: bytes = b"", headers: Mapping[str, str] | None = None
) -> tuple[int, bytes]:
    """Drive one HTTP request through an ASGI application.

    Args:
        application: The application.
        method: The HTTP method.
        path: The request path.
        body: The request body.
        headers: The request headers.

    Returns:
        The status and the response body.
    """
    sent: list[Message] = []
    scope: Scope = {
        "type": "http",
        "method": method,
        "path": path,
        "headers": [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()],
    }

    async def receive() -> Message:
        """Hand over the whole body at once."""
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message: Message) -> None:
        """Record one response message."""
        sent.append(message)

    asyncio.run(application(scope, receive, send))
    status = next(m["status"] for m in sent if m["type"] == "http.response.start")
    return status, b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")


def _signed(envelope: Mapping[str, Any], *, secret: str = SIGNING_SECRET) -> tuple[bytes, dict[str, str]]:
    """A body and the headers Slack would sign it with now.

    Args:
        envelope: The JSON body.
        secret: The secret to sign with.

    Returns:
        The body and its headers.
    """
    body = json.dumps(envelope).encode()
    timestamp = str(int(time.time()))
    return body, {
        "X-Slack-Request-Timestamp": timestamp,
        "X-Slack-Signature": signature.sign(secret, timestamp, body),
        "Content-Type": "application/json",
    }


def _reaction(event_id: str = "Ev1") -> dict[str, Any]:
    """An `event_callback` carrying a reaction on a message.

    Args:
        event_id: Slack's event id.

    Returns:
        The envelope.
    """
    return {
        "type": "event_callback",
        "team_id": "T1",
        "event_id": event_id,
        "event": {
            "type": "reaction_added",
            "reaction": "ticket",
            "item": {"type": "message", "channel": "C1", "ts": "1.2"},
        },
    }


@pytest.fixture
def configured(monkeypatch: pytest.MonkeyPatch) -> None:
    """A Slack App and a dispatch queue in this environment."""
    monkeypatch.setenv("SLACK_CLIENT_ID", "1111.2222")
    monkeypatch.setenv("SLACK_CLIENT_SECRET", "a-test-slack-client-secret")
    monkeypatch.setenv("SLACK_SIGNING_SECRET", SIGNING_SECRET)
    monkeypatch.setattr(settings, "WEBHOOK_DISPATCH_QUEUE_URL", QUEUE_URL, raising=False)


def test_health_answers_the_readiness_check() -> None:
    """The adapter's readiness check is answered at once, with the body every domain answers."""
    harness = Harness()

    status, body = _request(harness.ingress, "GET", "/health")

    assert (status, json.loads(body)) == (200, health_body())


@pytest.mark.usefixtures("configured")
def test_a_signed_event_is_claimed_queued_and_acknowledged() -> None:
    """A wanted event is claimed once, queued as is, and answered 200."""
    harness = Harness()
    body, headers = _signed(_reaction())

    status, answer = _request(harness.ingress, "POST", ingress.EVENTS_PATH, body, headers)

    assert (status, json.loads(answer)) == (200, {"ok": True})
    assert harness.queued == [_reaction()]
    assert harness.claims.held == {f"{ingress.PLATFORM_SCOPE}#{ingress.EVENT_SCOPE}#Ev1"}


@pytest.mark.usefixtures("configured")
def test_a_retried_event_is_answered_as_a_duplicate_and_queued_once() -> None:
    """Slack's retry of an event already taken is a no-op."""
    harness = Harness()
    body, headers = _signed(_reaction())

    _request(harness.ingress, "POST", ingress.EVENTS_PATH, body, headers)
    status, answer = _request(harness.ingress, "POST", ingress.EVENTS_PATH, body, {**headers, "X-Slack-Retry-Num": "1"})

    assert (status, json.loads(answer)) == (200, {"ok": True, "duplicate": True})
    assert len(harness.queued) == 1


@pytest.mark.usefixtures("configured")
@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"X-Slack-Request-Timestamp": str(int(time.time())), "X-Slack-Signature": "v0=00"},
        {"X-Slack-Request-Timestamp": "1", "X-Slack-Signature": signature.sign(SIGNING_SECRET, "1", b"{}")},
    ],
    ids=["unsigned", "mismatch", "stale"],
)
def test_the_signature_is_verified_before_anything_is_claimed_or_queued(headers: dict[str, str]) -> None:
    """An unverified request gets a 401 and is neither claimed nor queued."""
    harness = Harness()
    body = json.dumps(_reaction()).encode()

    status, answer = _request(harness.ingress, "POST", ingress.EVENTS_PATH, body, headers)

    assert status == 401
    assert json.loads(answer)["error_code"] == "INVALID_SIGNATURE"
    assert harness.queued == []
    assert harness.claims.held == set()


@pytest.mark.usefixtures("configured")
def test_a_body_signed_with_another_secret_is_rejected() -> None:
    """Only the App's own signing secret verifies."""
    harness = Harness()
    body, headers = _signed(_reaction(), secret="someone-else")

    status, _ = _request(harness.ingress, "POST", ingress.EVENTS_PATH, body, headers)

    assert status == 401
    assert harness.queued == []


@pytest.mark.usefixtures("configured")
def test_the_url_verification_challenge_is_echoed() -> None:
    """Slack's subscription handshake is answered by this function."""
    harness = Harness()
    body, headers = _signed({"type": "url_verification", "challenge": "abc"})

    status, answer = _request(harness.ingress, "POST", ingress.EVENTS_PATH, body, headers)

    assert (status, json.loads(answer)) == (200, {"challenge": "abc"})


@pytest.mark.usefixtures("configured")
def test_an_unwanted_message_is_acknowledged_without_a_claim() -> None:
    """A bot's message costs no claim and no job."""
    harness = Harness()
    envelope = {
        "type": "event_callback",
        "event_id": "Ev2",
        "event": {"type": "message", "bot_id": "B1", "channel": "C1", "ts": "1.2", "user": "U1"},
    }
    body, headers = _signed(envelope)

    status, _ = _request(harness.ingress, "POST", ingress.EVENTS_PATH, body, headers)

    assert status == 200
    assert harness.queued == []
    assert harness.claims.held == set()


@pytest.mark.usefixtures("configured")
def test_a_queue_failure_releases_the_claim_so_slack_can_retry() -> None:
    """When the job cannot be queued, the answer is a 500 and the event id is free again."""
    harness = Harness(fail_enqueue=True)
    body, headers = _signed(_reaction())

    status, answer = _request(harness.ingress, "POST", ingress.EVENTS_PATH, body, headers)

    assert status == 500
    assert json.loads(answer)["error_code"] == "INTERNAL_ERROR"
    assert harness.claims.held == set()
    assert harness.claims.released == [f"{ingress.PLATFORM_SCOPE}#{ingress.EVENT_SCOPE}#Ev1"]


@pytest.mark.usefixtures("configured")
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/slack/commands"),
        ("POST", "/api/slack/interactions"),
        ("GET", "/api/slack/oauth/callback"),
        ("GET", ingress.EVENTS_PATH),
        ("POST", "/api/github/webhooks"),
        ("POST", "/health"),
    ],
)
def test_every_other_request_is_not_found(method: str, path: str) -> None:
    """The function serves the events route and its health check alone, and routes nothing on."""
    harness = Harness()
    body, headers = _signed(_reaction())

    status, answer = _request(harness.ingress, method, path, body, headers)

    assert (status, json.loads(answer)) == (404, {"error_code": "NOT_FOUND"})
    assert harness.queued == []
    assert harness.claims.held == set()


def test_events_are_not_found_where_there_is_no_slack_app(monkeypatch: pytest.MonkeyPatch) -> None:
    """With no Slack App the events route answers 404, as the full application's does."""
    monkeypatch.setenv("SLACK_CLIENT_ID", "")
    monkeypatch.setenv("SLACK_CLIENT_SECRET", "")
    monkeypatch.setenv("SLACK_SIGNING_SECRET", "")
    monkeypatch.setattr(settings, "WEBHOOK_DISPATCH_QUEUE_URL", QUEUE_URL, raising=False)
    harness = Harness()
    body, headers = _signed(_reaction())

    status, _ = _request(harness.ingress, "POST", ingress.EVENTS_PATH, body, headers)

    assert status == 404
    assert harness.queued == []


def test_events_are_refused_for_a_retry_where_there_is_no_queue(monkeypatch: pytest.MonkeyPatch) -> None:
    """With no dispatch queue the event is answered 503 before anything is claimed, so Slack retries it."""
    monkeypatch.setenv("SLACK_CLIENT_ID", "1111.2222")
    monkeypatch.setenv("SLACK_CLIENT_SECRET", "a-test-slack-client-secret")
    monkeypatch.setenv("SLACK_SIGNING_SECRET", SIGNING_SECRET)
    monkeypatch.setattr(settings, "WEBHOOK_DISPATCH_QUEUE_URL", "", raising=False)
    harness = Harness()
    body, headers = _signed(_reaction())

    status, answer = _request(harness.ingress, "POST", ingress.EVENTS_PATH, body, headers)

    assert status == 503
    assert json.loads(answer)["error_code"] == "SERVICE_UNAVAILABLE"
    assert harness.claims.held == set()


def test_the_health_answer_matches_the_integrations_application() -> None:
    """The health body is the one the integrations application answers."""
    from fastapi.testclient import TestClient

    assert TestClient(entrypoint.build_app()).get("/health").json() == health_body()


def test_the_entrypoint_serves_the_slack_events_grant() -> None:
    """The entrypoint carries the grant Terraform must match: the idempotency claims alone."""
    assert slack_events_entrypoint.DOMAIN is CONSUMERS["integrations-slack-events"]
    assert slack_events_entrypoint.DOMAIN.tables == ("idempotency",)
    assert slack_events_entrypoint.DOMAIN.read_tables == ()


def test_the_integrations_entrypoint_builds_its_application_eagerly() -> None:
    """The integrations function is back on the standard entrypoint, which builds during init."""
    from app.common.composition.domains import DOMAINS

    assert entrypoint.DOMAIN is DOMAINS["integrations"]
    assert ingress.EVENTS_PATH in entrypoint.build_app().openapi()["paths"]


ACK_PATH_PROGRAM = """
import asyncio, json, os, sys, time
os.environ.update(
    SLACK_CLIENT_ID="1111.2222",
    SLACK_CLIENT_SECRET="secret",
    SLACK_SIGNING_SECRET="signing",
    WEBHOOK_DISPATCH_QUEUE_URL="https://sqs.test/dispatch",
)
import app.domains.integrations.slack_events_entrypoint
from app.domains.integrations.ingress_app import SlackIngress
from app.domains.integrations.slack import signature

class Claims:
    def claim(self, *args, **kwargs):
        return True
    def release(self, *args):
        pass

queued = []
front = SlackIngress(claims=Claims, enqueue=lambda envelope: queued.append(envelope) or True)
body = json.dumps({"type": "event_callback", "event_id": "Ev1", "event": {"type": "app_uninstalled"}}).encode()
stamp = str(int(time.time()))
signed = signature.sign("signing", stamp, body).encode()
headers = [(b"x-slack-request-timestamp", stamp.encode()), (b"x-slack-signature", signed)]
sent = []

async def receive():
    return {"type": "http.request", "body": body, "more_body": False}

async def send(message):
    sent.append(message)

for path, method in (("/health", "GET"), ("/api/slack/events", "POST")):
    asyncio.run(front({"type": "http", "method": method, "path": path, "headers": headers}, receive, send))
print(json.dumps({
    "statuses": [m["status"] for m in sent if m["type"] == "http.response.start"],
    "queued": len(queued),
    "modules": sorted(sys.modules),
}))
"""


def test_the_ack_path_imports_none_of_the_heavy_modules() -> None:
    """A cold process answers the health check and a Slack event without FastAPI, OTel or any router."""
    result = subprocess.run(
        [sys.executable, "-c", ACK_PATH_PROGRAM],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )

    assert result.returncode == 0, result.stderr[-2000:]
    report = json.loads(result.stdout.strip().splitlines()[-1])
    assert report["statuses"] == [200, 200]
    assert report["queued"] == 1
    heavy = [module for module in report["modules"] if module.startswith(HEAVY_PREFIXES)]
    assert heavy == []
