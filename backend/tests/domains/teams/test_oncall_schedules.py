"""On-call schedule routes: who keeps them, how layers rotate, and how overrides win.

A team member keeps the team's schedules. Rotations hand off on the schedule's
local wall clock, so a DST change moves no handoff; the last covering layer
decides, and an override beats every layer.
"""

from __future__ import annotations

from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient

from app.common.composition.domains import DOMAINS
from app.common.composition.wiring import build_domain_app
from tests.domains.helpers import GUEST, OWNER, add_member, add_team_member, make_team, make_workspace, sign_in

WORKSPACE = "01JB00000000000000000000WS"

TEAM = "01JB000000000000000000TEM1"

OTHER = "01JB000000000000000000TEM2"

ALICE = "01JB00000000000000000ALICE"

BOB = "01JB0000000000000000000BOB"

CAROL = "01JB00000000000000000CAROL"

STRANGER = "01JB0000000000000000STRANG"

BASE = f"/api/workspaces/{WORKSPACE}/teams/{TEAM}/oncall-schedules"


@pytest.fixture
def teams(repositories: Any) -> Iterator[TestClient]:
    """A client for the teams application, where schedules are kept, bound to the mocked tables."""
    from app.common.api.dependencies.repositories import bind_repositories

    app = build_domain_app(DOMAINS["teams"])
    bind_repositories(app, repositories)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def workspace(repositories: Any) -> str:
    """A team with three members, and a guest of a second team only."""
    make_workspace(repositories, WORKSPACE, "acme", OWNER)
    for user_id in (ALICE, BOB, CAROL):
        add_member(repositories, WORKSPACE, user_id, "member")
    add_member(repositories, WORKSPACE, GUEST, "guest")
    make_team(repositories, WORKSPACE, TEAM, "ENG")
    make_team(repositories, WORKSPACE, OTHER, "OPS")
    for user_id in (ALICE, BOB, CAROL):
        add_team_member(repositories, WORKSPACE, TEAM, user_id, "member")
    add_team_member(repositories, WORKSPACE, OTHER, GUEST, "member")
    return WORKSPACE


def _people(*user_ids: str) -> list[dict[str, str]]:
    """Participants for a layer, in turn order."""
    return [{"kind": "user", "id": user_id} for user_id in user_ids]


def _schedule(client: TestClient, **fields: Any) -> dict[str, Any]:
    """Create a schedule and answer its body, failing the test on any refusal."""
    body: dict[str, Any] = {"name": "Primary", "timezone": "UTC", "layers": []}
    body.update(fields)
    response = client.post(BASE, json=body)
    assert response.status_code == 201, response.text
    result: dict[str, Any] = response.json()
    return result


def _on_call(client: TestClient, schedule_id: str, at: str) -> dict[str, Any]:
    """Who is on call for a schedule at one instant."""
    response = client.get(f"{BASE}/{schedule_id}/on-call", params={"at": at})
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


def test_member_creates_reads_lists_and_deletes_a_schedule(teams: TestClient, workspace: str) -> None:
    """A team member keeps schedules, and a deleted one reads 404."""
    sign_in(teams, ALICE)
    created = _schedule(
        teams,
        layers=[{"name": "Week", "participants": _people(ALICE, BOB), "starts_on": "2026-01-05"}],
    )
    assert created["layers"][0]["layer_id"]
    assert created["layers"][0]["rotation_days"] == 7
    assert teams.get(f"{BASE}/{created['id']}").json()["name"] == "Primary"
    assert [row["id"] for row in teams.get(BASE).json()["schedules"]] == [created["id"]]
    assert teams.delete(f"{BASE}/{created['id']}").status_code == 204
    assert teams.get(f"{BASE}/{created['id']}").status_code == 404


def test_a_participant_outside_the_workspace_is_refused(teams: TestClient, workspace: str) -> None:
    """Paging someone who cannot see the workspace is a 422, not a silent gap."""
    sign_in(teams, ALICE)
    response = teams.post(
        BASE,
        json={"name": "Primary", "layers": [{"participants": _people(STRANGER), "starts_on": "2026-01-05"}]},
    )
    assert response.status_code == 422


