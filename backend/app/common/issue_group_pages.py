"""One status group of the issue list, paged in sort order off that group's sort index.

A grouped list asks for one group at a time: one team, one status. Each status
of a team is its own `ws_team_status` partition, and the issues table carries one
index per offered sort on that partition, so a group's page reads about one page
of the index whatever the group holds, and page 1 is the true top of the group
rather than the top of whatever a walk happened to read.

`updated_desc` reads the board column's `ws_team-status_updated-index`, whose
range is the bare `updated_at`, so a run of issues stamped alike is read whole
and ordered by id. The created, priority and due sorts read indexes ranged on
composites that end in the issue id, so their order is total. The due sort lists
undated issues last either way round, so it reads its dated span and then its
undated span, each in the requested direction.

A sort with no status index keeps the walk; `group_sort_indexed` says which, so a
response can tell the client that sort is only applied within what it loaded.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Callable, Optional

from webbpulse.dynamodb import encode_start_key

from app.common.api.dependencies.repositories import Repositories
from app.common.api.pagination import resume_key
from app.common.db.dynamo.issues import (
    DUE_SET_PREFIX,
    DUE_UNSET_PREFIX,
    STATUS_CREATED_INDEX,
    STATUS_CREATED_ORDER,
    STATUS_DUE_INDEX,
    STATUS_DUE_ORDER,
    STATUS_PRIORITY_INDEX,
    STATUS_PRIORITY_ORDER,
    STATUS_UPDATED_INDEX,
    TEAM_READ_PAGE,
    Issue,
    as_issue,
)
from app.common.issue_filters import IssueFilter
from app.common.issue_keys import current_all
from app.common.issue_rules import TRIAGE_STATUS_ID

Span = tuple[str, str]
"""An inclusive range of one index's range values."""

GroupKey = tuple[str, str]
"""Where one issue sits in a group's order: its stored range value, then its id."""


@dataclass(frozen=True)
class GroupSort:
    """How one list sort reads a status group.

    Attributes:
        index_name: The status sort index holding the order.
        attribute: The index's range attribute.
        descending: Whether the sort's own direction reads the range downward.
        spans: The ranges read one after another, each in the read's direction.
        stamped: Whether the range attribute is a backfilled composite, so the
            read waits for the status sort marker.
        unique: Whether no two rows share a range value, so a read may stop at
            any row without finishing a run of ties.
    """

    index_name: str
    attribute: str
    descending: bool
    spans: tuple[Optional[Span], ...] = (None,)
    stamped: bool = True
    unique: bool = True


GROUP_SORTS: dict[str, GroupSort] = {
    "updated_desc": GroupSort(STATUS_UPDATED_INDEX, "updated_at", descending=True, stamped=False, unique=False),
    "created_desc": GroupSort(STATUS_CREATED_INDEX, STATUS_CREATED_ORDER, descending=True),
    "priority_desc": GroupSort(STATUS_PRIORITY_INDEX, STATUS_PRIORITY_ORDER, descending=True),
    "due_asc": GroupSort(
        STATUS_DUE_INDEX,
        STATUS_DUE_ORDER,
        descending=False,
        spans=((DUE_SET_PREFIX, DUE_SET_PREFIX[0] + "$"), (DUE_UNSET_PREFIX, DUE_UNSET_PREFIX[0] + "$")),
    ),
}
"""Every list sort a status group pages off an index, by sort name."""


def group_sort_indexed(sort: str) -> bool:
    """Whether one list sort pages a status group off an index.

    Args:
        sort: The list sort's name.

    Returns:
        True when the server answers the group's true top N for that sort; False
        when the client can only sort within the pages it has loaded.
    """
    return sort in GROUP_SORTS


