"""The anonymous share reads: one token, one target, and nothing around it.

These routes take no credential but the token in the body, so the tests that matter
are the ones proving a token cannot be widened. A token for one issue must not
reach a second issue, a token for a view must not answer the issue route, and a
revoked or expired token must resolve to nothing.

Every refusal is the same 404. A reader probing with guessed tokens must not be
able to tell a revoked link from an expired one from a value that was never minted,
because each distinction would be a signal about what exists.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.domains.views.schemas.share import MAX_SHARE_TOKEN_LENGTH
from tests.domains.helpers import GUEST, MEMBER, add_team_member, sign_in, sign_out
from tests.domains.views.conftest import OTHER_TEAM, TEAM, seed_issue

pytestmark = pytest.mark.usefixtures("standard_plan")


def mint(client: TestClient, workspace_id: str, **payload: Any) -> dict[str, Any]:
    """Mint one share link as a member, then drop the session."""
    sign_in(client, MEMBER)
    created = client.post(f"/api/workspaces/{workspace_id}/share-links", json=payload)
    assert created.status_code == 201, created.text
    sign_out(client)
    return created.json()


def test_a_token_resolves_to_its_target(client: TestClient, issues_client: TestClient, workspace: str) -> None:
    """The heading read names the issue, its team and its workspace."""
    sign_in(issues_client, MEMBER)
    issue = seed_issue(issues_client, workspace, title="A shared issue")
    link = mint(client, workspace, target_type="issue", target_id=issue["id"])

    response = client.post("/api/shared/target", json={"token": link["token"]})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["target_type"] == "issue"
    assert body["title"] == "A shared issue"
    assert body["team_name"] == "Abc"


def test_a_shared_issue_reads_anonymously(client: TestClient, issues_client: TestClient, workspace: str) -> None:
    """The issue route answers with no session at all."""
    sign_in(issues_client, MEMBER)
    issue = seed_issue(issues_client, workspace, title="A shared issue")
    link = mint(client, workspace, target_type="issue", target_id=issue["id"])

    response = client.post("/api/shared/issue", json={"token": link["token"]})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["title"] == "A shared issue"
    assert body["issue_key"] == issue["key"]


def test_a_shared_issue_never_carries_internal_fields(
    client: TestClient, issues_client: TestClient, workspace: str
) -> None:
    """The public shape is declared separately, so no internal id leaks into it.

    The two families of schema are never derived from each other by exclusion, and
    this is what holds that: adding a field to the member-facing model must not be
    able to widen what an anonymous reader sees.
    """
    sign_in(issues_client, MEMBER)
    issue = seed_issue(issues_client, workspace, title="A shared issue", assignee_id=MEMBER)
    link = mint(client, workspace, target_type="issue", target_id=issue["id"])

    body = client.post("/api/shared/issue", json={"token": link["token"]}).json()

    for leaked in ("workspace_id", "team_id", "created_by", "assignee_id", "id", "issue_id"):
        assert leaked not in body, f"{leaked} reached an anonymous reader"


def test_a_shared_issue_names_people_without_identifying_them(
    client: TestClient, issues_client: TestClient, workspace: str
) -> None:
    """An assignee shows as a display name, never as an id or an email address."""
    sign_in(issues_client, MEMBER)
    issue = seed_issue(issues_client, workspace, assignee_id=MEMBER)
    link = mint(client, workspace, target_type="issue", target_id=issue["id"])

    body = client.post("/api/shared/issue", json={"token": link["token"]}).json()

    assert body["assignee_name"] == "Mo Member"
    assert "@" not in str(body["assignee_name"])
    assert MEMBER not in str(body)


def test_a_token_for_one_issue_cannot_reach_another(
    client: TestClient, issues_client: TestClient, workspace: str
) -> None:
    """There is no identifier but the token, so a second issue is unreachable.

    Asserted as a property of the answer rather than by trying a second id, because
    the routes take no id to try: this pins that the body describes exactly the one
    issue the token was minted for.
    """
    sign_in(issues_client, MEMBER)
    shared = seed_issue(issues_client, workspace, title="Shared")
    secret = seed_issue(issues_client, workspace, title="Not shared")
    link = mint(client, workspace, target_type="issue", target_id=shared["id"])

    body = client.post("/api/shared/issue", json={"token": link["token"]}).json()

    assert body["title"] == "Shared"
    assert "Not shared" not in str(body)
    assert secret["id"] not in str(body)


def test_an_issue_token_is_refused_by_the_view_route(
    client: TestClient, issues_client: TestClient, workspace: str
) -> None:
    """A token of the wrong kind answers the shared 404 rather than a 400."""
    sign_in(issues_client, MEMBER)
    issue = seed_issue(issues_client, workspace)
    link = mint(client, workspace, target_type="issue", target_id=issue["id"])

    assert client.post("/api/shared/view", json={"token": link["token"]}).status_code == 404


def test_an_unknown_token_is_a_404(client: TestClient, workspace: str) -> None:
    """A token that was never minted resolves to nothing."""
    assert client.post("/api/shared/target", json={"token": "not-a-real-token"}).status_code == 404
    assert client.post("/api/shared/issue", json={"token": "not-a-real-token"}).status_code == 404
    assert client.post("/api/shared/view", json={"token": "not-a-real-token"}).status_code == 404


@pytest.mark.parametrize("read", ["target", "issue", "view"])
def test_a_token_is_refused_alike_in_the_body_and_in_the_path(client: TestClient, workspace: str, read: str) -> None:
    """A bad token gets the same status and error code whichever form carries it."""
    suffix = "" if read == "target" else f"/{read}"
    in_path = client.get(f"/api/shared/not-a-real-token{suffix}")
    in_body = client.post(f"/api/shared/{read}", json={"token": "not-a-real-token"})

    assert in_body.status_code == in_path.status_code == 404
    assert in_body.json()["error_code"] == in_path.json()["error_code"] == "NOT_FOUND"
    assert in_body.json()["message"] == in_path.json()["message"]


@pytest.mark.parametrize("read", ["target", "issue", "view"])
def test_a_read_without_a_token_is_invalid(client: TestClient, workspace: str, read: str) -> None:
    """A missing or empty token is a validation failure rather than a lookup."""
    assert client.post(f"/api/shared/{read}", json={}).status_code == 422
    assert client.post(f"/api/shared/{read}", json={"token": ""}).status_code == 422


@pytest.mark.parametrize("read", ["target", "issue", "view"])
def test_a_read_refuses_a_field_it_does_not_know(
    client: TestClient, issues_client: TestClient, workspace: str, read: str
) -> None:
    """A live token does not carry an unknown field past validation."""
    sign_in(issues_client, MEMBER)
    issue = seed_issue(issues_client, workspace)
    token = mint(client, workspace, target_type="issue", target_id=issue["id"])["token"]

    response = client.post(f"/api/shared/{read}", json={"token": token, "workspace_id": workspace})

    assert response.status_code == 422, response.text


@pytest.mark.parametrize("read", ["target", "issue", "view"])
def test_a_read_bounds_the_token_length(client: TestClient, workspace: str, read: str) -> None:
    """A token at the limit is looked up, and one past it is refused unread."""
    at_limit = client.post(f"/api/shared/{read}", json={"token": "a" * MAX_SHARE_TOKEN_LENGTH})
    past_limit = client.post(f"/api/shared/{read}", json={"token": "a" * (MAX_SHARE_TOKEN_LENGTH + 1)})

    assert at_limit.status_code == 404
    assert past_limit.status_code == 422


def test_the_old_path_form_still_reads_an_issue(client: TestClient, issues_client: TestClient, workspace: str) -> None:
    """A page loaded before the body reads existed gets the answers they give."""
    sign_in(issues_client, MEMBER)
    issue = seed_issue(issues_client, workspace, title="Read by path")
    token = mint(client, workspace, target_type="issue", target_id=issue["id"])["token"]

    target = client.get(f"/api/shared/{token}")
    shared = client.get(f"/api/shared/{token}/issue")

    assert target.status_code == shared.status_code == 200
    assert target.json() == client.post("/api/shared/target", json={"token": token}).json()
    assert shared.json() == client.post("/api/shared/issue", json={"token": token}).json()


def test_the_old_path_form_still_pages_a_listing(client: TestClient, issues_client: TestClient, workspace: str) -> None:
    """The path form reads the same pages, and a cursor from it continues in the body form."""
    sign_in(issues_client, MEMBER)
    for index in range(3):
        seed_issue(issues_client, workspace, title=f"Issue {index}")
    token = mint(client, workspace, target_type="filter", target_id=TEAM, filter={"team_id": TEAM})["token"]

    first = client.get(f"/api/shared/{token}/view", params={"limit": 2})
    assert first.status_code == 200, first.text
    rest = client.post("/api/shared/view", json={"token": token, "cursor": first.json()["next_cursor"]})

    assert len(first.json()["issues"]) == 2
    assert len(rest.json()["issues"]) == 1


def test_the_supported_reads_keep_the_token_out_of_the_path() -> None:
    """Every share read that puts the token in its path is marked deprecated."""
    from scripts.export_openapi import document

    paths: dict[str, dict[str, Any]] = document()["paths"]
    reads = {path: operations for path, operations in paths.items() if path.startswith("/api/shared/")}

    supported = {
        (method, path)
        for path, operations in reads.items()
        for method, operation in operations.items()
        if not operation.get("deprecated", False)
    }

    assert supported == {("post", "/api/shared/target"), ("post", "/api/shared/issue"), ("post", "/api/shared/view")}


def test_a_revoked_token_stops_reading(client: TestClient, issues_client: TestClient, workspace: str) -> None:
    """Revoking closes the anonymous read immediately, with no cache to wait out."""
    sign_in(issues_client, MEMBER)
    issue = seed_issue(issues_client, workspace)
    link = mint(client, workspace, target_type="issue", target_id=issue["id"])

    assert client.post("/api/shared/issue", json={"token": link["token"]}).status_code == 200

    sign_in(client, MEMBER)
    client.delete(f"/api/workspaces/{workspace}/share-links/{link['token_hash']}")
    sign_out(client)

    assert client.post("/api/shared/issue", json={"token": link["token"]}).status_code == 404


def test_the_answer_does_not_depend_on_who_is_asking(
    client: TestClient, issues_client: TestClient, workspace: str
) -> None:
    """A signed in reader gets the same body an anonymous one does.

    A share that rendered differently for a member would turn the link into a way to
    probe membership, so the two answers have to be byte identical.
    """
    sign_in(issues_client, MEMBER)
    issue = seed_issue(issues_client, workspace, title="A shared issue")
    link = mint(client, workspace, target_type="issue", target_id=issue["id"])

    anonymous = client.post("/api/shared/issue", json={"token": link["token"]}).json()
    sign_in(client, GUEST)
    as_member = client.post("/api/shared/issue", json={"token": link["token"]}).json()

    assert anonymous == as_member


def test_a_shared_view_pages_its_issues(client: TestClient, issues_client: TestClient, workspace: str) -> None:
    """A view token answers a page of summaries from its own team."""
    sign_in(issues_client, MEMBER)
    seed_issue(issues_client, workspace, title="In the view")

    sign_in(client, MEMBER)
    view = client.post(
        f"/api/workspaces/{workspace}/views",
        json={"name": "A shared view", "team_id": TEAM},
    )
    assert view.status_code == 201, view.text
    sign_out(client)

    link = mint(client, workspace, target_type="view", target_id=view.json()["view_id"])
    response = client.post("/api/shared/view", json={"token": link["token"]})

    assert response.status_code == 200, response.text
    titles = [row["title"] for row in response.json()["issues"]]
    assert "In the view" in titles


def test_a_shared_view_stays_inside_its_own_team(client: TestClient, issues_client: TestClient, workspace: str) -> None:
    """Issues of another team never appear, whatever the view was edited to."""
    sign_in(issues_client, MEMBER)
    seed_issue(issues_client, workspace, team_id=TEAM, title="Inside")
    seed_issue(issues_client, workspace, team_id=OTHER_TEAM, title="Outside")

    sign_in(client, MEMBER)
    view = client.post(
        f"/api/workspaces/{workspace}/views",
        json={"name": "A shared view", "team_id": TEAM},
    )
    sign_out(client)

    link = mint(client, workspace, target_type="view", target_id=view.json()["view_id"])
    body = client.post("/api/shared/view", json={"token": link["token"]}).json()

    titles = [row["title"] for row in body["issues"]]
    assert "Inside" in titles
    assert "Outside" not in titles


def _team_view(client: TestClient, workspace: str, **payload: Any) -> str:
    """Create one team view as a member and answer its id."""
    sign_in(client, MEMBER)
    body: dict[str, Any] = {"name": "A shared view", "team_id": TEAM}
    body.update(payload)
    view = client.post(f"/api/workspaces/{workspace}/views", json=body)
    assert view.status_code == 201, view.text
    sign_out(client)
    return str(view.json()["view_id"])


def test_a_shared_view_shows_only_what_its_filter_selects(
    client: TestClient, issues_client: TestClient, workspace: str
) -> None:
    """A view filtered to urgent issues shares the urgent ones and nothing else."""
    sign_in(issues_client, MEMBER)
    seed_issue(issues_client, workspace, title="Urgent one", priority="urgent")
    seed_issue(issues_client, workspace, title="Quiet one", priority="low")

    view_id = _team_view(client, workspace, filter={"team_id": TEAM, "priority": ["urgent"]})
    link = mint(client, workspace, target_type="view", target_id=view_id)
    body = client.post("/api/shared/view", json={"token": link["token"]}).json()

    titles = [row["title"] for row in body["issues"]]
    assert titles == ["Urgent one"]


def test_a_shared_view_follows_its_saved_sort(client: TestClient, issues_client: TestClient, workspace: str) -> None:
    """The listing reads in the view's own sort rather than the table's order."""
    sign_in(issues_client, MEMBER)
    seed_issue(issues_client, workspace, title="Low", priority="low")
    seed_issue(issues_client, workspace, title="Urgent", priority="urgent")
    seed_issue(issues_client, workspace, title="Medium", priority="medium")

    view_id = _team_view(client, workspace, sort="priority_desc")
    link = mint(client, workspace, target_type="view", target_id=view_id)
    body = client.post("/api/shared/view", json={"token": link["token"]}).json()

    assert [row["title"] for row in body["issues"]] == ["Urgent", "Medium", "Low"]


def test_a_shared_view_follows_a_start_date_sort(client: TestClient, issues_client: TestClient, workspace: str) -> None:
    """The start date sort reads earliest first with unscheduled issues last, as the member list does."""
    sign_in(issues_client, MEMBER)
    seed_issue(issues_client, workspace, title="Unscheduled")
    seed_issue(issues_client, workspace, title="Later", start_date="2026-12-01")
    seed_issue(issues_client, workspace, title="Sooner", start_date="2026-01-01")

    view_id = _team_view(client, workspace, sort="start_asc")
    link = mint(client, workspace, target_type="view", target_id=view_id)
    body = client.post("/api/shared/view", json={"token": link["token"]}).json()

    assert [row["title"] for row in body["issues"]] == ["Sooner", "Later", "Unscheduled"]


def test_a_shared_view_breaks_priority_ties_by_newest_created(
    client: TestClient, issues_client: TestClient, workspace: str
) -> None:
    """An edit to an older issue does not lift it above a newer one of the same priority."""
    sign_in(issues_client, MEMBER)
    older = seed_issue(issues_client, workspace, title="Older", priority="high")
    seed_issue(issues_client, workspace, title="Newer", priority="high")
    edited = issues_client.patch(f"/api/workspaces/{workspace}/issues/{older['id']}", json={"body": "Edited"})
    assert edited.status_code == 200

    view_id = _team_view(client, workspace, sort="priority_desc")
    link = mint(client, workspace, target_type="view", target_id=view_id)
    body = client.post("/api/shared/view", json={"token": link["token"]}).json()

    assert [row["title"] for row in body["issues"]] == ["Newer", "Older"]


def test_a_shared_view_pages_with_an_offset_cursor(
    client: TestClient, issues_client: TestClient, workspace: str
) -> None:
    """A second page continues the first rather than repeating it."""
    sign_in(issues_client, MEMBER)
    for index in range(3):
        seed_issue(issues_client, workspace, title=f"Issue {index}")

    view_id = _team_view(client, workspace, sort="key_asc")
    link = mint(client, workspace, target_type="view", target_id=view_id)

    first = client.post("/api/shared/view", json={"token": link["token"], "limit": 2}).json()
    assert len(first["issues"]) == 2
    assert first["next_cursor"]
    second = client.post(
        "/api/shared/view", json={"token": link["token"], "limit": 2, "cursor": first["next_cursor"]}
    ).json()
    assert [row["title"] for row in second["issues"]] == ["Issue 2"]
    assert second["next_cursor"] is None


def test_a_filter_link_snapshots_an_unsaved_filter(
    client: TestClient, issues_client: TestClient, workspace: str
) -> None:
    """A filter link lists what the filter selected in its team, read anonymously."""
    sign_in(issues_client, MEMBER)
    seed_issue(issues_client, workspace, title="Urgent one", priority="urgent")
    seed_issue(issues_client, workspace, title="Quiet one", priority="low")
    seed_issue(issues_client, workspace, team_id=OTHER_TEAM, title="Elsewhere", priority="urgent")

    link = mint(
        client,
        workspace,
        target_type="filter",
        target_id=TEAM,
        filter={"team_id": TEAM, "priority": ["urgent"]},
        sort="updated_desc",
        title="Urgent work",
    )
    assert link["target_type"] == "filter"
    assert link["title"] == "Urgent work"

    heading = client.post("/api/shared/target", json={"token": link["token"]}).json()
    assert heading["target_type"] == "view"
    assert heading["title"] == "Urgent work"

    body = client.post("/api/shared/view", json={"token": link["token"]}).json()
    assert [row["title"] for row in body["issues"]] == ["Urgent one"]
    assert client.post("/api/shared/issue", json={"token": link["token"]}).status_code == 404


def test_a_filter_link_defaults_its_title_to_the_team(client: TestClient, workspace: str) -> None:
    """A filter link nobody named takes its team's name."""
    link = mint(client, workspace, target_type="filter", target_id=TEAM, filter={})
    assert link["title"] == "Abc issues"


