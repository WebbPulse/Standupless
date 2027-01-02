"""The translation of Linear view filters, one condition at a time and combined.

Every expected filter is also accepted by the saved view schema, and everything
without an exact equivalent is refused with the path that blocked it.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import pytest

from app.common.api.schemas.views import malformed_filter_keys, unknown_filter_keys
from app.common.db.dynamo.issues import Issue
from app.common.issue_filters import build_issue_filter
from app.common.linear_view_filters import Blocked, ViewLabel, ViewState, translate


def state(linear_id: str, kind: str, category: str, *, team: str = "T1", status: str = "", **extra: Any) -> ViewState:
    """One imported workflow state named after its id, on a status of its own unless `status` names one."""
    return ViewState(linear_id, linear_id.title(), kind, status or f"s-{linear_id}", category, team, **extra)


STATES = [
    state("todo", "unstarted", "unstarted"),
    state("doing", "started", "started"),
    state("review", "started", "started"),
    state("done", "completed", "completed"),
]

LABELS = [
    ViewLabel("bug", False, frozenset({"l-bug"})),
    ViewLabel("ui", False, frozenset({"l-ui", "l-ui-2"})),
    ViewLabel("type", True, frozenset()),
    ViewLabel("twin-a", False, frozenset({"l-twin"})),
    ViewLabel("twin-b", False, frozenset({"l-twin"})),
    ViewLabel("unused", False, frozenset()),
    ViewLabel("ours", False, frozenset({"l-ours"}), shared=True),
]


@dataclass
class References:
    """A hand-made set of imported records."""

    pinned: bool = False
    state_rows: list[ViewState] = field(default_factory=lambda: list(STATES))
    team_rows: dict[str, str] = field(default_factory=lambda: {"eng": "T1", "ops": "T2"})

    def teams(self) -> Mapping[str, str]:
        """The imported teams."""
        return self.team_rows

    def states(self) -> Iterable[ViewState]:
        """The imported states."""
        return self.state_rows

    def labels(self) -> Iterable[ViewLabel]:
        """The imported labels."""
        return LABELS

    def person(self, linear_id: str) -> str | None:
        """Two people are members."""
        return {"ann": "u-ann", "bo": "u-bo"}.get(linear_id)

    def project(self, linear_id: str) -> str | None:
        """One project was imported."""
        return {"p1": "P1"}.get(linear_id)

    def milestone(self, linear_id: str) -> str | None:
        """One milestone was imported."""
        return {"m1": "M1"}.get(linear_id)

    def cycle(self, linear_id: str) -> str | None:
        """One cycle was imported."""
        return {"c1": "C1"}.get(linear_id)

    def estimates(self, value: float) -> list[str] | None:
        """Two values are on the scale."""
        return {1.0: ["1"], 3.0: ["3"]}.get(value)


@pytest.mark.parametrize(
    ("linear", "expected"),
    [
        ({}, {}),
        ({"and": []}, {}),
        ({"state": {"type": {"eq": "started"}}}, {"status_category": ["started"]}),
        ({"state": {"type": {"nin": ["completed", "canceled"]}}}, {"status_category": ["unstarted", "started"]}),
        ({"state": {"id": {"in": ["review", "done"]}}}, {"status_id": ["s-review", "s-done"]}),
        ({"state": {"name": {"neq": "Done"}}}, {"status_id": ["s-todo", "s-doing", "s-review"]}),
        (
            {"state": {"or": [{"id": {"eq": "todo"}}, {"type": {"eq": "completed"}}]}},
            {"status_id": ["s-todo", "s-done"]},
        ),
        ({"assignee": {"id": {"in": ["ann", "bo"]}}}, {"assignee_id": ["u-ann", "u-bo"]}),
        ({"assignee": {"id": {"neq": "ann"}}}, {"assignee_id_not": ["u-ann", "none"]}),
        ({"assignee": {"isMe": {"eq": True}}}, {"assignee_id": ["me"]}),
        ({"assignee": {"null": True}}, {"assignee_id": ["none"]}),
        ({"project": {"null": False}}, {"project_id_not": ["none"]}),
        ({"project": {"id": {"eq": "p1"}}}, {"project_id": ["P1"]}),
        ({"projectMilestone": {"id": {"eq": "m1"}}}, {"project_milestone_id": ["M1"]}),
        ({"cycle": {"id": {"eq": "c1"}}}, {"cycle_id": ["C1"]}),
        ({"cycle": {"isActive": {"eq": True}}}, {"cycle_id": ["current"]}),
        ({"cycle": {"isNext": {"eq": True}}}, {"cycle_id": ["next"]}),
        ({"parent": {"null": True}}, {"parent_id": ["none"]}),
        ({"team": {"id": {"eq": "eng"}}}, {"team_id_in": ["T1"]}),
        ({"team": {"id": {"nin": ["eng"]}}}, {"team_id_not": ["T1"]}),
        ({"labels": {"id": {"in": ["bug"]}}}, {"label_id": ["l-bug"]}),
        ({"labels": {"some": {"id": {"in": ["bug", "ui"]}}}}, {"label_id": ["l-bug", "l-ui", "l-ui-2"]}),
        ({"labels": {"every": {"id": {"nin": ["bug"]}}}}, {"label_id_not": ["l-bug"]}),
        ({"labels": {"id": {"in": ["twin-a", "twin-b"]}}}, {"label_id": ["l-twin"]}),
        ({"labels": {"length": {"eq": 0}}}, {"label_id": ["none"]}),
        ({"labels": {"length": {"gt": 0}}}, {"label_id_not": ["none"]}),
        ({"priority": {"in": [1, 2]}}, {"priority": ["urgent", "high"]}),
        ({"priority": {"lte": 2, "neq": 0}}, {"priority": ["urgent", "high"]}),
        ({"estimate": {"in": [1, 3]}}, {"estimate": ["1", "3"]}),
        ({"estimate": {"neq": 3}}, {"estimate_not": ["3", "none"]}),
        ({"estimate": {"nin": [3]}}, {"estimate_not": ["3"]}),
        ({"estimate": {"null": True}}, {"estimate": ["none"]}),
        ({"dueDate": {"eq": "2026-10-01"}}, {"due_after": "2026-09-30", "due_before": "2026-10-02"}),
        (
            {"dueDate": {"gt": "2026-10-01", "lte": "2026-10-31"}},
            {"due_after": "2026-10-01", "due_before": "2026-11-01"},
        ),
        ({"createdAt": {"gte": "2026-10-01T00:00:00.000Z"}}, {"created_after": "2026-09-30"}),
        ({"createdAt": {"lt": "2026-10-01T00:00:00Z"}}, {"created_before": "2026-10-01"}),
        (
            {"and": [{"priority": {"eq": 1}}, {"assignee": {"null": True}}]},
            {"priority": ["urgent"], "assignee_id": ["none"]},
        ),
        (
            {"or": [{"priority": {"eq": 1}}, {"priority": {"eq": 2}}, {"assignee": {"null": True}}]},
            {"groups": [{"match": "any", "priority": ["urgent", "high"], "assignee_id": ["none"]}]},
        ),
        (
            {"labels": {"and": [{"some": {"id": {"eq": "bug"}}}, {"some": {"id": {"eq": "ui"}}}]}},
            {"label_id": ["l-bug"], "groups": [{"label_id": ["l-ui", "l-ui-2"]}]},
        ),
        (
            {"or": [{"priority": {"eq": 1}, "assignee": {"null": True}}, {"project": {"id": {"eq": "p1"}}}]},
            {
                "groups": [
                    {
                        "match": "any",
                        "project_id": ["P1"],
                        "groups": [{"priority": ["urgent"], "assignee_id": ["none"]}],
                    }
                ]
            },
        ),
        (
            {"assignee": {"or": [{"null": True}, {"id": {"nin": ["ann"]}}]}},
            {"groups": [{"match": "any", "assignee_id": ["none"], "groups": [{"assignee_id_not": ["u-ann", "none"]}]}]},
        ),
    ],
)
def test_a_filter_with_an_equivalent_is_translated(linear: dict[str, Any], expected: dict[str, Any]) -> None:
    """Each supported condition and nesting becomes the filter that means the same, in a shape views store."""
    found = translate(linear, References())

    assert found == expected
    assert unknown_filter_keys(found) == []
    assert malformed_filter_keys(found) == []
    build_issue_filter(user_id="u-ann", **found)


@pytest.mark.parametrize(
    ("linear", "path"),
    [
        (None, ""),
        ([], ""),
        ({"futureField": {"eq": 1}}, "futureField"),
        ({"creator": {"id": {"eq": "ann"}}}, "creator"),
        ({"subscribers": {"some": {"id": {"eq": "ann"}}}}, "subscribers"),
        ({"delegate": {"null": True}}, "delegate"),
        ({"updatedAt": {"gt": "2026-10-01"}}, "updatedAt"),
        ({"completedAt": {"gt": "-P2W"}}, "completedAt"),
        ({"hasBlockedByRelations": {"eq": True}}, "hasBlockedByRelations"),
        ({"searchableContent": {"contains": "api"}}, "searchableContent"),
        ({"priority": {"eq": 1}, "children": {"length": {"gt": 0}}}, "children"),
        ({"or": [{"priority": {"eq": 1}}, {}]}, "or[1]"),
        ({"and": {"priority": {"eq": 1}}}, "and"),
        ({"and": [{"or": [{"title": {"contains": "x"}}]}]}, "and[0].or[0].title"),
        ({"state": {"type": {"future": "started"}}}, "state.type.future"),
        ({"state": {"position": {"eq": 1}}}, "state.position"),
        ({"state": {"id": {"in": ["todo", "gone"]}}}, "state"),
        ({"state": {"type": {"eq": "triage"}}}, "state"),
        ({"state": {"id": {"in": []}}}, "state.id.in"),
        ({"state": None}, "state"),
        ({"assignee": {"id": {"in": ["ann", "stranger"]}}}, "assignee.id.in"),
        ({"assignee": {"isMe": {"eq": False}}}, "assignee.isMe"),
        ({"assignee": {"email": {"eq": "a@example.com"}}}, "assignee.email"),
        ({"assignee": {"null": True, "id": {"eq": "ann"}}}, "assignee.null"),
        ({"project": {"id": {"neq": "gone"}}}, "project.id.neq"),
        ({"project": {"status": {"type": {"eq": "started"}}}}, "project.status"),
        ({"projectMilestone": {"id": {"eq": "gone"}}}, "projectMilestone.id.eq"),
        ({"cycle": {"isPrevious": {"eq": True}}}, "cycle.isPrevious"),
        ({"cycle": {"id": {"eq": "gone"}}}, "cycle.id.eq"),
        ({"parent": {"id": {"eq": "issue"}}}, "parent"),
        ({"team": {"id": {"in": ["eng", "gone"]}}}, "team.id.in"),
        ({"team": {"null": True}}, "team.null"),
        ({"team": {"key": {"eq": "ENG"}}}, "team.key"),
        ({"labels": {"id": {"nin": ["bug"]}}}, "labels.id.nin"),
        ({"labels": {"some": {"id": {"neq": "bug"}}}}, "labels.some.id.neq"),
        ({"labels": {"every": {"id": {"in": ["bug"]}}}}, "labels.every.id.in"),
        ({"labels": {"some": {"name": {"eq": "Bug"}}}}, "labels.some.name"),
        ({"labels": {"and": [{"id": {"eq": "bug"}}, {"id": {"eq": "ui"}}]}}, "labels.and[0].id"),
        ({"labels": {"null": True}}, "labels.null"),
        ({"labels": {"length": {"gt": 1}}}, "labels.length"),
        ({"labels": {"id": {"eq": "type"}}}, "labels.id.eq"),
        ({"labels": {"id": {"eq": "twin-a"}}}, "labels.id.eq"),
        ({"labels": {"id": {"eq": "unused"}}}, "labels.id.eq"),
        ({"labels": {"id": {"eq": "ours"}}}, "labels.id.eq"),
        ({"priority": {"gt": 4}}, "priority"),
        ({"priority": {"eq": "1"}}, "priority.eq"),
        ({"priority": {"null": True}}, "priority.null"),
        ({"estimate": {"eq": 2}}, "estimate.eq"),
        ({"estimate": {"lt": 3}}, "estimate.lt"),
        ({"dueDate": {"lt": "P2W"}}, "dueDate.lt"),
        ({"dueDate": {"null": True}}, "dueDate.null"),
        ({"dueDate": {"eq": "2026-02-31"}}, "dueDate.eq"),
        ({"createdAt": {"gte": "-P2W"}}, "createdAt.gte"),
        ({"createdAt": {"gte": "2026-10-01T09:30:00.000Z"}}, "createdAt.gte"),
        ({"createdAt": {"gt": "2026-10-01T00:00:00.000Z"}}, "createdAt.gt"),
    ],
)
def test_a_filter_without_an_equivalent_names_what_blocked_it(linear: Any, path: str) -> None:
    """Anything not mapped, a key or operator Linear adds later included, refuses the whole filter."""
    with pytest.raises(Blocked) as refused:
        translate(linear, References())

    assert refused.value.path.startswith(path)
    assert str(refused.value)


@pytest.mark.parametrize("kind", [{"type": {"eq": "started"}}, {"id": {"eq": "doing"}}])
def test_a_status_shared_with_another_state_blocks(kind: dict[str, Any]) -> None:
    """Two states folded into one status cannot be told apart, by type or by id."""
    rows = [*STATES, state("triage", "triage", "started", status="s-doing")]

    with pytest.raises(Blocked, match="Triage"):
        translate({"state": kind}, References(state_rows=rows))


def test_a_type_sharing_a_category_falls_back_to_its_statuses() -> None:
    """A triage state kept as its own backlog status leaves a backlog filter on the backlog status alone."""
    rows = [state("triage", "triage", "backlog"), state("backlog", "backlog", "backlog")]

    found = translate({"state": {"type": {"eq": "backlog"}}}, References(state_rows=rows))

    assert found == {"status_id": ["s-backlog"]}


def test_a_workspace_status_is_held_to_the_team_its_linear_state_belongs_to() -> None:
    """A status every team shares would reach other teams from a workspace view, and not from a team's."""
    rows = [*STATES, state("qa", "started", "started", shared=True)]
    linear = {"state": {"id": {"eq": "qa"}}}

    assert translate(linear, References(state_rows=rows)) == {"team_id_in": ["T1"], "status_id": ["s-qa"]}
    assert translate(linear, References(state_rows=rows, pinned=True)) == {"status_id": ["s-qa"]}


