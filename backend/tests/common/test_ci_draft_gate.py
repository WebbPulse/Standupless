"""CI may leave the tests out on a draft only, and a draft can never pass the gate.

`run-tests` switches the test jobs of a shared workflow off. Set to false on a
ready pull request it would leave the required check green with no test run, so
the only value allowed is the draft expression, and `all-checks-passed` must
fail on a draft before it reads any other job.

It also holds the rule for the browsers the local end-to-end suite must have.

The `frontend-paths` job runs this file too. It does not read `run-tests`, so
switching the backend tests off cannot switch this guard off with them.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

WORKFLOW = Path(__file__).resolve().parents[3] / ".github" / "workflows" / "ci.yml"

RUN_TESTS = "${{ !github.event.pull_request.draft }}"

DRAFT = "${{ github.event.pull_request.draft }}"

TEST_COMMAND = re.compile(r"\$\{\{ !github\.event\.pull_request\.draft && '[^']+' \|\| '' \}\}")

GUARD_JOB = "frontend-paths"


@pytest.fixture(scope="module")
def jobs() -> dict[str, dict[str, Any]]:
    """Read the jobs of the CI workflow.

    Returns:
        Each job by its id.
    """
    document = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    return document["jobs"]


@pytest.mark.parametrize("job", ["backend", "cli"])
def test_python_tests_are_left_out_on_a_draft_only(jobs: dict[str, dict[str, Any]], job: str) -> None:
    """The Python suites take exactly the draft expression."""
    assert jobs[job]["with"]["run-tests"] == RUN_TESTS


def test_every_other_job_runs_its_tests(jobs: dict[str, dict[str, Any]]) -> None:
    """Any other `run-tests` input is plain true, so its tests run on a draft as well."""
    values = {
        name: job["with"]["run-tests"]
        for name, job in jobs.items()
        if name not in {"backend", "cli"} and "run-tests" in job.get("with", {})
    }
    assert values == dict.fromkeys(values, True)


def test_frontend_tests_are_left_out_on_a_draft_only(jobs: dict[str, dict[str, Any]]) -> None:
    """The frontend suite is a command on a ready pull request and empty on a draft."""
    assert TEST_COMMAND.fullmatch(jobs["frontend"]["with"]["test-command"])


def test_the_gate_always_runs_and_first_fails_a_draft(jobs: dict[str, dict[str, Any]]) -> None:
    """The gate cannot be skipped, and its first step exits with an error on a draft."""
    gate = jobs["all-checks-passed"]
    first = gate["steps"][0]
    assert gate["if"] == "always()"
    assert "continue-on-error" not in gate
    assert first["if"] == DRAFT
    assert "continue-on-error" not in first
    result = subprocess.run(["bash", "-e", "-c", first["run"]], capture_output=True, text=True, check=False)
    assert result.returncode == 1
    assert "::error::" in result.stdout


def test_the_guard_runs_outside_the_suites_it_guards(jobs: dict[str, dict[str, Any]]) -> None:
    """A job the gate needs, with no draft condition, runs this file."""
    guard = jobs[GUARD_JOB]
    commands = [step.get("run", "") for step in guard["steps"]]
    assert any(f"tests/common/{Path(__file__).name}" in command for command in commands)
    assert guard["if"] == "needs.changes.outputs.frontend_paths == 'true'"
    assert GUARD_JOB in jobs["all-checks-passed"]["needs"]


def test_the_local_suite_requires_webkit(jobs: dict[str, dict[str, Any]]) -> None:
    """The shared workflow installs WebKit and fails without it, so the WebKit tests cannot skip unnoticed."""
    options = jobs["e2e-local"]["with"]
    assert options["extra-browsers"] == "webkit"
    assert "playwright install" not in options["install-command"]
