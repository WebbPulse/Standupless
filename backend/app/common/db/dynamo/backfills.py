"""The data backfills that switch readers onto an index, and which of them this environment still lacks.

Each of these backfills ends by writing a marker row. Until the marker exists the
readers keep an older, slower read that answers the same, so a backfill nobody
ran shows no error anywhere. `/ready` reports the missing ones and the deploy
turns them into warnings.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Mapping

from botocore.exceptions import BotoCoreError, ClientError

from app.common.db.dynamo.base import build_repository
from app.common.db.dynamo.documents import DOCUMENT_RECENCY_READY_KEY
from app.common.db.dynamo.issues import STATUS_SORT_READY_KEY, TEAM_UPDATED_READY_KEY
from app.common.db.dynamo.planning import (
    BLOCKED_BY_READY_KEY,
    INITIATIVE_ORDER_READY_KEY,
    MIGRATION_PARTITION,
    PROJECT_ORDER_READY_KEY,
)
from app.common.db.dynamo.search_index import PLANNING_READY_KEY, PLANNING_READY_PARTITION
from app.common.db.dynamo.tables import PLANNING, SEARCH_INDEX, TableSpec

_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Backfill:
    """One backfill that ends in a marker row.

    Attributes:
        marker: The marker's name.
        script: The script under `backend/scripts` that writes it.
        table: The table the marker row lives in.
        key: The marker row's primary key.
    """

    marker: str
    script: str
    table: TableSpec
    key: Mapping[str, str]


def _planning_marker(marker: str, script: str) -> Backfill:
    """A backfill whose marker is filed in the planning table's migration partition.

    Args:
        marker: The marker's sort key.
        script: The script that writes it.

    Returns:
        The backfill.
    """
    return Backfill(marker, script, PLANNING, {"workspace_id": MIGRATION_PARTITION, "planning_key": marker})


MARKED_BACKFILLS: tuple[Backfill, ...] = (
    _planning_marker(PROJECT_ORDER_READY_KEY, "backfill_project_order_index.py"),
    _planning_marker(BLOCKED_BY_READY_KEY, "backfill_project_blocked_by.py"),
    _planning_marker(INITIATIVE_ORDER_READY_KEY, "backfill_initiative_order_index.py"),
    _planning_marker(DOCUMENT_RECENCY_READY_KEY, "backfill_document_recency_index.py"),
    _planning_marker(TEAM_UPDATED_READY_KEY, "backfill_team_updated_index.py"),
    _planning_marker(STATUS_SORT_READY_KEY, "backfill_status_sort_indexes.py"),
    Backfill(
        PLANNING_READY_KEY,
        "backfill_planning_search.py",
        SEARCH_INDEX,
        {"ws_team": PLANNING_READY_PARTITION, "term_doc": PLANNING_READY_KEY},
    ),
)
"""Every backfill that ends in a marker. A new one is added here with its marker."""


def pending_backfills() -> list[dict[str, str]] | None:
    """The backfills whose marker this environment does not hold.

    Returns:
        The marker and script of each missing one, or `None` when a marker could
        not be read, as on a function with no grant on one of the tables.
    """
    try:
        return [
            {"marker": backfill.marker, "script": backfill.script}
            for backfill in MARKED_BACKFILLS
            if build_repository(backfill.table).get(dict(backfill.key)) is None
        ]
    except (BotoCoreError, ClientError) as error:
        _log.info(
            "Could not read the backfill markers.",
            extra={"event": "backfills.unreadable", "reason": type(error).__name__},
        )
        return None
