"""An issue's delegate: who works it on the assignee's behalf, as Linear's delegate does.

Delegation never moves the assignee, each change is one `delegate_id` activity
row a poller can wake on, a delegate must be a live member of the issue's
workspace who can see its team, and the list filters on it like the assignee.
"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from app.common.db.dynamo.base import utc_now
from app.common.db.dynamo.users import APP_KIND, User
from tests.domains.helpers import ADMIN, GUEST, MEMBER, OUTSIDER, OWNER, add_member, make_workspace, sign_in
from tests.domains.issues.conftest import OTHER_TEAM, TEAM, create_issue


def _patch(client: TestClient, workspace: str, issue_id: str, **fields: Any) -> Any:
    """Patch one issue through the route and answer the raw response."""
    return client.patch(f"/api/workspaces/{workspace}/issues/{issue_id}", json=fields)


def _delegate_activity(client: TestClient, workspace: str, issue_id: str) -> list[tuple[Any, Any]]:
    """The issue's `delegate_id` changes, oldest first, as `(from, to)`."""
    feed = client.get(f"/api/workspaces/{workspace}/issues/{issue_id}/activity").json()["activity"]
    rows = [row for row in feed if row["kind"] == "field_changed" and row["field"] == "delegate_id"]
    return [(row["from"], row["to"]) for row in reversed(rows)]


def test_delegating_and_taking_it_back_leaves_the_assignee(client: TestClient, workspace: str, statuses: Any) -> None:
    """The delegate is set and cleared on its own, and the human assignee stays accountable throughout."""
    sign_in(client, OWNER)
    issue = create_issue(client, workspace, assignee_id=OWNER)

    delegated = _patch(client, workspace, issue["id"], delegate_id=MEMBER)
    cleared = _patch(client, workspace, issue["id"], delegate_id=None)

    assert delegated.status_code == 200, delegated.text
    assert delegated.json()["delegate_id"] == MEMBER
    assert delegated.json()["assignee_id"] == OWNER
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["delegate_id"] is None
    assert cleared.json()["assignee_id"] == OWNER


def test_each_delegation_change_records_one_activity_row(client: TestClient, workspace: str, statuses: Any) -> None:
    """Delegating, redelegating and taking it back each write a `delegate_id` row; a no-op writes none."""
    sign_in(client, OWNER)
    issue = create_issue(client, workspace)

    _patch(client, workspace, issue["id"], delegate_id=MEMBER)
    _patch(client, workspace, issue["id"], delegate_id=MEMBER)
    _patch(client, workspace, issue["id"], delegate_id=ADMIN)
    _patch(client, workspace, issue["id"], delegate_id=None)

    assert _delegate_activity(client, workspace, issue["id"]) == [(None, MEMBER), (MEMBER, ADMIN), (ADMIN, None)]


def test_me_delegates_to_the_caller(client: TestClient, workspace: str, statuses: Any) -> None:
    """`me` resolves to the caller, as it does for the assignee."""
    sign_in(client, MEMBER)
    issue = create_issue(client, workspace)

    response = _patch(client, workspace, issue["id"], delegate_id="me")

    assert response.status_code == 200, response.text
    assert response.json()["delegate_id"] == MEMBER


def test_a_user_of_another_workspace_is_refused(
    client: TestClient, repositories: Any, workspace: str, statuses: Any
) -> None:
    """Someone outside the issue's workspace cannot be its delegate, even as a member elsewhere."""
    make_workspace(repositories, "01JB00000000000000000000W2", "elsewhere", OUTSIDER)
    sign_in(client, OWNER)
    issue = create_issue(client, workspace)

    response = _patch(client, workspace, issue["id"], delegate_id=OUTSIDER)

    assert response.status_code == 422, response.text
    assert "not a member of this workspace" in response.text
    assert _delegate_activity(client, workspace, issue["id"]) == []


def test_a_delegate_who_cannot_see_the_team_is_refused(client: TestClient, workspace: str, statuses: Any) -> None:
    """A guest outside the team would be handed an issue they cannot open."""
    sign_in(client, OWNER)
    issue = create_issue(client, workspace, team_id=OTHER_TEAM)

    response = _patch(client, workspace, issue["id"], delegate_id=GUEST)

    assert response.status_code == 422, response.text
    assert "cannot see this team" in response.text


def test_a_suspended_member_is_refused(client: TestClient, repositories: Any, workspace: str, statuses: Any) -> None:
    """A suspended member takes no new work, delegated or assigned."""
    suspended = "01JB0000000000000000000SUS"
    membership = add_member(repositories, workspace, suspended, "member")
    repositories.memberships.put(membership.model_copy(update={"suspended_at": utc_now()}))
    sign_in(client, OWNER)
    issue = create_issue(client, workspace)

    response = _patch(client, workspace, issue["id"], delegate_id=suspended)

    assert response.status_code == 422, response.text
    assert "suspended" in response.text


def test_the_list_filters_by_delegate(client: TestClient, workspace: str, statuses: Any) -> None:
    """`delegate_id`, `none` and `delegate_id_not` read the delegate the way the assignee filters read theirs."""
    sign_in(client, OWNER)
    delegated = create_issue(client, workspace, title="Delegated", assignee_id=OWNER)
    plain = create_issue(client, workspace, title="Plain", assignee_id=OWNER)
    _patch(client, workspace, delegated["id"], delegate_id=MEMBER)

    def listed(**params: Any) -> list[str]:
        """The ids the list answers for `params`."""
        response = client.get(f"/api/workspaces/{workspace}/issues", params={"team_id": TEAM, **params})
        assert response.status_code == 200, response.text
        return [row["id"] for row in response.json()["issues"]]

    assert listed(delegate_id=MEMBER) == [delegated["id"]]
    assert listed(delegate_id="none") == [plain["id"]]
    assert listed(delegate_id_not=MEMBER) == [plain["id"]]
    sign_in(client, MEMBER)
    assert listed(delegate_id="me") == [delegated["id"]]


def test_delegating_to_an_agent_opens_its_session(
    client: TestClient, repositories: Any, workspace: str, statuses: Any
) -> None:
    """The issues image opens the agent's session through its own bundle; a description mention does too, once."""
    agent_id = "01JB00000000000000000AGNT1"
    repositories.users.create(User(id=agent_id, email="agent@agents.invalid", display_name="builder", kind=APP_KIND))
    add_member(repositories, workspace, agent_id, "app")
    sign_in(client, OWNER)
    issue = create_issue(client, workspace, body="@builder have a look")

    delegated = _patch(client, workspace, issue["id"], delegate_id=agent_id)

    assert delegated.status_code == 200, delegated.text
    [session] = repositories.agent_sessions.list_sessions(workspace, issue_id=issue["id"])
    assert session.agent_id == agent_id
    assert session.creator_id == OWNER
    assert session.source_comment_id is None
