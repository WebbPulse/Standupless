"""The workspace bootstrap a local store loads from, against real tables in moto.

The point of these routes is tenant isolation: every row a caller is handed must
be in their workspace and in a team they may read, and a private ask must reach
only its readers. Paging must hand every row out exactly once, and the change
feed cursor on the last page must catch a write that lands between pages.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Optional

import pytest
from fastapi.testclient import TestClient

from app.common import workspace_sync
from app.common.db.dynamo.base import utc_now
from app.common.db.dynamo.planning import Project, ProjectMilestone, milestone_key, project_key
from tests.domains.helpers import (
    ADMIN,
    GUEST,
    MEMBER,
    OUTSIDER,
    OWNER,
    add_member,
    add_team_member,
    make_private,
    make_team,
    make_workspace,
    sign_in,
)
from tests.domains.issues.conftest import OTHER_TEAM, TEAM, create_issue

OTHER_WORKSPACE = "01JB0000000000000000000WS2"

FOREIGN_TEAM = "01JB000000000000000000PRJ9"

INSIDER = "user-insider"


def _reference(client: TestClient, workspace: str) -> "dict[str, Any]":
    """The caller's reference body, failing loudly on a refusal."""
    response = client.get(f"/api/workspaces/{workspace}/sync/reference")
    assert response.status_code == 200, response.text
    return response.json()


