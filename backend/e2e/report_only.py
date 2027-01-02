"""Lets the named tests fail without failing the run, while still reporting the failure.

A test that depends on real staging mail cannot be run by a pull request, so its first
run is a release suite. `REPORT_ONLY` names the tests in that position. Their failures
stay failures in the terminal and in the JUnit file, and only pytest's count of failed
tests, which decides the exit status, leaves them out.

Membership is by exact node id, so renaming or moving a test makes it blocking again and
no marker or pattern can pull another test in. Only the setup and call phases are left
out. A fixture shared with other tests can tear down after any of them, so a teardown
failure still fails the run, and a report-only test does its own cleanup inside its body.
"""

from __future__ import annotations

import os
from collections.abc import Generator
from pathlib import Path
from typing import Final, Literal

import pytest
from webbpulse.e2e.xdist import worker_id

REPORT_ONLY: Final[frozenset[str]] = frozenset(
    {
        "e2e/test_email_intake.py::test_a_real_email_files_an_issue",
        "e2e/test_email_intake.py::test_an_invited_person_joins_the_workspace",
    }
)
"""The tests whose failures do not fail the run. STUP-1536 removes each after its first pass."""

HEADING: Final = "Report-only tests"

BROKEN_STEP: Final = "broken_step"
"""The recorded property a test puts its own failure message in, free of private data."""

Result = Literal["PASS", "FAIL", "NOT RUN"]


def _node_id(report: pytest.TestReport) -> str:
    """The reported test's node id without the group suffix older xdist releases append.

    Args:
        report: The report of one test phase.

    Returns:
        The plain node id.
    """
    return report.nodeid.partition("@")[0]


def is_excused(report: pytest.TestReport) -> bool:
    """Whether this report is a failure that must not fail the run.

    Args:
        report: The report of one test phase.

    Returns:
        True for a failed setup, call or worker crash of a test named in `REPORT_ONLY`.
    """
    return report.failed and report.when != "teardown" and _node_id(report) in REPORT_ONLY


def _detail(report: pytest.TestReport) -> str:
    """One line on why the phase failed, limited to text the test recorded for the purpose.

    Args:
        report: A failed report.

    Returns:
        The step the test recorded, or the phase alone when the failure is anything else.
    """
    for name, value in report.user_properties:
        if name == BROKEN_STEP:
            return " ".join(str(value).split())
    return f"failed outside a named step, in {report.when or 'an unknown phase'}"


class ReportOnlyPlugin:
    """Keeps excused failures out of the exit status and lists every result."""

    def __init__(self) -> None:
        """Start with no session and no results."""
        self._session: pytest.Session | None = None
        self._results: dict[str, tuple[Result, str]] = {}

    def pytest_sessionstart(self, session: pytest.Session) -> None:
        """Keep the session, whose failure count decides the exit status.

        Args:
            session: The starting session.
        """
        self._session = session

    @pytest.hookimpl(wrapper=True)
    def pytest_runtest_logreport(self, report: pytest.TestReport) -> Generator[None, None, None]:
        """Record a report-only result and undo the count an excused failure added.

        Args:
            report: The report of one test phase.

        Yields:
            Control to the other report hooks, so JUnit and the terminal see the failure.
        """
        self._record(report)
        session = self._session
        if session is None or not is_excused(report):
            yield
            return
        failed = session.testsfailed
        yield
        session.testsfailed = failed

    def _record(self, report: pytest.TestReport) -> None:
        """Keep the result of a report-only test for the summary.

        Args:
            report: The report of one test phase.
        """
        node_id = _node_id(report)
        if node_id not in REPORT_ONLY:
            return
        if report.failed:
            self._results[node_id] = ("FAIL", _detail(report))
        elif report.skipped:
            self._results[node_id] = ("NOT RUN", "skipped")
        elif report.when == "call":
            self._results[node_id] = ("PASS", "")

    def pytest_terminal_summary(self, terminalreporter: pytest.TerminalReporter) -> None:
        """Print every report-only result and add the same table to the job summary.

        A test with no report at all is listed as not run. A local run that reached
        neither test says nothing, and neither does an xdist worker, which saw only its share.

        Args:
            terminalreporter: The reporter the run prints through.
        """
        config = terminalreporter.config
        if config.option.collectonly or worker_id(config) != "master":
            return
        if not self._results and os.environ.get("E2E_ENVIRONMENT", "local") == "local":
            return
        rows = [(node_id, *self._results.get(node_id, ("NOT RUN", "no result"))) for node_id in sorted(REPORT_ONLY)]
        terminalreporter.write_sep("=", f"{HEADING} (a failure here does not fail the run)")
        for node_id, result, detail in rows:
            terminalreporter.write_line(" ".join(part for part in (result, node_id, detail) if part))
        target = os.environ.get("GITHUB_STEP_SUMMARY", "")
        if not target:
            return
        table = "".join(
            f"| `{node_id.rpartition('::')[2]}` | {result} | {detail.replace('|', '/')} |\n"
            for node_id, result, detail in rows
        )
        with Path(target).open("a", encoding="utf-8") as summary:
            summary.write(
                f"\n### {HEADING}\n\nA failure here does not fail the run.\n\n"
                f"| Test | Result | Step that broke |\n| --- | --- | --- |\n{table}\n"
            )


def pytest_configure(config: pytest.Config) -> None:
    """Register the plugin on the run.

    Args:
        config: The run's config.
    """
    config.pluginmanager.register(ReportOnlyPlugin(), "standupless-report-only")
