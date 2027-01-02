"""Alert intake: integration keys, `POST /v1/alerts` dedup and lifecycle, and severity routing.

An integration key authenticates the intake and nothing else. A trigger opens an
alert and starts the policy its severity routes to, a repeat with the same dedup
key appends to the open alert, acknowledge stops the run and resolve closes it.
"""

from __future__ import annotations

from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient
from webbpulse.identity.api_keys import mint

from app.common import team_purge, team_writes
from app.common.composition.domains import DOMAINS
from app.common.composition.wiring import build_domain_app
from tests.domains.helpers import GUEST, OWNER, add_member, add_team_member, make_team, make_workspace, sign_in

WORKSPACE = "01JB00000000000000000000WS"

TEAM = "01JB000000000000000000TEM1"

OTHER = "01JB000000000000000000TEM2"

ALICE = "01JB00000000000000000ALICE"

BOB = "01JB0000000000000000000BOB"

TEAM_BASE = f"/api/workspaces/{WORKSPACE}/teams/{TEAM}"

INTEGRATIONS = f"{TEAM_BASE}/alert-integrations"

INTAKE = "/v1/alerts"


@pytest.fixture
def teams(repositories: Any) -> Iterator[TestClient]:
    """A client for the teams application, where integrations and the intake live."""
    from app.common.api.dependencies.repositories import bind_repositories

    app = build_domain_app(DOMAINS["teams"])
    bind_repositories(app, repositories)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def sender(repositories: Any) -> Iterator[TestClient]:
    """A second client on the same application with no signed-in caller, as a monitoring tool posts."""
    from app.common.api.dependencies.repositories import bind_repositories

    app = build_domain_app(DOMAINS["teams"])
    bind_repositories(app, repositories)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def workspace(repositories: Any) -> str:
    """A team with two members, and a guest who belongs to a second team only."""
    make_workspace(repositories, WORKSPACE, "acme", OWNER)
    for user_id in (ALICE, BOB):
        add_member(repositories, WORKSPACE, user_id, "member")
    add_member(repositories, WORKSPACE, GUEST, "guest")
    make_team(repositories, WORKSPACE, TEAM, "ENG")
    make_team(repositories, WORKSPACE, OTHER, "OPS")
    for user_id in (ALICE, BOB):
        add_team_member(repositories, WORKSPACE, TEAM, user_id, "member")
    add_team_member(repositories, WORKSPACE, OTHER, GUEST, "member")
    return WORKSPACE


def _policy(client: TestClient, user_id: str, delay_minutes: int = 5) -> str:
    """Create a one-step policy notifying `user_id`, answering its id."""
    response = client.post(
        f"{TEAM_BASE}/escalation-policies",
        json={
            "name": f"Page {user_id[-5:]}",
            "steps": [{"targets": [{"kind": "user", "id": user_id}], "delay_minutes": delay_minutes}],
        },
    )
    assert response.status_code == 201, response.text
    policy_id: str = response.json()["id"]
    return policy_id


