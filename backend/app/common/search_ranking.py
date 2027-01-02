"""How a project, initiative or document search chooses between its postings and a full read.

Postings come newest id first, while hits are ranked by last edit, so a search can
only stop early by ranking every match. It fetches and ranks them all while there
are at most `RANKED_MATCHES_MAX`, and reads every row instead once there are more,
which costs less than fetching that many by id. The choice depends on the query and
the workspace, never on how many hits were asked for, so asking again for more hits
extends the same order.
"""

from __future__ import annotations

import logging
from itertools import islice
from typing import Iterator, Literal

from app.common.db.dynamo.search_index import PostingMatch, SearchQuery, planning_clauses

_log = logging.getLogger(__name__)

RANKED_MATCHES_MAX = 300
"""The most posted matches one kind's search fetches and ranks before it reads every row instead."""

PlanningKind = Literal["projects", "initiatives", "documents"]
"""The kinds a search matches from the planning postings."""

SearchPath = Literal["index", "rows_over_cap", "rows_index_off"]
"""What served one kind: its postings, a full read for too many matches, or a full read with the index off."""


def _within_cap(matches: Iterator[str]) -> list[str] | None:
    """Every match when there are at most `RANKED_MATCHES_MAX`, reading no further than one past it.

    Args:
        matches: Posting ids, read lazily.

    Returns:
        The posting ids, or `None` when there are more than the cap.
    """
    found = list(islice(matches, RANKED_MATCHES_MAX + 1))
    return found if len(found) <= RANKED_MATCHES_MAX else None


def _report(kind: PlanningKind, path: SearchPath, matches: int | None) -> None:
    """Log which path served one kind, so the cap can be checked against real traffic.

    Args:
        kind: The kind searched.
        path: What served it.
        matches: The posted matches counted, one past the cap when there are more, or `None` when none were read.
    """
    _log.info(
        "Chose how to serve a search.",
        extra={"event": "search.path", "search_kind": kind, "search_path": path, "search_matches": matches},
    )


def ids_to_rank(
    kind: PlanningKind, match: PostingMatch | None, query: SearchQuery, *namespaces: str
) -> list[str] | None:
    """The posting ids of every match of one kind, or `None` when the search should read every row.

    Args:
        kind: The kind searched.
        match: The posting ids matching some clauses, or `None` while the postings are not whole.
        query: The parsed search.
        namespaces: The namespaces a term may be posted under, any one satisfying it.

    Returns:
        At most `RANKED_MATCHES_MAX` posting ids, or `None` for a full read.
    """
    if match is None:
        _report(kind, "rows_index_off", None)
        return None
    found = _within_cap(match(planning_clauses(query, *namespaces)))
    if found is None:
        _report(kind, "rows_over_cap", RANKED_MATCHES_MAX + 1)
        return None
    _report(kind, "index", len(found))
    return found
