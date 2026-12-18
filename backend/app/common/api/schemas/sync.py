"""Response schemas for the workspace sync routes a local store bootstraps from.

The reference body carries everything small a client needs to render an issue:
teams, statuses, labels, projects, milestones, cycles and members. The issue
pages carry the rows themselves without their descriptions, which the client
reads on demand, plus the revision each row was read at.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field

from app.common.api.schemas.issues import IssueRead
from app.common.api.schemas.planning import CycleRead, MilestoneRead, ProjectRead
from app.common.api.schemas.teams import LabelRead, StatusRead, TeamRead
from app.common.api.schemas.workspaces import MemberRead
from app.common.db.dynamo.issues import Issue

SyncPhase = Literal["active", "closed"]
"""Which half of a team's issues a bootstrap page reads: open work first, then finished work."""


class SyncIssueRead(IssueRead):
    """One issue as a local store keeps it: every list field, no description, and its revision.

    `body` is never serialized here; a client reads the description through the
    issue route when it opens the issue. `revision` lets the store drop a stale
    write that lands after a newer one.
    """

    body: Optional[str] = Field(default=None, exclude=True)
    revision: int = Field(default=0, description="The row's write revision; a higher one is newer.")

    @classmethod
    def from_issue(cls, issue: Issue, parent: Optional[Issue] = None) -> "SyncIssueRead":
        """Build the sync shape from a stored issue row and, when the list named one, its parent.

        Args:
            issue: The stored row, as read from the table.
            parent: The row's parent in its own team, which fills `parent_key` and `parent_title`.

        Returns:
            The row without its description, stamped with the revision it was read at.
        """
        base = IssueRead.from_row(issue, parent)
        return cls.model_validate({**base.model_dump(exclude={"body"}), "revision": issue.read_revision() or 0})


class SyncIssuePageRead(BaseModel):
    """One page of a team's issues for a bootstrap.

    `next_cursor` reads the next page of the same phase. The last page carries
    `team_cursor`, the moment to send to the change feed for this team, set from
    when the first page was read so a write between pages is never missed.
    """

    issues: list[SyncIssueRead]
    next_cursor: Optional[str] = None
    team_cursor: Optional[datetime] = Field(
        default=None, description="On the last page only: the change feed cursor for this team."
    )


class SyncReferenceRead(BaseModel):
    """The reference data a local store needs beside the issues, filtered to what the caller may read.

    `etag` is the weak tag of the rest of the body, which the change feed compares
    to tell the client when to refetch it.
    """

    teams: list[TeamRead]
    team_statuses: dict[str, list[StatusRead]]
    workspace_labels: list[LabelRead]
    team_labels: dict[str, list[LabelRead]]
    projects: list[ProjectRead]
    milestones: list[MilestoneRead]
    cycles: list[CycleRead]
    members: list[MemberRead]
    etag: str = ""