def group_status(wanted: IssueFilter) -> Optional[str]:
    """The one live status a filter confines the list to, or `None` when it spans more.

    Only a filter every admitted issue of which sits in one live status partition
    qualifies: exactly one real status under `all`, and neither archived nor
    triage issues, which live in partitions of their own.

    Args:
        wanted: The resolved list filter.

    Returns:
        The status id, or `None`.
    """
    if wanted.match != "all" or wanted.archived_only or wanted.include_archived or wanted.triage_only:
        return None
    if len(wanted.status_ids) != 1:
        return None
    (status_id,) = tuple(wanted.status_ids)
    if not status_id or status_id == TRIAGE_STATUS_ID:
        return None
    return status_id


@dataclass
class _Position:
    """Where a group's page resumes: a span, and the last key answered in it, exclusive.

    Attributes:
        span: The index of the span being read.
        after: The last key answered in that span, or `None` for its start.
    """

    span: int = 0
    after: Optional[GroupKey] = None


def _decode(payload: Optional[dict[str, Any]]) -> _Position:
    """A cursor payload back as a position, the start when it is absent or unusable.

    Args:
        payload: The decoded cursor, or `None`.

    Returns:
        The position to resume from.
    """
    if not payload:
        return _Position()
    stored = payload.get("s")
    value = payload.get("v")
    issue_id = payload.get("i")
    if not isinstance(stored, Decimal) or not stored.is_finite() or stored != stored.to_integral_value() or stored < 0:
        return _Position()
    span = int(stored)
    if isinstance(value, str) and isinstance(issue_id, str):
        return _Position(span, (value, issue_id))
    return _Position(span)


def _encode(position: _Position, scope: str) -> Optional[str]:
    """A position as a cursor bound to `scope`.

    Args:
        position: Where the next page resumes.
        scope: What the cursor is bound to.

    Returns:
        The opaque cursor.
    """
    payload: dict[str, Any] = {"s": position.span}
    if position.after is not None:
        payload["v"], payload["i"] = position.after
    return encode_start_key(payload, scope=scope)


@dataclass
class _SpanRead:
    """What one read of a span found.

    Attributes:
        candidates: Every admitted issue past the resume key, with its key.
        read: How many rows past the resume key the read touched.
        last: The furthest key read, in the read's order.
        exhausted: Whether the span was read to its end.
    """

    candidates: list[tuple[GroupKey, Issue]] = field(default_factory=list)
    read: int = 0
    last: Optional[GroupKey] = None
    exhausted: bool = False


def group_page(
    repositories: Repositories,
    workspace_id: str,
    team_id: str,
    status_id: str,
    *,
    sort: str,
    reverse: bool,
    cursor: Optional[str],
    scope: str,
    limit: int,
    keep: Callable[[Issue], bool],
    max_rows: int,
    seconds: float,
) -> tuple[list[Issue], Optional[str]]:
    """One page of a live status group's issues that `keep` admits, in sort order, and the next cursor.

    Every read finishes the run of rows sharing its last range value, so the page
    is ordered by `(value, issue id)` exactly and a cursor resumes strictly after
    the last issue answered. Reading stops once the page holds `limit` issues and
    one more, or after `max_rows` rows or `seconds`; the page then comes back short
    with a cursor past everything read, so a sparse filter never skips a row.

    Args:
        repositories: The request's repositories.
        workspace_id: The workspace being listed.
        team_id: The team whose group is read.
        status_id: The live status the group is.
        sort: A sort in `GROUP_SORTS`.
        reverse: Whether the sort is turned around; undated issues still come last.
        cursor: The previous page's cursor, or `None` for the first page.
        scope: What the cursor is bound to; a cursor minted for another scope starts over.
        limit: The most issues the page answers.
        keep: Which issues the page may answer.
        max_rows: The most rows one page reads.
        seconds: How long one page may spend reading.

    Returns:
        The page's issues and the next cursor, `None` once the group is read to its end.
    """
    spec = GROUP_SORTS[sort]
    descending = spec.descending != reverse
    position = _decode(resume_key(cursor, scope))
    deadline = time.monotonic() + seconds
    answered: list[Issue] = []
    read = 0
    while position.span < len(spec.spans):
        need = limit - len(answered)
        if need <= 0 or read >= max_rows or time.monotonic() >= deadline:
            return answered, _encode(position, scope)
        found = _read_span(
            repositories,
            workspace_id,
            team_id,
            status_id,
            spec=spec,
            span=spec.spans[position.span],
            after=position.after,
            descending=descending,
            keep=keep,
            need=need,
            budget=max_rows - read,
            deadline=deadline,
        )
        read += found.read
        found.candidates.sort(key=lambda pair: pair[0], reverse=descending)
        taken = found.candidates[:need]
        answered.extend(issue for _, issue in taken)
        if len(found.candidates) > need:
            return answered, _encode(_Position(position.span, taken[-1][0]), scope)
        if not found.exhausted:
            return answered, _encode(_Position(position.span, found.last or position.after), scope)
        position = _Position(position.span + 1)
    return answered, None


