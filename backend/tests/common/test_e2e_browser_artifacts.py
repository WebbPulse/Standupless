"""The e2e suite must not leave gate cookies in the directory CI uploads publicly.

The shared e2e workflow uploads `e2e-browser-artifacts` from a public repository, and a
Playwright trace records the signed staging gate cookies. These tests run the real
`e2e/conftest.py` and the plugin's real `context` fixture over a fake browser in a
subprocess, then look at what a failing case left behind.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[2]
E2E_DIR = BACKEND_DIR / "e2e"
UPLOADED_DIR_NAME = "e2e-browser-artifacts"
COOKIE_VALUE = "signed-gate-cookie-value"

PROBE = f'''
"""A failing case on the plugin's `context`, over a fake browser."""

import json
import zipfile
from pathlib import Path

import pytest


class Tracing:
    """Tracing that writes a gate cookie into every trace it saves."""

    def start(self, **options: bool) -> None:
        """Accept the plugin's tracing options."""

    def stop(self, path: str | None = None) -> None:
        """Write a trace holding the cookie when given a path."""
        if path is not None:
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("trace.network", json.dumps(dict(cookie="{COOKIE_VALUE}")))


class Context:
    """A browser context with no open page."""

    pages: tuple[object, ...] = ()

    def __init__(self) -> None:
        """Attach the fake tracing."""
        self.tracing = Tracing()

    def add_cookies(self, cookies: list[dict[str, object]]) -> None:
        """Accept the gate cookies."""

    def cookies(self) -> list[dict[str, object]]:
        """Hold no cookie of its own."""
        return []

    def close(self) -> None:
        """Close nothing."""


class Browser:
    """A browser that opens fake contexts."""

    def new_context(self, **options: object) -> Context:
        """Open a fake context."""
        return Context()


class Cookies:
    """Stand-in for the minted gate cookies."""

    policy = signature = key_pair_id = "{COOKIE_VALUE}"

    def as_playwright_cookies(self) -> list[dict[str, object]]:
        """Return no cookies, since the fake context ignores them."""
        return []


@pytest.fixture(scope="session")
def browser() -> Browser:
    """Replace the plugin's real browser."""
    return Browser()


@pytest.fixture(scope="session")
def gate_cookies() -> Cookies:
    """Replace the cookies minted from AWS."""
    return Cookies()


def test_failing_case(context: Context) -> None:
    """Fail, so the plugin keeps the trace."""
    raise AssertionError("deliberate failure")


def test_published_dir(published_artifacts_dir: Path) -> None:
    """Sanitized files still go where CI uploads from."""
    assert published_artifacts_dir.resolve() == Path("{UPLOADED_DIR_NAME}").resolve()
'''
"""A failing case on the plugin's `context`, and the directory sanitized files go to."""


@pytest.fixture
def probe_run(tmp_path: Path) -> tuple[Path, str]:
    """Run the probe beside a copy of the real conftest, as CI runs the suite.

    Args:
        tmp_path: The test's temporary directory.

    Returns:
        The probe's working directory and the run's output.
    """
    suite = tmp_path / "backend"
    suite.mkdir()
    for name in ("conftest.py", "route_coverage_allowlist.py", "pytest.ini"):
        shutil.copy(E2E_DIR / name, suite / name)
    (suite / "test_probe.py").write_text(PROBE, encoding="utf-8")
    environment = {name: value for name, value in os.environ.items() if not name.startswith(("E2E_", "PYTEST_"))}
    environment["E2E_READ_ONLY"] = "true"
    environment["PYTHONPATH"] = os.pathsep.join((str(suite), str(BACKEND_DIR)))
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "test_probe.py",
            "-p",
            "no:cacheprovider",
            f"--basetemp={tmp_path / 'private'}",
        ],
        capture_output=True,
        text=True,
        cwd=suite,
        env=environment,
        check=False,
    )
    return suite, completed.stdout + completed.stderr


def test_a_failing_case_leaves_its_trace_outside_the_uploaded_directory(probe_run: tuple[Path, str]) -> None:
    """The trace is still written for a local reader, but not where CI uploads from.

    Args:
        probe_run: The probe's working directory and output.
    """
    suite, output = probe_run
    assert "1 failed, 1 passed" in output, output
    traces = list(suite.parent.rglob("*-trace.zip"))
    assert len(traces) == 1, output
    assert not traces[0].is_relative_to(suite), traces
    assert list((suite / UPLOADED_DIR_NAME).rglob("*")) == []
