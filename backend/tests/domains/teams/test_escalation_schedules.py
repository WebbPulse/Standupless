"""Timed escalation: one-shot schedules per pending step, and the consumer that advances the run.

A trigger schedules the run's next step, the consumer moves the alert on when that
schedule fires and schedules the step after it, and acknowledge or resolve deletes
the pending schedule. The consumer re-reads the alert every time, so a duplicate
fire, or one that lands after an acknowledge or a resolve, changes nothing.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any, Iterator

import boto3
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.composition.domains import DOMAINS
from app.common.composition.wiring import build_domain_app
from app.common.core.config import settings
from app.common.escalation_schedules import PendingStep, Wiring, wiring
from app.domains.teams.consumers.escalation import build_router, handle_record
from app.lambda_worker import WORKER_ROUTES
from tests.domains.helpers import OWNER, add_member, add_team_member, make_team, make_workspace, sign_in

WORKSPACE = "01JB00000000000000000000WS"

TEAM = "01JB000000000000000000TEM1"

ALICE = "01JB00000000000000000ALICE"

BOB = "01JB0000000000000000000BOB"

CAROL = "01JB000000000000000000CAROL"

TEAM_BASE = f"/api/workspaces/{WORKSPACE}/teams/{TEAM}"

GROUP = "standupless-test-escalation"

TARGET_ARN = "arn:aws:lambda:us-west-2:123456789012:function:standupless-test-events:teams-escalation"

ROLE_ARN = "arn:aws:iam::123456789012:role/standupless-test-escalation-scheduler"


@pytest.fixture
def scheduler(repositories: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    """The mocked Scheduler, with the escalation group made and the settings pointing at it."""
    monkeypatch.setattr(settings, "ESCALATION_SCHEDULE_ROLE_ARN", ROLE_ARN)
    monkeypatch.setattr(settings, "AWS_REGION", "us-west-2")
    client = boto3.client("scheduler", region_name="us-west-2")
    client.create_schedule_group(Name=GROUP)
    return client


@pytest.fixture
def teams(repositories: Any, scheduler: Any) -> Iterator[TestClient]:
    """A client for the teams application, signed in as a member of a three person team."""
    from app.common.api.dependencies.repositories import bind_repositories

    make_workspace(repositories, WORKSPACE, "acme", OWNER)
    make_team(repositories, WORKSPACE, TEAM, "ENG")
    for user_id in (ALICE, BOB, CAROL):
        add_member(repositories, WORKSPACE, user_id, "member")
        add_team_member(repositories, WORKSPACE, TEAM, user_id, "member")
    app = build_domain_app(DOMAINS["teams"])
    bind_repositories(app, repositories)
    with TestClient(app) as client:
        sign_in(client, ALICE)
        yield client


@pytest.fixture
def sender(repositories: Any, teams: TestClient) -> Iterator[TestClient]:
    """A second client with no signed-in caller, as a monitoring tool posts."""
    from app.common.api.dependencies.repositories import bind_repositories

    app = build_domain_app(DOMAINS["teams"])
    bind_repositories(app, repositories)
    with TestClient(app) as client:
        yield client


@pytest.fixture
def secret(teams: TestClient) -> str:
    """An integration key routing every alert to a three step policy: Alice, then Bob, then Carol."""
    policy = teams.post(
        f"{TEAM_BASE}/escalation-policies",
        json={
            "name": "Page the team",
            "steps": [
                {"targets": [{"kind": "user", "id": user_id}], "delay_minutes": 5} for user_id in (ALICE, BOB, CAROL)
            ],
        },
    )
    assert policy.status_code == 201, policy.text
    created = teams.post(
        f"{TEAM_BASE}/alert-integrations",
        json={"name": "Watchlamp", "default_policy_id": policy.json()["id"], "routes": []},
    )
    assert created.status_code == 201, created.text
    key: str = created.json()["secret"]
    return key


def _send(sender: TestClient, secret: str, action: str) -> dict[str, Any]:
    """Post one intake event for the same dedup key, answering the 202 body."""
    response = sender.post(
        "/v1/alerts",
        json={"event_action": action, "dedup_key": "check-42", "severity": "error", "summary": "down", "source": "w"},
        headers={"Authorization": f"Bearer {secret}"},
    )
    assert response.status_code == 202, response.text
    body: dict[str, Any] = response.json()
    return body


def _schedule_names(scheduler: Any) -> list[str]:
    """The names of every schedule left in the escalation group."""
    return sorted(item["Name"] for item in scheduler.list_schedules(GroupName=GROUP)["Schedules"])


def _record(scheduler: Any, name: str) -> dict[str, Any]:
    """The record a stored schedule would deliver to the consumer."""
    target = scheduler.get_schedule(Name=name, GroupName=GROUP)["Target"]
    [record] = json.loads(target["Input"])["Records"]
    assert isinstance(record, dict)
    return record


def _alert(repositories: Any, alert_id: str) -> Any:
    """The stored alert."""
    return repositories.alerts.get_alert(WORKSPACE, TEAM, alert_id)


def _due(repositories: Any, alert_id: str) -> datetime:
    """When the alert's pending step is due."""
    due = _alert(repositories, alert_id).escalation.next_escalation_at
    assert isinstance(due, datetime)
    return due


