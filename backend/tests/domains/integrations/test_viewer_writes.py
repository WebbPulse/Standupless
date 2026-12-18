"""The write paths a viewer could reach without a REST route: MCP tools, chat apps, GitHub sync and presence.

Each holds the same property the route walk holds for HTTP: a viewer reads, and
nothing is ever written in their name.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient
from webbpulse.identity.oauth import OAuthLinkRecord

from app.common.api.dependencies.authz import live_scopes_for
from app.common.db.dynamo.api_keys import API_KEY_SCOPES
from app.common.db.dynamo.base import utc_now
from app.domains.integrations.chat.people import ReadOnlyMember, member_context
from app.domains.integrations.issue_sync import _author_for_github
from app.domains.integrations.mcp.transport import READ_ONLY_ROLE
from app.domains.integrations.realtime import websocket
from tests.domains.helpers import add_member, make_user
from tests.domains.integrations.conftest import MEMBER, TEAM, WORKSPACE, seed_issue
from tests.domains.integrations.test_mcp import tool
from tests.domains.integrations.test_mcp_tools import answer, mint_for
from tests.domains.integrations.test_realtime import FakeSender, connected, verifier, ws_event

VIEWER = "01JB0000000000000000000VWR"

VIEWER_EMAIL = "viewer@example.com"

GITHUB_USER_ID = "4242"

ISSUE = "01JB0000000000000000000IS1"


@pytest.fixture
def viewer(repositories: Any, workspace: str) -> str:
    """A viewer of the fixture workspace with a confirmed email."""
    add_member(repositories, workspace, VIEWER, "viewer")
    make_user(repositories, VIEWER, VIEWER_EMAIL, "Vi Viewer")
    return VIEWER


def link_github(repositories: Any, user_id: str) -> None:
    """Link a GitHub account to a person, as signing in with GitHub does."""
    repositories.oauth_links.put(
        OAuthLinkRecord(
            provider_subject=f"github#{GITHUB_USER_ID}",
            provider="github",
            subject=GITHUB_USER_ID,
            user_id=user_id,
            linked_at=utc_now().isoformat(),
        )
    )


def test_a_viewers_key_ceiling_is_the_read_scopes() -> None:
    """The live ceiling a viewer's credential is cut to holds no write scope."""
    ceiling = live_scopes_for("viewer", VIEWER)

    assert ceiling
    assert all(scope.endswith(":read") for scope in ceiling)


def test_a_viewer_calls_read_tools_and_is_refused_write_tools(
    client: TestClient, repositories: Any, viewer: str
) -> None:
    """A read tool answers; a write tool is a READ_ONLY_ROLE protocol error carrying status 403."""
    secret = mint_for(repositories, viewer, API_KEY_SCOPES)

    teams = answer(tool(client, secret, "list_teams", {}))
    body = tool(client, secret, "create_issue", {"team_id": TEAM, "title": "No"}).json()

    assert TEAM in json.dumps(teams)
    assert body["error"]["code"] == READ_ONLY_ROLE
    assert body["error"]["data"] == {"error_code": "READ_ONLY_ROLE", "status": 403}
    assert "viewer" in body["error"]["message"]


def test_a_member_still_calls_write_tools(client: TestClient, repositories: Any, workspace: str) -> None:
    """The MCP refusal keys on the viewer role, not on the tool."""
    secret = mint_for(repositories, MEMBER, API_KEY_SCOPES)

    created = answer(tool(client, secret, "create_issue", {"team_id": TEAM, "title": "Yes"}))

    assert created["title"] == "Yes"


def test_chat_apps_never_act_as_a_viewer(repositories: Any, viewer: str) -> None:
    """Slack, Discord and email resolve a viewer's address to a refusal, never a context to write with."""
    with pytest.raises(ReadOnlyMember):
        member_context(repositories, WORKSPACE, VIEWER_EMAIL)


def test_github_writes_are_never_attributed_to_a_viewer(repositories: Any, viewer: str) -> None:
    """A viewer's linked GitHub account stores their writes under the GitHub login instead."""
    link_github(repositories, viewer)

    assert _author_for_github(repositories, WORKSPACE, GITHUB_USER_ID) is None


def test_github_writes_are_attributed_to_a_linked_member(repositories: Any, workspace: str) -> None:
    """A member's linked account still attributes, so only the viewer path changed."""
    link_github(repositories, MEMBER)

    assert _author_for_github(repositories, WORKSPACE, GITHUB_USER_ID) == MEMBER


def test_a_viewer_is_never_shown_editing(repositories: Any, viewer: str) -> None:
    """A presence message claiming an edit is recorded as viewing for a viewer."""
    seed_issue(repositories, WORKSPACE, TEAM, ISSUE, "ABC", 1)
    connected(repositories, ("c-1", MEMBER), ("c-2", viewer))
    sender = FakeSender()
    body = json.dumps({"action": "presence", "kind": "issue", "id": ISSUE, "editing": True})
    websocket.handle_event(repositories, ws_event("presence", "c-2", body=body), verifier, lambda: sender)

    response = websocket.handle_event(
        repositories,
        ws_event("presence", "c-1", body=json.dumps({"action": "presence", "kind": "issue", "id": ISSUE})),
        verifier,
        lambda: sender,
    )

    assert json.loads(response["body"])["viewers"] == [{"user_id": viewer, "editing": False}]
