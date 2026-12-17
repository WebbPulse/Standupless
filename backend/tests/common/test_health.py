"""`/health` reports the deployed commit when the deploy recorded one (STUP-1133, PLAT-737)."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.composition.wiring import OPENAPI_VERSION, add_root_routes
from app.common.core.health import DEPLOY_COMMIT_ENV, deployed_commit, health_body

SHA = "0123456789abcdef0123456789abcdef01234567"
"""A well-formed full commit sha."""


def test_the_body_names_the_commit_the_deploy_recorded() -> None:
    """A full sha in the environment is reported as `commit`."""
    assert health_body({DEPLOY_COMMIT_ENV: SHA}) == {
        "status": "healthy",
        "service": "Standupless API",
        "version": OPENAPI_VERSION,
        "commit": SHA,
    }


@pytest.mark.parametrize("value", ["", "   ", "abc123", SHA + "0", "g" * 40, "not a sha"])
def test_an_unset_or_malformed_commit_is_left_out(value: str) -> None:
    """Nothing, a short sha or a non-hex value leaves the field out rather than reporting it wrong.

    Args:
        value: What the deploy variable holds.
    """
    assert "commit" not in health_body({DEPLOY_COMMIT_ENV: value})
    assert deployed_commit({DEPLOY_COMMIT_ENV: value}) is None


def test_an_absent_variable_leaves_the_commit_out() -> None:
    """With no variable at all the body is the plain liveness answer."""
    assert health_body({}) == {"status": "healthy", "service": "Standupless API", "version": OPENAPI_VERSION}


def test_an_uppercase_sha_is_reported_lowercase() -> None:
    """The sha is normalized, so it compares equal to the one GitHub reports."""
    assert deployed_commit({DEPLOY_COMMIT_ENV: SHA.upper()}) == SHA


def test_the_application_route_reads_the_process_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """The full application's `/health` reports the commit set on the function.

    Args:
        monkeypatch: Sets the deploy variable for this case.
    """
    app = FastAPI()
    add_root_routes(app)
    client = TestClient(app)

    monkeypatch.delenv(DEPLOY_COMMIT_ENV, raising=False)
    assert "commit" not in client.get("/health").json()

    monkeypatch.setenv(DEPLOY_COMMIT_ENV, SHA)
    assert client.get("/health").json()["commit"] == SHA
