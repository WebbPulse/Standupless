"""The workspace change feed a local store pulls, against real tables in moto.

A pull must hand back what changed since each team's cursor and nothing a caller
may not read: a team taken away is reported for purging, a row that left a team
or the workspace is reported by id, and a cursor or change too large to answer
truthfully asks for that one team to bootstrap again.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Optional

import pytest
from fastapi.testclient import TestClient

from app.common import workspace_changes
from app.common.db.dynamo.activity import TOMBSTONE_RETENTION
from app.common.db.dynamo.base import utc_now
from app.common.db.dynamo.team_config import Label, label_key
from tests.domains.helpers import (
    ADMIN,
    MEMBER,
    OUTSIDER,
    OWNER,
    add_member,
    add_team_member,
    make_team,
    make_workspace,
    sign_in,
)
from tests.domains.issues.conftest import OTHER_TEAM, TEAM, create_issue

OTHER_WORKSPACE = "01JB0000000000000000000WS2"

FOREIGN_TEAM = "01JB000000000000000000PRJ9"

INSIDER = "user-insider"


def _pull(
    client: TestClient,
    workspace: str,
    cursors: "dict[str, datetime | str]",
    reference_etag: Optional[str] = None,
) -> "dict[str, Any]":
    """One pull, failing loudly on a refusal."""
    response = _post(client, workspace, cursors, reference_etag)
    assert response.status_code == 200, response.text
    return response.json()


def _post(
    client: TestClient,
    workspace: str,
    cursors: "dict[str, datetime | str]",
    reference_etag: Optional[str] = None,
) -> Any:
    """The raw response to one pull."""
    body: dict[str, Any] = {
        "cursors": {
            team: value.isoformat() if isinstance(value, datetime) else value for team, value in cursors.items()
        }
    }
    if reference_etag is not None:
        body["reference_etag"] = reference_etag
    return client.post(f"/api/workspaces/{workspace}/sync/changes", json=body)


def _team(body: "dict[str, Any]", team_id: str) -> "dict[str, Any]":
    """One team's answer in a pull."""
    [entry] = [entry for entry in body["teams"] if entry["team_id"] == team_id]
    return entry


def _team_cursor(client: TestClient, workspace: str, team_id: str) -> str:
    """The change feed cursor a full active bootstrap of one team hands out."""
    cursor: Optional[str] = None
    while True:
        params = {"team_id": team_id, "phase": "active", **({"cursor": cursor} if cursor else {})}
        body = client.get(f"/api/workspaces/{workspace}/sync/issues", params=params).json()
        cursor = body["next_cursor"]
        if cursor is None:
            return body["team_cursor"]


def test_a_write_after_the_cursor_comes_back_and_a_second_pull_repeats_only_the_overlap(
    client: TestClient, workspace: str, statuses: Any
) -> None:
    """A row written after the bootstrap is in the first pull; the next pull only re-reads it, same revision."""
    sign_in(client, MEMBER)
    cursor = _team_cursor(client, workspace, TEAM)
    created = create_issue(client, workspace, body="Secret details")

    first = _team(_pull(client, workspace, {TEAM: cursor}), TEAM)

    assert [row["id"] for row in first["issues"]] == [created["id"]]
    assert "body" not in first["issues"][0]
    assert first["resync_required"] is False
    assert first["cursor"] > cursor
    second = _team(_pull(client, workspace, {TEAM: first["cursor"]}), TEAM)
    assert [(row["id"], row["revision"]) for row in second["issues"]] == [
        (row["id"], row["revision"]) for row in first["issues"]
    ]
    assert second["cursor"] == first["cursor"]


def test_an_unchanged_team_answers_its_own_cursor(client: TestClient, workspace: str, statuses: Any) -> None:
    """A pull that finds nothing hands the cursor back unchanged, so two idle pulls are identical."""
    sign_in(client, MEMBER)
    create_issue(client, workspace)
    since = utc_now() + timedelta(seconds=1)

    entry = _team(_pull(client, workspace, {TEAM: since}), TEAM)

    assert entry["issues"] == [] and entry["removed_ids"] == []
    assert datetime.fromisoformat(entry["cursor"]) == since


def test_deletes_archives_and_team_moves_come_back_as_removed_ids(
    client: TestClient, workspace: str, statuses: Any
) -> None:
    """A deleted, archived or moved issue is dropped from its team, and a moved one shows up in its new team."""
    sign_in(client, MEMBER)
    deleted = create_issue(client, workspace, title="Deleted")
    archived = create_issue(client, workspace, title="Archived")
    moved = create_issue(client, workspace, title="Moved")
    since = utc_now() - timedelta(seconds=1)
    base = f"/api/workspaces/{workspace}/issues"
    assert client.delete(f"{base}/{deleted['id']}").status_code == 204
    assert client.post(f"{base}/{archived['id']}/archive").status_code == 200
    assert client.post(f"{base}/{moved['id']}/move", json={"team_id": OTHER_TEAM}).status_code == 200

    body = _pull(client, workspace, {TEAM: since, OTHER_TEAM: since})

    team = _team(body, TEAM)
    assert set(team["removed_ids"]) == {deleted["id"], archived["id"], moved["id"]}
    assert team["issues"] == []
    other = _team(body, OTHER_TEAM)
    assert [row["id"] for row in other["issues"]] == [moved["id"]]
    assert other["removed_ids"] == []


