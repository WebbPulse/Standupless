"""`/health` reports the deployed commit the deploy baked in (STUP-1133, PLAT-737)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.composition.wiring import OPENAPI_VERSION, add_root_routes
from app.common.core.health import DEPLOY_COMMIT_ENV, DEPLOY_COMMIT_FILE, TASK_ROOT_ENV, health_body

SHA = "0123456789abcdef0123456789abcdef01234567"
"""A well-formed full commit sha."""

OTHER_SHA = "fedcba9876543210fedcba9876543210fedcba98"
"""A second well-formed sha, for the file when the variable also holds one."""

MALFORMED = ["", "   ", "abc123", SHA + "0", "g" * 40, "not a sha"]
"""Values that are not a full commit sha."""


def _package(tmp_path: Path, content: str) -> dict[str, str]:
    """A package root holding a commit file, and the environment that names it.

    Args:
        tmp_path: Where to make the package root.
        content: What the commit file holds.

    Returns:
        An environment whose `LAMBDA_TASK_ROOT` is the package root.
    """
    (tmp_path / DEPLOY_COMMIT_FILE).write_text(content, encoding="utf-8")
    return {TASK_ROOT_ENV: str(tmp_path)}


def test_the_body_names_the_commit_the_image_deploy_set() -> None:
    """A full sha in the variable is reported as `commit`."""
    assert health_body({DEPLOY_COMMIT_ENV: SHA}) == {
        "status": "healthy",
        "service": "Standupless API",
        "version": OPENAPI_VERSION,
        "commit": SHA,
    }


def test_the_body_names_the_commit_the_zip_deploy_wrote(tmp_path: Path) -> None:
    """With no variable, the sha in the package root's file is reported, newline and all.

    Args:
        tmp_path: The package root.
    """
    assert health_body(_package(tmp_path, f"{SHA}\n"))["commit"] == SHA


def test_the_variable_wins_over_the_file(tmp_path: Path) -> None:
    """Both present, the variable is the one reported.

    Args:
        tmp_path: The package root.
    """
    environ = {**_package(tmp_path, OTHER_SHA), DEPLOY_COMMIT_ENV: SHA}
    assert health_body(environ)["commit"] == SHA


def test_a_malformed_variable_falls_back_to_the_file(tmp_path: Path) -> None:
    """A variable that is not a full sha does not hide a good file.

    Args:
        tmp_path: The package root.
    """
    environ = {**_package(tmp_path, OTHER_SHA), DEPLOY_COMMIT_ENV: "abc123"}
    assert health_body(environ)["commit"] == OTHER_SHA


@pytest.mark.parametrize("value", MALFORMED)
def test_a_malformed_commit_is_null(tmp_path: Path, value: str) -> None:
    """A short, padded-out or non-hex value in either source reports null rather than a wrong sha.

    Args:
        tmp_path: The package root.
        value: What both sources hold.
    """
    environ = {**_package(tmp_path, value), DEPLOY_COMMIT_ENV: value}
    assert health_body(environ)["commit"] is None


def test_no_source_reports_null(tmp_path: Path) -> None:
    """No variable and a package root with no commit file reports null.

    Args:
        tmp_path: An empty package root.
    """
    assert health_body({TASK_ROOT_ENV: str(tmp_path)})["commit"] is None
    assert health_body({})["commit"] is None


def test_an_uppercase_sha_is_reported_lowercase() -> None:
    """The sha is normalized, so it compares equal to the one GitHub reports."""
    assert health_body({DEPLOY_COMMIT_ENV: SHA.upper()})["commit"] == SHA


def test_the_application_route_reads_the_process_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """The full application's `/health` reports the commit set on the function, and null without it.

    Args:
        monkeypatch: Sets the deploy variable for this case.
    """
    app = FastAPI()
    add_root_routes(app)
    client = TestClient(app)

    monkeypatch.delenv(DEPLOY_COMMIT_ENV, raising=False)
    monkeypatch.delenv(TASK_ROOT_ENV, raising=False)
    assert client.get("/health").json()["commit"] is None

    monkeypatch.setenv(DEPLOY_COMMIT_ENV, SHA)
    assert client.get("/health").json()["commit"] == SHA
