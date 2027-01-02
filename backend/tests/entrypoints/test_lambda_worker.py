"""The worker handler routes each invocation by its alias, and refuses any other qualifier.

The worker functions replace one image function per consumer, so a consumer missing from
the alias map would silently stop being served at cutover, and an invocation routed to the
wrong consumer would acknowledge records nothing processed.
"""

from __future__ import annotations

import importlib.util
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, AsyncIterator, List, Mapping

import pytest
from fastapi import FastAPI
from webbpulse.events import register_stream_consumer

from app import lambda_worker
from app.common.agent_updates import INVALID_INVOCATION
from app.lambda_worker import (
    Dispatcher,
    UnknownWorkerAlias,
    WorkerInvocationFailed,
    alias_from_arn,
    is_health_probe,
)

APP_ROOT = Path(__file__).resolve().parents[2] / "app"
FUNCTION = "arn:aws:lambda:us-west-2:212598081999:function:standupless-staging-events"

STANDALONE_CONSUMERS = frozenset({"app.domains.discussion.consumers.sweep_entrypoint"})
"""Consumers deployed as a function of their own, outside the shared worker and its role."""


def _health_event(method: str = "GET", path: str = "/health") -> dict[str, Any]:
    """The HTTP API payload v2 event the deploy's invoke smoke sends."""
    return {
        "version": "2.0",
        "routeKey": "$default",
        "rawPath": path,
        "rawQueryString": "",
        "headers": {"user-agent": "webbpulse-lambda-api-deploy-smoke"},
        "requestContext": {"http": {"method": method, "path": path}, "requestId": "smoke"},
        "isBase64Encoded": False,
    }


@dataclass
class Context:
    """A Lambda context carrying only the invoked ARN."""

    invoked_function_arn: str


def _recording_app(seen: List[Any], name: str, started: List[str]) -> FastAPI:
    """A consumer application that records each record it handles and fails none."""

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        """Record that the lifespan ran."""
        started.append(name)
        yield

    app = FastAPI(lifespan=lifespan)

    def consume(record: Mapping[str, Any]) -> None:
        """Record which consumer saw the record."""
        seen.append((name, record["eventID"]))

    from fastapi import APIRouter

    router = APIRouter()
    register_stream_consumer(router, consume)
    app.include_router(router)
    return app


def _failing_app() -> FastAPI:
    """A consumer application whose events route answers 500."""
    from fastapi.responses import JSONResponse

    app = FastAPI()

    @app.post("/events")
    def boom() -> JSONResponse:  # pyright: ignore[reportUnusedFunction]
        """Fail the whole batch."""
        return JSONResponse({"detail": "down"}, status_code=500)

    return app


@pytest.mark.parametrize(
    ("arn", "alias"),
    [
        (f"{FUNCTION}:views-notify", "views-notify"),
        (f"{FUNCTION}:live", "live"),
        (FUNCTION, None),
        (f"{FUNCTION}:7", None),
        (f"{FUNCTION}:$LATEST", None),
        ("not-an-arn", None),
    ],
)
def test_the_alias_is_read_from_the_qualified_arn(arn: str, alias: str | None) -> None:
    """Only an alias qualifier names a consumer; a version or no qualifier names none."""
    assert alias_from_arn(arn) == alias


def test_an_invocation_runs_through_its_alias_consumer_only() -> None:
    """Two aliases on one worker reach two different consumers, each built once."""
    seen: List[Any] = []
    started: List[str] = []
    built: List[str] = []

    def load(module: str) -> FastAPI:
        """Build a recording app named after the module."""
        built.append(module)
        return _recording_app(seen, module, started)

    dispatch = Dispatcher({"a": "consumer.a", "b": "consumer.b"}, load)
    batch = {"Records": [{"eventID": "1"}, {"eventID": "2"}]}

    assert dispatch(batch, Context(f"{FUNCTION}:a")) == {"batchItemFailures": []}
    assert dispatch(batch, Context(f"{FUNCTION}:b")) == {"batchItemFailures": []}
    assert dispatch({"Records": [{"eventID": "3"}]}, Context(f"{FUNCTION}:a")) == {"batchItemFailures": []}

    assert seen == [
        ("consumer.a", "1"),
        ("consumer.a", "2"),
        ("consumer.b", "1"),
        ("consumer.b", "2"),
        ("consumer.a", "3"),
    ]
    assert built == ["consumer.a", "consumer.b"]
    assert started == ["consumer.a", "consumer.b"]


@pytest.mark.parametrize("qualifier", [":live", "", ":3", ":unknown"])
def test_an_unrouted_qualifier_is_refused_before_any_consumer_is_built(qualifier: str) -> None:
    """The plain alias, a version, an unqualified ARN and a stray alias all raise."""
    built: List[str] = []

    def load(module: str) -> FastAPI:
        """Record a build that must not happen."""
        built.append(module)
        return FastAPI()

    dispatch = Dispatcher({"a": "consumer.a"}, load)
    with pytest.raises(UnknownWorkerAlias):
        dispatch({"Records": []}, Context(f"{FUNCTION}{qualifier}"))
    assert built == []


def test_a_consumer_error_fails_the_invocation() -> None:
    """A non-2xx answer raises, so the event source retries the batch instead of dropping it."""
    dispatch = Dispatcher({"a": "consumer.a"}, lambda _module: _failing_app())
    with pytest.raises(WorkerInvocationFailed):
        dispatch({"Records": [{"eventID": "1"}]}, Context(f"{FUNCTION}:a"))