def _past(key: GroupKey, after: Optional[GroupKey], descending: bool) -> bool:
    """Whether a key comes strictly after the resume key in the read's order.

    Args:
        key: A key read from the index.
        after: The last key answered, or `None` when nothing was.
        descending: Whether the read descends.

    Returns:
        True when the issue belongs to this page or a later one.
    """
    if after is None:
        return True
    return key < after if descending else key > after


def _read_span(
    repositories: Repositories,
    workspace_id: str,
    team_id: str,
    status_id: str,
    *,
    spec: GroupSort,
    span: Optional[Span],
    after: Optional[GroupKey],
    descending: bool,
    keep: Callable[[Issue], bool],
    need: int,
    budget: int,
    deadline: float,
) -> _SpanRead:
    """Read one span from the resume key until it holds `need` issues and one more, or a bound stops it.

    Once the read decides to stop it keeps going to the end of the run of rows
    sharing the last value read, and drops whatever it read past that run, so
    the furthest key read is a safe place to resume.

    Args:
        repositories: The request's repositories.
        workspace_id: The workspace being listed.
        team_id: The team whose group is read.
        status_id: The live status the group is.
        spec: The sort's index.
        span: The range of values read, or `None` for the whole group.
        after: The last key answered, exclusive, or `None` for the span's start.
        descending: Whether the read descends.
        keep: Which issues the page may answer.
        need: How many issues the page still needs.
        budget: How many rows the page may still read.
        deadline: When the page must stop reading.

    Returns:
        What the read found.
    """
    found = _SpanRead()
    start_key: Optional[dict[str, Any]] = None
    stop_value: Optional[str] = None
    chunk = max(1, min(need + 1, TEAM_READ_PAGE))
    while True:
        page = repositories.issues.read_status_sorted(
            workspace_id,
            team_id,
            status_id,
            index_name=spec.index_name,
            attribute=spec.attribute,
            span=span,
            bound=after[0] if after is not None else None,
            ascending=not descending,
            start_key=start_key,
            max_items=chunk,
        )
        rows: list[tuple[GroupKey, Issue]] = []
        overran = False
        for item in page.items:
            value = str(item[spec.attribute])
            if stop_value is not None and value != stop_value:
                overran = True
                break
            key = (value, str(item["issue_id"]))
            if _past(key, after, descending):
                rows.append((key, as_issue(item)))
        issues = current_all(repositories.teams, (issue for _, issue in rows))
        for (key, _), issue in zip(rows, issues, strict=True):
            found.read += 1
            if found.last is None or _past(key, found.last, descending):
                found.last = key
            if keep(issue):
                found.candidates.append((key, issue))
        if overran:
            return found
        if page.last_evaluated_key is None:
            found.exhausted = True
            return found
        if (
            stop_value is None
            and page.items
            and (len(found.candidates) > need or found.read >= budget or time.monotonic() >= deadline)
        ):
            if spec.unique:
                return found
            stop_value = str(page.items[-1][spec.attribute])
        start_key = page.last_evaluated_key
