"""An agent's webhook: the admin routes that manage it and the signed delivery of its session events.

The secret is shown when the webhook is set up and when it is rotated, never
stored, and is the key every delivery is signed with. A disabled or missing
webhook gets nothing, and an agent's webhook stays out of the workspace's own
webhook list, count and routes.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any

import pytest
from fastapi.testclient import TestClient
from webbpulse.events.webhooks import WebhookResponse

from app.common.agent_session_events import AGENT_SESSION_EVENT_JOB
from app.common.db.dynamo.users import APP_KIND, User
from app.domains.integrations.consumers import dispatch
from app.domains.integrations.outbound import delivery
from app.domains.integrations.outbound.agent_sessions import agent_webhook_id, deliver_event
from tests.domains.helpers import ADMIN, MEMBER, add_member, sign_in
from tests.domains.integrations.conftest import WORKSPACE

AGENT = "01JB00000000000000000AGNT1"

AGENT_PATH = f"/api/workspaces/{WORKSPACE}/agents/{AGENT}/webhook"

URL = "https://agent.example.test/events"


class RecordingSender:
    """A sender that records each request and answers with a fixed status."""

    def __init__(self, status_code: int = 200) -> None:
        """Start with nothing sent.

        Args:
            status_code: The status every request is answered with.
        """
        self.sent: list[tuple[str, bytes, dict[str, str]]] = []
        self.status_code = status_code

    def post(self, url: str, *, body: bytes, headers: Any, timeout: float) -> WebhookResponse:
        """Record one request and answer with the configured status.

        Args:
            url: Where it was sent.
            body: The raw body.
            headers: The headers.
            timeout: The timeout, unused.

        Returns:
            The configured response.
        """
        self.sent.append((url, body, dict(headers)))
        return WebhookResponse(status_code=self.status_code, body="ok")


@pytest.fixture
def agent(repositories: Any, workspace: str) -> str:
    """One agent of the workspace.

    Args:
        repositories: The mocked bundle.
        workspace: The seeded workspace.

    Returns:
        The agent's user id.
    """
    repositories.users.create(User(id=AGENT, email="agent@agents.invalid", display_name="builder", kind=APP_KIND))
    add_member(repositories, workspace, AGENT, "app")
    return AGENT


@pytest.fixture
def sender(monkeypatch: pytest.MonkeyPatch) -> RecordingSender:
    """Replace the pinned HTTPS sender the ping and redeliver routes use.

    Args:
        monkeypatch: The patcher.

    Returns:
        The recording sender.
    """
    fake = RecordingSender()
    monkeypatch.setattr("app.domains.integrations.outbound.delivery.PinnedHttpsSender", lambda *a, **k: fake)
    return fake


@pytest.fixture
def jobs(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Capture every attempt job the delivery path queues.

    Args:
        monkeypatch: The patcher.

    Returns:
        The captured job payloads.
    """
    captured: list[dict[str, Any]] = []

    def record(queue_url: str, envelope: Any, **kwargs: Any) -> str:
        """Keep one queued payload."""
        captured.append(dict(envelope.payload))
        return "message-id"

    monkeypatch.setattr(delivery, "enqueue", record)
    return captured


def set_up(client: TestClient, url: str = URL, **extra: Any) -> dict[str, Any]:
    """Set up the agent's webhook as the signed-in admin.

    Args:
        client: The test client.
        url: The URL.
        **extra: More fields for the body.

    Returns:
        The response body.
    """
    response = client.put(AGENT_PATH, json={"url": url, **extra})
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def event(action: str = "created", session_id: str = "01JB0000000000000000SESS01") -> dict[str, Any]:
    """An agent session event as the request side queues it.

    Args:
        action: `created` or `prompted`.
        session_id: The session.

    Returns:
        The event.
    """
    return {
        "type": "AgentSessionEvent",
        "action": action,
        "createdAt": "2026-12-10T00:00:00+00:00",
        "workspaceId": WORKSPACE,
        "appUserId": AGENT,
        "agentSession": {"id": session_id, "issueId": "01JB0000000000000000ISSUE1", "agentId": AGENT},
        "actor": {"id": MEMBER, "name": "Member", "kind": "user"},
    }


