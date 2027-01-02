"""The line each MCP tool call logs with its duration and processor time."""

from __future__ import annotations

import logging
import time
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.domains.integrations.mcp import endpoint
from tests.domains.helpers import MEMBER
from tests.domains.integrations.test_mcp import mint, tool


def _timings(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    """The timing lines captured so far."""
    return [record for record in caplog.records if record.message == "mcp_tool_timed"]


def test_a_tool_call_logs_its_name_and_time_and_nothing_it_was_asked(
    client: TestClient, workspace: str, repositories: Any, caplog: pytest.LogCaptureFixture
) -> None:
    """One line per call names the tool and its two figures, and never the query."""
    secret = mint(repositories, MEMBER, ("issues:write", "issues:read"))
    with caplog.at_level(logging.INFO, logger=endpoint.__name__):
        tool(client, secret, "search_issues", {"query": "a private phrase"})

    (line,) = _timings(caplog)
    assert vars(line)["tool"] == "search_issues"
    assert vars(line)["duration_ms"] >= 0
    assert vars(line)["cpu_ms"] >= 0
    assert all("a private phrase" not in str(value) for value in vars(line).values())


def test_waiting_counts_towards_the_duration_and_not_the_processor_time(caplog: pytest.LogCaptureFixture) -> None:
    """A handler that only waits is logged as slow with next to no processor time."""
    with caplog.at_level(logging.INFO, logger=endpoint.__name__):
        answered = endpoint._timed("search_issues", lambda: time.sleep(0.2) or "answer")

    (line,) = _timings(caplog)
    assert answered == "answer"
    assert vars(line)["duration_ms"] >= 200
    assert vars(line)["cpu_ms"] < 100


def test_a_handler_that_fails_is_still_timed(caplog: pytest.LogCaptureFixture) -> None:
    """The line is written when the handler raises, and the error still reaches the caller."""

    def refuse() -> None:
        """Fail as a handler does."""
        raise ValueError("refused")

    with caplog.at_level(logging.INFO, logger=endpoint.__name__), pytest.raises(ValueError, match="refused"):
        endpoint._timed("search_issues", refuse)

    assert len(_timings(caplog)) == 1