def test_a_filter_link_cannot_name_another_team(client: TestClient, workspace: str) -> None:
    """A filter whose team_id differs from the link's team is refused, not widened."""
    sign_in(client, MEMBER)
    response = client.post(
        f"/api/workspaces/{workspace}/share-links",
        json={"target_type": "filter", "target_id": TEAM, "filter": {"team_id": OTHER_TEAM}},
    )
    assert response.status_code == 422, response.text


def test_a_filter_link_refuses_an_unknown_filter_key(client: TestClient, workspace: str) -> None:
    """The snapshot is held to the saved view filter's own keys."""
    sign_in(client, MEMBER)
    response = client.post(
        f"/api/workspaces/{workspace}/share-links",
        json={"target_type": "filter", "target_id": TEAM, "filter": {"workspace_id": "elsewhere"}},
    )
    assert response.status_code == 422, response.text
    assert response.json()["error_code"] == "INVALID_FILTER"


def test_a_filter_link_bounds_its_values(client: TestClient, workspace: str) -> None:
    """A snapshot carrying an oversized value list is refused before it is stored."""
    sign_in(client, MEMBER)
    response = client.post(
        f"/api/workspaces/{workspace}/share-links",
        json={"target_type": "filter", "target_id": TEAM, "filter": {"label_id": [f"l{i}" for i in range(51)]}},
    )
    assert response.status_code == 422, response.text


