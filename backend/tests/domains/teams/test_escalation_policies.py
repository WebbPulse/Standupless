"""Escalation policy routes: who keeps them, what a step may target, and how a run progresses.

A run waits each step's delay before the next, starts over `repeat` more times,
then stays exhausted on the last step; an acknowledgement freezes it where it
stood. A schedule target notifies whoever that schedule has on call.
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

TEAM_BASE = f"/api/workspaces/{WORKSPACE}/teams/{TEAM}"

BASE = f"{TEAM_BASE}/escalation-policies"

START = "2026-03-04T12:00:00Z"


@pytest.fixture
def teams(repositories: Any) -> Iterator[TestClient]:
    """A client for the teams application, where policies are kept, bound to the mocked tables."""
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


def _user(user_id: str) -> dict[str, str]:
    """A user target."""
    return {"kind": "user", "id": user_id}


def _policy(client: TestClient, steps: list[dict[str, Any]], repeat: int = 0) -> str:
    """Create a policy and answer its id, failing the test on any refusal."""
    response = client.post(BASE, json={"name": "Primary", "steps": steps, "repeat": repeat})
    assert response.status_code == 201, response.text
    policy_id: str = response.json()["id"]
    return policy_id


def _position(client: TestClient, policy_id: str, at: str, **params: str) -> dict[str, Any]:
    """Where a run begun at `START` stands at `at`."""
    response = client.get(f"{BASE}/{policy_id}/position", params={"started_at": START, "at": at, **params})
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


def test_member_creates_reads_patches_and_deletes_a_policy(teams: TestClient, workspace: str) -> None:
    """A team member keeps policies, a patch replaces steps whole, and a deleted one reads 404."""
    sign_in(teams, ALICE)
    policy_id = _policy(teams, [{"targets": [_user(ALICE)], "delay_minutes": 5}])
    assert [row["id"] for row in teams.get(BASE).json()["escalation_policies"]] == [policy_id]
    patched = teams.patch(f"{BASE}/{policy_id}", json={"steps": [{"targets": [_user(BOB)]}], "repeat": 2})
    assert patched.status_code == 200
    assert patched.json()["steps"] == [{"targets": [_user(BOB)], "delay_minutes": 30}]
    assert patched.json()["repeat"] == 2
    assert teams.delete(f"{BASE}/{policy_id}").status_code == 204
    assert teams.get(f"{BASE}/{policy_id}").status_code == 404


def test_targets_must_exist(teams: TestClient, workspace: str) -> None:
    """A stranger or another team's schedule is a 422, and a policy needs a step."""
    sign_in(teams, ALICE)
    stranger = teams.post(BASE, json={"name": "P", "steps": [{"targets": [_user(STRANGER)]}]})
    assert stranger.status_code == 422
    missing = teams.post(BASE, json={"name": "P", "steps": [{"targets": [{"kind": "schedule", "id": "nope"}]}]})
    assert missing.status_code == 422
    assert teams.post(BASE, json={"name": "P", "steps": []}).status_code == 422


def test_a_guest_outside_the_team_cannot_see_its_policies(teams: TestClient, workspace: str) -> None:
    """The team stays invisible to a guest outside it."""
    sign_in(teams, ALICE)
    policy_id = _policy(teams, [{"targets": [_user(ALICE)]}])
    sign_in(teams, GUEST)
    assert teams.get(f"{BASE}/{policy_id}").status_code == 404


def test_steps_progress_after_each_delay(teams: TestClient, workspace: str) -> None:
    """Step 1 holds for its delay, then step 2 notifies its own targets."""
    sign_in(teams, ALICE)
    policy_id = _policy(
        teams,
        [{"targets": [_user(ALICE)], "delay_minutes": 5}, {"targets": [_user(BOB)], "delay_minutes": 10}],
    )
    first = _position(teams, policy_id, "2026-03-04T12:04:59Z")
    assert (first["step_index"], first["responders"]) == (0, [ALICE])
    assert first["next_escalation_at"] == "2026-03-04T12:05:00Z"
    second = _position(teams, policy_id, "2026-03-04T12:05:00Z")
    assert (second["step_index"], second["responders"], second["exhausted"]) == (1, [BOB], False)
    assert second["next_escalation_at"] == "2026-03-04T12:15:00Z"


def test_repeat_runs_the_steps_again_then_exhausts(teams: TestClient, workspace: str) -> None:
    """With one repeat, the second pass starts at step 1, and after it the run stops on the last step."""
    sign_in(teams, ALICE)
    policy_id = _policy(
        teams,
        [{"targets": [_user(ALICE)], "delay_minutes": 5}, {"targets": [_user(BOB)], "delay_minutes": 5}],
        repeat=1,
    )
    again = _position(teams, policy_id, "2026-03-04T12:10:00Z")
    assert (again["step_index"], again["cycle"], again["exhausted"]) == (0, 1, False)
    done = _position(teams, policy_id, "2026-03-04T12:20:00Z")
    assert (done["step_index"], done["cycle"], done["exhausted"]) == (1, 1, True)
    assert done["next_escalation_at"] is None
    later = _position(teams, policy_id, "2026-03-05T12:00:00Z")
    assert (later["step_index"], later["cycle"], later["exhausted"]) == (1, 1, True)


def test_acknowledging_stops_escalation_where_it_stood(teams: TestClient, workspace: str) -> None:
    """Acknowledged during step 1, the run never reaches step 2 and schedules nothing more."""
    sign_in(teams, ALICE)
    policy_id = _policy(
        teams,
        [{"targets": [_user(ALICE)], "delay_minutes": 5}, {"targets": [_user(BOB)], "delay_minutes": 5}],
    )
    acked = _position(teams, policy_id, "2026-03-04T13:00:00Z", acknowledged_at="2026-03-04T12:03:00Z")
    assert (acked["step_index"], acked["next_escalation_at"], acked["exhausted"]) == (0, None, False)


def test_a_schedule_target_notifies_whoever_is_on_call(teams: TestClient, workspace: str) -> None:
    """A step naming a schedule resolves it at the instant read, and a person named twice is notified once."""
    sign_in(teams, ALICE)
    schedule = teams.post(
        f"{TEAM_BASE}/oncall-schedules",
        json={
            "name": "Daily",
            "layers": [
                {
                    "participants": [_user(CAROL), _user(BOB)],
                    "rotation_days": 1,
                    "handoff_time": "00:00",
                    "starts_on": "2026-03-04",
                }
            ],
        },
    )
    assert schedule.status_code == 201, schedule.text
    target = {"kind": "schedule", "id": schedule.json()["id"]}
    policy_id = _policy(teams, [{"targets": [target, _user(CAROL), _user(ALICE)]}])
    assert _position(teams, policy_id, "2026-03-04T12:01:00Z")["responders"] == [CAROL, ALICE]
