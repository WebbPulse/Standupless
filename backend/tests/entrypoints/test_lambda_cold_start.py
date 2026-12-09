"""Cold start hygiene for the zip-packaged API and worker functions.

Importing a Lambda handler module runs inside the init phase of every cold start, so
it must reach no AWS service and open no socket. And because Lambda freezes the
sandbox as soon as an invocation answers, each request must flush its trace before
it does.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import List

import pytest
from fastapi.testclient import TestClient

from app import lambda_api, lambda_worker
from app.lambda_worker import Dispatcher

BACKEND = Path(__file__).resolve().parents[2]
FUNCTION = "arn:aws:lambda:us-west-2:123456789012:function:standupless-staging-worker"

PROBE = """
import importlib, json, socket, sys
import botocore.client

calls = []

def refuse_connect(self, address):
    calls.append(f"socket {address!r}")
    raise OSError("network refused at import")

def refuse_api_call(self, operation_name, api_params):
    calls.append(f"{self.meta.service_model.service_name}.{operation_name}")
    raise RuntimeError("AWS refused at import")

socket.socket.connect = refuse_connect
botocore.client.BaseClient._make_api_call = refuse_api_call

for module in sys.argv[1:]:
    importlib.import_module(module)

print(json.dumps(calls))
"""


def _handler_modules() -> List[str]:
    """Every module a cold start imports: both handlers and each routed consumer.

    Returns:
        The module names, API and worker handlers first.
    """
    return ["app.lambda_api", "app.lambda_worker", *sorted(set(lambda_worker.WORKER_ROUTES.values()))]


def test_importing_the_handlers_calls_no_aws_service_and_opens_no_socket() -> None:
    """Every handler module imports with AWS and the network refused, and asks for neither."""
    result = subprocess.run(
        [sys.executable, "-c", PROBE, *_handler_modules()],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )

    assert result.returncode == 0, result.stderr[-2000:]
    assert json.loads(result.stdout.strip().splitlines()[-1]) == []


def test_building_the_api_app_leaves_the_stripe_sdk_unimported() -> None:
    """The Stripe SDK loads on a route's first Stripe call, never during the cold start."""
    program = "import sys, app.lambda_api as api; api.build_app(); print('stripe' in sys.modules)"
    result = subprocess.run(
        [sys.executable, "-c", program],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )

    assert result.returncode == 0, result.stderr[-2000:]
    assert result.stdout.strip().splitlines()[-1] == "False"


@pytest.fixture
def flushes(monkeypatch: pytest.MonkeyPatch) -> List[int]:
    """Run as a traced Lambda function and record each end-of-request trace flush.

    Args:
        monkeypatch: pytest's environment and attribute patcher.

    Returns:
        The timeout of every flush, in order.
    """
    import webbpulse.otel

    seen: List[int] = []
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "standupless-staging-api")
    monkeypatch.delenv("WEBBPULSE_OTEL_DISABLED", raising=False)
    monkeypatch.delenv("OTEL_SDK_DISABLED", raising=False)
    monkeypatch.setattr(webbpulse.otel, "flush_tracing", seen.append)
    return seen


def test_each_api_request_flushes_its_trace_before_answering(flushes: List[int]) -> None:
    """The API app flushes once per request, so a frozen sandbox loses no spans."""
    with TestClient(lambda_api.build_app()) as client:
        assert client.get("/").status_code == 200
        assert len(flushes) == 1
        assert client.get("/").status_code == 200

    assert len(flushes) == 2


def test_each_worker_invocation_flushes_its_trace_before_answering(flushes: List[int]) -> None:
    """A worker invocation flushes once, through the consumer app it was routed to."""
    dispatch = Dispatcher()

    assert dispatch({"Records": []}, _context("views-search")) == {"batchItemFailures": []}
    assert len(flushes) == 1


class _Context:
    """The one attribute of a Lambda context the dispatcher reads."""

    def __init__(self, invoked_function_arn: str) -> None:
        """Hold the qualified ARN of the invocation.

        Args:
            invoked_function_arn: the ARN the function was invoked through.
        """
        self.invoked_function_arn = invoked_function_arn


def _context(alias: str) -> _Context:
    """A context for an invocation through one worker alias.

    Args:
        alias: the alias the event source mapping invokes.

    Returns:
        The context.
    """
    return _Context(f"{FUNCTION}:{alias}")