def test_an_unknown_timezone_is_refused(teams: TestClient, workspace: str) -> None:
    """A timezone the zone database lacks is a 422."""
    sign_in(teams, ALICE)
    assert teams.post(BASE, json={"name": "Primary", "timezone": "Mars/Olympus"}).status_code == 422


def test_a_guest_outside_the_team_cannot_see_its_schedules(teams: TestClient, workspace: str) -> None:
    """The team stays invisible to a guest outside it."""
    sign_in(teams, ALICE)
    created = _schedule(teams)
    sign_in(teams, GUEST)
    assert teams.get(f"{BASE}/{created['id']}").status_code == 404
    assert teams.post(BASE, json={"name": "Mine"}).status_code == 404


def test_daily_rotation_hands_off_at_the_handoff_time(teams: TestClient, workspace: str) -> None:
    """Each participant holds one day, from the handoff time to the next."""
    sign_in(teams, ALICE)
    layer = {"participants": _people(ALICE, BOB, CAROL), "rotation_days": 1, "handoff_time": "09:00"}
    created = _schedule(teams, layers=[{**layer, "starts_on": "2026-03-02"}])
    assert _on_call(teams, created["id"], "2026-03-02T08:59:00Z")["user_id"] is None
    assert _on_call(teams, created["id"], "2026-03-02T09:00:00Z")["user_id"] == ALICE
    assert _on_call(teams, created["id"], "2026-03-03T08:59:00Z")["user_id"] == ALICE
    assert _on_call(teams, created["id"], "2026-03-03T09:00:00Z")["user_id"] == BOB
    assert _on_call(teams, created["id"], "2026-03-04T12:00:00Z")["user_id"] == CAROL
    assert _on_call(teams, created["id"], "2026-03-05T12:00:00Z")["user_id"] == ALICE


def test_handoff_stays_at_local_time_across_daylight_saving(teams: TestClient, workspace: str) -> None:
    """New York springs forward on 2026-03-08, so the 09:00 handoff moves from 14:00 to 13:00 UTC."""
    sign_in(teams, ALICE)
    created = _schedule(
        teams,
        timezone="America/New_York",
        layers=[{"participants": _people(ALICE, BOB), "rotation_days": 1, "starts_on": "2026-03-07"}],
    )
    assert _on_call(teams, created["id"], "2026-03-07T14:00:00Z")["user_id"] == ALICE
    assert _on_call(teams, created["id"], "2026-03-08T12:59:00Z")["user_id"] == ALICE
    assert _on_call(teams, created["id"], "2026-03-08T13:00:00Z")["user_id"] == BOB
    assert _on_call(teams, created["id"], "2026-03-09T12:59:00Z")["user_id"] == BOB
    assert _on_call(teams, created["id"], "2026-03-09T13:00:00Z")["user_id"] == ALICE


def test_the_last_covering_layer_wins_and_restrictions_leave_gaps_to_lower_layers(
    teams: TestClient, workspace: str
) -> None:
    """A weekday business-hours layer above a round-the-clock one decides only inside its window."""
    sign_in(teams, ALICE)
    created = _schedule(
        teams,
        layers=[
            {"layer_id": "base", "participants": _people(ALICE), "starts_on": "2026-01-01"},
            {
                "layer_id": "office",
                "participants": _people(BOB),
                "starts_on": "2026-01-01",
                "restriction": {"weekdays": [0, 1, 2, 3, 4], "start": "09:00", "end": "17:00"},
            },
        ],
    )
    inside = _on_call(teams, created["id"], "2026-03-04T10:00:00Z")
    assert (inside["user_id"], inside["layer_id"]) == (BOB, "office")
    assert _on_call(teams, created["id"], "2026-03-04T18:00:00Z")["user_id"] == ALICE
    assert _on_call(teams, created["id"], "2026-03-07T10:00:00Z")["user_id"] == ALICE


def test_an_overnight_restriction_covers_past_midnight(teams: TestClient, workspace: str) -> None:
    """A Friday 22:00 to 06:00 window still covers Saturday 03:00, and not Friday 03:00."""
    sign_in(teams, ALICE)
    created = _schedule(
        teams,
        layers=[
            {
                "participants": _people(CAROL),
                "starts_on": "2026-01-01",
                "restriction": {"weekdays": [4], "start": "22:00", "end": "06:00"},
            }
        ],
    )
    assert _on_call(teams, created["id"], "2026-03-07T03:00:00Z")["user_id"] == CAROL
    assert _on_call(teams, created["id"], "2026-03-06T03:00:00Z")["user_id"] is None