def job(action: str = "created", seed: str = "01JB0000000000000000SESS01#created") -> dict[str, Any]:
    """The dispatch job carrying one event.

    Args:
        action: The event's action.
        seed: What names the event.

    Returns:
        The job payload.
    """
    return {
        "kind": AGENT_SESSION_EVENT_JOB,
        "workspace_id": WORKSPACE,
        "agent_id": AGENT,
        "seed": seed,
        "event": event(action),
    }


def test_setting_up_shows_the_secret_once(client: TestClient, agent: str, repositories: Any) -> None:
    """The first PUT returns the secret; reads after it carry the hint and never the secret, nor does the row."""
    sign_in(client, ADMIN)

    created = set_up(client)
    read = client.get(AGENT_PATH)
    changed = client.put(AGENT_PATH, json={"enabled": False})
    stored = repositories.github.get_endpoint(WORKSPACE, agent_webhook_id(AGENT))

    assert created["secret"].startswith("whsec_")
    assert created["secret_hint"] == created["secret"][-4:]
    assert created["url"] == URL
    assert created["enabled"] is True
    assert created["agent_id"] == AGENT
    assert read.status_code == 200
    assert read.json()["secret"] is None
    assert read.json()["secret_hint"] == created["secret_hint"]
    assert changed.status_code == 200
    assert changed.json()["secret"] is None
    assert changed.json()["enabled"] is False
    assert stored is not None
    assert created["secret"] not in stored.model_dump_json()


def test_rotating_shows_a_new_secret(client: TestClient, agent: str) -> None:
    """Rotate mints a different secret and shows it once."""
    sign_in(client, ADMIN)
    created = set_up(client)

    rotated = client.post(f"{AGENT_PATH}/rotate")

    assert rotated.status_code == 200, rotated.text
    assert rotated.json()["secret"].startswith("whsec_")
    assert rotated.json()["secret"] != created["secret"]
    assert client.get(AGENT_PATH).json()["secret"] is None


def test_deleting_forgets_the_webhook(client: TestClient, agent: str) -> None:
    """After a delete the webhook reads as absent and rotate and delete are 404s."""
    sign_in(client, ADMIN)
    set_up(client)

    deleted = client.delete(AGENT_PATH)

    assert deleted.status_code == 204
    assert client.get(AGENT_PATH).status_code == 404
    assert client.post(f"{AGENT_PATH}/rotate").status_code == 404
    assert client.delete(AGENT_PATH).status_code == 404


@pytest.mark.parametrize("url", ["http://agent.example.test/events", "ftp://agent.example.test"])
def test_the_url_must_be_https(client: TestClient, agent: str, url: str) -> None:
    """A URL that is not https is refused before anything is stored."""
    sign_in(client, ADMIN)

    response = client.put(AGENT_PATH, json={"url": url})

    assert response.status_code == 422
    assert client.get(AGENT_PATH).status_code == 404


def test_setting_up_needs_a_url(client: TestClient, agent: str) -> None:
    """A first PUT with no URL is a 422."""
    sign_in(client, ADMIN)

    response = client.put(AGENT_PATH, json={"enabled": True})

    assert response.status_code == 422
    assert "URL_REQUIRED" in response.text