def test_every_consumer_entrypoint_has_an_alias() -> None:
    """Each image consumer function the workers replace is reachable through one alias."""
    on_disk = {
        ".".join(path.relative_to(APP_ROOT.parent).with_suffix("").parts)
        for path in APP_ROOT.glob("domains/*/consumers/*_entrypoint.py")
    }
    routed = set(lambda_worker.WORKER_ROUTES.values())
    outside_consumers = {"app.domains.issues.entrypoint", "app.domains.workspaces.agents_entrypoint"}
    assert STANDALONE_CONSUMERS <= on_disk
    assert (on_disk - STANDALONE_CONSUMERS) | outside_consumers == routed
    assert len(routed) == len(lambda_worker.WORKER_ROUTES)


@pytest.mark.parametrize("module", sorted(STANDALONE_CONSUMERS))
def test_a_standalone_consumer_is_never_routed_to_the_worker(module: str) -> None:
    """The worker's role can delete attachment objects, which the upload sweep must not be able to do."""
    assert module not in lambda_worker.WORKER_ROUTES.values()


@pytest.mark.parametrize("module", sorted(lambda_worker.WORKER_ROUTES.values()))
def test_every_routed_module_exists(module: str) -> None:
    """A typo in the map would only surface on the first invocation in AWS."""
    assert importlib.util.find_spec(module) is not None


def test_every_alias_is_a_valid_lambda_alias_name() -> None:
    """Lambda alias names are letters, digits, hyphens and underscores, and not all digits."""
    import re

    for alias in lambda_worker.WORKER_ROUTES:
        assert re.fullmatch(r"(?!^[0-9]+$)[a-zA-Z0-9-_]{1,128}", alias), alias


@pytest.mark.parametrize("alias", ["views-search", "teams-purge", "issues-rollup"])
def test_a_real_consumer_answers_an_empty_batch(alias: str) -> None:
    """The real entrypoints build, start and answer through the dispatcher."""
    dispatch = Dispatcher()
    assert dispatch({"Records": []}, Context(f"{FUNCTION}:{alias}")) == {"batchItemFailures": []}


def test_the_agents_alias_returns_the_consumers_reply() -> None:
    """The synchronous agents invocation gets the consumer's own reply back, not a batch answer."""
    dispatch = Dispatcher()

    reply = dispatch({"unexpected": True}, Context(f"{FUNCTION}:workspaces-agents"))

    assert reply == {"status": 400, "agent": None, "detail": INVALID_INVOCATION}


@pytest.mark.parametrize(
    ("event", "probe"),
    [
        (_health_event(), True),
        (_health_event(method="POST"), False),
        (_health_event(path="/events"), False),
        ({"Records": [{"eventID": "1"}]}, False),
        ({"requestContext": {"eventType": "MESSAGE", "routeKey": "$default"}, "body": "{}"}, False),
        ({**_health_event(), "version": "1.0"}, False),
        ([], False),
    ],
)
def test_only_the_http_get_health_event_is_a_probe(event: Any, probe: bool) -> None:
    """Stream, queue, schedule and WebSocket events never look like the smoke."""
    assert is_health_probe(event) is probe


def test_a_health_probe_on_a_routed_alias_starts_its_consumer_and_answers_200() -> None:
    """The smoke proves the alias's consumer imports and starts, and handles no records."""
    import json

    seen: List[Any] = []
    started: List[str] = []
    dispatch = Dispatcher({"a": "consumer.a"}, lambda module: _recording_app(seen, module, started))

    answer = dispatch(_health_event(), Context(f"{FUNCTION}:a"))

    assert answer["statusCode"] == 200
    assert json.loads(answer["body"]) == {
        "status": "healthy",
        "service": "Standupless worker",
        "alias": "a",
        "consumer": "consumer.a",
    }
    assert started == ["consumer.a"]
    assert seen == []


@pytest.mark.parametrize(("qualifier", "alias"), [(":live", "live"), ("", None), (":3", None)])
def test_a_health_probe_on_an_unrouted_qualifier_answers_200_without_a_consumer(
    qualifier: str, alias: str | None
) -> None:
    """The worker's plain alias is a deploy target too, so the smoke reaches it."""
    import json

    built: List[str] = []

    def load(module: str) -> FastAPI:
        """Record a build that must not happen."""
        built.append(module)
        return FastAPI()

    answer = Dispatcher({"a": "consumer.a"}, load)(_health_event(), Context(f"{FUNCTION}{qualifier}"))

    assert answer["statusCode"] == 200
    assert json.loads(answer["body"])["alias"] == alias
    assert json.loads(answer["body"])["consumer"] is None
    assert built == []


def test_a_health_probe_fails_when_the_consumer_cannot_start() -> None:
    """A consumer that cannot build fails the smoke instead of answering 200."""

    def load(_module: str) -> FastAPI:
        """Fail like a broken import."""
        raise ImportError("broken consumer")

    with pytest.raises(ImportError):
        Dispatcher({"a": "consumer.a"}, load)(_health_event(), Context(f"{FUNCTION}:a"))


@pytest.mark.parametrize("alias", ["views-search", "integrations-import"])
def test_a_real_consumer_answers_the_health_probe(alias: str) -> None:
    """The real entrypoints build and start through the smoke path."""
    assert Dispatcher()(_health_event(), Context(f"{FUNCTION}:{alias}"))["statusCode"] == 200
