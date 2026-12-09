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
from app.lambda_worker import Dispatcher, UnknownWorkerAlias, WorkerInvocationFailed, alias_from_arn

APP_ROOT = Path(__file__).resolve().parents[2] / "app"
FUNCTION = "arn:aws:lambda:us-west-2:212598081999:function:standupless-staging-events"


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
    assert on_disk | {"app.domains.issues.entrypoint"} == routed
    assert len(routed) == len(lambda_worker.WORKER_ROUTES)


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