def test_a_filter_link_needs_a_visible_team(client: TestClient, workspace: str) -> None:
    """A team the caller cannot see answers the same 404 an absent one does."""
    sign_in(client, MEMBER)
    response = client.post(
        f"/api/workspaces/{workspace}/share-links",
        json={"target_type": "filter", "target_id": "no-such-team", "filter": {}},
    )
    assert response.status_code == 404, response.text


def test_a_shared_issue_carries_tokens_for_its_embeds(
    client: TestClient, issues_client: TestClient, workspace: str
) -> None:
    """Every embed the body and comments name gets a token bound to the shared issue."""
    from app.common.media_tokens import read_media_token

    sign_in(issues_client, MEMBER)
    body = (
        f"Look ![shot](/api/workspaces/{workspace}/attachments/01JBATTACHMENT0000000000A1/content?issue_id=x)"
        " and ![elsewhere](/api/workspaces/01JB00000000000000000000W2/attachments/01JBATTACHMENT0000000000A2/content)"
    )
    issue = seed_issue(issues_client, workspace, title="With media", body=body)
    link = mint(client, workspace, target_type="issue", target_id=issue["id"])

    media = client.post("/api/shared/issue", json={"token": link["token"]}).json()["media"]

    assert list(media) == ["01JBATTACHMENT0000000000A1"]
    grant = read_media_token(media["01JBATTACHMENT0000000000A1"], workspace, "01JBATTACHMENT0000000000A1")
    assert grant.issue_id == issue["id"]


