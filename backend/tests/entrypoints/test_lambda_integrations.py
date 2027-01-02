"""The integrations function answers Slack from a light process and everything else from the full application.

Slack drops an answer slower than three seconds, so a cold process must not build the
application before it acknowledges an event. Every other request, and the deploy's smoke,
must reach the same application the per-domain entrypoint serves.
"""

from __future__ import annotations

import asyncio
import json
import os
import stat
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator, Mapping

import pytest
from fastapi import FastAPI

from app import lambda_integrations
from app.common.core.config import settings
from app.domains.integrations.ingress_app import Message, Receive, Scope, Send
from app.domains.integrations.slack.ingress import EVENTS_PATH
from app.lambda_integrations import IntegrationsFunction

BACKEND = Path(__file__).resolve().parents[2]

RUN_SH = BACKEND / "run_integrations.sh"

GATEWAY: Mapping[str, str] = {"x-amzn-request-context": "{}"}
"""The header the adapter adds to an invocation."""

HEAVY_PREFIXES = ("fastapi", "starlette", "opentelemetry", "app.domains.integrations.endpoints")
"""Modules whose import is the cold start cost a Slack event must not pay."""

COLD_PROCESS = """
import json, sys
from app.lambda_integrations import IntegrationsFunction
IntegrationsFunction()
print(json.dumps(sorted(sys.modules)))
"""