def test_an_override_beats_every_layer_inside_its_window(teams: TestClient, workspace: str) -> None:
    """The override covers its window, the rotation resumes after, and deleting it restores the layer."""
    sign_in(teams, ALICE)
    created = _schedule(teams, layers=[{"participants": _people(ALICE), "starts_on": "2026-01-01"}])
    response = teams.post(
        f"{BASE}/{created['id']}/overrides",
        json={"user_id": CAROL, "starts_at": "2026-03-04T00:00:00Z", "ends_at": "2026-03-05T00:00:00Z"},
    )
    assert response.status_code == 201, response.text
    override_id = response.json()["id"]
    during = _on_call(teams, created["id"], "2026-03-04T12:00:00Z")
    assert (during["user_id"], during["source"], during["override_id"]) == (CAROL, "override", override_id)
    assert _on_call(teams, created["id"], "2026-03-05T00:00:00Z")["user_id"] == ALICE
    listed = teams.get(f"{BASE}/{created['id']}/overrides").json()["overrides"]
    assert [row["id"] for row in listed] == [override_id]
    assert teams.delete(f"{BASE}/{created['id']}/overrides/{override_id}").status_code == 204
    assert _on_call(teams, created["id"], "2026-03-04T12:00:00Z")["user_id"] == ALICE


def test_of_overlapping_overrides_the_later_one_wins(teams: TestClient, workspace: str) -> None:
    """Two overrides over the same hour: the one made second decides."""
    sign_in(teams, ALICE)
    created = _schedule(teams)
    window = {"starts_at": "2026-03-04T00:00:00Z", "ends_at": "2026-03-05T00:00:00Z"}
    teams.post(f"{BASE}/{created['id']}/overrides", json={"user_id": BOB, **window})
    teams.post(f"{BASE}/{created['id']}/overrides", json={"user_id": CAROL, **window})
    assert _on_call(teams, created["id"], "2026-03-04T12:00:00Z")["user_id"] == CAROL


def test_an_override_that_ends_before_it_starts_is_refused(teams: TestClient, workspace: str) -> None:
    """An empty or inverted window is a 422."""
    sign_in(teams, ALICE)
    created = _schedule(teams)
    response = teams.post(
        f"{BASE}/{created['id']}/overrides",
        json={"user_id": BOB, "starts_at": "2026-03-05T00:00:00Z", "ends_at": "2026-03-04T00:00:00Z"},
    )
    assert response.status_code == 422


def test_patching_layers_replaces_them_whole(teams: TestClient, workspace: str) -> None:
    """A patch that sends layers swaps the rotation, and one that does not keeps it."""
    sign_in(teams, ALICE)
    created = _schedule(teams, layers=[{"participants": _people(ALICE), "starts_on": "2026-01-01"}])
    renamed = teams.patch(f"{BASE}/{created['id']}", json={"name": "Renamed"})
    assert renamed.status_code == 200
    assert renamed.json()["layers"][0]["participants"] == _people(ALICE)
    swapped = teams.patch(
        f"{BASE}/{created['id']}", json={"layers": [{"participants": _people(BOB), "starts_on": "2026-01-01"}]}
    )
    assert swapped.status_code == 200
    assert _on_call(teams, created["id"], "2026-03-04T12:00:00Z")["user_id"] == BOB


def _timeline(client: TestClient, schedule_id: str, start: str, end: str) -> dict[str, Any]:
    """A schedule's timeline over one window, failing the test on any refusal."""
    response = client.get(f"{BASE}/{schedule_id}/timeline", params={"from": start, "to": end})
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


def _cuts(spans: list[dict[str, Any]]) -> list[tuple[str, str, str, str]]:
    """Each span as its start, end, person and source, in Z-suffixed UTC."""
    return [
        (
            row["starts_at"].replace("+00:00", "Z"),
            row["ends_at"].replace("+00:00", "Z"),
            row["user_id"],
            row["source"],
        )
        for row in spans
    ]


