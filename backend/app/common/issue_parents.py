"""The parent rows a page of sub-issues names, so a list can label each child with its parent.

A sub-issue listed apart from its parent, grouped or filtered away from it, still
has to say whose step it is. Parents already on the page are reused, and the rest
cost one `BatchGetItem` per page rather than one read per row. A parent is only
reported when it sits in the child's own team, because sub-issues never cross
teams and a parent elsewhere could sit in a team the caller cannot see. A parent
the caller may not read, such as a private ask, is left out too, so its child
carries only `parent_id`, the same as the issue detail answers it.
"""

from __future__ import annotations

from typing import Callable, Iterable, Optional

from app.common.db.dynamo.issues import Issue, IssueRepository
from app.common.db.dynamo.teams import TeamRepository
from app.common.issue_keys import current_all


def _public_only(issue: Issue) -> bool:
    """Whether a parent may be named when no reader was given: only when it is not a private ask.

    Args:
        issue: The parent row.

    Returns:
        True when the parent is not private.
    """
    return not issue.private


def parents_of(
    issues: IssueRepository,
    teams: TeamRepository,
    workspace_id: str,
    rows: Iterable[Issue],
    readable: Optional[Callable[[Issue], bool]] = None,
) -> dict[str, Issue]:
    """Each named parent keyed by id, under its current key, for the rows that have one the caller may read.

    Args:
        issues: The issue repository the missing parents are read from.
        teams: The team repository that gives each parent its current key.
        workspace_id: The workspace the rows belong to.
        rows: The page of issues whose parents are wanted.
        readable: The caller's `issue_reader` check. Left out, a private parent
            is never named, so a caller that forgets it cannot leak a title.

    Returns:
        The readable parents in each child's own team, keyed by issue id.
    """
    allowed = readable if readable is not None else _public_only
    page = list(rows)
    on_page = {row.issue_id: row for row in page}
    wanted = [row.parent_id for row in page if row.parent_id and row.parent_id not in on_page]
    fetched = issues.get_many(workspace_id, wanted) if wanted else {}
    found: dict[str, Issue] = {}
    for row in page:
        parent_id = row.parent_id
        if not parent_id or parent_id == row.issue_id or parent_id in found:
            continue
        parent = on_page.get(parent_id) or fetched.get(parent_id)
        if parent is not None and parent.team_id == row.team_id:
            found[parent_id] = parent
    named = current_all(teams, found.values())
    return {parent.issue_id: parent for parent in named if allowed(parent)}
