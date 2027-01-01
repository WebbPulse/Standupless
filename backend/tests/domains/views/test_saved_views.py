"""Saved view routes: listing by scope, creating, patching and deleting.

The property worth holding is that scope is derived rather than asserted. A caller
sends a team or does not, and everything else about who may read or change the
view follows from that plus the authorization context, so there is no field a
caller can set to widen their own reach.
"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient
from webbpulse.testing import count_dynamodb_reads

from tests.domains.helpers import ADMIN, GUEST, MEMBER, OWNER, add_team_member, make_team, sign_in
from tests.domains.views.conftest import OTHER_TEAM, TEAM, seed_issue


def create_view(client: TestClient, workspace: str, **payload: Any) -> "dict[str, Any]":
    """Save one view through the route, failing loudly on a refusal."""
    body: "dict[str, Any]" = {"name": "My view"}
    body.update(payload)
    response = client.post(f"/api/workspaces/{workspace}/views", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def test_a_view_with_no_team_is_personal(client: TestClient, workspace: str) -> None:
    """Scope comes from the absence of a team, not from the payload."""
    sign_in(client, MEMBER)

    view = create_view(client, workspace, name="Just mine")

    assert view["scope"] == "personal"
    assert view["team_id"] is None
    assert view["owner_id"] == MEMBER


def test_a_view_naming_a_team_is_a_team_view(client: TestClient, workspace: str) -> None:
    """Naming a team shares the view with everyone who can read that team."""
    sign_in(client, MEMBER)

    view = create_view(client, workspace, name="Team board", team_id=TEAM)

    assert view["scope"] == "team"
    assert view["team_id"] == TEAM


def test_another_members_personal_view_is_not_found(client: TestClient, workspace: str) -> None:
    """A personal view is invisible to everyone else, including an admin."""
    sign_in(client, MEMBER)
    view = create_view(client, workspace, name="Private")

    sign_in(client, ADMIN)
    response = client.get(f"/api/workspaces/{workspace}/views/{view['view_id']}")

    assert response.status_code == 404
    assert response.json()["error_code"] == "NOT_FOUND"


def test_a_guest_cannot_read_a_view_of_a_team_they_are_outside(client: TestClient, workspace: str) -> None:
    """The view of an invisible team is not found rather than refused."""
    sign_in(client, OWNER)
    view = create_view(client, workspace, name="Other team", team_id=OTHER_TEAM)

    sign_in(client, GUEST)
    response = client.get(f"/api/workspaces/{workspace}/views/{view['view_id']}")

    assert response.status_code == 404


def test_a_guest_reads_a_view_of_the_team_they_are_in(client: TestClient, workspace: str) -> None:
    """Team membership is what makes a shared view readable."""
    sign_in(client, OWNER)
    view = create_view(client, workspace, name="Our team", team_id=TEAM)

    sign_in(client, GUEST)
    response = client.get(f"/api/workspaces/{workspace}/views/{view['view_id']}")

    assert response.status_code == 200
    assert response.json()["view_id"] == view["view_id"]


def test_a_guest_cannot_save_a_view_on_a_team_they_are_outside(client: TestClient, workspace: str) -> None:
    """Creating a shared view needs membership in the team it is shared with."""
    sign_in(client, GUEST)

    response = client.post(
        f"/api/workspaces/{workspace}/views",
        json={"name": "Sneaky", "team_id": OTHER_TEAM},
    )

    assert response.status_code == 404


def test_a_reader_cannot_change_another_members_team_view(client: TestClient, workspace: str) -> None:
    """Readable is not writable: a found view the caller may not change is a 403.

    The guest can read this view because they are in the team, which is what
    makes the refusal a 403 rather than the 404 an invisible view would get.
    """
    sign_in(client, MEMBER)
    view = create_view(client, workspace, name="Mine to keep", team_id=TEAM)

    sign_in(client, GUEST)
    assert client.get(f"/api/workspaces/{workspace}/views/{view['view_id']}").status_code == 200

    response = client.patch(
        f"/api/workspaces/{workspace}/views/{view['view_id']}",
        json={"name": "Taken over"},
    )

    assert response.status_code == 403
    assert response.json()["error_code"] == "FORBIDDEN"


def test_a_team_admin_may_change_a_team_view_they_do_not_own(client: TestClient, workspace: str) -> None:
    """A shared view is the team's, so its admins may curate it."""
    sign_in(client, MEMBER)
    view = create_view(client, workspace, name="Draft", team_id=TEAM)

    sign_in(client, ADMIN)
    response = client.patch(
        f"/api/workspaces/{workspace}/views/{view['view_id']}",
        json={"name": "Curated"},
    )

    assert response.status_code == 200
    assert response.json()["name"] == "Curated"