def test_a_delete_is_still_answered_well_inside_the_retention(
    client: TestClient, workspace: str, statuses: Any
) -> None:
    """Tombstones are kept for thirty days, so a cursor three weeks old still learns of a delete."""
    sign_in(client, MEMBER)
    gone = create_issue(client, workspace)
    assert client.delete(f"/api/workspaces/{workspace}/issues/{gone['id']}").status_code == 204

    entry = _team(_pull(client, workspace, {TEAM: utc_now() - timedelta(days=21)}), TEAM)

    assert TOMBSTONE_RETENTION == timedelta(days=30)
    assert entry["resync_required"] is False
    assert entry["removed_ids"] == [gone["id"]]


def test_a_cursor_older_than_the_retention_resyncs_that_team_only(
    client: TestClient, workspace: str, statuses: Any
) -> None:
    """Past the tombstone window a delete could be missed, so that team resyncs and the fresh one does not."""
    sign_in(client, MEMBER)
    stale = utc_now() - TOMBSTONE_RETENTION - timedelta(minutes=1)

    body = _pull(client, workspace, {TEAM: stale, OTHER_TEAM: utc_now()})

    team = _team(body, TEAM)
    assert team["resync_required"] is True
    assert team["issues"] == [] and team["removed_ids"] == []
    assert _team(body, OTHER_TEAM)["resync_required"] is False


