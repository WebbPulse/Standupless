"""Run search's project, initiative and document tests against the planning postings as well as the full read.

A test seeds rows straight into the tables, which no stream delivers to the
consumer, so in posted mode every search first posts the workspace the way the
backfill would and then answers from the postings.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.common.db.dynamo.search_index import SearchIndexRepository
from scripts.backfill_planning_search import index_workspace

SEARCH_MODES = ("scan", "posted")
"""Matching against a read of every row, and matching from the planning postings."""


def post_on_search(monkeypatch: pytest.MonkeyPatch, repositories: Any, workspace: str) -> None:
    """Make every search post the workspace's planning rows first and then read them from the postings.

    Args:
        monkeypatch: The test's patcher, which undoes this afterwards.
        repositories: The bundle the application under test reads.
        workspace: The workspace the test searches.
    """

    def ready(_self: SearchIndexRepository) -> bool:
        """Post the workspace, then answer that the postings are whole."""
        index_workspace(repositories, workspace)
        return True

    monkeypatch.setattr(SearchIndexRepository, "planning_ready", ready)


def use_search_mode(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch, repositories: Any, workspace: str
) -> str:
    """Switch search onto the postings when the parametrized mode asks for it.

    Args:
        request: The fixture request carrying the mode as its param.
        monkeypatch: The test's patcher.
        repositories: The bundle the application under test reads.
        workspace: The workspace the test searches.

    Returns:
        The mode in force.
    """
    mode = str(request.param)
    if mode == "posted":
        post_on_search(monkeypatch, repositories, workspace)
    return mode