class Recorder:
    """A full application and a light one that record what reached them."""

    def __init__(self, *, failures: int = 0) -> None:
        """Start with nothing built.

        Args:
            failures: How many builds fail before one succeeds.
        """
        self.failures = failures
        self.builds = 0
        self.events: list[str] = []
        self.function = IntegrationsFunction(light=self._light, load=self._load)

    async def _light(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Answer 204 in place of the Slack ingress."""
        del receive
        self.events.append(f"light {scope['path']}")
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    def _load(self) -> FastAPI:
        """Build a small application whose lifespan is recorded.

        Returns:
            The application.

        Raises:
            RuntimeError: While builds are set to fail.
        """
        self.builds += 1
        if self.builds <= self.failures:
            raise RuntimeError("broken build")

        @asynccontextmanager
        async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
            """Record the start and the stop."""
            self.events.append("started")
            yield
            self.events.append("stopped")

        app = FastAPI(lifespan=lifespan)

        @app.api_route("/{path:path}", methods=["GET", "POST"])
        def serve(path: str) -> dict[str, str]:
            """Answer any path."""
            self.events.append(f"full /{path}")
            return {"path": path}

        return app


async def _request(
    function: IntegrationsFunction, method: str, path: str, headers: Mapping[str, str] | None = None
) -> int:
    """Send one HTTP request through the function.

    Args:
        function: The function under test.
        method: The HTTP method.
        path: The request path.
        headers: The request headers.

    Returns:
        The response status.
    """
    sent: list[Message] = []
    scope: Scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "scheme": "http",
        "method": method,
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "query_string": b"",
        "headers": [(name.encode(), value.encode()) for name, value in (headers or {}).items()],
    }

    async def receive() -> Message:
        """Hand over an empty body."""
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Message) -> None:
        """Record one response message."""
        sent.append(message)

    await function(scope, receive, send)
    return int(next(message["status"] for message in sent if message["type"] == "http.response.start"))


@pytest.fixture
def slack_queue(monkeypatch: pytest.MonkeyPatch) -> None:
    """Configure Slack and its dispatch queue."""
    monkeypatch.setattr(type(settings), "slack_configured", property(lambda _self: True))
    monkeypatch.setattr(settings, "WEBHOOK_DISPATCH_QUEUE_URL", "https://sqs.test/webhook-dispatch")


@pytest.mark.usefixtures("slack_queue")
def test_a_slack_event_never_builds_the_application() -> None:
    """The readiness check and a Slack event are answered by the ingress alone."""
    recorder = Recorder()

    async def run() -> list[int]:
        """Send what a cold process receives when Slack wakes it."""
        return [
            await _request(recorder.function, "GET", "/health"),
            await _request(recorder.function, "POST", EVENTS_PATH, GATEWAY),
        ]

    assert asyncio.run(run()) == [204, 204]
    assert recorder.events == ["light /health", f"light {EVENTS_PATH}"]
    assert recorder.builds == 0


@pytest.mark.usefixtures("slack_queue")
def test_every_other_request_shares_one_started_application() -> None:
    """The application is built and started once, on the first request that needs it."""
    recorder = Recorder()

    async def run() -> list[int]:
        """Send two ordinary requests."""
        return [
            await _request(recorder.function, "POST", "/api/mcp", GATEWAY),
            await _request(recorder.function, "GET", EVENTS_PATH, GATEWAY),
        ]

    assert asyncio.run(run()) == [200, 200]
    assert recorder.builds == 1
    assert recorder.events == ["started", "full /api/mcp", f"full {EVENTS_PATH}"]


def test_the_deploy_smoke_builds_the_application() -> None:
    """A health check that came as an invocation proves the full application starts."""
    recorder = Recorder()

    assert asyncio.run(_request(recorder.function, "GET", "/health", GATEWAY)) == 200
    assert recorder.events == ["started", "full /health"]


@pytest.mark.usefixtures("slack_queue")
def test_a_slack_event_with_no_queue_reaches_the_application(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without a dispatch queue the event runs in the request, which the ingress refuses to do."""
    monkeypatch.setattr(settings, "WEBHOOK_DISPATCH_QUEUE_URL", "")
    recorder = Recorder()

    assert asyncio.run(_request(recorder.function, "POST", EVENTS_PATH, GATEWAY)) == 200
    assert recorder.events == ["started", f"full {EVENTS_PATH}"]


def test_a_failed_build_is_tried_again() -> None:
    """One failed build fails its own request and not the sandbox's later ones."""
    recorder = Recorder(failures=1)

    async def run() -> int:
        """Fail once, then succeed."""
        with pytest.raises(RuntimeError, match="broken build"):
            await _request(recorder.function, "GET", "/api/mcp", GATEWAY)
        return await _request(recorder.function, "GET", "/api/mcp", GATEWAY)

    assert asyncio.run(run()) == 200
    assert recorder.builds == 2


def test_shutdown_stops_the_application() -> None:
    """The application's lifespan ends with the server's."""
    recorder = Recorder()
    sent: list[str] = []

    async def run() -> None:
        """Serve one request, then run uvicorn's lifespan to its end."""
        await _request(recorder.function, "GET", "/api/mcp", GATEWAY)
        messages = iter(("lifespan.startup", "lifespan.shutdown"))

        async def receive() -> Message:
            """Hand over the next lifespan message."""
            return {"type": next(messages)}

        async def send(message: Message) -> None:
            """Record the answer."""
            sent.append(message["type"])

        await recorder.function({"type": "lifespan"}, receive, send)

    asyncio.run(run())

    assert sent == ["lifespan.startup.complete", "lifespan.shutdown.complete"]
    assert recorder.events[-1] == "stopped"


def test_the_loaded_application_serves_the_integrations_routes() -> None:
    """The full application is the one the integrations entrypoint builds."""
    from app.domains.integrations.entrypoint import build_app

    def paths(app: FastAPI) -> set[str]:
        """Every path an application declares."""
        return {path for route in app.routes if (path := getattr(route, "path", None))}

    assert paths(lambda_integrations.load_application()) == paths(build_app())


def test_a_cold_process_imports_none_of_the_heavy_modules() -> None:
    """Starting the function imports neither FastAPI nor OpenTelemetry nor any router."""
    result = subprocess.run(
        [sys.executable, "-c", COLD_PROCESS],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )

    assert result.returncode == 0, result.stderr[-2000:]
    modules: list[str] = json.loads(result.stdout.strip().splitlines()[-1])
    assert [module for module in modules if module.startswith(HEAVY_PREFIXES)] == []


def test_the_start_script_is_executable_and_runs_this_entrypoint() -> None:
    """The Web Adapter execs the script, so it must be mode 0755 and start this module."""
    assert stat.S_IMODE(os.stat(RUN_SH).st_mode) == 0o755
    script = RUN_SH.read_text()
    assert script.startswith("#!/bin/sh\n")
    assert "exec python3 -m app.lambda_integrations" in script
    assert "AWS_LWA_PORT" in script
