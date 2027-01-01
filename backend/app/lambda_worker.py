"""The `events` and `jobs` worker functions' handler, `app.lambda_worker.handler`.

The `lambda-api` zip module runs every stream, queue, schedule and WebSocket consumer on
two worker functions instead of one image function each. Each consumer gets its own alias
on its worker (an `extra_alias`), and every trigger is wired to that alias, so the alias in
`context.invoked_function_arn` names the consumer an invocation is for. The handler builds
that consumer's existing application once per process and posts the event to its
pass-through route in process, exactly as the Web Adapter posts it to the image function
today, so the consumers themselves do not change.

An invocation through any other qualifier, the worker's plain `alias_name` included, is
refused with `UnknownWorkerAlias` rather than guessed at, because running a batch through
the wrong consumer's grant and handler would acknowledge records nothing processed.

The one exception is the deploy's invoke smoke, an HTTP API `GET /health` event, which every
alias answers with 200 once its consumer, if it has one, has built and started.
"""

from __future__ import annotations

import asyncio
import importlib
import json
import threading
from contextlib import AsyncExitStack
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Mapping, Optional, Protocol

from app.common.composition.wiring import Domain, configure_logging, configure_tracing

if TYPE_CHECKING:  # pragma: no cover
    from fastapi import FastAPI

WORKER = Domain(name="worker", title="Standupless worker")
"""The worker functions' descriptor: their service name for logs and traces, and no routers."""

WORKER_ROUTES: Mapping[str, str] = {
    "issues-rollup": "app.domains.issues.entrypoint",
    "planning-rollup": "app.domains.planning.consumers.rollup_entrypoint",
    "views-notify": "app.domains.views.consumers.notify_entrypoint",
    "views-search": "app.domains.views.consumers.search_entrypoint",
    "integrations-events": "app.domains.integrations.consumers.events_entrypoint",
    "integrations-dispatch": "app.domains.integrations.consumers.dispatch_entrypoint",
    "integrations-stream": "app.domains.integrations.consumers.stream_entrypoint",
    "integrations-realtime": "app.domains.integrations.consumers.realtime_entrypoint",
    "integrations-email": "app.domains.integrations.consumers.email_entrypoint",
    "integrations-import": "app.domains.integrations.consumers.import_entrypoint",
    "workspaces-export": "app.domains.workspaces.consumers.export_entrypoint",
    "discussion-purge": "app.domains.discussion.consumers.purge_entrypoint",
    "integrations-purge": "app.domains.integrations.consumers.purge_entrypoint",
    "views-purge": "app.domains.views.consumers.purge_entrypoint",
    "planning-purge": "app.domains.planning.consumers.purge_entrypoint",
    "issues-purge": "app.domains.issues.consumers.purge_entrypoint",
    "teams-purge": "app.domains.teams.consumers.purge_entrypoint",
    "teams-escalation": "app.domains.teams.consumers.escalation_entrypoint",
    "workspaces-purge": "app.domains.workspaces.consumers.purge_entrypoint",
    "workspaces-agents": "app.domains.workspaces.agents_entrypoint",
}
"""Worker alias to the entrypoint module whose `build_app` serves that consumer.

One alias per image function the workers replace, named after it without `-consumer`.
`issues-rollup` is the `issues` domain function's own event surface: its two stream
mappings and the cycle close schedule post to the issues application's pass-through route.
The notify digest and the cycle schedule keep targeting the consumer they target today,
through `views-notify` and `planning-rollup`.

`workspaces-agents` and `workspaces-purge` are the two consumers that write the `users`
table. The shared worker role must not hold that write, because the integrations consumers
run as it, so neither alias belongs on the `events` or `jobs` function.
"""


class LambdaContext(Protocol):
    """The part of the Lambda context object the dispatcher reads."""

    @property
    def invoked_function_arn(self) -> str:
        """The ARN the invocation named, qualified by the alias it came through."""
        ...


class UnknownWorkerAlias(LookupError):
    """The invocation came through a qualifier no consumer is routed from."""


class WorkerInvocationFailed(RuntimeError):
    """The consumer answered the event with a non-2xx status, so the whole batch is retried."""


def alias_from_arn(arn: str) -> Optional[str]:
    """The alias qualifying a function ARN, or None for an unqualified or version ARN.

    A qualified ARN is `arn:aws:lambda:<region>:<account>:function:<name>:<qualifier>`. A
    numeric qualifier is a version, which names no consumer.
    """
    parts = arn.split(":")
    if len(parts) != 8 or parts[5] != "function":
        return None
    qualifier = parts[7]
    if not qualifier or qualifier.isdigit() or qualifier == "$LATEST":
        return None
    return qualifier


def _load_app(module: str) -> "FastAPI":
    """Import one consumer's entrypoint module and build its application."""
    build_app: Callable[[], "FastAPI"] = importlib.import_module(module).build_app
    return build_app()