def test_the_owner_may_change_their_own_personal_view(client: TestClient, workspace: str) -> None:
    """The ordinary case: a member curates what they saved."""
    sign_in(client, MEMBER)
    view = create_view(client, workspace, name="Before")

    response = client.patch(
        f"/api/workspaces/{workspace}/views/{view['view_id']}",
        json={"name": "After", "sort": "created_desc"},
    )

    assert response.status_code == 200
    assert response.json()["name"] == "After"
    assert response.json()["sort"] == "created_desc"


def test_a_patch_may_clear_the_grouping(client: TestClient, workspace: str) -> None:
    """`group_by` is nullable, so sending null is how a view is ungrouped."""
    sign_in(client, MEMBER)
    view = create_view(client, workspace, name="Grouped", group_by="assignee")
    assert view["group_by"] == "assignee"

    response = client.patch(
        f"/api/workspaces/{workspace}/views/{view['view_id']}",
        json={"group_by": None},
    )

    assert response.status_code == 200
    assert response.json()["group_by"] is None


def test_an_unknown_filter_key_is_rejected(client: TestClient, workspace: str) -> None:
    """The filter is a fixed set of keys, so a typo fails rather than matching all."""
    sign_in(client, MEMBER)

    response = client.post(
        f"/api/workspaces/{workspace}/views",
        json={"name": "Typo", "filter": {"assigne_id": MEMBER}},
    )

    assert response.status_code == 422
    assert response.json()["error_code"] == "INVALID_FILTER"


def test_relative_date_bounds_are_kept_as_written(client: TestClient, workspace: str) -> None:
    """A relative bound is stored as sent, and an absolute day beside it is untouched."""
    sign_in(client, MEMBER)
    sent = {"created_after": "-2w", "due_before": "+7d", "completed_after": "today", "updated_before": "2026-10-01"}

    view = create_view(client, workspace, name="This fortnight", filter=sent)

    assert view["filter"] == sent


def test_a_malformed_relative_date_bound_is_rejected(client: TestClient, workspace: str) -> None:
    """A relative bound that does not parse is `INVALID_FILTER`, groups included."""
    sign_in(client, MEMBER)

    for bad in ({"created_after": "-2weeks"}, {"groups": [{"due_before": "soon"}]}):
        response = client.post(f"/api/workspaces/{workspace}/views", json={"name": "Typo", "filter": bad})
        assert response.status_code == 422, bad
        assert response.json()["error_code"] == "INVALID_FILTER"


def test_a_known_filter_key_is_kept(client: TestClient, workspace: str) -> None:
    """A stored filter round trips, because running one is the issue list's job."""
    sign_in(client, MEMBER)

    view = create_view(client, workspace, name="Mine open", filter={"assignee_id": "me", "priority": "high"})

    assert view["filter"] == {"assignee_id": "me", "priority": "high"}


def test_listing_mine_leaves_out_team_views(client: TestClient, workspace: str) -> None:
    """The default scope is the caller's own saved views."""
    sign_in(client, MEMBER)
    create_view(client, workspace, name="Personal")
    create_view(client, workspace, name="Shared", team_id=TEAM)

    response = client.get(f"/api/workspaces/{workspace}/views")

    assert response.status_code == 200
    assert [row["name"] for row in response.json()["views"]] == ["Personal"]


def test_listing_all_merges_personal_and_visible_team_views(client: TestClient, workspace: str) -> None:
    """`all` is what the caller may read, built rather than filtered."""
    sign_in(client, OWNER)
    create_view(client, workspace, name="Owner shared", team_id=OTHER_TEAM)

    sign_in(client, GUEST)
    create_view(client, workspace, name="Guest personal")
    create_view(client, workspace, name="Guest shared", team_id=TEAM)

    response = client.get(f"/api/workspaces/{workspace}/views", params={"scope": "all"})

    assert response.status_code == 200
    assert [row["name"] for row in response.json()["views"]] == ["Guest personal", "Guest shared"]


