"""The list route: filters, sorts, the fan-out across teams, and cursors.

The fan-out is the part with no index behind it, so these hold that a merged page
is ordered by the requested sort rather than by whichever team was read first,
and that a cursor walks the whole set without repeating or dropping a row.
"""

from __future__ import annotations

import json
from typing import Any, Callable

import pytest
from fastapi.testclient import TestClient

from tests.domains.helpers import MEMBER, OWNER, sign_in
from tests.domains.issues.conftest import OTHER_TEAM, TEAM, create_issue


def _ids(body: Any) -> "list[str]":
    """Just the ids of a list response, which is what order assertions read."""
    return [row["id"] for row in body["issues"]]


def test_the_list_fans_out_across_every_visible_team(client: TestClient, workspace: str, statuses: Any) -> None:
    """With no `team_id`, the answer spans the workspace."""
    sign_in(client, OWNER)
    here = create_issue(client, workspace, title="Here")
    there = create_issue(client, workspace, team_id=OTHER_TEAM, title="There")

    listed = client.get(f"/api/workspaces/{workspace}/issues").json()

    assert set(_ids(listed)) == {here["id"], there["id"]}


def test_a_team_filter_narrows_to_one_team(client: TestClient, workspace: str, statuses: Any) -> None:
    """The indexed path, where the read is one query rather than a merge."""
    sign_in(client, OWNER)
    here = create_issue(client, workspace, title="Here")
    create_issue(client, workspace, team_id=OTHER_TEAM, title="There")

    listed = client.get(f"/api/workspaces/{workspace}/issues", params={"team_id": TEAM}).json()

    assert _ids(listed) == [here["id"]]


def test_assignee_me_resolves_to_the_caller(client: TestClient, workspace: str, statuses: Any) -> None:
    """`me` is the contract's spelling for the signed in caller."""
    sign_in(client, OWNER)
    mine = create_issue(client, workspace, title="Mine", assignee_id=OWNER)
    create_issue(client, workspace, title="Theirs", assignee_id=MEMBER)

    listed = client.get(f"/api/workspaces/{workspace}/issues", params={"assignee_id": "me"}).json()

    assert _ids(listed) == [mine["id"]]


def test_filters_narrow_by_status_priority_label_and_parent(
    client: TestClient, workspace: str, repositories: Any, statuses: Any
) -> None:
    """Each filter the contract names, applied against a seeded set."""
    from app.common.db.dynamo.team_config import Label, label_key, new_config_id

    label_id = new_config_id()
    repositories.team_config.create_label(
        Label(
            workspace_id=workspace,
            config_key=label_key(TEAM, label_id),
            team_id=TEAM,
            label_id=label_id,
            name="Bug",
            color="#ff0000",
        )
    )

    sign_in(client, OWNER)
    urgent = create_issue(client, workspace, title="Urgent", priority="urgent")
    labelled = create_issue(client, workspace, title="Labelled", label_ids=[label_id])
    parent = create_issue(client, workspace, title="Parent")
    child = create_issue(client, workspace, title="Child", parent_id=parent["id"])
    started = create_issue(client, workspace, title="Started", status_id=statuses["started"].status_id)

    base = f"/api/workspaces/{workspace}/issues"
    assert _ids(client.get(base, params={"priority": "urgent"}).json()) == [urgent["id"]]
    assert _ids(client.get(base, params={"label_id": label_id}).json()) == [labelled["id"]]
    assert _ids(client.get(base, params={"parent_id": parent["id"]}).json()) == [child["id"]]
    assert _ids(client.get(base, params={"status_id": statuses["started"].status_id}).json()) == [started["id"]]


def test_a_sub_issue_names_its_parent_on_the_page_or_off_it(client: TestClient, workspace: str, statuses: Any) -> None:
    """The parent key and title ride on a sub-issue whether or not the parent is listed beside it."""
    sign_in(client, OWNER)
    parent = create_issue(client, workspace, title="Parent work")
    child = create_issue(client, workspace, title="Child step", parent_id=parent["id"])
    base = f"/api/workspaces/{workspace}/issues"

    together = {row["id"]: row for row in client.get(base).json()["issues"]}
    apart = client.get(base, params={"parent_id": parent["id"]}).json()["issues"]

    assert (together[child["id"]]["parent_key"], together[child["id"]]["parent_title"]) == (
        parent["key"],
        "Parent work",
    )
    assert together[parent["id"]]["parent_key"] is None
    assert [(row["parent_key"], row["parent_title"]) for row in apart] == [(parent["key"], "Parent work")]


