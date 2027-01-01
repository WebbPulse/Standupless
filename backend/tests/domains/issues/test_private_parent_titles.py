"""A sub-issue names its parent only to a caller who may read that parent.

A child row carries `parent_key` and `parent_title` so a list can label it apart
from its parent. When the parent is a private ask the caller cannot read, the row
keeps only `parent_id`, exactly as the issue detail answers every parent, on the
issue list, its delta, its Focus order, the sync bootstrap and the change feed alike.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.common.db.dynamo.base import utc_now
from tests.domains.helpers import ADMIN, MEMBER, OWNER, make_private, sign_in
from tests.domains.issues.conftest import TEAM, create_issue

SECRET_TITLE = "Payroll question"


@pytest.fixture
def family(client: TestClient, workspace: str, statuses: Any, repositories: Any) -> "dict[str, Any]":
    """A private ask filed by `MEMBER`, with a public issue they then moved under it.

    Returns:
        The created parent and child, keyed `parent` and `child`.
    """
    sign_in(client, MEMBER)
    parent = create_issue(client, workspace, title=SECRET_TITLE)
    make_private(repositories, workspace, parent["id"])
    child = create_issue(client, workspace, title="Public follow up", assignee_id=OWNER)
    moved = client.patch(f"/api/workspaces/{workspace}/issues/{child['id']}", json={"parent_id": parent["id"]})
    assert moved.status_code == 200, moved.text
    return {"parent": parent, "child": child}


def _child_row(rows: "list[dict[str, Any]]", child_id: str) -> "dict[str, Any]":
    """The one row among `rows` for the child, failing loudly when it is missing."""
    matches = [row for row in rows if row["id"] == child_id]
    assert len(matches) == 1, rows
    return matches[0]


def _list_rows(client: TestClient, workspace: str, **params: Any) -> "list[dict[str, Any]]":
    """The rows the caller's workspace issue list answers."""
    response = client.get(f"/api/workspaces/{workspace}/issues", params=params)
    assert response.status_code == 200, response.text
    body = response.json()
    return body.get("issues") or body["items"]


def _sync_rows(client: TestClient, workspace: str) -> "list[dict[str, Any]]":
    """The rows of the first sync bootstrap page for `TEAM`."""
    response = client.get(f"/api/workspaces/{workspace}/sync/issues", params={"team_id": TEAM, "phase": "active"})
    assert response.status_code == 200, response.text
    return response.json()["issues"]


@pytest.mark.parametrize("subject", [OWNER, ADMIN])
def test_a_non_reader_sees_the_child_without_its_parents_title(
    client: TestClient, workspace: str, family: Any, subject: str
) -> None:
    """The list and the sync bootstrap keep `parent_id` but name neither the key nor the title."""
    sign_in(client, subject)
    assert client.get(f"/api/workspaces/{workspace}/issues/{family['parent']['id']}").status_code == 404

    for row in (
        _child_row(_list_rows(client, workspace, team_id=TEAM), family["child"]["id"]),
        _child_row(_sync_rows(client, workspace), family["child"]["id"]),
    ):
        assert row["parent_id"] == family["parent"]["id"]
        assert row["parent_key"] is None
        assert row["parent_title"] is None

    detail = client.get(f"/api/workspaces/{workspace}/issues/{family['child']['id']}").json()
    assert (detail["parent_id"], detail["parent_key"], detail["parent_title"]) == (family["parent"]["id"], None, None)


def test_a_non_reader_polling_the_delta_gets_no_parent_title(
    client: TestClient, workspace: str, family: Any, repositories: Any
) -> None:
    """A delta that carries the child does not name its unreadable parent either."""
    cursor = (utc_now() - timedelta(seconds=30)).isoformat()
    stored = repositories.issues.get(workspace, family["child"]["id"])
    repositories.issues.replace(stored.model_copy(update={"updated_at": utc_now()}))

    sign_in(client, OWNER)
    row = _child_row(_list_rows(client, workspace, team_id=TEAM, updated_since=cursor), family["child"]["id"])

    assert (row["parent_key"], row["parent_title"]) == (None, None)
    assert SECRET_TITLE not in str(row)


def test_a_reader_of_the_parent_still_sees_its_title(client: TestClient, workspace: str, family: Any) -> None:
    """The person who filed the ask can read it, so their child rows still name it."""
    sign_in(client, MEMBER)

    for row in (
        _child_row(_list_rows(client, workspace, team_id=TEAM), family["child"]["id"]),
        _child_row(_sync_rows(client, workspace), family["child"]["id"]),
    ):
        assert row["parent_key"] == family["parent"]["key"]
        assert row["parent_title"] == SECRET_TITLE


def _changed_rows(client: TestClient, workspace: str) -> "list[dict[str, Any]]":
    """The rows the change feed answers for `TEAM` since shortly before the test began."""
    since = (utc_now() - timedelta(seconds=30)).isoformat()
    response = client.post(f"/api/workspaces/{workspace}/sync/changes", json={"cursors": {TEAM: since}})
    assert response.status_code == 200, response.text
    return [row for team in response.json()["teams"] for row in team["issues"]]


def test_the_change_feed_names_the_parent_only_to_its_reader(client: TestClient, workspace: str, family: Any) -> None:
    """A pulled change leaves the parent out for a non-reader and keeps it for the person who asked."""
    sign_in(client, OWNER)
    hidden = _child_row(_changed_rows(client, workspace), family["child"]["id"])
    sign_in(client, MEMBER)
    shown = _child_row(_changed_rows(client, workspace), family["child"]["id"])

    assert (hidden["parent_id"], hidden["parent_key"], hidden["parent_title"]) == (family["parent"]["id"], None, None)
    assert (shown["parent_key"], shown["parent_title"]) == (family["parent"]["key"], SECRET_TITLE)


def test_a_focus_list_does_not_name_an_unreadable_parent(client: TestClient, workspace: str, family: Any) -> None:
    """An assignee who cannot read the parent sees their own issue in Focus without its title."""
    sign_in(client, OWNER)
    row = _child_row(_list_rows(client, workspace, assignee_id="me", totals_by="focus"), family["child"]["id"])

    assert (row["parent_id"], row["parent_key"], row["parent_title"]) == (family["parent"]["id"], None, None)
