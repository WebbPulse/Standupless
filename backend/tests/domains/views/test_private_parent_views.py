"""The board and search answer a sub-issue without the title of a parent the caller cannot read."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from tests.domains.helpers import MEMBER, OWNER, make_private, sign_in
from tests.domains.views.conftest import TEAM, seed_issue
from tests.domains.views.test_search import index_issue

SECRET_TITLE = "Payroll question"


def test_board_and_search_never_carry_an_unreadable_parents_title(
    client: TestClient, issues_client: TestClient, workspace: str, repositories: Any, statuses: Any
) -> None:
    """A workspace owner outside the private ask finds the child and nothing of its parent's title."""
    sign_in(issues_client, MEMBER)
    parent = seed_issue(issues_client, workspace, title=SECRET_TITLE)
    make_private(repositories, workspace, parent["id"])
    child = seed_issue(issues_client, workspace, title="Repair the widget pipeline")
    moved = issues_client.patch(f"/api/workspaces/{workspace}/issues/{child['id']}", json={"parent_id": parent["id"]})
    assert moved.status_code == 200, moved.text
    index_issue(repositories, workspace, TEAM, child)

    sign_in(client, OWNER)
    board = client.get(f"/api/workspaces/{workspace}/board", params={"team_id": TEAM})
    found = client.get(f"/api/workspaces/{workspace}/search", params={"q": "widget"})

    for response in (board, found):
        assert response.status_code == 200, response.text
        assert child["id"] in response.text
        assert SECRET_TITLE not in response.text
