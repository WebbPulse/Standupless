"""The Linear importer's saved views, driven end to end against the fake Linear GraphQL server.

A shared issue view with an exact filter becomes a view of its owner, every other
one is counted and a blocked one named, and a second import changes the views
the first one wrote. No real Linear workspace or key is involved.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.common import linear_import
from app.common.db.dynamo.views import SavedView
from app.common.issue_import import IMPORT_REPOSITORIES
from tests.domains.helpers import ADMIN, MEMBER
from tests.domains.integrations.conftest import TEAM, WORKSPACE
from tests.domains.integrations.linear_fake import FakeLinear
from tests.domains.integrations.test_linear_import import LINEAR_TEAM, bucket, imported_issue, linear, sleeps, start

__all__ = ["bucket", "linear", "sleeps"]

CREATED = "2026-08-10T09:00:00.000Z"

URGENT = {"priority": {"eq": 1}}


def view(number: int, **fields: Any) -> dict[str, Any]:
    """A shared workspace view of urgent issues owned by the member, with any field replaced."""
    return {
        "id": f"view-{number}",
        "name": f"View {number}",
        "description": None,
        "shared": True,
        "modelName": "Issue",
        "filterData": URGENT,
        "createdAt": CREATED,
        "owner": {"email": "Member@example.com"},
        "team": None,
        **fields,
    }


def stored(repositories: Any) -> dict[str, SavedView]:
    """Every saved view of the workspace by name."""
    return {row.name: row for row in repositories.views.iter_all(WORKSPACE)}


def view_problems(job: dict[str, Any]) -> list[str]:
    """What the import said about views."""
    return [problem["message"] for problem in job["problems"] if problem["field"] == "views"]


def test_shared_views_keep_their_name_filter_owner_and_team(
    client: TestClient, repositories: Any, workspace: str, bucket: str, linear: FakeLinear
) -> None:
    """A team's view is filed under the team and a workspace view shared with everyone, ids mapped."""
    node = next(item for item in linear.issues[LINEAR_TEAM] if item["identifier"] == "ENG-1")
    linear.labels = [dict(label, isGroup=False, team=None) for label in node["labels"]]
    linear.users = [{"id": "user-1", "email": "member@example.com"}]
    linear.custom_views = [
        view(
            1,
            description="What we ship next",
            team={"id": LINEAR_TEAM, "parent": None},
            filterData={
                "and": [
                    {"project": {"id": {"eq": node["project"]["id"]}}},
                    {"projectMilestone": {"id": {"eq": node["projectMilestone"]["id"]}}},
                    {"cycle": {"id": {"eq": node["cycle"]["id"]}}},
                    {"labels": {"id": {"in": [node["labels"][0]["id"]]}}},
                    {"assignee": {"id": {"eq": "user-1"}}},
                    {"estimate": {"eq": 3}},
                ]
            },
        ),
        view(2),
    ]

    job = start(client).json()

    assert job["status"] == "completed", job
    assert view_problems(job) == []
    assert job["counts"]["views"] == 2
    issue = imported_issue(repositories, linear, 1)
    team_view, shared = (stored(repositories)[name] for name in ("View 1", "View 2"))
    assert (team_view.owner_id, team_view.team_id, team_view.scope) == (MEMBER, TEAM, "team")
    assert team_view.description == "What we ship next"
    assert team_view.filter["team_id"] == TEAM
    assert team_view.filter["project_id"] == [issue.project_id]
    assert team_view.filter["project_milestone_id"] == [issue.project_milestone_id]
    assert team_view.filter["cycle_id"] == [issue.cycle_id]
    assert team_view.filter["label_id"][0] in issue.label_ids
    assert team_view.filter["assignee_id"] == [MEMBER]
    assert team_view.filter["estimate"] == ["3"]
    assert (shared.owner_id, shared.team_id, shared.scope) == (MEMBER, None, "workspace")
    assert shared.filter == {"priority": ["urgent"]}