def test_a_trigger_schedules_its_next_step_once(
    sender: TestClient, secret: str, scheduler: Any, repositories: Any
) -> None:
    """The run's pending step gets one `at()` schedule that deletes itself after firing."""
    alert_id = _send(sender, secret, "trigger")["alert_id"]
    name = f"alert-{alert_id}-c0-s0"

    assert _schedule_names(scheduler) == [name]
    stored = scheduler.get_schedule(Name=name, GroupName=GROUP)
    assert stored["ActionAfterCompletion"] == "DELETE"
    assert stored["ScheduleExpression"] == f"at({_due(repositories, alert_id).strftime('%Y-%m-%dT%H:%M:%S')})"
    assert stored["Target"]["Arn"] == TARGET_ARN
    assert _record(scheduler, name) == PendingStep(WORKSPACE, TEAM, alert_id, 0, 0).record()


def test_a_due_step_advances_the_run_and_schedules_the_next(
    sender: TestClient, secret: str, scheduler: Any, repositories: Any
) -> None:
    """When step 1's delay is up the alert reaches step 2, notifies Bob and schedules step 3."""
    alert_id = _send(sender, secret, "trigger")["alert_id"]
    due = _due(repositories, alert_id)

    assert handle_record(repositories, _record(scheduler, f"alert-{alert_id}-c0-s0"), due) == "advanced"

    run = _alert(repositories, alert_id).escalation
    assert (run.step_index, run.cycle, run.responders) == (1, 0, [BOB])
    assert run.next_escalation_at == due + timedelta(minutes=5)
    assert [(entry.step_index, entry.responders, entry.reached_at) for entry in run.history] == [(1, [BOB], due)]
    assert f"alert-{alert_id}-c0-s1" in _schedule_names(scheduler)


def test_a_duplicate_fire_changes_nothing(sender: TestClient, secret: str, scheduler: Any, repositories: Any) -> None:
    """The same schedule delivered twice moves the run one step, not two."""
    alert_id = _send(sender, secret, "trigger")["alert_id"]
    record = _record(scheduler, f"alert-{alert_id}-c0-s0")
    later = _due(repositories, alert_id) + timedelta(minutes=1)

    assert handle_record(repositories, record, later) == "advanced"
    advanced = _alert(repositories, alert_id)
    assert handle_record(repositories, record, later) == "stale"

    again = _alert(repositories, alert_id)
    assert again.escalation.step_index == 1
    assert again.version == advanced.version


def test_an_early_fire_waits(sender: TestClient, secret: str, scheduler: Any, repositories: Any) -> None:
    """A delivery well before the step is due leaves the run where it is."""
    alert_id = _send(sender, secret, "trigger")["alert_id"]
    record = _record(scheduler, f"alert-{alert_id}-c0-s0")

    assert handle_record(repositories, record, _due(repositories, alert_id) - timedelta(minutes=3)) == "early"
    assert _alert(repositories, alert_id).escalation.step_index == 0


def test_acknowledging_in_step_one_means_step_two_never_fires(
    sender: TestClient, secret: str, scheduler: Any, repositories: Any
) -> None:
    """Acknowledge deletes the pending schedule, and a fire that slipped through does nothing."""
    alert_id = _send(sender, secret, "trigger")["alert_id"]
    record = _record(scheduler, f"alert-{alert_id}-c0-s0")
    due = _due(repositories, alert_id)

    _send(sender, secret, "acknowledge")

    assert _schedule_names(scheduler) == []
    assert handle_record(repositories, record, due + timedelta(minutes=1)) == "stale"
    alert = _alert(repositories, alert_id)
    assert (alert.status, alert.escalation.step_index, alert.escalation.history) == ("acknowledged", 0, [])
    assert _schedule_names(scheduler) == []


def test_a_fire_after_a_resolve_changes_nothing(
    sender: TestClient, secret: str, scheduler: Any, repositories: Any
) -> None:
    """Resolve deletes the pending schedule; a late fire leaves the resolved alert untouched."""
    alert_id = _send(sender, secret, "trigger")["alert_id"]
    record = _record(scheduler, f"alert-{alert_id}-c0-s0")
    due = _due(repositories, alert_id)

    _send(sender, secret, "resolve")
    resolved = _alert(repositories, alert_id)

    assert _schedule_names(scheduler) == []
    assert handle_record(repositories, record, due + timedelta(minutes=1)) == "stale"
    assert _alert(repositories, alert_id).version == resolved.version
    assert _schedule_names(scheduler) == []