def _page(
    client: TestClient, workspace: str, team_id: str, phase: str = "active", cursor: Optional[str] = None
) -> "dict[str, Any]":
    """One bootstrap page, failing loudly on a refusal."""
    params = {"team_id": team_id, "phase": phase}
    if cursor is not None:
        params["cursor"] = cursor
    response = client.get(f"/api/workspaces/{workspace}/sync/issues", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _all_ids(client: TestClient, workspace: str, team_id: str, phase: str = "active") -> "list[str]":
    """Every issue id a phase answers across all its pages, in the order handed out."""
    ids: list[str] = []
    cursor: Optional[str] = None
    while True:
        body = _page(client, workspace, team_id, phase, cursor)
        ids.extend(row["id"] for row in body["issues"])
        cursor = body["next_cursor"]
        if cursor is None:
            return ids


def _project(repositories: Any, workspace: str, team_ids: "list[str]", name: str) -> str:
    """Seed one project on `team_ids` with one milestone and answer the project id."""
    project = Project(workspace_id=workspace, planning_key="", team_ids=team_ids, name=name, created_by=OWNER)
    project.planning_key = project_key(project.project_id)
    repositories.planning.create_project(project)
    milestone = ProjectMilestone(
        workspace_id=workspace,
        planning_key="",
        project_id=project.project_id,
        name=f"{name} milestone",
        sort_order="V",
        created_by=OWNER,
    )
    milestone.planning_key = milestone_key(project.project_id, milestone.milestone_id)
    repositories.planning.create_milestone(milestone)
    return project.project_id


@pytest.fixture
def private_team(client: TestClient, workspace: str, statuses: Any, repositories: Any) -> "dict[str, Any]":
    """`OTHER_TEAM` made private with only the insider on it, holding one issue and one project."""
    add_member(repositories, workspace, INSIDER, "member")
    add_team_member(repositories, workspace, OTHER_TEAM, INSIDER, "member")
    sign_in(client, INSIDER)
    created = create_issue(client, workspace, team_id=OTHER_TEAM, title="Private")
    repositories.memberships.set_team_private(workspace, OTHER_TEAM, True)
    return {"issue": created, "project_id": _project(repositories, workspace, [OTHER_TEAM], "Hidden")}


@pytest.fixture
def foreign_workspace(repositories: Any) -> str:
    """A second tenant with its own team, which nobody in the first workspace belongs to."""
    make_workspace(repositories, OTHER_WORKSPACE, "globex", OUTSIDER)
    make_team(repositories, OTHER_WORKSPACE, FOREIGN_TEAM, "GLX")
    return OTHER_WORKSPACE


def test_the_active_phase_reads_open_rows_without_bodies(client: TestClient, workspace: str, statuses: Any) -> None:
    """An open issue comes back in the active phase with its revision and no description."""
    sign_in(client, MEMBER)
    created = create_issue(client, workspace, body="Secret details")

    body = _page(client, workspace, TEAM)

    assert [row["id"] for row in body["issues"]] == [created["id"]]
    row = body["issues"][0]
    assert "body" not in row
    assert row["body_version"] == created["body_version"]
    assert body["next_cursor"] is None
    assert body["team_cursor"] is not None
    edited = client.patch(f"/api/workspaces/{workspace}/issues/{created['id']}", json={"title": "Renamed"})
    assert edited.status_code == 200, edited.text
    assert _page(client, workspace, TEAM)["issues"][0]["revision"] > row["revision"]


def test_phases_split_open_from_finished_and_skip_archived_and_deleted(
    client: TestClient, workspace: str, statuses: Any
) -> None:
    """Finished work reads in the closed phase only, and archived or trashed rows in neither."""
    sign_in(client, MEMBER)
    open_issue = create_issue(client, workspace, title="Open")
    done = create_issue(client, workspace, title="Done", status_id=statuses["completed"].status_id)
    archived = create_issue(client, workspace, title="Archived", status_id=statuses["completed"].status_id)
    trashed = create_issue(client, workspace, title="Trashed")
    assert client.post(f"/api/workspaces/{workspace}/issues/{archived['id']}/archive").status_code == 200
    assert client.delete(f"/api/workspaces/{workspace}/issues/{trashed['id']}").status_code == 204

    assert _all_ids(client, workspace, TEAM, "active") == [open_issue["id"]]
    assert _all_ids(client, workspace, TEAM, "closed") == [done["id"]]


def test_a_guest_reads_only_the_team_they_are_on(client: TestClient, workspace: str, statuses: Any) -> None:
    """The other team is absent from the reference and its pages answer the absent-team 404."""
    sign_in(client, MEMBER)
    create_issue(client, workspace, team_id=OTHER_TEAM, title="Elsewhere")
    mine = create_issue(client, workspace, title="Here")

    sign_in(client, GUEST)
    reference = _reference(client, workspace)
    assert [team["id"] for team in reference["teams"]] == [TEAM]
    assert set(reference["team_statuses"]) == {TEAM}
    assert set(reference["team_labels"]) == {TEAM}
    assert all(cycle["team_id"] == TEAM for cycle in reference["cycles"])
    assert _all_ids(client, workspace, TEAM) == [mine["id"]]
    response = client.get(f"/api/workspaces/{workspace}/sync/issues", params={"team_id": OTHER_TEAM})
    assert response.status_code == 404


@pytest.mark.parametrize("subject", [OWNER, ADMIN, MEMBER])
def test_a_private_team_is_absent_to_everyone_outside_it(
    client: TestClient, workspace: str, private_team: Any, subject: str
) -> None:
    """Workspace role does not open a private team: no team, statuses, project, milestone or page."""
    sign_in(client, subject)
    reference = _reference(client, workspace)

    assert OTHER_TEAM not in {team["id"] for team in reference["teams"]}
    assert OTHER_TEAM not in reference["team_statuses"]
    assert OTHER_TEAM not in reference["team_labels"]
    assert private_team["project_id"] not in {project["project_id"] for project in reference["projects"]}
    assert all(row["project_id"] != private_team["project_id"] for row in reference["milestones"])
    response = client.get(f"/api/workspaces/{workspace}/sync/issues", params={"team_id": OTHER_TEAM})
    assert response.status_code == 404


def test_a_private_team_member_reads_it(client: TestClient, workspace: str, private_team: Any) -> None:
    """Membership is what opens a private team, to the reference and the pages alike."""
    sign_in(client, INSIDER)
    reference = _reference(client, workspace)

    assert OTHER_TEAM in {team["id"] for team in reference["teams"]}
    assert private_team["project_id"] in {project["project_id"] for project in reference["projects"]}
    assert _all_ids(client, workspace, OTHER_TEAM) == [private_team["issue"]["id"]]


def test_a_shared_project_lists_only_the_readable_teams(
    client: TestClient, workspace: str, private_team: Any, repositories: Any
) -> None:
    """A project on a private team and a public one shows to an outsider with the private team cut."""
    shared = _project(repositories, workspace, [TEAM, OTHER_TEAM], "Shared")
    sign_in(client, MEMBER)

    projects = {project["project_id"]: project for project in _reference(client, workspace)["projects"]}

    assert projects[shared]["team_ids"] == [TEAM]


@pytest.mark.parametrize("subject", [OWNER, ADMIN])
def test_a_private_ask_never_reaches_a_non_reader(
    client: TestClient, workspace: str, statuses: Any, repositories: Any, subject: str
) -> None:
    """A private ask stays out of the page of anyone outside its readers, whatever their role."""
    sign_in(client, MEMBER)
    ask = create_issue(client, workspace, title="Payroll question")
    other = create_issue(client, workspace, title="Public")
    make_private(repositories, workspace, ask["id"])

    sign_in(client, subject)
    assert _all_ids(client, workspace, TEAM) == [other["id"]]
    sign_in(client, MEMBER)
    assert set(_all_ids(client, workspace, TEAM)) == {ask["id"], other["id"]}


def test_another_workspace_is_unreachable(
    client: TestClient, workspace: str, statuses: Any, foreign_workspace: str
) -> None:
    """A caller cannot read another tenant's reference or pages, nor name its team under their own."""
    sign_in(client, MEMBER)
    create_issue(client, workspace)

    assert client.get(f"/api/workspaces/{foreign_workspace}/sync/reference").status_code in {403, 404}
    foreign = client.get(f"/api/workspaces/{foreign_workspace}/sync/issues", params={"team_id": FOREIGN_TEAM})
    assert foreign.status_code in {403, 404}
    crossed = client.get(f"/api/workspaces/{workspace}/sync/issues", params={"team_id": FOREIGN_TEAM})
    assert crossed.status_code == 404
    assert FOREIGN_TEAM not in {team["id"] for team in _reference(client, workspace)["teams"]}


def test_a_cursor_minted_for_one_team_does_not_page_another(
    client: TestClient, workspace: str, statuses: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cursor is bound to its workspace, team and phase; replayed elsewhere it starts that read over."""
    monkeypatch.setattr(workspace_sync, "SYNC_PAGE_SIZE", 1)
    sign_in(client, MEMBER)
    create_issue(client, workspace, title="One")
    create_issue(client, workspace, title="Two")
    elsewhere = create_issue(client, workspace, team_id=OTHER_TEAM, title="Elsewhere")
    cursor = _page(client, workspace, TEAM)["next_cursor"]
    assert cursor is not None

    replayed = _page(client, workspace, OTHER_TEAM, cursor=cursor)

    assert [row["id"] for row in replayed["issues"]] == [elsewhere["id"]]


def test_paging_hands_every_row_out_exactly_once(
    client: TestClient, workspace: str, statuses: Any, repositories: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Across partitions and page boundaries every open row appears once, and only the last page has a cursor."""
    monkeypatch.setattr(workspace_sync, "SYNC_PAGE_SIZE", 3)
    sign_in(client, MEMBER)
    created = [create_issue(client, workspace, title=f"Backlog {n}")["id"] for n in range(4)]
    created += [
        create_issue(client, workspace, title=f"Started {n}", status_id=statuses["started"].status_id)["id"]
        for n in range(3)
    ]
    created.append(create_issue(client, workspace, title="Triage", status_id=statuses["backlog"].status_id)["id"])
    triaged = repositories.issues.get(workspace, created[-1])
    repositories.issues.replace(triaged.model_copy(update={"in_triage": True}))

    pages: list[dict[str, Any]] = []
    cursor: Optional[str] = None
    while True:
        body = _page(client, workspace, TEAM, cursor=cursor)
        pages.append(body)
        cursor = body["next_cursor"]
        if cursor is None:
            break

    ids = [row["id"] for body in pages for row in body["issues"]]
    assert sorted(ids) == sorted(created)
    assert len(ids) == len(set(ids))
    assert len(pages) >= 3
    assert all(body["team_cursor"] is None for body in pages[:-1])
    assert pages[-1]["team_cursor"] is not None


def test_a_write_between_pages_is_caught_by_the_first_delta(
    client: TestClient, workspace: str, statuses: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The last page's cursor dates from the first page, so a delta from it returns what moved meanwhile."""
    monkeypatch.setattr(workspace_sync, "SYNC_PAGE_SIZE", 1)
    sign_in(client, MEMBER)
    first = create_issue(client, workspace, title="First")
    create_issue(client, workspace, title="Second")
    opening = _page(client, workspace, TEAM)
    assert opening["next_cursor"] is not None

    moved = client.patch(f"/api/workspaces/{workspace}/issues/{first['id']}", json={"title": "Renamed"})
    assert moved.status_code == 200, moved.text
    fresh = create_issue(client, workspace, title="Late")

    cursor: Optional[str] = opening["next_cursor"]
    last = opening
    while cursor is not None:
        last = _page(client, workspace, TEAM, cursor=cursor)
        cursor = last["next_cursor"]
    since = datetime.fromisoformat(last["team_cursor"])
    delta = client.get(
        f"/api/workspaces/{workspace}/issues", params={"team_id": TEAM, "updated_since": since.isoformat()}
    )

    assert delta.status_code == 200, delta.text
    changed = {row["id"]: row for row in delta.json()["issues"]}
    assert changed[first["id"]]["title"] == "Renamed"
    assert fresh["id"] in changed


def test_the_reference_carries_members_and_answers_304_when_unchanged(
    client: TestClient, workspace: str, statuses: Any
) -> None:
    """The members come along, and a poll with the body's own tag costs a 304."""
    sign_in(client, MEMBER)
    first = client.get(f"/api/workspaces/{workspace}/sync/reference")
    etag = first.headers["etag"]
    second = client.get(f"/api/workspaces/{workspace}/sync/reference", headers={"If-None-Match": etag})

    assert first.status_code == 200
    assert first.json()["etag"] == etag
    assert {OWNER, ADMIN, MEMBER, GUEST} <= {member["user_id"] for member in first.json()["members"]}
    assert second.status_code == 304


@pytest.mark.parametrize("revocation", ["suspended", "removed"])
def test_a_suspended_or_removed_member_is_refused(
    client: TestClient,
    workspace: str,
    statuses: Any,
    repositories: Any,
    monkeypatch: pytest.MonkeyPatch,
    revocation: Literal["suspended", "removed"],
) -> None:
    """Both bootstrap routes answer the workspace 404, even to a tag or resume cursor issued before the revocation."""
    monkeypatch.setattr(workspace_sync, "SYNC_PAGE_SIZE", 1)
    sign_in(client, MEMBER)
    create_issue(client, workspace, title="One")
    create_issue(client, workspace, title="Two")
    etag = client.get(f"/api/workspaces/{workspace}/sync/reference").headers["etag"]
    cursor = _page(client, workspace, TEAM)["next_cursor"]
    assert cursor is not None

    if revocation == "suspended":
        membership = repositories.memberships.get(workspace, MEMBER)
        repositories.memberships.put(membership.model_copy(update={"suspended_at": utc_now(), "suspended_by": OWNER}))
    else:
        repositories.memberships.remove_user(workspace, MEMBER)

    assert client.get(f"/api/workspaces/{workspace}/sync/reference").status_code == 404
    assert client.get(f"/api/workspaces/{workspace}/sync/reference", headers={"If-None-Match": etag}).status_code == 404
    issues = f"/api/workspaces/{workspace}/sync/issues"
    assert client.get(issues, params={"team_id": TEAM, "phase": "active"}).status_code == 404
    assert client.get(issues, params={"team_id": TEAM, "phase": "active", "cursor": cursor}).status_code == 404