def test_views_left_out_are_counted_and_blocked_ones_named(
    client: TestClient, repositories: Any, workspace: str, bucket: str, linear: FakeLinear
) -> None:
    """Personal and non-issue views are only counted; a blocked view is named with what blocked it."""
    linear.custom_views = [
        view(1, shared=False),
        view(2, modelName="Project"),
        view(3, filterData={**URGENT, "creator": {"isMe": {"eq": True}}}),
        view(4, team={"id": "team-elsewhere", "parent": None}),
        view(5, owner={"email": "gone@example.com"}),
        view(6, filterData={"project": {"id": {"eq": "project-elsewhere"}}}),
        view(7),
    ]

    job = start(client).json()

    assert job["status"] == "completed", job
    tallies = {name: count for name, count in job["counts"].items() if name.startswith("views")}
    assert tallies == {"views": 1, "views_personal": 1, "views_not_issues": 1, "views_blocked": 4}
    assert set(stored(repositories)) == {"View 7"}
    messages = view_problems(job)
    assert [message.split(" left out: ")[0] for message in messages] == [f'View "View {n}"' for n in (3, 4, 5, 6)]
    assert "creator" in messages[0]
    assert "project.id.eq" in messages[3]


def test_a_second_import_updates_its_views_and_adds_none(
    client: TestClient, repositories: Any, workspace: str, bucket: str, linear: FakeLinear
) -> None:
    """Linear's name and filter win, display settings and owner stay, and a deleted view comes back."""
    linear.custom_views = [view(1), view(2), view(3)]
    start(client)
    first = stored(repositories)
    repositories.views.update(
        WORKSPACE,
        first["View 1"].view_key,
        name="Renamed here",
        filter={},
        group_by="assignee",
        owner_id=ADMIN,
    )
    repositories.views.delete(WORKSPACE, first["View 2"].view_key)
    linear.custom_views[2]["filterData"] = {"title": {"contains": "x"}}

    job = start(client).json()

    assert job["status"] == "completed", job
    second = stored(repositories)
    assert {row.view_id for row in second.values()} == {row.view_id for row in first.values()}
    assert len(second) == 3
    edited = second["View 1"]
    assert (edited.filter, edited.group_by, edited.owner_id) == ({"priority": ["urgent"]}, "assignee", ADMIN)
    assert second["View 3"].filter == {"priority": ["urgent"]}
    assert job["counts"]["views_blocked"] == 1


@pytest.mark.parametrize(
    ("attribute", "code"),
    [("rejected_operations", "graphql_validation_failed"), ("forbidden_operations", "forbidden")],
)
def test_views_linear_will_not_list_do_not_fail_the_import(
    client: TestClient, workspace: str, bucket: str, linear: FakeLinear, attribute: str, code: str
) -> None:
    """A rejected query, and a key that may not read views, are each a warning on a completed import."""
    setattr(linear, attribute, {"CustomViews"})

    job = start(client).json()

    assert job["status"] == "completed", job
    assert view_problems(job) == [f"Linear would not list views ({code}), left out"]


def test_a_list_a_filter_needs_and_linear_withholds_blocks_only_that_view(
    client: TestClient, repositories: Any, workspace: str, bucket: str, linear: FakeLinear
) -> None:
    """Without the people list, a view on an assignee is blocked and the next one still comes over."""
    linear.forbidden_operations = {"Users"}
    linear.custom_views = [view(1, filterData={"assignee": {"id": {"eq": "user-1"}}}), view(2)]

    job = start(client).json()

    assert job["status"] == "completed", job
    assert set(stored(repositories)) == {"View 2"}
    assert "people" in view_problems(job)[0]


def test_blocked_views_are_listed_even_when_problems_overflow(
    client: TestClient,
    workspace: str,
    bucket: str,
    linear: FakeLinear,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Views come last in the import, so their problems go first in a list that is cut short."""
    monkeypatch.setattr("app.common.issue_import.MAX_PROBLEMS", 1)
    linear.custom_views = [view(1, filterData={"title": {"contains": "x"}})]

    job = start(client).json()

    assert len(view_problems(job)) == 1


def test_the_import_function_may_write_views() -> None:
    """The import's repositories, which its function's grants follow, carry the views table."""
    assert "views" in IMPORT_REPOSITORIES
    assert linear_import.WORKSPACE_PHASES[-1] == "views"
