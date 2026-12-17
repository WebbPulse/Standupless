"""The Slack events function's ASGI application, which acknowledges Slack from a light import set.

Slack retries any Events API request it has no answer to within three seconds,
and the integrations function's cold start, which imports FastAPI, every
integrations router and the OpenTelemetry SDK, takes longer than that. So
`POST /api/slack/events` is routed to a function of its own, on the integrations
image, that serves `SlackIngress` and nothing else. It answers the Lambda Web
Adapter's `/health` readiness check, verifies each event's `v0` signature, then
claims and queues it through `slack.ingress.acknowledge`, the same function the
FastAPI route calls. Every other path answers 404, because no other route is sent
here.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Mapping, MutableMapping

from app.common.core.config import settings
from app.domains.integrations.slack import ingress, signature

if TYPE_CHECKING:  # pragma: no cover
    from app.domains.integrations.slack.ingress import EventClaims

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

_log = logging.getLogger(__name__)

SERVICE_NAME = "standupless-integrations-slack-events"
"""The service name the Slack events function logs under."""

HEALTH_PATH = "/health"
"""The path the Lambda Web Adapter's readiness check and the deploy smoke probe."""

HEALTH_BODY: dict[str, str] = {"status": "healthy", "service": "Standupless API", "version": "0.1.0"}
"""What every domain application's `/health` answers, answered here the same way."""

INTERNAL_ERROR: dict[str, str] = {"error_code": "INTERNAL_ERROR", "message": "The event could not be queued."}
"""The answer when the event could not be claimed or queued, so Slack retries it."""

NOT_FOUND: dict[str, str] = {"error_code": "NOT_FOUND"}
"""The answer to any path but the two this function serves, and to events with no Slack App."""

NO_QUEUE: dict[str, str] = {"error_code": "SERVICE_UNAVAILABLE", "message": "There is no dispatch queue."}
"""The answer when this function has no dispatch queue to put an event on, so Slack retries it."""


def enqueue_event(envelope: Mapping[str, Any]) -> bool:
    """Send one Events API envelope to the dispatch queue as a `slack.event` job.

    Args:
        envelope: The verified envelope.

    Returns:
        True once queued, False when this environment has no dispatch queue.
    """
    from webbpulse.events import enqueue

    queue_url = settings.WEBHOOK_DISPATCH_QUEUE_URL
    if not queue_url:
        return False
    enqueue(queue_url, ingress.event_job(envelope))
    return True


def event_claims() -> EventClaims:
    """The `idempotency` table's claims, built on the first Slack event.

    Returns:
        The repository the Events API route claims event ids in.
    """
    from app.common.db.dynamo.idempotency import IdempotencyRepository

    return IdempotencyRepository()


async def _respond(send: Send, status: int, body: Mapping[str, Any], *, head: bool = False) -> None:
    """Send one JSON response.

    Args:
        send: The ASGI send callable.
        status: The HTTP status code.
        body: The JSON body.
        head: Whether to send the headers alone, for a `HEAD` request.
    """
    payload = json.dumps(body, separators=(",", ":")).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(payload)).encode())],
        }
    )
    await send({"type": "http.response.body", "body": b"" if head else payload})


async def _read_body(receive: Receive) -> bytes:
    """Read a request's whole body.

    Args:
        receive: The ASGI receive callable.

    Returns:
        The body's bytes.
    """
    chunks: list[bytes] = []
    while True:
        message = await receive()
        if message["type"] != "http.request":
            break
        chunks.append(message.get("body", b""))
        if not message.get("more_body", False):
            break
    return b"".join(chunks)


def _header(scope: Scope, name: bytes) -> str | None:
    """One request header's value, or `None` when it is absent.

    Args:
        scope: The HTTP scope.
        name: The lower case header name.

    Returns:
        The first value sent for the header.
    """
    for key, value in scope.get("headers", []):
        if key == name:
            return value.decode("latin-1")
    return None