def test_listing_over_several_teams_leaves_out_a_team_the_caller_cannot_see(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """The one read over every team's views answers only the caller's teams, a private team's views included in none."""
    third = "01JB0000000000000000000TM3"
    private = "01JB0000000000000000000TM4"
    for team_id, key in ((third, "THR"), (private, "PRV")):
        make_team(repositories, workspace, team_id, key)
    add_team_member(repositories, workspace, third, GUEST, "member")
    sign_in(client, OWNER)
    for name, team_id in (("In team", TEAM), ("In other", OTHER_TEAM), ("In third", third), ("In private", private)):
        create_view(client, workspace, name=name, team_id=team_id)
    repositories.memberships.set_team_private(workspace, private, True)

    listed: dict[str, list[str]] = {}
    for user_id in (GUEST, MEMBER, OWNER):
        sign_in(client, user_id)
        for scope in ("team", "all"):
            response = client.get(f"/api/workspaces/{workspace}/views", params={"scope": scope})
            assert response.status_code == 200, response.text
            listed[f"{user_id} {scope}"] = [row["name"] for row in response.json()["views"]]

    everyone = ["In other", "In team", "In third"]
    assert listed == {
        f"{GUEST} team": ["In team", "In third"],
        f"{GUEST} all": ["In team", "In third"],
        f"{MEMBER} team": everyone,
        f"{MEMBER} all": everyone,
        f"{OWNER} team": everyone,
        f"{OWNER} all": everyone,
    }


def test_listing_takes_the_same_reads_however_many_teams_there_are(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """Ten more teams, each with a view, add no read to the list."""
    sign_in(client, OWNER)
    create_view(client, workspace, name="First", team_id=TEAM)
    params = {"scope": "all"}
    client.get(f"/api/workspaces/{workspace}/views", params=params)
    with count_dynamodb_reads() as few:
        client.get(f"/api/workspaces/{workspace}/views", params=params)
    for index in range(10):
        team_id = f"01JB0000000000000000000M{index:02d}"
        make_team(repositories, workspace, team_id, f"MO{index}")
        create_view(client, workspace, name=f"View {index}", team_id=team_id)

    with count_dynamodb_reads() as many:
        response = client.get(f"/api/workspaces/{workspace}/views", params=params)

    assert len(response.json()["views"]) == 11
    assert many.total == few.total, many.describe()


def test_each_team_answers_its_oldest_views_up_to_the_limit(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """The one read keeps the bound on any one team's views that a read per team had."""
    sign_in(client, OWNER)
    made = {
        team_id: [create_view(client, workspace, name=f"{index}", team_id=team_id)["view_id"] for index in range(3)]
        for team_id in (TEAM, OTHER_TEAM)
    }

    rows = repositories.views.list_for_teams(workspace, [TEAM, OTHER_TEAM], limit=2)

    found = {team_id: [row.view_id for row in rows if row.team_id == team_id] for team_id in made}
    assert found == {team_id: sorted(ids)[:2] for team_id, ids in made.items()}
    assert repositories.views.list_for_teams(workspace, []) == []


def test_listing_team_views_of_an_invisible_team_is_not_found(client: TestClient, workspace: str) -> None:
    """Naming a team a guest is outside of is a 404, not an empty list."""
    sign_in(client, GUEST)

    response = client.get(
        f"/api/workspaces/{workspace}/views",
        params={"scope": "team", "team_id": OTHER_TEAM},
    )

    assert response.status_code == 404


def test_deleting_a_view_removes_it(client: TestClient, workspace: str) -> None:
    """Delete answers 204 and the view stops being readable."""
    sign_in(client, MEMBER)
    view = create_view(client, workspace, name="Temporary")

    assert client.delete(f"/api/workspaces/{workspace}/views/{view['view_id']}").status_code == 204
    assert client.get(f"/api/workspaces/{workspace}/views/{view['view_id']}").status_code == 404


def test_a_non_member_sees_no_views_at_all(client: TestClient, workspace: str) -> None:
    """Someone outside the workspace gets the same answer as for a missing one."""
    sign_in(client, "01JB000000000000000000OUTS")

    response = client.get(f"/api/workspaces/{workspace}/views")

    assert response.status_code == 404


def test_the_my_issues_filter_keys_are_kept(client: TestClient, workspace: str) -> None:
    """A view can be saved as created by me or subscribed by me, like the My issues tabs."""
    sign_in(client, MEMBER)

    view = create_view(client, workspace, name="Mine", filter={"creator_id": "me", "subscriber_id": "me"})

    assert view["filter"]["creator_id"] == "me"
    assert view["filter"]["subscriber_id"] == "me"


def test_a_json_boolean_is_blocked_round_trips_and_runs_like_the_list(
    client: TestClient, issues_client: TestClient, workspace: str
) -> None:
    """`is_blocked` sent as JSON true is stored as the text the list takes and selects the same rows."""
    sign_in(issues_client, MEMBER)
    blocker = seed_issue(issues_client, workspace, title="Blocker")
    blocked = seed_issue(issues_client, workspace, title="Blocked")
    seed_issue(issues_client, workspace, title="Free")
    linked = issues_client.post(
        f"/api/workspaces/{workspace}/issues/{blocker['id']}/links",
        json={"type": "blocks", "target_issue_id": blocked["id"]},
    )
    assert linked.status_code == 201, linked.text

    sign_in(client, MEMBER)
    view = create_view(client, workspace, name="Blocked", team_id=TEAM, filter={"is_blocked": True})
    patched = client.patch(
        f"/api/workspaces/{workspace}/views/{view['view_id']}",
        json={"filter": {"is_blocked": False}},
    )
    assert patched.status_code == 200, patched.text

    assert view["filter"] == {"is_blocked": "true"}
    assert patched.json()["filter"] == {"is_blocked": "false"}
    base = f"/api/workspaces/{workspace}/issues"
    by_view = issues_client.get(base, params={"team_id": TEAM, **view["filter"]}).json()["issues"]
    by_list = issues_client.get(base, params={"team_id": TEAM, "is_blocked": "true"}).json()["issues"]
    assert [row["id"] for row in by_view] == [row["id"] for row in by_list] == [blocked["id"]]


def test_a_view_keeps_condition_groups_two_levels_deep(client: TestClient, workspace: str) -> None:
    """Groups round trip with their booleans normalized, a third level and a search inside are refused."""
    sign_in(client, MEMBER)
    nested = [{"match": "any", "priority": "urgent", "groups": [{"is_blocked": True, "assignee_id": "me"}]}]

    view = create_view(client, workspace, name="Grouped", filter={"groups": nested})
    deep = client.post(
        f"/api/workspaces/{workspace}/views",
        json={"name": "Deep", "filter": {"groups": [{"groups": [{"groups": [{"priority": "low"}]}]}]}},
    )
    searched = client.post(
        f"/api/workspaces/{workspace}/views",
        json={"name": "Searched", "filter": {"groups": [{"q": "token"}]}},
    )

    assert view["filter"]["groups"] == [
        {"match": "any", "priority": "urgent", "groups": [{"is_blocked": "true", "assignee_id": "me"}]}
    ]
    assert deep.status_code == 422
    assert deep.json()["error_code"] == "INVALID_FILTER"
    assert searched.status_code == 422
    assert searched.json()["error_code"] == "INVALID_FILTER"


def test_the_new_filter_keys_are_kept(client: TestClient, workspace: str) -> None:
    """Content, completed dates, label all, sub-issues and subscriber exclusion all store as sent."""
    sign_in(client, MEMBER)
    wanted = {
        "content": "token",
        "content_not": "flaky",
        "completed_after": "2026-01-01",
        "completed_before": "2026-12-31",
        "label_id_all": ["01JB0000000000000000000LB1", "01JB0000000000000000000LB2"],
        "has_sub_issues": "true",
        "subscriber_id_not": MEMBER,
        "match": "any",
    }

    view = create_view(client, workspace, name="Everything", filter=wanted)

    assert view["filter"] == wanted
