"""The issue list's default order, paged off each team's `updated_at` index.

The general list has no index spanning a workspace's issues, so its team walk
reads every team through `TEAM_SCAN_BUDGET` rows and sorts them in memory. For the
`updated_desc` sort, and its reverse, each team's rows already come in order from
`ws_team-updated_at-index`, so a page merges one ordered stream per team and reads
about one page plus a peek from each, whatever the teams hold.

Every filter still runs in memory over the rows read, so a sparse filter reads
further into each stream; the list's fill bound caps those rows and the page then
comes back short with a cursor, as the walk's does. The other sorts, the completed
by recency option and the archive view keep the walk, because no index holds their
order.
"""

from __future__ import annotations

import json
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable, Optional, Union

from webbpulse.dynamodb import encode_start_key

from app.common.api.dependencies.repositories import Repositories
from app.common.api.pagination import resume_key
from app.common.db.dynamo.issues import Issue
from app.common.issue_keys import current_all

INDEXED_SORTS: frozenset[str] = frozenset({"updated_desc"})
"""The sorts whose order `ws_team-updated_at-index` holds, either way round."""

StreamKey = tuple[str, str]
"""Where one issue sits in a team's stream: its stored `updated_at`, then its id."""

Resume = Union[tuple[str, str, bool], None]
"""Where a team's stream starts again: a stream key and whether that issue is included, or `None` for the top."""

DONE = 0
"""The cursor value of a team whose stream has been read to its end."""


@dataclass
class _Stream:
    """One team's issues in index order, as far as this page has read them.

    Attributes:
        team_id: The team the stream reads.
        start: Where the stream resumes, from the cursor.
        descending: Whether the stream reads newest first.
        pending: Admitted issues read but not yet answered, in order.
        read_to: The key of the last issue read, admitted or not.
        bound: The `updated_at` the next read starts from.
        strict: Whether the next read leaves out issues stamped exactly `bound`.
        done: Whether the stream has been read to its end.
    """

    team_id: str
    start: Resume
    descending: bool
    pending: deque[tuple[StreamKey, Issue]] = field(default_factory=deque)
    read_to: Optional[StreamKey] = None
    bound: Optional[str] = None
    strict: bool = False
    done: bool = False

    def __post_init__(self) -> None:
        """Start the first read at the resume position's `updated_at`, inclusive, so its ties are reread."""
        if self.start is not None:
            self.bound = self.start[0]

    def before(self, first: StreamKey, second: StreamKey) -> bool:
        """Whether one key is listed before another in this stream's order.

        Args:
            first: The key tested.
            second: The key compared against.

        Returns:
            True when `first` comes strictly earlier.
        """
        return first > second if self.descending else first < second

    def admits_position(self, key: StreamKey) -> bool:
        """Whether a key is at or past where the stream resumes.

        Args:
            key: A key read from the index.

        Returns:
            True when the issue belongs to this page or a later one.
        """
        if self.start is None:
            return True
        mark: StreamKey = (self.start[0], self.start[1])
        if key == mark:
            return self.start[2]
        return self.before(mark, key)

    def resume(self) -> Union[Resume, int]:
        """Where the next page resumes this stream, or `DONE` once nothing is left in it.

        Returns:
            The first unanswered admitted issue, included; else past the last issue
            read; else the stream's own start when this page read none of it.
        """
        if self.pending:
            key = self.pending[0][0]
            return (key[0], key[1], True)
        if self.done:
            return DONE
        if self.read_to is not None:
            return (self.read_to[0], self.read_to[1], False)
        return self.start


def _decode_resume(value: object) -> Union[Resume, int]:
    """One team's cursor value, or `None` when it is absent or unusable.

    Args:
        value: The value a cursor carried for the team.

    Returns:
        `DONE`, a resume position, or `None` to start from the top.
    """
    if value == DONE:
        return DONE
    if not isinstance(value, str):
        return None
    try:
        parsed = json.loads(value)
    except ValueError:
        return None
    if isinstance(parsed, list) and len(parsed) == 3:
        stamp, issue_id, included = parsed
        if isinstance(stamp, str) and isinstance(issue_id, str) and isinstance(included, bool):
            return (stamp, issue_id, included)
    return None


