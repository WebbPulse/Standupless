"""The bodies of the workspace route that answers every visible team's config at once.

A page that shows issues from several teams needs each one's statuses, labels,
members and cycles. Asking each team's routes in turn costs four requests a team,
so this body carries them all. A caller that asks with `share_workspace_rows`
gets the workspace statuses and labels once, at the top level, with each team
carrying only what makes its lists differ from them, so the body does not grow
with the team count times the workspace's statuses or labels. A caller that does
not ask gets every team's full lists, as clients built before that shape read them.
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
    """The full body, one entry per team the caller finds, each with its full statuses and labels.

    Deprecated: it is answered to callers that do not ask with
    `share_workspace_rows`, and goes once those clients have aged out.
    """

    teams: list[TeamConfigRead]


class SharedTeamConfigRead(BaseModel):
    """One team's statuses, labels, members and cycles, its statuses and labels as differences from the workspace's.

    A team's statuses, as its statuses route answers them, are the body's
    `workspace_statuses` without the ids in `hidden_status_ids`, with each entry
    of `statuses` added or put in place of the workspace status of the same id,
    ordered by `position`, then `name`, then `id`. Its labels are built the same
    way from `workspace_labels`, `hidden_label_ids` and `labels`, ordered by the
    lowercased `name`, then `id`.

    `statuses` and `labels` therefore hold only the team's own rows, its parent
    team's, and the workspace rows it renames or describes. `cycles` is as
    `TeamConfigRead` gives it.
    """

    team_id: str
    statuses: list[StatusRead]
    labels: list[LabelRead]
    hidden_status_ids: list[str]
    hidden_label_ids: list[str]
    members: list[TeamMemberRead]
    cycles: list[CycleRead]


class SharedTeamConfigListRead(BaseModel):
    """The body answered with `share_workspace_rows`: the workspace statuses and labels once, then each team.

    `workspace_statuses` and `workspace_labels` are the workspace's shown
    statuses and labels as a team that overrides none of them sees them, each in
    its team route's order, and are empty when no team is answered.
    """

    workspace_statuses: list[StatusRead]
    workspace_labels: list[LabelRead]
    teams: list[SharedTeamConfigRead]