def test_the_query_matches_a_key_or_a_title_prefix(client: TestClient, workspace: str, statuses: Any) -> None:
    """`q` is a key or a title prefix, case insensitive, per the contract."""
    sign_in(client, OWNER)
    first = create_issue(client, workspace, title="Payments break on retry")
    create_issue(client, workspace, title="Unrelated")

    base = f"/api/workspaces/{workspace}/issues"
    assert _ids(client.get(base, params={"q": "payments"}).json()) == [first["id"]]
    assert _ids(client.get(base, params={"q": "abc-1"}).json()) == [first["id"]]
    assert _ids(client.get(base, params={"q": "break on"}).json()) == []


def test_key_asc_orders_by_number_within_a_team(client: TestClient, workspace: str, statuses: Any) -> None:
    """Numbers are numeric, so ten sorts after nine rather than before it."""
    sign_in(client, OWNER)
    created = [create_issue(client, workspace, title=f"Issue {n}") for n in range(1, 12)]

    listed = client.get(
        f"/api/workspaces/{workspace}/issues",
        params={"team_id": TEAM, "sort": "key_asc", "limit": 100},
    ).json()

    assert _ids(listed) == [row["id"] for row in created]


def test_priority_desc_puts_urgent_first_and_none_last(client: TestClient, workspace: str, statuses: Any) -> None:
    """The contract's ordering, with `none` a rank rather than an omission."""
    sign_in(client, OWNER)
    low = create_issue(client, workspace, title="Low", priority="low")
    urgent = create_issue(client, workspace, title="Urgent", priority="urgent")
    plain = create_issue(client, workspace, title="Plain")

    listed = client.get(f"/api/workspaces/{workspace}/issues", params={"sort": "priority_desc", "limit": 100}).json()

    assert _ids(listed) == [urgent["id"], low["id"], plain["id"]]


def test_priority_desc_breaks_ties_by_newest_created_not_last_updated(
    client: TestClient, workspace: str, statuses: Any
) -> None:
    """Editing an issue leaves its place in a priority bucket alone."""
    sign_in(client, OWNER)
    older = create_issue(client, workspace, title="Older", priority="high")
    newer = create_issue(client, workspace, title="Newer", priority="high")
    edited = client.patch(f"/api/workspaces/{workspace}/issues/{older['id']}", json={"title": "Older, edited"})
    assert edited.status_code == 200

    listed = client.get(f"/api/workspaces/{workspace}/issues", params={"sort": "priority_desc", "limit": 100}).json()

    assert _ids(listed) == [newer["id"], older["id"]]


def test_due_asc_puts_the_soonest_first_and_undated_last(client: TestClient, workspace: str, statuses: Any) -> None:
    """An issue with no due date sorts after every dated one rather than first."""
    sign_in(client, OWNER)
    later = create_issue(client, workspace, title="Later", due_date="2026-12-01")
    sooner = create_issue(client, workspace, title="Sooner", due_date="2026-01-01")
    undated = create_issue(client, workspace, title="Undated")

    listed = client.get(f"/api/workspaces/{workspace}/issues", params={"sort": "due_asc", "limit": 100}).json()

    assert _ids(listed) == [sooner["id"], later["id"], undated["id"]]


def test_a_cursor_walks_the_whole_set_without_repeating(client: TestClient, workspace: str, statuses: Any) -> None:
    """Paging through in twos visits every issue exactly once."""
    sign_in(client, OWNER)
    expected = {create_issue(client, workspace, title=f"Issue {n}")["id"] for n in range(6)}

    seen: "list[str]" = []
    cursor = None
    for _ in range(10):
        params: "dict[str, Any]" = {"limit": 2, "sort": "key_asc"}
        if cursor:
            params["cursor"] = cursor
        body = client.get(f"/api/workspaces/{workspace}/issues", params=params).json()
        seen.extend(_ids(body))
        cursor = body["next_cursor"]
        if not cursor:
            break

    assert cursor is None
    assert len(seen) == len(set(seen))
    assert set(seen) == expected