def _integration(
    client: TestClient, default_policy_id: str, routes: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """Create an integration, answering the created body with its one-time secret."""
    response = client.post(
        INTEGRATIONS, json={"name": "Watchlamp", "default_policy_id": default_policy_id, "routes": routes or []}
    )
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


def _event(action: str, dedup_key: str = "check-42", severity: str = "error", **extra: Any) -> dict[str, Any]:
    """One intake body in the PagerDuty Events v2 shape Watchlamp sends."""
    return {
        "event_action": action,
        "dedup_key": dedup_key,
        "severity": severity,
        "summary": extra.pop("summary", "api.example.com is down"),
        "source": "watchlamp",
        "timestamp": "2026-03-04T12:00:00Z",
        "links": [{"href": "https://status.example.com/checks/42", "text": "Check"}],
        "custom_details": {"region": "us-west-2", "attempts": 3},
        **extra,
    }


def _post(client: TestClient, secret: str | None, body: dict[str, Any]) -> Any:
    """Post one event with `secret` as the bearer credential, or with none."""
    headers = {"Authorization": f"Bearer {secret}"} if secret is not None else {}
    return client.post(INTAKE, json=body, headers=headers)


def _alerts(client: TestClient) -> list[dict[str, Any]]:
    """The team's alerts, newest first."""
    response = client.get(f"{TEAM_BASE}/alerts")
    assert response.status_code == 200, response.text
    alerts: list[dict[str, Any]] = response.json()["alerts"]
    return alerts


def test_bad_keys_are_refused_with_the_contract_errors(
    teams: TestClient, sender: TestClient, workspace: str, repositories: Any
) -> None:
    """No key, a malformed one or a product key is 401 `invalid_key`; a rotated or deleted one is 403 `key_revoked`."""
    sign_in(teams, ALICE)
    created = _integration(teams, _policy(teams, ALICE))

    assert _post(sender, None, _event("trigger")).json() == {"error": "invalid_key"}
    assert _post(sender, None, _event("trigger")).status_code == 401
    assert _post(sender, "not-a-key", _event("trigger")).status_code == 401
    product_key = mint(user_id=ALICE, tenant_id=WORKSPACE, scopes=("issues:read",), name="cli")
    repositories.api_keys.put(product_key.record)
    refused = _post(sender, product_key.plaintext, _event("trigger"))
    assert (refused.status_code, refused.json()) == (401, {"error": "invalid_key"})

    rotated = teams.post(f"{INTEGRATIONS}/{created['integration_id']}/rotate-key")
    assert rotated.status_code == 200, rotated.text
    assert rotated.json()["secret"] != created["secret"]
    stale = _post(sender, created["secret"], _event("trigger"))
    assert (stale.status_code, stale.json()) == (403, {"error": "key_revoked"})
    assert _post(sender, rotated.json()["secret"], _event("trigger")).status_code == 202

    assert teams.delete(f"{INTEGRATIONS}/{created['integration_id']}").status_code == 204
    gone = _post(sender, rotated.json()["secret"], _event("trigger"))
    assert (gone.status_code, gone.json()) == (403, {"error": "key_revoked"})


def test_an_integration_key_is_not_a_product_credential(teams: TestClient, sender: TestClient, workspace: str) -> None:
    """The intake key reaches no product route, and the integration lists only its prefix."""
    sign_in(teams, ALICE)
    created = _integration(teams, _policy(teams, ALICE))
    response = sender.get(f"{TEAM_BASE}/alerts", headers={"Authorization": f"Bearer {created['secret']}"})
    assert response.status_code == 401
    listed = teams.get(INTEGRATIONS).json()["integrations"]
    assert [row["key_prefix"] for row in listed] == [created["key_prefix"]]
    assert "secret" not in listed[0]


def test_trigger_opens_an_alert_and_starts_its_escalation(
    teams: TestClient, sender: TestClient, workspace: str
) -> None:
    """A first trigger answers 202 and the alert records step 0, its responders and when step 1 is due."""
    sign_in(teams, ALICE)
    created = _integration(teams, _policy(teams, BOB, delay_minutes=5))
    response = _post(sender, created["secret"], _event("trigger"))
    assert response.status_code == 202, response.text
    accepted = response.json()
    assert accepted["dedup_key"] == "check-42"
    assert accepted["status"] == "triggered"

    [alert] = _alerts(teams)
    assert alert["alert_id"] == accepted["alert_id"]
    assert alert["links"] == [{"href": "https://status.example.com/checks/42", "text": "Check"}]
    assert alert["custom_details"] == {"region": "us-west-2", "attempts": 3}
    escalation = alert["escalation"]
    assert escalation["step_index"] == 0
    assert escalation["responders"] == [BOB]
    assert escalation["next_escalation_at"] is not None


def test_a_repeated_trigger_appends_to_the_open_alert(teams: TestClient, sender: TestClient, workspace: str) -> None:
    """The same dedup key appends an event to the open alert; another dedup key opens another alert."""
    sign_in(teams, ALICE)
    secret = _integration(teams, _policy(teams, ALICE))["secret"]
    first = _post(sender, secret, _event("trigger")).json()
    second = _post(sender, secret, _event("trigger", severity="critical", summary="still down")).json()
    assert second["alert_id"] == first["alert_id"]

    alert = teams.get(f"{TEAM_BASE}/alerts/{first['alert_id']}").json()
    assert alert["event_count"] == 2
    assert (alert["severity"], alert["summary"]) == ("critical", "still down")

    other = _post(sender, secret, _event("trigger", dedup_key="check-43")).json()
    assert other["alert_id"] != first["alert_id"]
    assert len(_alerts(teams)) == 2


def test_acknowledge_stops_escalation_and_resolve_closes(teams: TestClient, sender: TestClient, workspace: str) -> None:
    """Acknowledge clears the next step, resolve closes, repeats change nothing, and a later trigger opens anew."""
    sign_in(teams, ALICE)
    secret = _integration(teams, _policy(teams, ALICE))["secret"]
    opened = _post(sender, secret, _event("trigger")).json()

    acked = _post(sender, secret, _event("acknowledge")).json()
    assert (acked["alert_id"], acked["status"]) == (opened["alert_id"], "acknowledged")
    assert _post(sender, secret, _event("acknowledge")).json()["status"] == "acknowledged"
    alert = teams.get(f"{TEAM_BASE}/alerts/{opened['alert_id']}").json()
    assert alert["escalation"]["next_escalation_at"] is None
    assert alert["event_count"] == 2

    resolved = _post(sender, secret, _event("resolve")).json()
    assert (resolved["alert_id"], resolved["status"]) == (opened["alert_id"], "resolved")
    again = _post(sender, secret, _event("resolve")).json()
    assert (again["alert_id"], again["status"]) == (opened["alert_id"], "resolved")
    assert teams.get(f"{TEAM_BASE}/alerts/{opened['alert_id']}").json()["event_count"] == 3

    reopened = _post(sender, secret, _event("trigger")).json()
    assert reopened["alert_id"] != opened["alert_id"]
    assert reopened["status"] == "triggered"


def test_acknowledge_or_resolve_for_an_unknown_dedup_key_is_ignored(
    teams: TestClient, sender: TestClient, workspace: str
) -> None:
    """An event that names no alert answers 202 `ignored` and stores nothing."""
    sign_in(teams, ALICE)
    secret = _integration(teams, _policy(teams, ALICE))["secret"]
    for action in ("acknowledge", "resolve"):
        response = _post(sender, secret, _event(action, dedup_key="never-sent"))
        assert response.status_code == 202
        assert response.json() == {"alert_id": "", "dedup_key": "never-sent", "status": "ignored"}
    assert _alerts(teams) == []


def test_routing_picks_the_policy_for_the_severity(teams: TestClient, sender: TestClient, workspace: str) -> None:
    """A severity with a route starts that route's policy; any other severity starts the default."""
    sign_in(teams, ALICE)
    default_policy = _policy(teams, ALICE)
    critical_policy = _policy(teams, BOB)
    secret = _integration(teams, default_policy, routes=[{"severities": ["critical"], "policy_id": critical_policy}])[
        "secret"
    ]

    critical = _post(sender, secret, _event("trigger", dedup_key="db", severity="critical")).json()
    warning = _post(sender, secret, _event("trigger", dedup_key="disk", severity="warning")).json()

    by_id = {alert["alert_id"]: alert["escalation"] for alert in _alerts(teams)}
    assert (by_id[critical["alert_id"]]["policy_id"], by_id[critical["alert_id"]]["responders"]) == (
        critical_policy,
        [BOB],
    )
    assert (by_id[warning["alert_id"]]["policy_id"], by_id[warning["alert_id"]]["responders"]) == (
        default_policy,
        [ALICE],
    )


def test_integration_writes_are_validated_and_kept_by_members(teams: TestClient, workspace: str) -> None:
    """An unknown policy or a severity routed twice is 422, and someone outside the team cannot create one."""
    sign_in(teams, ALICE)
    policy_id = _policy(teams, ALICE)
    unknown = teams.post(INTEGRATIONS, json={"name": "x", "default_policy_id": "01JB0000000000000000NOPOLI"})
    assert unknown.status_code == 422
    twice = teams.post(
        INTEGRATIONS,
        json={
            "name": "x",
            "default_policy_id": policy_id,
            "routes": [
                {"severities": ["critical"], "policy_id": policy_id},
                {"severities": ["critical", "error"], "policy_id": policy_id},
            ],
        },
    )
    assert twice.status_code == 422

    sign_in(teams, GUEST)
    refused = teams.post(INTEGRATIONS, json={"name": "x", "default_policy_id": policy_id})
    assert refused.status_code in (403, 404)


def test_the_intake_refuses_an_oversized_or_malformed_event(
    teams: TestClient, sender: TestClient, workspace: str
) -> None:
    """Details over the size cap, an unknown action and a dedup key over 255 characters are 422."""
    sign_in(teams, ALICE)
    secret = _integration(teams, _policy(teams, ALICE))["secret"]
    huge = {f"k{index}": "v" * 200 for index in range(90)}
    assert _post(sender, secret, _event("trigger", custom_details=huge)).status_code == 422
    assert _post(sender, secret, _event("escalate")).status_code == 422
    assert _post(sender, secret, _event("trigger", dedup_key="d" * 256)).status_code == 422


def test_a_deleted_teams_key_is_refused_before_the_purge_revokes_it(
    teams: TestClient, sender: TestClient, workspace: str, repositories: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The key stops working with the delete itself, while the integration row still waits for the purge."""
    sign_in(teams, ALICE)
    created = _integration(teams, _policy(teams, ALICE))
    started: list[tuple[str, str]] = []
    monkeypatch.setattr(team_purge, "start", lambda workspace_id, team_id: started.append((workspace_id, team_id)))

    assert team_writes.delete_team(repositories, WORKSPACE, TEAM)

    assert started == [(WORKSPACE, TEAM)]
    assert repositories.team_config.get_alert_integration(WORKSPACE, TEAM, created["integration_id"]) is not None
    refused = _post(sender, created["secret"], _event("trigger"))
    assert (refused.status_code, refused.json()) == (403, {"error": "key_revoked"})


def test_a_missing_or_bad_key_is_refused_before_the_body_is_validated(
    teams: TestClient, sender: TestClient, workspace: str
) -> None:
    """No key or an invalid one is 401 with a Bearer challenge, and a revoked one 403, whatever the body."""
    sign_in(teams, ALICE)
    created = _integration(teams, _policy(teams, ALICE))
    rotated = teams.post(f"{INTEGRATIONS}/{created['integration_id']}/rotate-key")
    assert rotated.status_code == 200, rotated.text

    for body in ({}, {"event_action": "escalate"}):
        for secret in (None, "not-a-key"):
            refused = _post(sender, secret, body)
            assert (refused.status_code, refused.json()) == (401, {"error": "invalid_key"})
            assert refused.headers["WWW-Authenticate"] == "Bearer"
        revoked = _post(sender, created["secret"], body)
        assert (revoked.status_code, revoked.json()) == (403, {"error": "key_revoked"})
        assert "WWW-Authenticate" not in revoked.headers

    unparsable = sender.post(INTAKE, content=b"{not json", headers={"Content-Type": "application/json"})
    assert (unparsable.status_code, unparsable.json()) == (401, {"error": "invalid_key"})


def test_a_working_key_with_a_malformed_body_gets_field_errors(
    teams: TestClient, sender: TestClient, workspace: str
) -> None:
    """Once the key authenticates, a bad body is the usual 422 naming each failing body field."""
    sign_in(teams, ALICE)
    secret = _integration(teams, _policy(teams, ALICE))["secret"]

    empty = _post(sender, secret, {})
    assert empty.status_code == 422, empty.text
    fields = {error["field"] for error in empty.json()["details"]}
    assert {"event_action", "dedup_key", "severity", "summary", "source"} <= fields

    unparsable = sender.post(
        INTAKE, content=b"{not json", headers={"Content-Type": "application/json", "Authorization": f"Bearer {secret}"}
    )
    assert unparsable.status_code == 422, unparsable.text
    assert [error["type"] for error in unparsable.json()["details"]] == ["json_invalid"]


def test_the_intake_still_documents_its_body_and_key(teams: TestClient) -> None:
    """The OpenAPI operation keeps `AlertEventBody` as its request body and declares no identity `security`.

    A declared requirement is what the production e2e authorizer check reads as
    "behind the identity authorizer", and the intake verifies its integration key
    before the body instead.
    """
    document = teams.get(teams.app.openapi_url or "").json()
    operation = document["paths"][INTAKE]["post"]
    body = operation["requestBody"]
    assert body["required"] is True
    assert body["content"]["application/json"]["schema"] == {"$ref": "#/components/schemas/AlertEventBody"}
    assert "AlertEventBody" in document["components"]["schemas"]
    assert not operation.get("security")


def test_the_key_is_read_from_any_casing_of_the_bearer_scheme(
    teams: TestClient, sender: TestClient, workspace: str
) -> None:
    """A lowercase `bearer` scheme is accepted, and another scheme is refused as no key."""
    sign_in(teams, ALICE)
    secret = _integration(teams, _policy(teams, ALICE))["secret"]
    accepted = sender.post(INTAKE, json=_event("trigger"), headers={"Authorization": f"bearer {secret}"})
    assert accepted.status_code == 202, accepted.text
    refused = sender.post(INTAKE, json=_event("trigger"), headers={"Authorization": f"Basic {secret}"})
    assert (refused.status_code, refused.json()) == (401, {"error": "invalid_key"})
