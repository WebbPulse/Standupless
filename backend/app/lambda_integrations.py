"""The integrations worker function's entrypoint, run by `run_integrations.sh` as `python -m app.lambda_integrations`.

One function serves every integrations HTTP route, Slack's events included. Slack allows
three seconds for an answer, and building the whole integrations application takes longer
than that on a cold start. So the process starts with `SlackIngress` alone, which needs
neither FastAPI nor any router, and builds the application on the first request that is
not a Slack event. Importing this module imports neither.
"""

from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack
from typing import TYPE_CHECKING, Callable

from app.common.core.config import settings
from app.domains.integrations.ingress_app import (
    HEALTH_PATH,
    ASGIApp,
    Message,
    Receive,
    Scope,
    Send,
    SlackIngress,
)
from app.domains.integrations.slack import ingress

if TYPE_CHECKING:  # pragma: no cover
    from fastapi import FastAPI

SERVICE_NAME = "standupless-integrations"
"""The service name the function logs under, the one its image function uses."""

GATEWAY_CONTEXT_HEADER = b"x-amzn-request-context"
"""The header the Lambda Web Adapter adds to an invocation and leaves off its own readiness check."""


def load_application() -> FastAPI:
    """Build the full integrations application the way its own entrypoint does.

    Tracing is configured before the build, because the server span middleware can only be
    added to an application that is not built yet.

    Returns:
        The application, its lifespan not entered yet.
    """
    from app.common.composition.wiring import check_signing_key, configure_tracing
    from app.domains.integrations.entrypoint import DOMAIN, build_app

    configure_tracing(DOMAIN)
    check_signing_key([DOMAIN])
    return build_app()


def is_light(scope: Scope) -> bool:
    """Whether the Slack ingress alone answers a request, so the full application need not exist.

    The adapter's readiness check is light, or the application would be built before the
    first event could be answered. The deploy's `/health` smoke is an invocation, so it is
    not light and fails when the application cannot build. A Slack event with no dispatch
    queue runs in the request, which only the full application can do.

    Args:
        scope: The HTTP scope.

    Returns:
        True for the readiness check and for Slack events that can be queued.
    """
    path = scope.get("path", "")
    if path == HEALTH_PATH:
        return all(name != GATEWAY_CONTEXT_HEADER for name, _ in scope.get("headers", []))
    return (
        path == ingress.EVENTS_PATH
        and scope.get("method") == "POST"
        and bool(settings.WEBHOOK_DISPATCH_QUEUE_URL)
        and settings.slack_configured
    )


class IntegrationsFunction:
    """The ASGI application uvicorn serves: the Slack ingress now, everything else on demand."""

    def __init__(self, *, light: ASGIApp | None = None, load: Callable[[], FastAPI] = load_application) -> None:
        """Bind the ingress and the application's loader.

        Args:
            light: Answers the readiness check and Slack events; a `SlackIngress` by default.
            load: Builds the full application, called once it is first needed.
        """
        self._light: ASGIApp = light if light is not None else SlackIngress()
        self._load = load
        self._full: ASGIApp | None = None
        self._lifespans = AsyncExitStack()
        self._building = asyncio.Lock()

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
        if scope["type"] != "http":
            return
        application = self._light if is_light(scope) else await self._application()
        await application(scope, receive, send)

    async def _application(self) -> ASGIApp:
        """The full application, built and started on first use.

        A build that fails is not kept, so the next request tries again.

        Returns:
            The application, flushing its telemetry before each answer on Lambda.
        """
        async with self._building:
            if self._full is not None:
                return self._full
            from webbpulse.otel import TelemetryFlushMiddleware

            app = self._load()
            await self._lifespans.enter_async_context(app.router.lifespan_context(app))
            full: ASGIApp = TelemetryFlushMiddleware(app)
            self._full = full
            return full

    async def _serve_lifespan(self, receive: Receive, send: Send) -> None:
        """Answer uvicorn's lifespan, closing the full application's own one at shutdown.

        Args:
            receive: The ASGI receive callable.
            send: The ASGI send callable.
        """
        while True:
            message: Message = await receive()
            if message["type"] == "lifespan.startup":
                await send({"type": "lifespan.startup.complete"})
            elif message["type"] == "lifespan.shutdown":
                await self._lifespans.aclose()
                await send({"type": "lifespan.shutdown.complete"})
                return


def main() -> None:
    """Configure logging, then serve the function with uvicorn on the adapter's port."""
    import uvicorn
    from webbpulse.lambda_entry import resolve_port

    from app.common.composition.logs import configure_logging

    configure_logging(SERVICE_NAME)
    uvicorn.run(IntegrationsFunction(), host="0.0.0.0", port=resolve_port(), log_config=None, access_log=False)  # nosec B104


if __name__ == "__main__":
    main()