def test_too_many_changes_resync_that_team_only(
    client: TestClient, workspace: str, statuses: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A team with more changes than a pull carries resyncs; a quiet team in the same pull does not."""
    monkeypatch.setattr(workspace_changes, "DELTA_TEAM_CAP", 2)
    sign_in(client, MEMBER)
    since = utc_now() - timedelta(seconds=1)
    for title in ("One", "Two", "Three"):
        create_issue(client, workspace, title=title)
    quiet = create_issue(client, workspace, team_id=OTHER_TEAM, title="Quiet")

    body = _pull(client, workspace, {TEAM: since, OTHER_TEAM: since})

    assert _team(body, TEAM)["resync_required"] is True
    other = _team(body, OTHER_TEAM)
    assert other["resync_required"] is False
    assert [row["id"] for row in other["issues"]] == [quiet["id"]]


def test_too_many_tombstones_resync_every_pulled_team(
    client: TestClient, workspace: str, statuses: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """More tombstones than one read takes could hide a delete from any team, so all of them resync."""
    monkeypatch.setattr(workspace_changes, "TOMBSTONE_READ_CAP", 1)
    sign_in(client, MEMBER)
    since = utc_now() - timedelta(seconds=1)
    for title in ("One", "Two"):
        gone = create_issue(client, workspace, title=title)
        assert client.delete(f"/api/workspaces/{workspace}/issues/{gone['id']}").status_code == 204

    body = _pull(client, workspace, {TEAM: since, OTHER_TEAM: since})

    assert [entry["resync_required"] for entry in body["teams"]] == [True, True]


def test_losing_a_private_team_reports_it_removed_and_answers_nothing_of_it(
    client: TestClient, workspace: str, statuses: Any, repositories: Any
) -> None:
    """A member taken off a private team gets the team in `teams_removed` and none of its rows."""
    add_member(repositories, workspace, INSIDER, "member")
    add_team_member(repositories, workspace, OTHER_TEAM, INSIDER, "member")
    repositories.memberships.set_team_private(workspace, OTHER_TEAM, True)
    sign_in(client, INSIDER)
    since = utc_now() - timedelta(seconds=1)
    create_issue(client, workspace, team_id=OTHER_TEAM, title="Private")
    assert OTHER_TEAM in [
        entry["team_id"] for entry in _pull(client, workspace, {TEAM: since, OTHER_TEAM: since})["teams"]
    ]

    repositories.memberships.delete_team_membership(workspace, OTHER_TEAM, INSIDER)
    body = _pull(client, workspace, {TEAM: since, OTHER_TEAM: since})

    assert body["teams_removed"] == [OTHER_TEAM]
    assert [entry["team_id"] for entry in body["teams"]] == [TEAM]
    assert "Private" not in str(body)


def test_a_readable_team_without_a_cursor_is_reported_added(
    client: TestClient, workspace: str, statuses: Any, repositories: Any
) -> None:
    """A team the client holds no cursor for is named for bootstrapping and answered nothing."""
    sign_in(client, MEMBER)

    body = _pull(client, workspace, {TEAM: utc_now()})

    assert OTHER_TEAM in body["teams_added"]
    assert [entry["team_id"] for entry in body["teams"]] == [TEAM]
    assert body["teams_removed"] == []


def test_a_private_team_the_caller_never_saw_is_removed_not_answered(
    client: TestClient, workspace: str, statuses: Any, repositories: Any
) -> None:
    """Naming a private team in the cursors reads nothing of it, even for a workspace owner."""
    add_member(repositories, workspace, INSIDER, "member")
    add_team_member(repositories, workspace, OTHER_TEAM, INSIDER, "member")
    sign_in(client, INSIDER)
    since = utc_now() - timedelta(seconds=1)
    create_issue(client, workspace, team_id=OTHER_TEAM, title="Private")
    repositories.memberships.set_team_private(workspace, OTHER_TEAM, True)

    for caller in (OWNER, ADMIN, MEMBER):
        sign_in(client, caller)
        body = _pull(client, workspace, {TEAM: since, OTHER_TEAM: since})
        assert body["teams_removed"] == [OTHER_TEAM]
        assert OTHER_TEAM not in body["teams_added"]
        assert "Private" not in str(body)


def test_another_workspaces_team_is_never_read(
    client: TestClient, workspace: str, statuses: Any, repositories: Any
) -> None:
    """A foreign team named in the cursors is reported removed, and the foreign workspace refuses the caller."""
    make_workspace(repositories, OTHER_WORKSPACE, "globex", OUTSIDER)
    make_team(repositories, OTHER_WORKSPACE, FOREIGN_TEAM, "GLX")
    since = utc_now() - timedelta(days=1)
    sign_in(client, OUTSIDER)
    foreign = create_issue(client, OTHER_WORKSPACE, team_id=FOREIGN_TEAM, title="Globex roadmap")
    sign_in(client, MEMBER)

    body = _pull(client, workspace, {TEAM: since, FOREIGN_TEAM: since})

    assert body["teams_removed"] == [FOREIGN_TEAM]
    assert [team["team_id"] for team in body["teams"]] == [TEAM]
    assert foreign["id"] not in str(body)
    assert "Globex" not in str(body)
    assert _post(client, OTHER_WORKSPACE, {FOREIGN_TEAM: since}).status_code in (403, 404)


def test_a_suspended_or_removed_member_is_refused(
    client: TestClient, workspace: str, statuses: Any, repositories: Any
) -> None:
    """Suspension and removal both refuse the pull the way every workspace route does, as a 404 on the workspace."""
    sign_in(client, MEMBER)
    since = utc_now()
    assert _post(client, workspace, {TEAM: since}).status_code == 200
    membership = repositories.memberships.get(workspace, MEMBER)
    repositories.memberships.put(membership.model_copy(update={"suspended_at": utc_now(), "suspended_by": OWNER}))

    assert _post(client, workspace, {TEAM: since}).status_code == 404

    repositories.memberships.remove_user(workspace, MEMBER)
    assert _post(client, workspace, {TEAM: since}).status_code == 404


def test_the_reference_comes_back_only_when_its_tag_moved(
    client: TestClient, workspace: str, statuses: Any, repositories: Any
) -> None:
    """An unchanged reference is left out; a new label changes the tag and the pull carries the new body."""
    sign_in(client, OWNER)
    reference = client.get(f"/api/workspaces/{workspace}/sync/reference").json()
    since = utc_now()

    assert _pull(client, workspace, {TEAM: since}, reference["etag"])["reference"] is None
    assert _pull(client, workspace, {TEAM: since})["reference"] is None

    repositories.team_config.create_label(
        Label(
            workspace_id=workspace,
            config_key=label_key(TEAM, "lb-new"),
            team_id=TEAM,
            label_id="lb-new",
            name="Fresh",
            color="#ff0000",
        )
    )

    moved = _pull(client, workspace, {TEAM: since}, reference["etag"])["reference"]
    assert moved is not None
    assert moved["etag"] != reference["etag"]
    assert "Fresh" in [label["name"] for label in moved["team_labels"][TEAM]]


def test_the_issue_delta_still_works_beside_the_feed(client: TestClient, workspace: str, statuses: Any) -> None:
    """The list delta by `updated_since` keeps answering as before."""
    sign_in(client, MEMBER)
    since = utc_now() - timedelta(seconds=1)
    created = create_issue(client, workspace)

    response = client.get(
        f"/api/workspaces/{workspace}/issues", params={"team_id": TEAM, "updated_since": since.isoformat()}
    )

    assert response.status_code == 200, response.text
    assert created["id"] in [row["id"] for row in response.json()["issues"]]


def test_an_oversized_team_id_in_the_cursors_is_refused(client: TestClient, workspace: str, statuses: Any) -> None:
    """A cursor keyed by a team id longer than any real one is a validation error, not a read."""
    sign_in(client, MEMBER)

    assert _post(client, workspace, {"t" * 65: utc_now()}).status_code == 422