def _encode_resume(value: Union[Resume, int]) -> Union[str, int]:
    """One team's resume position in the form a cursor key holds.

    Args:
        value: `DONE` or a resume position; `None` is never encoded.

    Returns:
        `DONE`, or the position as a JSON string that `_decode_resume` reads back.
    """
    if isinstance(value, tuple):
        return json.dumps([value[0], value[1], value[2]])
    return DONE


def updated_page(
    repositories: Repositories,
    workspace_id: str,
    teams: list[str],
    *,
    cursor: Optional[str],
    scope: str,
    limit: int,
    keep: Callable[[Issue], bool],
    descending: bool,
    max_rows: int,
    seconds: float,
) -> tuple[list[Issue], Optional[str]]:
    """One page of the issues `keep` admits by `updated_at`, merged across teams, and the next cursor.

    Each team's stream is read in chunks of the rows the page still needs plus a
    peek, so a page with no filter dropping rows reads about `limit + 1` issues per
    team. An issue is answered only while every unfinished team has an issue in
    hand to compare it with, so the merge never answers out of order. Reading stops
    at `max_rows` issues or after `seconds`; the page then comes back short with a
    cursor that resumes every team where it stopped. Each team still reads until it
    holds one issue past where it resumed, or ends, so every page moves forward.

    The cursor holds one position per team: the first admitted issue it read but
    did not answer, included, or else the last issue it read, excluded. A team
    whose filter rejected a long run of rows therefore does not read them again.
    Ties on `updated_at` are ordered by issue id, and each read finishes its run of
    ties, so a position inside a run is exact.

    Args:
        repositories: The request's repositories.
        workspace_id: The workspace being listed.
        teams: The teams to merge, in the order the cursor indexes them.
        cursor: The previous page's cursor, or `None` for the first page.
        scope: What the cursor is bound to; a cursor minted for another scope starts over.
        limit: The most issues the page answers; `max_rows` caps it too.
        keep: Which issues the page may answer.
        descending: Newest first, the sort's own direction, rather than its reverse.
        max_rows: The most issues one page reads.
        seconds: How long one page may spend reading.

    Returns:
        The page's issues and the next cursor, `None` once every team is read to its end.
    """
    limit = min(limit, max_rows)
    position = resume_key(cursor, scope) or {}
    streams: list[_Stream] = []
    for index, team_id in enumerate(teams):
        resumed = _decode_resume(position.get(str(index)))
        start = resumed if isinstance(resumed, tuple) else None
        stream = _Stream(team_id=team_id, start=start, descending=descending)
        stream.done = resumed == DONE
        streams.append(stream)

    deadline = time.monotonic() + seconds
    read = 0
    answered: list[Issue] = []

    def refill(stream: _Stream) -> int:
        """Read the next chunk of one stream into its pending issues.

        Args:
            stream: A stream with nothing pending and more to read.

        Returns:
            How many issues the read touched.
        """
        wanted = max(1, min(limit - len(answered) + 1, max_rows - read))
        rows, more = repositories.issues.read_team_updated(
            workspace_id,
            stream.team_id,
            bound=stream.bound,
            strict=stream.strict,
            ascending=not descending,
            max_items=wanted,
        )
        ordered = sorted(
            ((stamp, issue.issue_id), issue) for issue, stamp in rows if stream.admits_position((stamp, issue.issue_id))
        )
        if descending:
            ordered.reverse()
        current = current_all(repositories.teams, (issue for _, issue in ordered))
        for (key, _), issue in zip(ordered, current, strict=True):
            stream.read_to = key
            if keep(issue):
                stream.pending.append((key, issue))
        if rows:
            stream.bound = rows[-1][1]
            stream.strict = True
        stream.done = not more
        return len(rows)

    while len(answered) < limit:
        for stream in streams:
            while not stream.pending and not stream.done:
                spent = read >= max_rows or time.monotonic() >= deadline
                if spent and stream.read_to is not None:
                    break
                read += refill(stream)
        if any(not stream.pending and not stream.done for stream in streams):
            break
        ready = [stream for stream in streams if stream.pending]
        if not ready:
            break
        best = ready[0]
        for stream in ready[1:]:
            if stream.before(stream.pending[0][0], best.pending[0][0]):
                best = stream
        answered.append(best.pending.popleft()[1])

    resumes = {str(index): stream.resume() for index, stream in enumerate(streams)}
    if all(value == DONE for value in resumes.values()):
        return answered, None
    payload = {name: _encode_resume(value) for name, value in resumes.items() if value is not None}
    return answered, encode_start_key(payload, scope=scope)
