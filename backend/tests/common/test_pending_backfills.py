"""`/ready` names the backfills an environment still lacks (STUP-1439)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from botocore.exceptions import ClientError
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.composition.wiring import add_root_routes
from app.common.db.dynamo import backfills
from app.common.db.dynamo.backfills import MARKED_BACKFILLS, pending_backfills
from app.common.db.dynamo.client import get_table

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
"""Where the backfill scripts live."""

MARKS_READY = re.compile(r"\.mark_\w*ready\(")
"""A script's call that writes its marker."""


@pytest.fixture
def unmigrated(repositories: Any) -> Any:
    """Every table with no marker in it, as an environment is before any backfill runs.

    The shared tables start with most markers set, so each is dropped here.

    Args:
        repositories: The repositories over the test tables.

    Returns:
        Those repositories.
    """
    for backfill in MARKED_BACKFILLS:
        get_table(backfill.table).delete_item(Key=dict(backfill.key))
    return repositories


def _ready() -> dict[str, Any]:
    """The body `/ready` answers, asserting it answered 200.

    Returns:
        The decoded body.
    """
    app = FastAPI()
    add_root_routes(app)
    response = TestClient(app).get("/ready")
    assert response.status_code == 200
    return response.json()


def test_every_script_that_writes_a_marker_is_registered() -> None:
    """A new backfill cannot ship without being reported when it has not run."""
    writing = {path.name for path in SCRIPTS.glob("backfill_*.py") if MARKS_READY.search(path.read_text("utf-8"))}
    assert writing == {backfill.script for backfill in MARKED_BACKFILLS}


def test_an_environment_with_no_markers_lists_every_backfill(unmigrated: Any) -> None:
    """Before any backfill runs, `/ready` still answers 200 and names them all.

    Args:
        unmigrated: The repositories over tables with no marker.
    """
    assert _ready()["pending_backfills"] == [
        {"marker": backfill.marker, "script": backfill.script} for backfill in MARKED_BACKFILLS
    ]


def test_the_markers_the_repositories_write_clear_the_list(unmigrated: Any) -> None:
    """Each backfill leaves the list once its own repository call has written its marker.

    Args:
        unmigrated: The repositories over tables with no marker.
    """
    unmigrated.planning.mark_project_order_ready()
    unmigrated.planning.mark_initiative_order_ready()
    unmigrated.issues.mark_team_updated_ready()
    unmigrated.issues.mark_status_sort_ready()
    unmigrated.documents.mark_recency_ready()
    left = pending_backfills()
    assert left is not None
    assert [entry["marker"] for entry in left] == ["project_blocked_by_rows", "planning_names"]
    unmigrated.planning.mark_blocked_by_ready()
    unmigrated.search_index.mark_planning_ready()
    assert _ready()["pending_backfills"] == []


def test_a_function_with_no_grant_stays_ready(dynamo_tables: None, monkeypatch: pytest.MonkeyPatch) -> None:
    """A denied marker read reports null rather than an empty list or a failed probe.

    Args:
        dynamo_tables: The tables the readiness check describes.
        monkeypatch: Replaces the repository with one that is denied.
    """

    def denied(*_: Any, **__: Any) -> Any:
        """Refuse as DynamoDB does for a role with no grant.

        Raises:
            ClientError: Always.
        """
        raise ClientError({"Error": {"Code": "AccessDeniedException", "Message": "denied"}}, "GetItem")

    monkeypatch.setattr(backfills, "build_repository", denied)
    assert _ready() == {"status": "ready", "database": "up", "pending_backfills": None}
