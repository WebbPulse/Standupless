"""The public alert intake, `POST /v1/alerts`, against the deployed stage.

The unit tests pin the intake's rules in process. This module proves the deployed
shape: the gateway routes the unprefixed path to the teams function, a caller with
no key is refused with 401 before its body is read, a working key with a malformed
body gets field errors, a valid event opens an alert, and a repeated dedup key
appends to that alert instead of opening a second one.

It exists because the route once answered 404 on staging after its Terraform had
applied but before the teams function carried the handler, and no e2e case touched
it. Every assertion below fails on a 404, so that regression now fails the run.

The run mints its own alert integration key, in a workspace it owns and schedules
for deletion, the same way the CLI flow mints its API key. The alert it opens is
resolved before the test ends so its escalation stops.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any, TypedDict

import httpx
import pytest
from webbpulse.e2e.xdist import worker_id

WRITES = pytest.mark.e2e_writes

INTAKE = "/v1/alerts"

DEDUP_KEY = "e2e-intake-check"


class IntakeTeam(TypedDict):
    """The workspace, team and minted key one run posts alerts with."""

    workspace_id: str
    team_path: str
    secret: str


def _created_id(response: httpx.Response, what: str, key: str) -> str:
    """The created resource's identifier, failing with the status when the create did not take.

    Args:
        response: The create response.
        what: The resource's name, for the failure message.
        key: The body field carrying the identifier.

    Returns:
        The identifier the create answered with.
    """
    if response.status_code not in (200, 201):
        pytest.fail(f"creating the {what} answered {response.status_code}: {response.text[:400]}")
    return str(response.json()[key])


@pytest.fixture(scope="module")
def intake_team(
    api: Any,
    e2e_env: Any,
    request: pytest.FixtureRequest,
    schedule_workspace_deletion: Callable[[str], None],
) -> Iterator[IntakeTeam]:
    """A workspace and team this run owns, with an escalation policy and an alert integration key.

    Named with the worker id because a workspace slug is unique across every tenant and
    module fixtures are per worker under xdist. Afterwards the team is deleted with its
    policy and integration still on it, so the deployed team purge has a live key to
    revoke (STUP-1452), and the workspace is scheduled for deletion.

    Args:
        api: The signed in client.
        e2e_env: The stage under test.
        request: The requesting test, for the xdist worker id.
        schedule_workspace_deletion: Schedules this run's workspace for deletion.

    Yields:
        The workspace id, the team's path and the integration key's one-time secret.
    """
    worker = worker_id(request.config)
    prefix = e2e_env.resource_prefix if worker == "master" else f"{e2e_env.resource_prefix}{worker}-"
    workspace_body = {"name": f"{prefix}alerts", "slug": f"{prefix}alerts".replace("_", "-")[-40:].strip("-")}
    workspace_id = _created_id(api.post("/api/workspaces", json=workspace_body), "workspace", "id")
    team_path = ""
    try:
        teams = f"/api/workspaces/{workspace_id}/teams"
        team_body = {"name": f"{prefix}alerts-team", "key_prefix": "ALR"}
        team_path = f"{teams}/{_created_id(api.post(teams, json=team_body), 'team', 'id')}"
        user_id = str(api.get("/api/users/me").json()["id"])
        policy = {
            "name": f"{prefix}alerts-policy",
            "steps": [{"targets": [{"kind": "user", "id": user_id}], "delay_minutes": 30}],
        }
        policies = f"{team_path}/escalation-policies"
        policy_id = _created_id(api.post(policies, json=policy), "escalation policy", "id")
        integrations = f"{team_path}/alert-integrations"
        integration = {"name": f"{prefix}alerts-intake", "default_policy_id": policy_id, "routes": []}
        minted = api.post(integrations, json=integration)
        _created_id(minted, "alert integration", "integration_id")
        yield IntakeTeam(workspace_id=workspace_id, team_path=team_path, secret=str(minted.json()["secret"]))
    finally:
        try:
            if team_path:
                deleted = api.delete(team_path)
                assert deleted.status_code == 204, f"deleting {team_path} answered {deleted.status_code}"
        finally:
            schedule_workspace_deletion(workspace_id)


def _event(action: str, summary: str = "e2e intake check is down") -> dict[str, Any]:
    """One intake body in the PagerDuty Events v2 shape monitoring tools send.

    Args:
        action: The event action, `trigger`, `acknowledge` or `resolve`.
        summary: The alert's one-line summary.

    Returns:
        The JSON body for `POST /v1/alerts`.
    """
    return {
        "event_action": action,
        "dedup_key": DEDUP_KEY,
        "severity": "error",
        "summary": summary,
        "source": "standupless-e2e",
        "custom_details": {"suite": "staging-e2e"},
    }


def _post(anon: Any, secret: str | None, body: Any) -> httpx.Response:
    """Post one event to the intake as a monitoring tool does, with no signed in identity.

    Args:
        anon: The gate-carrying client with no identity.
        secret: The integration key to present as the Bearer credential, or None for none.
        body: The JSON body to send.

    Returns:
        The intake's response.
    """
    headers = {"Authorization": f"Bearer {secret}"} if secret is not None else None
    return anon.post(INTAKE, json=body, headers=headers)


def _expect(response: httpx.Response, status: int, case: str) -> None:
    """Fail with the case, the status and the body when the intake answered otherwise.

    Args:
        response: The intake's response.
        status: The status the contract promises for this case.
        case: What the request was, for the failure message.
    """
    if response.status_code == 404:
        pytest.fail(f"{case}: POST {INTAKE} answered 404, so the deployed stage does not serve the alert intake")
    assert response.status_code == status, (
        f"{case}: expected {status}, got {response.status_code}: {response.text[:400]}"
    )


def test_the_intake_refuses_a_missing_or_unknown_key(anon: Any) -> None:
    """No key, or a key that is not an alert integration key, is refused with 401 `invalid_key`.

    Writes nothing, so it also runs on the read-only production smoke.

    Args:
        anon: The gate-carrying client with no identity.
    """
    missing = _post(anon, None, _event("trigger"))
    _expect(missing, 401, "no key")
    assert missing.json() == {"error": "invalid_key"}

    unknown = _post(anon, "not-an-alert-key", _event("trigger"))
    _expect(unknown, 401, "an unknown key")
    assert unknown.json() == {"error": "invalid_key"}

    unread = _post(anon, None, {})
    _expect(unread, 401, "no key and an empty body")


@WRITES
def test_a_working_key_with_a_malformed_body_gets_field_errors(anon: Any, intake_team: IntakeTeam) -> None:
    """A valid key with an invalid body gets the contract's 422 and its field errors, and opens nothing.

    Args:
        anon: The gate-carrying client with no identity.
        intake_team: The run's team and its integration key.
    """
    empty = _post(anon, intake_team["secret"], {})
    _expect(empty, 422, "an empty body")
    fields = {str(error.get("field")) for error in empty.json().get("details", [])}
    assert {"event_action", "dedup_key", "summary"} <= fields, f"the 422 named the wrong fields: {empty.text[:400]}"

    bad_action = _post(anon, intake_team["secret"], {**_event("trigger"), "event_action": "escalate"})
    _expect(bad_action, 422, "an unknown event action")


@WRITES
def test_a_valid_event_opens_an_alert_and_a_repeat_is_deduplicated(
    api: Any, anon: Any, intake_team: IntakeTeam
) -> None:
    """A trigger opens one alert, a repeat with the same dedup key appends to it, and resolve closes it.

    Args:
        api: The signed in client, which reads the team's alerts back.
        anon: The gate-carrying client with no identity, which posts as a monitoring tool does.
        intake_team: The run's team and its integration key.
    """
    secret = intake_team["secret"]
    alerts = f"{intake_team['team_path']}/alerts"

    first = _post(anon, secret, _event("trigger"))
    _expect(first, 202, "a valid trigger")
    opened = first.json()
    try:
        assert opened["status"] == "triggered", opened
        assert opened["dedup_key"] == DEDUP_KEY, opened

        repeat = _post(anon, secret, _event("trigger", summary="e2e intake check is still down"))
        _expect(repeat, 202, "a repeated trigger")
        assert repeat.json()["alert_id"] == opened["alert_id"], "a repeated dedup key opened a second alert"

        read = api.get(f"{alerts}/{opened['alert_id']}")
        assert read.status_code == 200, read.text[:400]
        assert read.json()["event_count"] == 2, read.json()

        listed = api.get(alerts)
        assert listed.status_code == 200, listed.text[:400]
        assert [row["alert_id"] for row in listed.json()["alerts"]] == [opened["alert_id"]]
    finally:
        resolved = _post(anon, secret, _event("resolve"))
        _expect(resolved, 202, "resolving the alert")
    assert resolved.json()["status"] == "resolved", resolved.json()