def test_a_filter_finds_an_issue_older_than_the_first_read_window(
    client: TestClient, workspace: str, statuses: Any
) -> None:
    """A filter matching only the oldest issue returns it, however many newer ones there are.

    A page of one used to read only the newest four issues of the team before
    filtering, so the urgent first issue was never seen.
    """
    sign_in(client, OWNER)
    oldest = create_issue(client, workspace, title="Oldest", priority="urgent")
    for n in range(6):
        create_issue(client, workspace, title=f"Newer {n}", priority="low")

    for sort in ("updated_desc", "created_desc", "key_asc"):
        body = client.get(
            f"/api/workspaces/{workspace}/issues", params={"priority": "urgent", "limit": 1, "sort": sort}
        ).json()
        assert _ids(body) == [oldest["id"]], sort
        assert body["next_cursor"] is None


def test_a_spent_scan_budget_hands_back_a_cursor_that_resumes_the_walk(
    client: TestClient, workspace: str, statuses: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When the budget and the fill bound stop the team walk, the cursor carries on across teams without a gap."""
    from app.common import issue_writes

    monkeypatch.setattr(issue_writes, "TEAM_SCAN_BUDGET", 2)
    monkeypatch.setattr(issue_writes, "LIST_FILL_BUDGET", issue_writes.FillBudget(rows=2, seconds=8.0))
    sign_in(client, OWNER)
    expected = {create_issue(client, workspace, title=f"Here {n}")["id"] for n in range(3)}
    expected |= {create_issue(client, workspace, team_id=OTHER_TEAM, title=f"There {n}")["id"] for n in range(2)}

    seen: "list[str]" = []
    cursor = None
    for _ in range(20):
        params: "dict[str, Any]" = {"limit": 50}
        if cursor:
            params["cursor"] = cursor
        body = client.get(f"/api/workspaces/{workspace}/issues", params=params).json()
        assert len(body["issues"]) <= 2
        seen.extend(_ids(body))
        cursor = body["next_cursor"]
        if not cursor:
            break

    assert cursor is None
    assert len(seen) == len(set(seen))
    assert set(seen) == expected


def _project_on(repositories: Any, workspace: str, team_id: str, name: str) -> str:
    """Seed one project on one team and answer its id.

    Args:
        repositories: The mocked repositories.
        workspace: The workspace the project belongs to.
        team_id: The one team the project spans.
        name: The project's name.

    Returns:
        The new project's id.
    """
    from app.common.db.dynamo.planning import Project, project_key

    project = Project(workspace_id=workspace, planning_key="", team_ids=[team_id], name=name, created_by=OWNER)
    project.planning_key = project_key(project.project_id)
    repositories.planning.create_project(project)
    return project.project_id


def _walk(client: TestClient, workspace: str, params: "dict[str, Any]") -> "tuple[list[list[str]], str | None]":
    """Every page one list query answers, following its cursor.

    Args:
        client: The signed in test client.
        workspace: The workspace to list.
        params: The query, without a cursor.

    Returns:
        The ids of each page in turn, and the last cursor, `None` once the walk ended.
    """
    pages: "list[list[str]]" = []
    cursor = None
    for _ in range(20):
        body = client.get(
            f"/api/workspaces/{workspace}/issues", params={**params, **({"cursor": cursor} if cursor else {})}
        ).json()
        pages.append(_ids(body))
        cursor = body["next_cursor"]
        if not cursor:
            break
    return pages, cursor


def test_a_project_filter_without_a_team_fills_its_first_page_past_the_scan_budget(
    client: TestClient, workspace: str, repositories: Any, statuses: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Projects whose issues sit past the first stretch of the walk still answer them on page one.

    The first stretch used to read only the unrelated team, so the page came back
    empty with a cursor (STUP-1012), and every project's issues needed another call.
    """
    from app.common import issue_writes

    monkeypatch.setattr(issue_writes, "TEAM_SCAN_BUDGET", 2)
    sign_in(client, OWNER)
    for n in range(3):
        create_issue(client, workspace, title=f"Unrelated {n}")
    projects = [_project_on(repositories, workspace, OTHER_TEAM, f"Project {n}") for n in range(3)]
    expected = {
        create_issue(client, workspace, team_id=OTHER_TEAM, title=f"Planned {n}", project_id=project)["id"]
        for project in projects
        for n in range(2)
    }

    pages, cursor = _walk(client, workspace, {"project_id": projects, "limit": 50})

    assert pages == [pages[0]]
    assert set(pages[0]) == expected
    assert cursor is None


def test_several_projects_in_one_team_page_disjointly_to_the_end(
    client: TestClient, workspace: str, repositories: Any, statuses: Any
) -> None:
    """A project filter holding several ids advances page by page over every match, then ends (STUP-1041)."""
    sign_in(client, OWNER)
    projects = [_project_on(repositories, workspace, TEAM, f"Project {n}") for n in range(3)]
    expected = {
        create_issue(client, workspace, title=f"Planned {n}", project_id=project)["id"]
        for project in projects
        for n in range(3)
    }
    create_issue(client, workspace, title="Unplanned")

    pages, cursor = _walk(
        client,
        workspace,
        {"team_id": TEAM, "project_id": projects, "status_category_not": ["completed", "cancelled"], "limit": 2},
    )
    seen = [issue_id for page in pages for issue_id in page]

    assert cursor is None
    assert all(pages)
    assert len(seen) == len(set(seen))
    assert set(seen) == expected


def test_a_cursor_from_another_query_is_ignored(client: TestClient, workspace: str, statuses: Any) -> None:
    """A cursor carries the scope it was minted under, so a foreign one restarts.

    Restarting is a correct answer where a 500 on a stale bookmark would not be.
    """
    sign_in(client, OWNER)
    for n in range(4):
        create_issue(client, workspace, title=f"Issue {n}")

    first = client.get(f"/api/workspaces/{workspace}/issues", params={"limit": 2, "sort": "key_asc"}).json()

    replayed = client.get(
        f"/api/workspaces/{workspace}/issues",
        params={"limit": 2, "sort": "created_desc", "cursor": first["next_cursor"]},
    ).json()

    assert len(replayed["issues"]) == 2


def test_a_malformed_cursor_starts_from_the_beginning(client: TestClient, workspace: str, statuses: Any) -> None:
    """A truncated bookmark is not a server error."""
    sign_in(client, OWNER)
    create_issue(client, workspace, title="Only one")

    body = client.get(f"/api/workspaces/{workspace}/issues", params={"cursor": "!!not-base64!!"}).json()

    assert len(body["issues"]) == 1


def test_the_limit_is_bounded(client: TestClient, workspace: str, statuses: Any) -> None:
    """The contract caps a page at a hundred, and the route enforces it."""
    sign_in(client, OWNER)

    assert client.get(f"/api/workspaces/{workspace}/issues", params={"limit": 101}).status_code == 422
    assert client.get(f"/api/workspaces/{workspace}/issues", params={"limit": 0}).status_code == 422


def _walk_content_groups(
    client: TestClient, workspace: str, between: "Callable[[int, list[str]], None]"
) -> "list[str]":
    """Every id a nested `content` group query answers, two to a page.

    Args:
        client: The signed in test client.
        workspace: The workspace to list.
        between: Run after each page but the last, with the page index and the ids seen so far.

    Returns:
        The ids in the order the pages answered them.
    """
    groups = json.dumps([{"match": "any", "content": "needle", "groups": [{"content": "haystack"}]}])
    seen: "list[str]" = []
    cursor = None
    for page in range(20):
        params: "dict[str, Any]" = {"limit": 2, "groups": groups}
        if cursor:
            params["cursor"] = cursor
        body = client.get(f"/api/workspaces/{workspace}/issues", params=params).json()
        seen.extend(_ids(body))
        cursor = body["next_cursor"]
        if not cursor:
            break
        between(page, seen)
    assert cursor is None
    return seen


def test_pages_stay_disjoint_when_a_new_match_lands_mid_walk(client: TestClient, workspace: str, statuses: Any) -> None:
    """An issue created between pages does not push a seen row onto the next page.

    An offset cursor counted rows into a set that had grown at the front, so the
    last row of one page came back first on the next.
    """
    sign_in(client, OWNER)
    expected = {create_issue(client, workspace, title=f"needle {n}")["id"] for n in range(3)}
    expected |= {create_issue(client, workspace, title=f"haystack {n}")["id"] for n in range(3)}
    create_issue(client, workspace, title="Unrelated")

    def add_match(page: int, seen: "list[str]") -> None:
        """Create one more matching issue after the first page."""
        if page == 0:
            create_issue(client, workspace, title="needle late")

    seen = _walk_content_groups(client, workspace, add_match)

    assert len(seen) == len(set(seen))
    assert expected <= set(seen)


def test_pages_stay_disjoint_when_an_unseen_match_is_updated_mid_walk(
    client: TestClient, workspace: str, statuses: Any
) -> None:
    """An issue edited between pages moves in the order without repeating a row or dropping an untouched one."""
    sign_in(client, OWNER)
    created = [create_issue(client, workspace, title=f"needle {n}")["id"] for n in range(3)]
    created += [create_issue(client, workspace, title=f"haystack {n}")["id"] for n in range(3)]
    edited: "list[str]" = []

    def edit_unseen(page: int, seen: "list[str]") -> None:
        """Edit the oldest matching issue not yet listed, moving it to the front of the newest first order."""
        if page == 0:
            target = next(issue_id for issue_id in created if issue_id not in seen)
            response = client.patch(f"/api/workspaces/{workspace}/issues/{target}", json={"priority": "high"})
            assert response.status_code == 200
            edited.append(target)

    seen = _walk_content_groups(client, workspace, edit_unseen)

    assert len(seen) == len(set(seen))
    assert set(created) - set(edited) <= set(seen)


def test_segmented_orders_page_like_one_page(client: TestClient, workspace: str, statuses: Any) -> None:
    """A reversed due date sort with closed issues last pages through the same order one big page gives.

    The cursor resumes after a place that names its segment, so the issues a
    reversed sort lists last and the closed issues listed newest closed first each
    page in their own order.
    """
    sign_in(client, OWNER)
    for n in range(3):
        create_issue(client, workspace, title=f"dated {n}", due_date=f"2026-01-0{n + 1}")
    for n in range(2):
        create_issue(client, workspace, title=f"undated {n}")
    for n in range(3):
        create_issue(client, workspace, title=f"done {n}", status_id=statuses["completed"].status_id)
    base = f"/api/workspaces/{workspace}/issues"
    params: "dict[str, Any]" = {"sort": "due_asc", "reverse": True, "completed_by_recency": True}
    whole = _ids(client.get(base, params={**params, "limit": 50}).json())
    paged: "list[str]" = []
    cursor = None
    for _ in range(20):
        body = client.get(base, params={**params, "limit": 2, **({"cursor": cursor} if cursor else {})}).json()
        paged.extend(_ids(body))
        cursor = body["next_cursor"]
        if not cursor:
            break

    assert len(whole) == 8
    assert paged == whole


def test_team_id_in_takes_a_team_key_and_refuses_one_naming_no_team(
    client: TestClient, workspace: str, statuses: Any
) -> None:
    """`team_id_in=XYZ` lists what the team's id lists, and an unknown key is a 400 naming it."""
    sign_in(client, OWNER)
    create_issue(client, workspace, title="Here")
    there = create_issue(client, workspace, team_id=OTHER_TEAM, title="There")

    by_key = client.get(f"/api/workspaces/{workspace}/issues", params={"team_id_in": "XYZ"})
    by_id = client.get(f"/api/workspaces/{workspace}/issues", params={"team_id_in": OTHER_TEAM})
    unknown = client.get(f"/api/workspaces/{workspace}/issues", params={"team_id_in": "NOPE"})

    assert _ids(by_key.json()) == _ids(by_id.json()) == [there["id"]]
    assert unknown.status_code == 400
    assert unknown.json()["error_code"] == "UNKNOWN_TEAM"
    assert "NOPE" in unknown.json()["message"]