def test_timeline_spans_start_and_end_at_handoffs_and_clip_to_the_window(teams: TestClient, workspace: str) -> None:
    """A daily rotation cuts at each 09:00 handoff, leaves the hours before it starts empty, and stops at `to`."""
    sign_in(teams, ALICE)
    layer = {"layer_id": "day", "name": "Day", "participants": _people(ALICE, BOB), "rotation_days": 1}
    created = _schedule(teams, layers=[{**layer, "starts_on": "2026-03-02"}])
    body = _timeline(teams, created["id"], "2026-03-02T00:00:00Z", "2026-03-04T00:00:00Z")
    assert _cuts(body["spans"]) == [
        ("2026-03-02T09:00:00Z", "2026-03-03T09:00:00Z", ALICE, "layer"),
        ("2026-03-03T09:00:00Z", "2026-03-04T00:00:00Z", BOB, "layer"),
    ]
    assert [row["layer_id"] for row in body["spans"]] == ["day", "day"]
    assert [(row["layer_id"], row["name"]) for row in body["layers"]] == [("day", "Day")]
    assert _cuts(body["layers"][0]["spans"]) == _cuts(body["spans"])
    assert body["overrides"] == []
    assert body["timezone"] == "UTC"


def test_timeline_override_beats_the_layer_and_the_rotation_resumes_after(teams: TestClient, workspace: str) -> None:
    """The override splits the layer's span, while the layer's own row and the override row stay whole."""
    sign_in(teams, ALICE)
    created = _schedule(teams, layers=[{"participants": _people(ALICE), "starts_on": "2026-01-01"}])
    override = teams.post(
        f"{BASE}/{created['id']}/overrides",
        json={"user_id": CAROL, "starts_at": "2026-03-04T12:00:00Z", "ends_at": "2026-03-04T15:00:00Z"},
    ).json()
    body = _timeline(teams, created["id"], "2026-03-04T00:00:00Z", "2026-03-05T00:00:00Z")
    assert _cuts(body["spans"]) == [
        ("2026-03-04T00:00:00Z", "2026-03-04T12:00:00Z", ALICE, "layer"),
        ("2026-03-04T12:00:00Z", "2026-03-04T15:00:00Z", CAROL, "override"),
        ("2026-03-04T15:00:00Z", "2026-03-05T00:00:00Z", ALICE, "layer"),
    ]
    assert body["spans"][1]["override_id"] == override["id"]
    assert _cuts(body["layers"][0]["spans"]) == [("2026-03-04T00:00:00Z", "2026-03-05T00:00:00Z", ALICE, "layer")]
    assert _cuts(body["overrides"]) == [("2026-03-04T12:00:00Z", "2026-03-04T15:00:00Z", CAROL, "override")]


def test_timeline_later_override_wins_where_two_overlap(teams: TestClient, workspace: str) -> None:
    """Where two overrides overlap the one made second decides, and each still shows whole in the override row."""
    sign_in(teams, ALICE)
    created = _schedule(teams)
    base = f"{BASE}/{created['id']}/overrides"
    teams.post(base, json={"user_id": BOB, "starts_at": "2026-03-04T00:00:00Z", "ends_at": "2026-03-04T12:00:00Z"})
    teams.post(base, json={"user_id": CAROL, "starts_at": "2026-03-04T06:00:00Z", "ends_at": "2026-03-04T18:00:00Z"})
    body = _timeline(teams, created["id"], "2026-03-03T00:00:00Z", "2026-03-05T00:00:00Z")
    assert _cuts(body["spans"]) == [
        ("2026-03-04T00:00:00Z", "2026-03-04T06:00:00Z", BOB, "override"),
        ("2026-03-04T06:00:00Z", "2026-03-04T18:00:00Z", CAROL, "override"),
    ]
    assert [row["user_id"] for row in body["overrides"]] == [BOB, CAROL]