def test_a_team_merged_with_another_blocks_unless_both_are_named() -> None:
    """Two Linear teams in one Standupless team are only filtered on together."""
    references = References(team_rows={"eng": "T1", "ops": "T1"})

    with pytest.raises(Blocked, match="shares its Standupless team"):
        translate({"team": {"id": {"eq": "eng"}}}, references)
    assert translate({"team": {"id": {"in": ["eng", "ops"]}}}, references) == {"team_id_in": ["T1"]}


def test_a_filter_past_the_group_bounds_blocks() -> None:
    """More groups, or deeper ones, than a view stores are refused rather than cut."""
    pair = {"or": [{"priority": {"eq": 1}}, {"assignee": {"null": True}}]}

    with pytest.raises(Blocked, match="more than 10 groups"):
        translate({"and": [pair] * 11}, References())
    with pytest.raises(Blocked, match="groups deep"):
        translate(
            {
                "or": [
                    {"project": {"null": True}},
                    {
                        "and": [
                            {"estimate": {"null": True}},
                            {"or": [pair, {"cycle": {"null": True}, "parent": {"null": True}}]},
                        ]
                    },
                ]
            },
            References(),
        )


def issue(**fields: Any) -> Issue:
    """One stored issue with the fields a case sets."""
    return Issue(
        workspace_id="W",
        issue_id="I",
        team_id="T1",
        number=1,
        key="ENG-1",
        title="One",
        status_id="s-todo",
        created_by="u-ann",
        **fields,
    )