def test_a_shared_issue_says_when_its_files_open_again(
    client: TestClient, issues_client: TestClient, workspace: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A workspace out of downloads tells an anonymous reader until when, and only when there are embeds."""
    until = datetime(2027, 2, 1, tzinfo=timezone.utc)
    monkeypatch.setattr("app.domains.views.endpoints.shared.downloads_blocked_until", lambda *_: until)
    sign_in(issues_client, MEMBER)
    embed = f"![shot](/api/workspaces/{workspace}/attachments/01JBATTACHMENT0000000000A1/content?issue_id=x)"
    answers = []
    for body in (embed, "Just text"):
        issue = seed_issue(issues_client, workspace, title="Shared", body=body)
        link = mint(client, workspace, target_type="issue", target_id=issue["id"])
        answers.append(client.post("/api/shared/issue", json={"token": link["token"]}).json())

    assert datetime.fromisoformat(answers[0]["downloads_blocked_until"]) == until
    assert answers[1]["downloads_blocked_until"] is None


def test_a_shared_issue_without_embeds_carries_no_tokens(
    client: TestClient, issues_client: TestClient, workspace: str
) -> None:
    """A body with no embeds signs nothing."""
    sign_in(issues_client, MEMBER)
    issue = seed_issue(issues_client, workspace, title="Plain", body="Just text")
    link = mint(client, workspace, target_type="issue", target_id=issue["id"])

    assert client.post("/api/shared/issue", json={"token": link["token"]}).json()["media"] == {}


def test_a_filter_link_refuses_the_subscriber_filter(client: TestClient, workspace: str) -> None:
    """Whom the minter follows is personal, so an anonymous reader cannot be shown it."""
    sign_in(client, MEMBER)
    response = client.post(
        f"/api/workspaces/{workspace}/share-links",
        json={"target_type": "filter", "target_id": TEAM, "filter": {"subscriber_id": "me"}},
    )
    assert response.status_code == 422, response.text
    assert response.json()["error_code"] == "INVALID_FILTER"


def test_a_link_stops_reading_once_its_creator_leaves_the_workspace(
    client: TestClient, issues_client: TestClient, workspace: str, repositories: Any
) -> None:
    """Removing the creator closes every link they minted, with nobody revoking it."""
    sign_in(issues_client, MEMBER)
    issue = seed_issue(issues_client, workspace)
    link = mint(client, workspace, target_type="issue", target_id=issue["id"])
    assert client.post("/api/shared/target", json={"token": link["token"]}).status_code == 200

    repositories.memberships.delete(workspace, MEMBER)

    assert client.post("/api/shared/target", json={"token": link["token"]}).status_code == 404
    assert client.post("/api/shared/issue", json={"token": link["token"]}).status_code == 404


def test_a_guest_creators_link_reads_only_while_they_stay_in_the_team(
    client: TestClient, issues_client: TestClient, workspace: str, repositories: Any
) -> None:
    """A creator demoted to guest needs a membership in the link's team for it to keep serving."""
    sign_in(issues_client, MEMBER)
    issue = seed_issue(issues_client, workspace)
    link = mint(client, workspace, target_type="issue", target_id=issue["id"])

    repositories.memberships.set_role(workspace, MEMBER, "guest")
    assert client.post("/api/shared/target", json={"token": link["token"]}).status_code == 404

    add_team_member(repositories, workspace, TEAM, MEMBER, "member")
    assert client.post("/api/shared/target", json={"token": link["token"]}).status_code == 200

    repositories.memberships.delete_team_membership(workspace, TEAM, MEMBER)
    assert client.post("/api/shared/target", json={"token": link["token"]}).status_code == 404


def test_a_filter_link_refuses_a_subscriber_inside_a_group(client: TestClient, workspace: str) -> None:
    """A personal key nested in a group is as personal as one at the top, at any depth."""
    sign_in(client, MEMBER)
    for groups in (
        [{"match": "any", "subscriber_id": MEMBER}],
        [{"match": "any", "groups": [{"subscriber_id_not": MEMBER}]}],
    ):
        response = client.post(
            f"/api/workspaces/{workspace}/share-links",
            json={"target_type": "filter", "target_id": TEAM, "filter": {"groups": groups}},
        )
        assert response.status_code == 422, response.text
        assert response.json()["error_code"] == "INVALID_FILTER"


def test_a_filter_link_keeps_a_group(client: TestClient, workspace: str) -> None:
    """A group with no personal key is a valid snapshot."""
    sign_in(client, MEMBER)
    response = client.post(
        f"/api/workspaces/{workspace}/share-links",
        json={
            "target_type": "filter",
            "target_id": TEAM,
            "filter": {"groups": [{"match": "any", "priority": ["urgent", "high"], "is_blocked": True}]},
        },
    )
    assert response.status_code == 201, response.text