def test_the_last_step_ends_the_run(sender: TestClient, secret: str, scheduler: Any, repositories: Any) -> None:
    """Once the last step's delay is up the run is exhausted and nothing more is scheduled."""
    alert_id = _send(sender, secret, "trigger")["alert_id"]
    for step_index in range(3):
        record = _record(scheduler, f"alert-{alert_id}-c0-s{step_index}")
        handle_record(repositories, record, _due(repositories, alert_id))

    run = _alert(repositories, alert_id).escalation
    assert (run.step_index, run.next_escalation_at) == (2, None)
    assert [entry.step_index for entry in run.history] == [1, 2]
    assert _schedule_names(scheduler) == [f"alert-{alert_id}-c0-s{index}" for index in range(3)]


def test_the_consumer_route_takes_the_schedule_input(
    sender: TestClient, secret: str, scheduler: Any, repositories: Any
) -> None:
    """The schedule's own input, posted to the consumer's pass-through path, advances an overdue run."""
    alert_id = _send(sender, secret, "trigger")["alert_id"]
    alert = _alert(repositories, alert_id)
    past = alert.escalation.started_at - timedelta(minutes=6)
    overdue = alert.model_copy(
        update={
            "escalation": alert.escalation.model_copy(
                update={"started_at": past, "next_escalation_at": past + timedelta(minutes=5)}
            )
        }
    )
    assert repositories.alerts.replace_alert(overdue) is not None
    target = scheduler.get_schedule(Name=f"alert-{alert_id}-c0-s0", GroupName=GROUP)["Target"]

    app = FastAPI()
    app.include_router(build_router(repositories))
    with TestClient(app) as consumer:
        response = consumer.post("/events", json=json.loads(target["Input"]))

    assert response.status_code == 200, response.text
    assert response.json() == {"batchItemFailures": []}
    assert _alert(repositories, alert_id).escalation.step_index == 1


def test_a_record_naming_no_step_is_dropped(repositories: Any) -> None:
    """A record without the alert and step a schedule carries is reported malformed and touches nothing."""
    assert handle_record(repositories, {"eventSource": "standupless.escalation", "alert_id": "x"}) == "malformed"


def test_the_scheduler_role_names_the_group_and_the_consumer(monkeypatch: pytest.MonkeyPatch) -> None:
    """The role's ARN alone gives the schedule group and the consumer, in the function's region."""
    monkeypatch.setattr(settings, "ESCALATION_SCHEDULE_ROLE_ARN", ROLE_ARN)
    monkeypatch.setattr(settings, "AWS_REGION", "us-west-2")

    assert wiring() == Wiring(group=GROUP, target_arn=TARGET_ARN, role_arn=ROLE_ARN)


def test_the_schedule_target_alias_routes_to_the_escalation_consumer(monkeypatch: pytest.MonkeyPatch) -> None:
    """The alias a schedule invokes is the events worker route that runs the escalation consumer."""
    monkeypatch.setattr(settings, "ESCALATION_SCHEDULE_ROLE_ARN", ROLE_ARN)
    monkeypatch.setattr(settings, "AWS_REGION", "us-west-2")

    wired = wiring()

    assert wired is not None
    function, alias = wired.target_arn.rsplit(":", 2)[1:]
    assert function == "standupless-test-events"
    assert WORKER_ROUTES[alias] == "app.domains.teams.consumers.escalation_entrypoint"


@pytest.mark.parametrize(
    ("role_arn", "region"),
    [
        ("", "us-west-2"),
        (ROLE_ARN, "auto"),
        (ROLE_ARN, ""),
        ("arn:aws:iam::123456789012:role/standupless-test-other-role", "us-west-2"),
        ("arn:aws:iam::123456789012:role/-escalation-scheduler", "us-west-2"),
        ("arn:aws:iam::123456789012:user/standupless-test-escalation-scheduler", "us-west-2"),
        ("arn:aws:s3:::standupless-test-escalation-scheduler", "us-west-2"),
        ("not-an-arn", "us-west-2"),
    ],
)
def test_an_unusable_role_or_region_leaves_escalation_unwired(
    role_arn: str, region: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A role that is unset or not the scheduler role, or an unknown region, means no schedule is made."""
    monkeypatch.setattr(settings, "ESCALATION_SCHEDULE_ROLE_ARN", role_arn)
    monkeypatch.setattr(settings, "AWS_REGION", region)

    assert wiring() is None