async def _serve_lifespan(receive: Receive, send: Send) -> None:
    """Answer uvicorn's lifespan at once, since there is nothing to start or stop.

    Args:
        receive: The ASGI receive callable.
        send: The ASGI send callable.
    """
    while True:
        message = await receive()
        if message["type"] == "lifespan.startup":
            await send({"type": "lifespan.startup.complete"})
        elif message["type"] == "lifespan.shutdown":
            await send({"type": "lifespan.shutdown.complete"})
            return


class SlackIngress:
    """The ASGI application uvicorn serves for the Slack events function."""

    def __init__(
        self,
        *,
        claims: Callable[[], EventClaims] = event_claims,
        enqueue: Callable[[Mapping[str, Any]], bool] = enqueue_event,
    ) -> None:
        """Bind the event claims and the queue.

        Args:
            claims: Builds the event id claims on the first Slack event.
            enqueue: Queues one verified envelope, returning False with no queue.
        """
        self._claims_factory = claims
        self._claims: EventClaims | None = None
        self._enqueue = enqueue

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Answer one ASGI connection.

        Args:
            scope: The connection scope.
            receive: The ASGI receive callable.
            send: The ASGI send callable.
        """
        if scope["type"] == "lifespan":
            await _serve_lifespan(receive, send)
            return
        if scope["type"] != "http":
            return
        method = scope.get("method", "")
        path = scope.get("path", "")
        if path == HEALTH_PATH and method in ("GET", "HEAD"):
            await _respond(send, 200, HEALTH_BODY, head=method == "HEAD")
            return
        if path != ingress.EVENTS_PATH or method != "POST" or not settings.slack_configured:
            await _respond(send, 404, NOT_FOUND, head=method == "HEAD")
            return
        if not settings.WEBHOOK_DISPATCH_QUEUE_URL:
            await _respond(send, 503, NO_QUEUE)
            return
        await self._acknowledge(scope, receive, send)

    async def _acknowledge(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Verify one Events API request, then claim, queue and answer it.

        Args:
            scope: The HTTP scope.
            receive: The ASGI receive callable.
            send: The ASGI send callable.
        """
        body = await _read_body(receive)
        try:
            signature.verify(
                settings.SLACK_SIGNING_SECRET,
                _header(scope, b"x-slack-request-timestamp"),
                _header(scope, b"x-slack-signature"),
                body,
            )
        except signature.SignatureRejected:
            _log.warning(
                "Rejected a Slack request whose signature did not verify.",
                extra={"event": "integrations.slack.signature_rejected"},
            )
            await _respond(send, ingress.INVALID_SIGNATURE.status, ingress.INVALID_SIGNATURE.body)
            return
        if self._claims is None:
            self._claims = self._claims_factory()
        try:
            answer = ingress.acknowledge(
                body,
                retried=bool(_header(scope, ingress.RETRY_HEADER.encode())),
                claims=self._claims,
                enqueue=self._enqueue,
                run_inline=self._refuse_inline,
            )
        except Exception:
            _log.exception(
                "Could not queue a Slack event.",
                extra={"event": "integrations.slack.event_queue_failed"},
            )
            await _respond(send, 500, INTERNAL_ERROR)
            return
        await _respond(send, answer.status, answer.body)

    @staticmethod
    def _refuse_inline(envelope: Mapping[str, Any]) -> None:
        """Refuse to run an event in the request, which this function never does.

        Args:
            envelope: The envelope the queue declined.

        Raises:
            RuntimeError: Always, since this function answers events only where a queue exists.
        """
        del envelope
        raise RuntimeError("The dispatch queue declined a Slack event.")


def serve() -> None:
    """Configure logging, then serve `SlackIngress` with uvicorn on the adapter's port."""
    import uvicorn
    from webbpulse.lambda_entry import resolve_port

    from app.common.composition.logs import configure_logging

    configure_logging(SERVICE_NAME)
    uvicorn.run(SlackIngress(), host="0.0.0.0", port=resolve_port(), log_config=None, access_log=False)  # nosec B104
