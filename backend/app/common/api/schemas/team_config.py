"""The body of the workspace route that answers every visible team's config at once.

A page that shows issues from several teams needs each one's statuses, labels,
members and cycles. Asking each team's routes in turn costs four requests a team,
so this body carries them all, each list in the order its per-team route answers.
"""

from __future__ import annotations

from pydantic import BaseModel

from app.common.api.schemas.planning import CycleRead
from app.common.api.schemas.teams import LabelRead, StatusRead, TeamMemberRead


class TeamConfigRead(BaseModel):
    """One team's statuses, labels, members and cycles, each as its own list route answers it.

    `cycles` is every cycle of the team, by start date, and is empty for a
    private team a workspace admin administers without being in it, whose
    planning stays hidden from them as its issues do.
    """

    team_id: str
    statuses: list[StatusRead]
    labels: list[LabelRead]
    members: list[TeamMemberRead]
    cycles: list[CycleRead]


class TeamConfigListRead(BaseModel):
    """The body the workspace team config route answers with, one entry per team the caller finds."""

    teams: list[TeamConfigRead]