def test_timeline_override_reaching_past_the_window_is_clipped(teams: TestClient, workspace: str) -> None:
    """An override that started before `from` and ends after `to` covers exactly the window."""
    sign_in(teams, ALICE)
    created = _schedule(teams)
    teams.post(
        f"{BASE}/{created['id']}/overrides",
        json={"user_id": BOB, "starts_at": "2026-03-01T00:00:00Z", "ends_at": "2026-03-10T00:00:00Z"},
    )
    body = _timeline(teams, created["id"], "2026-03-04T00:00:00Z", "2026-03-05T00:00:00Z")
    expected = [("2026-03-04T00:00:00Z", "2026-03-05T00:00:00Z", BOB, "override")]
    assert _cuts(body["spans"]) == expected
    assert _cuts(body["overrides"]) == expected


def test_timeline_restricted_layer_hands_back_to_the_lower_layer(teams: TestClient, workspace: str) -> None:
    """A business-hours layer above a round-the-clock one decides 09:00 to 17:00 on a weekday only."""
    sign_in(teams, ALICE)
    created = _schedule(
        teams,
        layers=[
            {"layer_id": "base", "participants": _people(ALICE), "starts_on": "2026-01-01"},
            {
                "layer_id": "office",
                "participants": _people(BOB),
                "starts_on": "2026-01-01",
                "restriction": {"weekdays": [0, 1, 2, 3, 4], "start": "09:00", "end": "17:00"},
            },
        ],
    )
    body = _timeline(teams, created["id"], "2026-03-06T00:00:00Z", "2026-03-08T00:00:00Z")
    assert _cuts(body["spans"]) == [
        ("2026-03-06T00:00:00Z", "2026-03-06T09:00:00Z", ALICE, "layer"),
        ("2026-03-06T09:00:00Z", "2026-03-06T17:00:00Z", BOB, "layer"),
        ("2026-03-06T17:00:00Z", "2026-03-08T00:00:00Z", ALICE, "layer"),
    ]
    assert _cuts(body["layers"][1]["spans"]) == [("2026-03-06T09:00:00Z", "2026-03-06T17:00:00Z", BOB, "layer")]


def test_timeline_handoff_follows_local_time_across_daylight_saving(teams: TestClient, workspace: str) -> None:
    """New York springs forward on 2026-03-08, so the 09:00 handoff moves from 14:00 to 13:00 UTC."""
    sign_in(teams, ALICE)
    created = _schedule(
        teams,
        timezone="America/New_York",
        layers=[{"participants": _people(ALICE, BOB), "rotation_days": 1, "starts_on": "2026-03-07"}],
    )
    body = _timeline(teams, created["id"], "2026-03-07T14:00:00Z", "2026-03-09T14:00:00Z")
    assert _cuts(body["spans"]) == [
        ("2026-03-07T14:00:00Z", "2026-03-08T13:00:00Z", ALICE, "layer"),
        ("2026-03-08T13:00:00Z", "2026-03-09T13:00:00Z", BOB, "layer"),
        ("2026-03-09T13:00:00Z", "2026-03-09T14:00:00Z", ALICE, "layer"),
    ]


def test_timeline_defaults_to_fourteen_days_and_refuses_a_bad_window(teams: TestClient, workspace: str) -> None:
    """With only `from` the window runs 14 days; past 31 days or backwards is a 422."""
    sign_in(teams, ALICE)
    created = _schedule(teams)
    url = f"{BASE}/{created['id']}/timeline"
    body = teams.get(url, params={"from": "2026-03-01T00:00:00Z"}).json()
    assert body["ends_at"].replace("+00:00", "Z") == "2026-03-15T00:00:00Z"
    assert teams.get(url, params={"from": "2026-03-01T00:00:00Z", "to": "2026-04-01T00:00:00Z"}).status_code == 200
    assert teams.get(url, params={"from": "2026-03-01T00:00:00Z", "to": "2026-04-01T00:00:01Z"}).status_code == 422
    assert teams.get(url, params={"from": "2026-03-02T00:00:00Z", "to": "2026-03-01T00:00:00Z"}).status_code == 422
    assert teams.get(url, params={"from": "2026-03-01T00:00:00"}).status_code == 422


def test_timeline_of_another_teams_schedule_is_invisible_to_a_guest(teams: TestClient, workspace: str) -> None:
    """The timeline reads 404 for a guest outside the team, like the schedule itself."""
    sign_in(teams, ALICE)
    created = _schedule(teams)
    sign_in(teams, GUEST)
    assert teams.get(f"{BASE}/{created['id']}/timeline").status_code == 404
