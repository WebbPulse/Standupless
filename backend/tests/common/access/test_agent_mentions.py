"""Agents as mentionable members: a mention names them, notifies them in-app only, and reads as theirs.

An agent holds a workspace membership with the `app` role and no team membership,
so the mention resolver must find it through the workspace, the notify consumer
must write its mention row without trying to mail it at its synthesized address
or push an alert to it, and everything it writes must read back as an `app` actor.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient
from webbpulse.identity.email import RecordingEmailSender

from app.common import push as push_module
from app.common.email import reset_email_sender
from app.common.mentions import mentioned_user_ids
from app.common.push_senders import PushMessage, PushOutcome
from app.domains.views.consumers.notify import handle_record
from tests.common.access.test_agent_api_keys import client, create_agent, mint_agent_key, workspace
from tests.common.access.test_key_creator_liveness import TEAM, WORKSPACE, as_key, as_person
from tests.domains.helpers import MEMBER
from tests.domains.views.test_notify_consumer import COMMENTS_ARN, _image, _record, flush_digests, inbox_of

__all__ = ["client", "workspace"]


class RecordingPushSender:
    """Keeps each push message instead of sending it."""

    def __init__(self) -> None:
        """Start with nothing sent."""
        self.sent: list[tuple[str, PushMessage]] = []

    def send(self, token: str, message: PushMessage) -> PushOutcome:
        """Record one message.

        Args:
            token: The device token.
            message: The message.

        Returns:
            That the send worked.
        """
        self.sent.append((token, message))
        return PushOutcome.SENT


@pytest.fixture
def recorder() -> Iterator[RecordingEmailSender]:
    """A recording email sender installed as the process-wide one for one test.

    Yields:
        The recorder.
    """
    sender = RecordingEmailSender()
    reset_email_sender(sender)
    yield sender
    reset_email_sender(None)


@pytest.fixture
def pusher(monkeypatch: pytest.MonkeyPatch) -> RecordingPushSender:
    """Every push message the consumer would send, kept instead of sent.

    Args:
        monkeypatch: The pytest monkeypatch fixture.

    Returns:
        The recording sender.
    """
    recording = RecordingPushSender()
    monkeypatch.setattr(push_module, "sender_for", lambda _platform: recording)
    return recording


def create_issue(client: TestClient, title: str) -> str:
    """Create one issue as the member and return its id.

    Args:
        client: The test client.
        title: The issue title.

    Returns:
        The issue id.
    """
    as_person(client, MEMBER)
    response = client.post(f"/api/workspaces/{WORKSPACE}/issues", json={"team_id": TEAM, "title": title})
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def test_a_mention_of_an_agent_resolves_to_its_user_id(client: TestClient, workspace: str, repositories: Any) -> None:
    """The agent's handle names it like a person's, beside a person's in the same body."""
    agent_id = create_agent(client)

    found = mentioned_user_ids(repositories, workspace, "@triage-bot can you look, and @MoMember too")

    assert found == [agent_id, MEMBER]


def test_mentioning_an_agent_in_a_comment_stores_its_id(client: TestClient, workspace: str, repositories: Any) -> None:
    """The comment route records the agent among the comment's mentions."""
    agent_id = create_agent(client)
    issue_id = create_issue(client, "Needs the bot")

    response = client.post(
        f"/api/workspaces/{WORKSPACE}/issues/{issue_id}/comments", json={"body": "@triage-bot please triage"}
    )

    assert response.status_code == 201, response.text
    stored = repositories.comments.get(WORKSPACE, issue_id, response.json()["comment_id"])
    assert stored is not None
    assert stored.mentions == [agent_id]
    assert response.json()["mentions"] == [agent_id]


def test_a_mentioned_agent_gets_an_inbox_row_and_no_email_or_push(
    client: TestClient,
    workspace: str,
    repositories: Any,
    recorder: RecordingEmailSender,
    pusher: RecordingPushSender,
) -> None:
    """The mention lands in the agent's inbox, and nothing is mailed or pushed to its synthesized address."""
    agent_id = create_agent(client)
    repositories.inbox.push_devices.register(agent_id, "ios", "ab" * 32, WORKSPACE, "a-session")
    issue_id = create_issue(client, "Needs the bot")
    comment = client.post(
        f"/api/workspaces/{WORKSPACE}/issues/{issue_id}/comments", json={"body": "@triage-bot please triage"}
    )
    assert comment.status_code == 201, comment.text

    handle_record(
        repositories,
        _record(
            COMMENTS_ARN,
            "INSERT",
            new=_image(
                workspace_id=WORKSPACE,
                issue_id=issue_id,
                comment_id=comment.json()["comment_id"],
                author_id=MEMBER,
                team_id=TEAM,
                body="@triage-bot please triage",
                mentions=[agent_id],
            ),
        ),
    )
    flush_digests(repositories)

    assert [row["kind"] for row in inbox_of(repositories, WORKSPACE, agent_id)] == ["mentioned"]
    assert recorder.sent == []
    assert [message.alert for _token, message in pusher.sent if message.alert is not None] == []


def test_an_agent_wants_only_the_in_app_channel(client: TestClient, workspace: str, repositories: Any) -> None:
    """Every kind reaches an agent in-app, and no kind reaches it by email, chat or push."""
    agent = repositories.users.get(create_agent(client))
    person = repositories.users.get(MEMBER)

    assert agent.wants_notification("mentioned", "in_app") is True
    assert [agent.wants_notification("mentioned", channel) for channel in ("email", "chat", "push")] == [
        False,
        False,
        False,
    ]
    assert person.wants_notification("mentioned", "email") is True


def test_an_agents_comment_reads_as_an_app_author(client: TestClient, workspace: str) -> None:
    """The comment list names the agent as its author, with `kind` `app`, and a person's as `user`."""
    agent_id = create_agent(client)
    issue_id = create_issue(client, "Talked about")
    assert (
        client.post(f"/api/workspaces/{WORKSPACE}/issues/{issue_id}/comments", json={"body": "By Mo"}).status_code
        == 201
    )
    as_key(client, mint_agent_key(client, agent_id)["secret"])
    assert (
        client.post(f"/api/workspaces/{WORKSPACE}/issues/{issue_id}/comments", json={"body": "By the bot"}).status_code
        == 201
    )

    as_person(client, MEMBER)
    response = client.get(f"/api/workspaces/{WORKSPACE}/issues/{issue_id}/comments")

    assert response.status_code == 200, response.text
    kinds = {comment["body"]: comment["author"]["kind"] for comment in response.json()["comments"]}
    assert kinds == {"By Mo": "user", "By the bot": "app"}


def test_a_delta_read_carries_an_agents_change(client: TestClient, workspace: str) -> None:
    """An issue the agent changed comes back from an `updated_since` read like any other change."""
    agent_id = create_agent(client)
    issue_id = create_issue(client, "Watched")
    since = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    as_key(client, mint_agent_key(client, agent_id)["secret"])
    assert client.patch(f"/api/workspaces/{WORKSPACE}/issues/{issue_id}", json={"priority": "high"}).status_code == 200

    as_person(client, MEMBER)
    response = client.get(f"/api/workspaces/{WORKSPACE}/issues", params={"team_id": TEAM, "updated_since": since})

    assert response.status_code == 200, response.text
    assert issue_id in [item["id"] for item in response.json()["issues"]]