async def _post_event(app: "FastAPI", event: Any) -> Any:
    """Post `event` to the application's pass-through route and return the decoded reply.

    The request carries no `x-amzn-request-context` header, which is what the consumer
    routes read as a pass-through invocation rather than a gateway request.
    """
    from webbpulse.events import events_path

    body = json.dumps(event).encode()
    scope: Dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": events_path(),
        "raw_path": events_path().encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode()),
        ],
        "client": ("127.0.0.1", 0),
        "server": ("127.0.0.1", 8080),
    }
    received = False
    status: List[int] = []
    chunks: List[bytes] = []

    async def receive() -> Dict[str, Any]:
        """Hand over the whole body once, then report the client gone."""
        nonlocal received
        if received:
            return {"type": "http.disconnect"}
        received = True
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message: Mapping[str, Any]) -> None:
        """Collect the status and the body chunks."""
        if message["type"] == "http.response.start":
            status.append(int(message["status"]))
        elif message["type"] == "http.response.body":
            chunks.append(bytes(message.get("body", b"")))

    await app(scope, receive, send)

    code = status[0] if status else 500
    payload = b"".join(chunks)
    if not 200 <= code < 300:
        raise WorkerInvocationFailed(f"The consumer answered {code}: {payload[:500]!r}")
    return json.loads(payload) if payload else None


HEALTH_PATH = "/health"
"""The path of the deploy's invoke smoke, which the worker answers on every alias."""


def is_health_probe(event: Any) -> bool:
    """Whether an event is the deploy's invoke smoke: an HTTP API payload v2 `GET /health`.

    No trigger of the worker sends this shape. Stream, queue and schedule events carry no
    `requestContext`, and WebSocket events carry one without an `http` member.

    Args:
        event: The invocation's event.

    Returns:
        True for an HTTP API v2 GET event whose path is `/health`.
    """
    if not isinstance(event, Mapping) or event.get("version") != "2.0":
        return False
    request_context = event.get("requestContext")
    http = request_context.get("http") if isinstance(request_context, Mapping) else None
    if not isinstance(http, Mapping):
        return False
    return http.get("method") == "GET" and event.get("rawPath") == HEALTH_PATH


class Dispatcher:
    """Routes each invocation to its alias's consumer application, built once per process.

    One event loop lives for the process, so each application's lifespan is entered once,
    when it is first built, and stays open across invocations the way it does under uvicorn.
    """

    def __init__(
        self,
        routes: Mapping[str, str] = WORKER_ROUTES,
        load_app: Callable[[str], "FastAPI"] = _load_app,
    ) -> None:
        """Bind the alias map and the application loader.

        Args:
            routes: Alias to the entrypoint module serving it.
            load_app: Builds the application for one entrypoint module.
        """
        self._routes = dict(routes)
        self._load_app = load_app
        self._apps: Dict[str, "FastAPI"] = {}
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._lifespans = AsyncExitStack()
        self._lock = threading.Lock()
        self._configured = False

    def route(self, context: LambdaContext) -> str:
        """The entrypoint module the invocation's alias is routed to.

        Raises:
            UnknownWorkerAlias: The invocation's qualifier is not a routed alias.
        """
        alias = alias_from_arn(context.invoked_function_arn)
        module = self._routes.get(alias) if alias is not None else None
        if module is None:
            raise UnknownWorkerAlias(
                f"No consumer is routed from {context.invoked_function_arn!r}; "
                f"the worker serves the aliases {sorted(self._routes)}."
            )
        return module

    def __call__(self, event: Any, context: LambdaContext) -> Any:
        """Run one invocation through its alias's consumer and return the consumer's reply.

        The deploy's `/health` invoke smoke is answered by `health` instead.

        Raises:
            UnknownWorkerAlias: The invocation's qualifier is not a routed alias.
            WorkerInvocationFailed: The consumer answered with a non-2xx status.
        """
        if is_health_probe(event):
            return self.health(context)
        module = self.route(context)
        with self._lock:
            app = self._started_app(module)
            return self._event_loop().run_until_complete(_post_event(app, event))

    def health(self, context: LambdaContext) -> Dict[str, Any]:
        """Answer the deploy's `/health` invoke smoke for the alias it came through.

        A routed alias builds and starts its consumer first, so the smoke fails when that
        consumer cannot import or its lifespan cannot start. Any other qualifier, the
        worker's plain alias included, answers once the worker itself has loaded: the probe
        carries no records, so no consumer can acknowledge anything it did not process.

        Args:
            context: The invocation's context, whose ARN names the alias.

        Returns:
            An HTTP API payload v2 response with status 200 and a JSON body naming the alias
            and the consumer module it is routed to, or null for none.
        """
        alias = alias_from_arn(context.invoked_function_arn)
        module = self._routes.get(alias) if alias is not None else None
        if module is not None:
            with self._lock:
                self._started_app(module)
        body = {"status": "healthy", "service": WORKER.title, "alias": alias, "consumer": module}
        return {
            "statusCode": 200,
            "headers": {"content-type": "application/json"},
            "body": json.dumps(body),
            "isBase64Encoded": False,
        }

    def _started_app(self, module: str) -> "FastAPI":
        """The consumer application for `module`, built and started on first use.

        The caller holds the lock.

        Args:
            module: The entrypoint module serving one alias.

        Returns:
            The application, its lifespan entered.
        """
        loop = self._event_loop()
        app = self._apps.get(module)
        if app is None:
            app = self._load_app(module)
            loop.run_until_complete(self._lifespans.enter_async_context(app.router.lifespan_context(app)))
            self._apps[module] = app
        return app

    def _event_loop(self) -> asyncio.AbstractEventLoop:
        """The process's one loop, created with logging and tracing on the first invocation."""
        if self._loop is None:
            if not self._configured:
                configure_logging(WORKER.service_name)
                configure_tracing(WORKER)
                self._configured = True
            self._loop = asyncio.new_event_loop()
        return self._loop


handler = Dispatcher()
"""The worker functions' Lambda handler."""