def test_a_private_address_is_refused(client: TestClient, agent: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """The SSRF guard holds on the agent's URL as on any webhook's."""
    monkeypatch.setattr("app.domains.integrations.outbound.ssrf.resolve_host", lambda host, port: ["10.0.0.5"])
    sign_in(client, ADMIN)

    response = client.put(AGENT_PATH, json={"url": URL})

    assert response.status_code == 422
    assert "UNSAFE_URL" in response.text


@pytest.mark.parametrize(
    ("method", "suffix"),
    [
        ("GET", ""),
        ("PUT", ""),
        ("DELETE", ""),
        ("POST", "/rotate"),
        ("GET", "/deliveries"),
        ("POST", "/ping"),
        ("POST", "/deliveries/01JB0000000000000000DELIV1/redeliver"),
    ],
)
def test_only_an_admin_manages_it(client: TestClient, agent: str, method: str, suffix: str) -> None:
    """A member is refused every route."""
    sign_in(client, MEMBER)

    response = client.request(method, f"{AGENT_PATH}{suffix}", json={"url": URL} if method == "PUT" else None)

    assert response.status_code == 403


def test_a_person_is_not_an_agent(client: TestClient, agent: str) -> None:
    """A person's id, or an unknown id, answers 404."""
    sign_in(client, ADMIN)

    for agent_id in (MEMBER, "01JB0000000000000000NOAGNT"):
        response = client.put(f"/api/workspaces/{WORKSPACE}/agents/{agent_id}/webhook", json={"url": URL})
        assert response.status_code == 404


def test_it_is_not_one_of_the_workspace_webhooks(client: TestClient, agent: str, repositories: Any) -> None:
    """The workspace list, count and routes never see an agent's webhook."""
    sign_in(client, ADMIN)
    set_up(client)

    listed = client.get(f"/api/workspaces/{WORKSPACE}/webhooks")
    through_workspace = client.get(f"/api/workspaces/{WORKSPACE}/webhooks/{agent_webhook_id(AGENT)}/deliveries")

    assert listed.status_code == 200
    assert listed.json() == []
    assert repositories.github.count_endpoints(WORKSPACE) == 0
    assert through_workspace.status_code == 404


def test_an_event_is_delivered_signed_with_the_shown_secret(
    client: TestClient, agent: str, repositories: Any, jobs: list[dict[str, Any]]
) -> None:
    """The dispatch job logs a delivery a receiver verifies with the secret exactly as shown."""
    sign_in(client, ADMIN)
    secret = set_up(client)["secret"]
    sender = RecordingSender()
    record = {"body": json.dumps({"payload": job("prompted", "01JB0000000000000000SESS01#act")})}

    dispatch.handle_record(repositories, record)
    assert len(jobs) == 1
    outcome = delivery.run_attempt(repositories, jobs[0], sender=sender)

    assert outcome == "delivered"
    url, body, headers = sender.sent[0]
    message = f"{headers['X-Webhook-Timestamp']}.".encode() + body
    expected = hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()
    sent = json.loads(body)
    assert url == URL
    assert headers["X-Webhook-Signature"] == f"sha256={expected}"
    assert headers["X-Webhook-Event"] == "AgentSessionEvent"
    assert headers["X-Webhook-Delivery"] == jobs[0]["delivery_id"]
    assert sent["type"] == "AgentSessionEvent"
    assert sent["action"] == "prompted"
    assert sent["agentSession"]["id"] == "01JB0000000000000000SESS01"
    assert sent["webhookId"] == agent_webhook_id(AGENT)
    assert sent["webhookDeliveryId"] == jobs[0]["delivery_id"]


def test_the_same_event_is_delivered_once(
    client: TestClient, agent: str, repositories: Any, jobs: list[dict[str, Any]]
) -> None:
    """A redelivered dispatch job logs no second delivery once the first was attempted."""
    sign_in(client, ADMIN)
    set_up(client)
    deliver_event(repositories, job())
    delivery.run_attempt(repositories, jobs[0], sender=RecordingSender())

    again = deliver_event(repositories, job())

    assert again is False
    assert len(jobs) == 1


def test_a_disabled_webhook_gets_nothing(
    client: TestClient, agent: str, repositories: Any, jobs: list[dict[str, Any]]
) -> None:
    """While disabled, no delivery is queued; enabling it again resumes them."""
    sign_in(client, ADMIN)
    set_up(client, enabled=False)

    while_off = deliver_event(repositories, job())
    client.put(AGENT_PATH, json={"enabled": True})
    once_on = deliver_event(repositories, job(seed="01JB0000000000000000SESS02#created"))

    assert while_off is False
    assert once_on is True
    assert len(jobs) == 1


def test_an_agent_without_a_webhook_gets_nothing(agent: str, repositories: Any, jobs: list[dict[str, Any]]) -> None:
    """No webhook configured means no delivery."""
    assert deliver_event(repositories, job()) is False
    assert jobs == []


def test_re_enabling_clears_the_failure_run(client: TestClient, agent: str, repositories: Any) -> None:
    """Turning an auto-disabled webhook back on clears the failure count and the notice."""
    sign_in(client, ADMIN)
    set_up(client)
    repositories.github.update_endpoint(
        WORKSPACE, agent_webhook_id(AGENT), active=False, consecutive_failures=10, disabled_reason="failing"
    )

    response = client.put(AGENT_PATH, json={"enabled": True})

    assert response.status_code == 200
    assert response.json()["enabled"] is True
    assert response.json()["consecutive_failures"] == 0
    assert response.json()["disabled_reason"] is None


def test_the_delivery_log_shows_a_failing_receiver(
    client: TestClient, agent: str, repositories: Any, jobs: list[dict[str, Any]]
) -> None:
    """A delivery the receiver refused is listed with its state, status and body."""
    sign_in(client, ADMIN)
    set_up(client)
    deliver_event(repositories, job())
    delivery.run_attempt(repositories, jobs[0], sender=RecordingSender(status_code=500))

    listed = client.get(f"{AGENT_PATH}/deliveries")

    assert listed.status_code == 200, listed.text
    entries = listed.json()
    assert len(entries) == 1
    assert entries[0]["delivery_id"] == jobs[0]["delivery_id"]
    assert entries[0]["webhook_id"] == agent_webhook_id(AGENT)
    assert entries[0]["event_type"] == "AgentSessionEvent"
    assert entries[0]["action"] == "created"
    assert entries[0]["state"] in ("retrying", "failed")
    assert entries[0]["attempts"][0]["status_code"] == 500
    assert json.loads(entries[0]["request_body"])["agentSession"]["agentId"] == AGENT


def test_a_ping_is_signed_with_the_shown_secret(client: TestClient, agent: str, sender: RecordingSender) -> None:
    """A test ping goes out now, signed with the secret, and lands in the log as a test."""
    sign_in(client, ADMIN)
    secret = set_up(client)["secret"]

    pinged = client.post(f"{AGENT_PATH}/ping")

    assert pinged.status_code == 200, pinged.text
    assert pinged.json()["is_test"] is True
    assert pinged.json()["state"] == "delivered"
    url, body, headers = sender.sent[0]
    message = f"{headers['X-Webhook-Timestamp']}.".encode() + body
    assert url == URL
    assert headers["X-Webhook-Signature"] == f"sha256={hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()}"
    assert json.loads(body)["action"] == "ping"
    assert [entry["delivery_id"] for entry in client.get(f"{AGENT_PATH}/deliveries").json()] == [
        pinged.json()["delivery_id"]
    ]


def test_a_logged_delivery_can_be_sent_again(
    client: TestClient, agent: str, repositories: Any, jobs: list[dict[str, Any]], sender: RecordingSender
) -> None:
    """Redeliver sends the original body again as a new entry pointing back at it."""
    sign_in(client, ADMIN)
    set_up(client)
    deliver_event(repositories, job("prompted", "01JB0000000000000000SESS01#act"))
    delivery.run_attempt(repositories, jobs[0], sender=RecordingSender(status_code=500))

    again = client.post(f"{AGENT_PATH}/deliveries/{jobs[0]['delivery_id']}/redeliver")

    assert again.status_code == 200, again.text
    assert again.json()["redelivery_of"] == jobs[0]["delivery_id"]
    assert again.json()["delivery_id"] != jobs[0]["delivery_id"]
    assert again.json()["state"] == "delivered"
    assert json.loads(sender.sent[0][1])["action"] == "prompted"


def test_redelivering_an_unknown_delivery_is_404(client: TestClient, agent: str, sender: RecordingSender) -> None:
    """A delivery id that names nothing is a 404 and sends nothing."""
    sign_in(client, ADMIN)
    set_up(client)

    response = client.post(f"{AGENT_PATH}/deliveries/01JB0000000000000000NOPE01/redeliver")

    assert response.status_code == 404
    assert sender.sent == []


@pytest.mark.parametrize(("method", "suffix"), [("GET", "/deliveries"), ("POST", "/ping")])
def test_the_log_and_ping_need_a_webhook(
    client: TestClient, agent: str, sender: RecordingSender, method: str, suffix: str
) -> None:
    """With no webhook set up, the log and ping are 404s."""
    sign_in(client, ADMIN)

    response = client.request(method, f"{AGENT_PATH}{suffix}")

    assert response.status_code == 404
    assert sender.sent == []
