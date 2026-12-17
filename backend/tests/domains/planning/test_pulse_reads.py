"""Pulse reads: the polled unread count and the feed pages read what they show, never the whole workspace.

The properties worth holding are that the unread count with nothing new is two
reads, the marker and the newest events; that a count or a feed page with
entries reads the projects and initiatives those entries name by key rather than
listing every project and initiative of the workspace, so its reads stay the
same as the workspace grows; and that the counts and entries are the ones the
follow rules give.
"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient
from webbpulse.dynamodb import new_ulid
from webbpulse.testing import DynamoDBReads, count_dynamodb_reads

from app.common import pulse
from app.common.db.dynamo.planning import as_project_item, project_key
from tests.domains.helpers import ADMIN, MEMBER, sign_in
from tests.domains.planning.conftest import TEAM, WORKSPACE, seed_project


def _post_update(client: TestClient, workspace: str, project_id: str, body: str = "All good") -> None:
    """Post one project update, failing loudly on a refusal."""
    response = client.post(
        f"/api/workspaces/{workspace}/projects/{project_id}/updates", json={"body": body, "health": "on_track"}
    )
    assert response.status_code == 201, response.text


def _initiative(client: TestClient, workspace: str, **payload: Any) -> str:
    """Create one initiative and answer its id, failing loudly on a refusal."""
    body: dict[str, Any] = {"name": "Expand to Europe"}
    body.update(payload)
    response = client.post(f"/api/workspaces/{workspace}/initiatives", json=body)
    assert response.status_code == 201, response.text
    return str(response.json()["initiative_id"])


def _viewer(user_id: str) -> pulse.PulseViewer:
    """A reader who may see `TEAM`, not a guest."""
    return pulse.PulseViewer(workspace_id=WORKSPACE, user_id=user_id, visible_teams=frozenset({TEAM}), is_guest=False)


def _grow(repositories: Any, template_id: str, projects: int) -> None:
    """Write `projects` unrelated copies of a project straight to the table, so a large workspace seeds quickly.

    Args:
        repositories: The mocked repositories.
        template_id: The project copied.
        projects: How many copies to add.
    """
    planning = repositories.planning
    template = planning.get_project(WORKSPACE, template_id)
    assert template is not None
    rows: list[dict[str, Any]] = []
    for index in range(projects):
        project_id = new_ulid()
        update = {
            "project_id": project_id,
            "planning_key": project_key(project_id),
            "name": f"P{index}",
            "lead_id": None,
            "member_ids": [],
        }
        rows.append(as_project_item(template.model_copy(update=update)))
    planning._repository.put_many(rows)


def _queries(reads: DynamoDBReads) -> int:
    """How many `Query` pages the block read."""
    return len(reads.of("Query"))


def _seed_followed(client: TestClient, workspace: str) -> tuple[str, str, str]:
    """A project MEMBER leads, one inside an initiative MEMBER owns, and one MEMBER leads but unfollowed.

    ADMIN posts one update to each project and one to the initiative, so MEMBER has
    three unread "for me" entries: the led project, the initiative's project and the
    initiative.

    Returns:
        The led project's id, the initiative's project id and the unfollowed project's id.
    """
    sign_in(client, ADMIN)
    led = seed_project(client, workspace, name="Led", lead_id=MEMBER)["project_id"]
    inside = seed_project(client, workspace, name="Inside")["project_id"]
    dropped = seed_project(client, workspace, name="Dropped", lead_id=MEMBER)["project_id"]
    seed_project(client, workspace, name="Unrelated")
    initiative_id = _initiative(client, workspace, owner_id=MEMBER)
    added = client.put(f"/api/workspaces/{workspace}/initiatives/{initiative_id}/projects/{inside}")
    assert added.status_code == 200, added.text
    sign_in(client, MEMBER)
    unfollowed = client.delete(f"/api/workspaces/{workspace}/projects/{dropped}/follow")
    assert unfollowed.status_code == 200, unfollowed.text
    sign_in(client, ADMIN)
    for project_id in (led, inside, dropped):
        _post_update(client, workspace, project_id)
    response = client.post(
        f"/api/workspaces/{workspace}/initiatives/{initiative_id}/updates", json={"body": "News", "health": "on_track"}
    )
    assert response.status_code == 201, response.text
    return led, inside, dropped


def test_the_count_with_nothing_new_reads_the_marker_and_the_newest_events(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """A polled count after the reader caught up is two reads, however many projects the workspace holds."""
    led, _, _ = _seed_followed(client, workspace)
    _grow(repositories, led, 40)
    viewer = _viewer(MEMBER)
    pulse.mark_read(repositories, viewer)

    with count_dynamodb_reads() as reads:
        assert pulse.unread_count(repositories, viewer) == 0
    reads.assert_at_most(2)


def test_the_count_follows_the_rules_and_reads_only_the_subjects_it_counts(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """The count is what the follow rules give, and its reads stay the same as the workspace grows."""
    led, _, _ = _seed_followed(client, workspace)
    viewer = _viewer(MEMBER)

    with count_dynamodb_reads() as small:
        assert pulse.unread_count(repositories, viewer) == 3
    _grow(repositories, led, 60)
    with count_dynamodb_reads() as large:
        assert pulse.unread_count(repositories, viewer) == 3

    assert large.count == small.count
    assert _queries(large) == 2


def test_a_feed_page_reads_only_the_subjects_it_shows(client: TestClient, workspace: str, repositories: Any) -> None:
    """A "recent" page queries the events alone and a "for me" page adds the follows, at any workspace size."""
    led, inside, _ = _seed_followed(client, workspace)
    viewer = _viewer(MEMBER)

    for_me, _ = pulse.list_feed(repositories, viewer, scope="for_me")
    assert [(entry.event.event_type, entry.event.project_id) for entry in for_me] == [
        ("initiative_update", None),
        ("project_update", inside),
        ("project_update", led),
    ]
    assert for_me[1].initiative is not None

    with count_dynamodb_reads() as small:
        recent, _ = pulse.list_feed(repositories, viewer, scope="recent")
    _grow(repositories, led, 60)
    with count_dynamodb_reads() as large:
        assert len(pulse.list_feed(repositories, viewer, scope="recent")[0]) == len(recent) == 4
    with count_dynamodb_reads() as followed:
        pulse.list_feed(repositories, viewer, scope="for_me")

    assert large.count == small.count
    assert _queries(large) == 1
    assert _queries(followed) == 2


def test_a_popular_page_reads_the_window_and_only_the_subjects_it_ranks(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """Popular reads the window's events and each shown update's thread, never the workspace's subject lists."""
    led, _, _ = _seed_followed(client, workspace)
    viewer = _viewer(MEMBER)
    _grow(repositories, led, 60)

    with count_dynamodb_reads() as reads:
        entries, _ = pulse.list_popular(repositories, viewer)

    assert len(entries) == 4
    assert _queries(reads) <= 1 + len(entries)
