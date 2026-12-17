"""A light ASGI front for the integrations function that acknowledges Slack before the app is built.

Building the integrations application imports FastAPI, every integrations router
and the OpenTelemetry SDK, which on a cold start takes longer than the three
seconds Slack waits for an answer. `SlackIngress` is what uvicorn serves instead.
It answers the Lambda Web Adapter's `/health` readiness check at once, so the
init phase ends before any of that is imported, and it answers Slack's Events API
itself: it verifies the signature, then claims and queues the event through
`slack.ingress.acknowledge`, the same function the FastAPI route calls. Every
other request, and an Events API request in an environment with no Slack App or
no dispatch queue, is handed to the full application, built and started on the
first such request.
"""

from __future__ import annotations

import asyncio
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

SERVICE_NAME = "standupless-integrations"
"""The integrations domain's service name, which `DOMAINS` derives the same way."""

HEALTH_PATH = "/health"
"""The path the Lambda Web Adapter's readiness check and the deploy smoke probe."""

HEALTH_BODY: dict[str, str] = {"status": "healthy", "service": "Standupless API", "version": "0.1.0"}
"""What the full application's `/health` answers, answered here without building it."""

INTERNAL_ERROR: dict[str, str] = {"error_code": "INTERNAL_ERROR", "message": "The event could not be queued."}
"""The answer when the event could not be claimed or queued, so Slack retries it."""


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


def load_application() -> ASGIApp:
    """Configure tracing, then build the full integrations application.

    Tracing is configured first because the server span middleware can only be
    added to an application whose middleware stack is not built yet. On Lambda the
    application is wrapped in the end-of-request telemetry flush, as
    `webbpulse.lambda_entry.run_uvicorn` would have wrapped it.

    Returns:
        The application to hand every request the ingress does not answer.
    """
    from webbpulse.lambda_entry import is_lambda
    from webbpulse.otel import TelemetryFlushMiddleware

    from app.common.composition.domains import DOMAINS
    from app.common.composition.wiring import configure_tracing
    from app.domains.integrations.entrypoint import build_app

    configure_tracing(DOMAINS["integrations"])
    application = build_app()
    if is_lambda():
        flushed: ASGIApp = TelemetryFlushMiddleware(application, enabled=True)
        return flushed
    return application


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


class _Lifespan:
    """Drives an inner application's lifespan from outside its server."""

    def __init__(self) -> None:
        """Start with no lifespan running."""
        self._inbox: asyncio.Queue[Message] = asyncio.Queue()
        self._outbox: asyncio.Queue[Message] = asyncio.Queue()
        self._task: asyncio.Task[None] | None = None

    async def _exchange(self, message: Message) -> Message:
        """Send the application one lifespan event and wait for its answer.

        Args:
            message: The event to send.

        Returns:
            The application's answer.

        Raises:
            RuntimeError: When the application's lifespan ended without answering.
        """
        task = self._task
        if task is None:
            raise RuntimeError("The lifespan is not running.")
        await self._inbox.put(message)
        answer = asyncio.ensure_future(self._outbox.get())
        await asyncio.wait({answer, task}, return_when=asyncio.FIRST_COMPLETED)
        if answer.done():
            return answer.result()
        answer.cancel()
        task.result()
        raise RuntimeError("The application's lifespan ended without answering.")

    async def startup(self, application: ASGIApp) -> None:
        """Run the application's startup, as uvicorn would have before serving it.

        Args:
            application: The application to start.

        Raises:
            RuntimeError: When the startup fails.
        """
        scope: Scope = {"type": "lifespan", "asgi": {"version": "3.0", "spec_version": "2.0"}, "state": {}}
        self._task = asyncio.ensure_future(application(scope, self._inbox.get, self._outbox.put))
        answer = await self._exchange({"type": "lifespan.startup"})
        if answer["type"] != "lifespan.startup.complete":
            raise RuntimeError(f"The application failed to start: {answer.get('message', '')}")

    async def shutdown(self) -> None:
        """Run the application's shutdown, when it was started."""
        if self._task is None or self._task.done():
            return
        await self._exchange({"type": "lifespan.shutdown"})


class SlackIngress:
    """The ASGI application uvicorn serves for the integrations function."""

    def __init__(
        self,
        load: Callable[[], ASGIApp] = load_application,
        *,
        claims: Callable[[], EventClaims] = event_claims,
        enqueue: Callable[[Mapping[str, Any]], bool] = enqueue_event,
    ) -> None:
        """Bind the loader of the full application and the event claim and queue.

        Args:
            load: Builds the full application on the first request it must answer.
            claims: Builds the event id claims on the first Slack event.
            enqueue: Queues one verified envelope, returning False with no queue.
        """
        self._load = load
        self._claims_factory = claims
        self._claims: EventClaims | None = None
        self._enqueue = enqueue
        self._application: ASGIApp | None = None
        self._lifespan = _Lifespan()
        self._lock = asyncio.Lock()

    @property
    def loaded(self) -> bool:
        """Whether the full application has been built and started."""
        return self._application is not None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Answer one ASGI connection.

        Args:
            scope: The connection scope.
            receive: The ASGI receive callable.
            send: The ASGI send callable.
        """
        if scope["type"] == "lifespan":
            await self._serve_lifespan(receive, send)
            return
        if scope["type"] == "http":
            method = scope.get("method", "")
            path = scope.get("path", "")
            if path == HEALTH_PATH and method in ("GET", "HEAD"):
                await _respond(send, 200, HEALTH_BODY, head=method == "HEAD")
                return
            if path == ingress.EVENTS_PATH and method == "POST" and self._answers_events():
                await self._acknowledge(scope, receive, send)
                return
        application = await self._application_for_request()
        await application(scope, receive, send)

    def _answers_events(self) -> bool:
        """Whether this environment has a Slack App and a dispatch queue for events.

        Returns:
            False hands the request to the full application, which answers 404 with no
            Slack App and runs the event in the request with no queue.
        """
        return bool(settings.WEBHOOK_DISPATCH_QUEUE_URL) and settings.slack_configured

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
        """Refuse to run an event in the request, which only an environment with no queue does.

        Args:
            envelope: The envelope the queue declined.

        Raises:
            RuntimeError: Always, since the ingress answers events only where a queue exists.
        """
        del envelope
        raise RuntimeError("The dispatch queue declined a Slack event.")

    async def _application_for_request(self) -> ASGIApp:
        """The full application, built and started on the first request that needs it.

        Returns:
            The started application.
        """
        async with self._lock:
            if self._application is None:
                application = self._load()
                await self._lifespan.startup(application)
                self._application = application
            return self._application

    async def _serve_lifespan(self, receive: Receive, send: Send) -> None:
        """Answer uvicorn's lifespan at once, and shut the full application down with it.

        Args:
            receive: The ASGI receive callable.
            send: The ASGI send callable.
        """
        while True:
            message = await receive()
            if message["type"] == "lifespan.startup":
                await send({"type": "lifespan.startup.complete"})
            elif message["type"] == "lifespan.shutdown":
                await self._lifespan.shutdown()
                await send({"type": "lifespan.shutdown.complete"})
                return


def serve() -> None:
    """Configure logging, then serve `SlackIngress` with uvicorn on the adapter's port."""
    import uvicorn
    from webbpulse.lambda_entry import resolve_port

    from app.common.composition.logs import configure_logging

    configure_logging(SERVICE_NAME)
    uvicorn.run(SlackIngress(), host="0.0.0.0", port=resolve_port(), log_config=None, access_log=False)  # nosec B104
