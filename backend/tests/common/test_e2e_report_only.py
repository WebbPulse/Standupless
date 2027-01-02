"""Unit tests for the two staging tests that may fail without failing the run."""

from __future__ import annotations

import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

import pytest

E2E = Path(__file__).resolve().parents[2] / "e2e"

INTAKE = "test_a_real_email_files_an_issue"
INVITE = "test_an_invited_person_joins_the_workspace"
PASSING = f"def {INTAKE}(): pass\ndef {INVITE}(): pass\n"


@dataclass(frozen=True)
class _Run:
    """What one small suite did."""

    code: int
    output: str
    summary: str
    results: dict[str, str]


def _run(tmp_path: Path, listed: str, others: str = "def test_other(): pass\n", *args: str) -> _Run:
    """Run a small suite, laid out like the real one, with the real plugin loaded.

    Args:
        tmp_path: The directory the suite is written to.
        listed: The source of `e2e/test_email_intake.py`.
        others: The source of a module of ordinary tests.
        args: More pytest arguments.

    Returns:
        The exit code, output, job summary and each test's JUnit result.
    """
    suite = tmp_path / "e2e"
    suite.mkdir()
    (tmp_path / "pytest.ini").write_text("[pytest]\n")
    (suite / "conftest.py").write_text('pytest_plugins = ["report_only"]\n')
    (suite / "test_email_intake.py").write_text(listed)
    (suite / "test_other.py").write_text(others)
    summary, junit = tmp_path / "summary", tmp_path / "junit.xml"
    environment = {
        "PATH": os.environ["PATH"],
        "PYTHONPATH": str(E2E),
        "GITHUB_STEP_SUMMARY": str(summary),
        "E2E_ENVIRONMENT": "staging",
    }
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "e2e", "--tb=short", f"--junitxml={junit}", *args],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    results: dict[str, str] = {}
    if junit.exists():
        for case in ET.parse(junit).iter("testcase"):
            tags = {child.tag for child in case} & {"failure", "error", "skipped"}
            results[str(case.get("name"))] = ",".join(sorted(tags)) or "passed"
    return _Run(done.returncode, done.stdout + done.stderr, summary.read_text() if summary.exists() else "", results)


FAILING = (
    "import pytest\n"
    f"def {INTAKE}(record_property):\n"
    "    record_property('broken_step', 'no issue filed in time: nothing arrived')\n"
    "    pytest.fail('no issue filed in time: nothing arrived', pytrace=False)\n"
    f"def {INVITE}(): raise RuntimeError('private text')\n"
)


@pytest.mark.parametrize("workers", [(), ("-n", "2")], ids=["serial", "xdist"])
def test_a_listed_failure_is_reported_and_does_not_fail_the_run(tmp_path: Path, workers: tuple[str, ...]) -> None:
    """Both listed tests fail, every result says so, and the run still exits 0."""
    run = _run(tmp_path, FAILING, "def test_other(): pass\n", *workers)

    assert run.code == 0, run.output
    assert run.results == {INTAKE: "failure", INVITE: "failure", "test_other": "passed"}
    assert f"| `{INTAKE}` | FAIL | no issue filed in time: nothing arrived |" in run.summary
    assert f"| `{INVITE}` | FAIL | failed outside a named step, in call |" in run.summary
    assert "private text" not in run.summary
    assert run.summary.count("### Report-only tests") == 1
    assert "2 failed, 1 passed" in run.output


@pytest.mark.parametrize("workers", [(), ("-n", "2")], ids=["serial", "xdist"])
def test_an_ordinary_failure_still_fails_the_run(tmp_path: Path, workers: tuple[str, ...]) -> None:
    """An ordinary failure exits 1 even beside excused ones."""
    run = _run(tmp_path, FAILING, "def test_other(): assert False\n", *workers)

    assert run.code == 1, run.output
    assert run.results["test_other"] == "failure"


def test_an_unlisted_test_in_the_same_module_still_fails_the_run(tmp_path: Path) -> None:
    """Only the exact names are excused, not their module or a name that starts the same."""
    run = _run(tmp_path, f"{PASSING}def {INTAKE}_twice(): assert False\n")

    assert run.code == 1, run.output


def test_an_ordinary_setup_error_still_fails_the_run(tmp_path: Path) -> None:
    """A fixture error in an ordinary test exits 1."""
    others = "import pytest\n@pytest.fixture\ndef broken(): raise RuntimeError\ndef test_other(broken): pass\n"
    run = _run(tmp_path, PASSING, others)

    assert run.code == 1, run.output


def test_a_listed_setup_error_does_not_fail_the_run(tmp_path: Path) -> None:
    """A listed test that cannot start is reported as failed in setup and exits 0."""
    listed = (
        "import pytest\n@pytest.fixture\ndef broken(): raise RuntimeError('private text')\n"
        f"def {INTAKE}(broken): pass\ndef {INVITE}(): pass\n"
    )
    run = _run(tmp_path, listed)

    assert run.code == 0, run.output
    assert run.results[INTAKE] == "error"
    assert f"| `{INTAKE}` | FAIL | failed outside a named step, in setup |" in run.summary
    assert f"| `{INVITE}` | PASS |  |" in run.summary


def test_a_shared_teardown_error_after_a_listed_test_still_fails_the_run(tmp_path: Path) -> None:
    """A teardown error can belong to a fixture other tests share, so it is never excused."""
    listed = (
        "import pytest\n@pytest.fixture\ndef shared():\n    yield\n    raise RuntimeError\n"
        f"def {INTAKE}(shared): pass\ndef {INVITE}(): pass\n"
    )
    run = _run(tmp_path, listed)

    assert run.code == 1, run.output
    assert f"| `{INTAKE}` | FAIL | failed outside a named step, in teardown |" in run.summary


def test_a_skipped_or_missing_test_reads_as_not_run(tmp_path: Path) -> None:
    """Neither a skip nor an absent test can be taken for a pass."""
    run = _run(tmp_path, f"import pytest\ndef {INTAKE}(): pytest.skip('no')\n")

    assert run.code == 0, run.output
    assert f"| `{INTAKE}` | NOT RUN | skipped |" in run.summary
    assert f"| `{INVITE}` | NOT RUN | no result |" in run.summary


def test_the_listed_names_are_the_tests_that_exist() -> None:
    """Both listed tests are defined in the real module, so neither entry is stale."""
    source = (E2E / "test_email_intake.py").read_text(encoding="utf-8")

    assert f"def {INTAKE}(" in source
    assert f"def {INVITE}(" in source