@pytest.mark.parametrize(
    ("linear", "fields", "expected"),
    [
        ({"createdAt": {"gte": "2026-10-01T00:00:00Z"}}, {"created_at": datetime(2026, 10, 1, tzinfo=UTC)}, True),
        (
            {"createdAt": {"gte": "2026-10-01T00:00:00Z"}},
            {"created_at": datetime(2026, 9, 30, 23, 59, tzinfo=UTC)},
            False,
        ),
        ({"createdAt": {"lt": "2026-10-01T00:00:00Z"}}, {"created_at": datetime(2026, 10, 1, tzinfo=UTC)}, False),
        ({"dueDate": {"lte": "2026-10-01"}}, {"due_date": "2026-10-01"}, True),
        ({"dueDate": {"lt": "2026-10-01"}}, {"due_date": "2026-10-01"}, False),
        ({"dueDate": {"lt": "2026-10-01"}}, {}, False),
        ({"assignee": {"id": {"neq": "ann"}}}, {"assignee_id": "u-bo"}, True),
        ({"assignee": {"id": {"neq": "ann"}}}, {}, False),
        ({"assignee": {"or": [{"null": True}, {"id": {"nin": ["ann"]}}]}}, {}, True),
        ({"assignee": {"or": [{"null": True}, {"id": {"nin": ["ann"]}}]}}, {"assignee_id": "u-ann"}, False),
        ({"estimate": {"nin": [3]}}, {}, True),
        ({"estimate": {"neq": 3}}, {}, False),
        ({"labels": {"every": {"id": {"nin": ["bug"]}}}}, {}, True),
        ({"labels": {"every": {"id": {"nin": ["bug"]}}}}, {"label_ids": ["l-ui", "l-bug"]}, False),
        (
            {"or": [{"priority": {"eq": 1}, "assignee": {"null": True}}, {"project": {"id": {"eq": "p1"}}}]},
            {"priority": "urgent", "assignee_id": "u-bo"},
            False,
        ),
        (
            {"or": [{"priority": {"eq": 1}, "assignee": {"null": True}}, {"project": {"id": {"eq": "p1"}}}]},
            {"priority": "urgent"},
            True,
        ),
    ],
)
def test_the_translated_filter_keeps_the_issues_linear_kept(
    linear: dict[str, Any], fields: dict[str, Any], expected: bool
) -> None:
    """Run through the issue list's own matcher, the edges fall where Linear's do."""
    wanted = build_issue_filter(user_id="u-ann", **translate(linear, References()))

    assert wanted.conditions_hold(issue(**fields)) is expected
