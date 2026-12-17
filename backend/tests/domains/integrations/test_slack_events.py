"""The Events API receiver's acknowledgement: claim, queue and answer, with the work left to dispatch.

Slack is faked at `api.call` as in `test_slack.py`. These tests replace the
in-process dispatch fixture with a recorder, so what the request did before it
answered is told apart from what the queued job does afterwards.
"""

from __future__ import annotations

import json
import time
from typing import Any, Iterator, Mapping

import pytest
from fastapi.testclient import TestClient

from app.common.core.config import settings
from app.common.db.dynamo.slack import SlackInstallation
from app.domains.integrations.consumers import dispatch
from app.domains.integrations.slack import api, commands, events, install, signature
from tests.domains.helpers import OWNER
from tests.domains.integrations.conftest import WORKSPACE
from tests.domains.integrations.test_slack import SLACK_TEAM, FakeSlack, _answer

SIGNING_SECRET = "a-test-slack-signing-secret"

ACK_BUDGET_SECONDS = 3.0
"""How long Slack waits for an answer before it retries the request."""


@pytest.fixture
def slack(monkeypatch: pytest.MonkeyPatch) -> FakeSlack:
    """A configured Slack App with every call faked."""
    monkeypatch.setenv("SLACK_CLIENT_ID", "1111.2222")
    monkeypatch.setenv("SLACK_CLIENT_SECRET", "a-test-slack-client-secret")
    monkeypatch.setenv("SLACK_SIGNING_SECRET", SIGNING_SECRET)
    fake = FakeSlack()
    monkeypatch.setattr(api, "call", fake.call)
    monkeypatch.setattr(commands, "respond", lambda url, payload: True)
    return fake


@pytest.fixture
def installed(repositories: Any, workspace: str, github_env: None, slack: FakeSlack) -> SlackInstallation:
    """The Slack App installed in the test workspace."""
    return install.bind(repositories, WORKSPACE, OWNER, _answer())


@pytest.fixture
def queued(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every job body sent to the dispatch queue, recorded rather than run."""
    sent: list[str] = []
    monkeypatch.setattr(events, "send_to_dispatch", lambda job: sent.append(job.to_json()))
    return sent


@pytest.fixture
def slack_client(client: TestClient, installed: SlackInstallation) -> Iterator[TestClient]:
    """The integrations client with the Slack App installed."""
    yield client


def _post(client: TestClient, envelope: Mapping[str, Any], *, retry: int | None = None) -> Any:
    """Post one signed Events API request, as a retry when `retry` is given."""
    body = json.dumps(envelope).encode()
    stamp = str(int(time.time()))
    headers = {
        "content-type": "application/json",
        "x-slack-request-timestamp": stamp,
        "x-slack-signature": signature.sign(SIGNING_SECRET, stamp, body),
    }
    if retry is not None:
        headers["x-slack-retry-num"] = str(retry)
        headers["x-slack-retry-reason"] = "http_timeout"
    return client.post("/api/slack/events", content=body, headers=headers)


def _uninstall(event_id: str | None = "EvQ1") -> dict[str, Any]:
    """An `app_uninstalled` envelope, whose work is visible in the installation table."""
    envelope: dict[str, Any] = {"type": "event_callback", "team_id": SLACK_TEAM, "event": {"type": "app_uninstalled"}}
    if event_id is not None:
        envelope["event_id"] = event_id
    return envelope


def _run(repositories: Any, body: str) -> None:
    """Deliver one queued job body to the dispatch consumer, as its event source mapping does."""
    dispatch.handle_record(repositories, {"messageId": "m1", "body": body})


def test_an_event_is_acknowledged_before_its_work_runs(
    slack_client: TestClient, repositories: Any, queued: list[str]
) -> None:
    """The request answers inside Slack's budget with the event queued, and the job does the work."""
    started = time.monotonic()
    response = _post(slack_client, _uninstall())
    elapsed = time.monotonic() - started

    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert elapsed < ACK_BUDGET_SECONDS
    assert repositories.github.slack.get(WORKSPACE) is not None
    assert len(queued) == 1
    job = json.loads(queued[0])
    assert job["name"] == events.SLACK_EVENT_JOB
    assert job["payload"]["kind"] == events.SLACK_EVENT_JOB
    assert job["payload"]["envelope"]["event_id"] == "EvQ1"

    _run(repositories, queued[0])
    assert repositories.github.slack.get(WORKSPACE) is None


def test_a_retry_of_a_queued_event_is_not_queued_again(
    slack_client: TestClient, repositories: Any, queued: list[str]
) -> None:
    """Slack's retries of one event id are answered as duplicates, so the work runs once."""
    assert _post(slack_client, _uninstall()).json() == {"ok": True}
    for attempt in (1, 2):
        assert _post(slack_client, _uninstall(), retry=attempt).json() == {"ok": True, "duplicate": True}
    assert len(queued) == 1


def test_a_retry_with_no_event_id_is_dropped(slack_client: TestClient, queued: list[str]) -> None:
    """A retry that carries no event id cannot be told from its original, so it is not queued."""
    assert _post(slack_client, _uninstall(None), retry=1).json() == {"ok": True, "duplicate": True}
    assert queued == []


def test_a_failed_enqueue_releases_the_claim_for_slacks_retry(
    slack_client: TestClient, monkeypatch: pytest.MonkeyPatch, queued: list[str]
) -> None:
    """An enqueue that raises fails the request and frees the event id, so the retry is queued."""
    recorder = events.send_to_dispatch

    def refuse(job: Any) -> None:
        """Fail the way an unreachable queue would."""
        raise RuntimeError("queue unavailable")

    monkeypatch.setattr(events, "send_to_dispatch", refuse)
    with pytest.raises(RuntimeError):
        _post(slack_client, _uninstall())

    monkeypatch.setattr(events, "send_to_dispatch", recorder)
    assert _post(slack_client, _uninstall(), retry=1).json() == {"ok": True}
    assert len(queued) == 1


def test_an_environment_without_a_dispatch_queue_runs_the_event_in_the_request(
    slack_client: TestClient, repositories: Any, monkeypatch: pytest.MonkeyPatch, queued: list[str]
) -> None:
    """With no queue configured the event is handled inline rather than dropped."""
    monkeypatch.setattr(settings, "WEBHOOK_DISPATCH_QUEUE_URL", "", raising=False)
    assert _post(slack_client, _uninstall()).json() == {"ok": True}
    assert queued == []
    assert repositories.github.slack.get(WORKSPACE) is None


def test_a_job_without_an_envelope_is_dropped(repositories: Any, installed: SlackInstallation) -> None:
    """A malformed `slack.event` job is logged and dropped rather than retried forever."""
    body = json.dumps({"name": events.SLACK_EVENT_JOB, "payload": {"kind": events.SLACK_EVENT_JOB}})
    _run(repositories, body)
    assert repositories.github.slack.get(WORKSPACE) is not None
