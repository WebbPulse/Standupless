"""The content report route: who may report what, what support receives and what nobody else learns."""

from __future__ import annotations

import logging
from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient

from app.common.composition.domains import DOMAINS
from app.common.composition.wiring import build_domain_app
from app.common.core.config import settings
from app.common.db.dynamo.api_keys import API_KEY_SCOPES
from app.common.email import reset_email_sender
from app.domains.discussion.content_reports import REPORTS_PER_HOUR
from tests.domains.helpers import GUEST, MEMBER, OWNER, add_member, add_team_member, make_user, sign_in, sign_out

from .conftest import TEAM

VIEWER = "01JB0000000000000000000VWR"

ORIGIN = "https://standupless.example"

SUPPORT = "support@standupless.example"

COMMENT_BODY = "Words nobody should copy"


@pytest.fixture(autouse=True)
def fixed_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin the frontend origin, which the link and the support address derive from."""
    monkeypatch.setattr(settings, "FRONTEND_URL", ORIGIN)


@pytest.fixture
def recorder() -> Iterator[Any]:
    """A recording sender installed as the process-wide one for one test."""
    from webbpulse.identity.email import RecordingEmailSender

    sender = RecordingEmailSender()
    reset_email_sender(sender)
    yield sender
    reset_email_sender(None)


@pytest.fixture
def document_id(repositories: Any, workspace: str) -> str:
    """One document under a project of the team every role can see."""
    from app.common.api.dependencies.repositories import bind_repositories

    app = build_domain_app(DOMAINS["planning"])
    bind_repositories(app, repositories)
    base = f"/api/workspaces/{workspace}"
    with TestClient(app) as planning:
        sign_in(planning, OWNER)
        project = planning.post(f"{base}/projects", json={"team_id": TEAM, "name": "Launch"})
        assert project.status_code == 201, project.text
        created = planning.post(f"{base}/projects/{project.json()['project_id']}/documents", json={"title": "Plan"})
        assert created.status_code == 201, created.text
    return created.json()["document_id"]


def report(client: TestClient, workspace: str, **payload: Any) -> Any:
    """Send one report and answer the raw response."""
    return client.post(f"/api/workspaces/{workspace}/reports", json=payload)


def comment_on(client: TestClient, workspace: str, parent: str) -> str:
    """Post one comment as the owner under `issues/<id>` or `documents/<id>`."""
    sign_in(client, OWNER)
    response = client.post(f"/api/workspaces/{workspace}/{parent}/comments", json={"body": COMMENT_BODY})
    assert response.status_code == 201, response.text
    return response.json()["comment_id"]


def test_a_reported_issue_reaches_support(client: TestClient, workspace: str, issue: Any, recorder: Any) -> None:
    """Support gets the link, the reporter, the author and the reason, and can reply to the reporter."""
    sign_in(client, MEMBER)

    response = report(client, workspace, target_kind="issue", target_id=issue.issue_id, reason="It names a customer.")

    assert response.status_code == 204, response.text
    [message] = recorder.sent
    assert message.to == SUPPORT
    assert message.reply_to == ("member@example.com",)
    assert f"{ORIGIN}/w/acme/issues/{issue.key}" in message.text
    assert "Mel Member" in message.text
    assert "It names a customer." in message.text
    assert OWNER in message.text


def test_a_reported_comment_is_linked_and_never_quoted(
    client: TestClient, workspace: str, issue: Any, recorder: Any
) -> None:
    """A comment by the workspace's owner can be reported, and its text stays out of the email."""
    comment_id = comment_on(client, workspace, f"issues/{issue.issue_id}")
    sign_in(client, GUEST)

    response = report(client, workspace, target_kind="comment", target_id=comment_id, issue_id=issue.issue_id)

    assert response.status_code == 204, response.text
    [message] = recorder.sent
    assert f"/issues/{issue.key}#comment-{comment_id}" in message.text
    assert COMMENT_BODY not in message.text + message.html + message.subject
    assert issue.title not in message.text + message.html + message.subject


def test_a_document_comment_can_be_reported(
    client: TestClient, workspace: str, document_id: str, recorder: Any
) -> None:
    """A comment on a document is linked on its document."""
    comment_id = comment_on(client, workspace, f"documents/{document_id}")
    sign_in(client, MEMBER)

    response = report(client, workspace, target_kind="comment", target_id=comment_id, document_id=document_id)

    assert response.status_code == 204, response.text
    assert f"/documents/{document_id}#comment-{comment_id}" in recorder.sent[0].text


def test_a_viewer_can_report(client: TestClient, repositories: Any, workspace: str, issue: Any, recorder: Any) -> None:
    """The read-only role may report what it can read."""
    add_member(repositories, workspace, VIEWER, "viewer")
    add_team_member(repositories, workspace, TEAM, VIEWER, "member")
    make_user(repositories, VIEWER, "viewer@example.com", "Vi Viewer")
    sign_in(client, VIEWER)

    assert report(client, workspace, target_kind="issue", target_id=issue.issue_id).status_code == 204
    assert len(recorder.sent) == 1


def test_content_the_caller_cannot_see_is_absent(
    client: TestClient, workspace: str, issue: Any, hidden_issue: Any, recorder: Any
) -> None:
    """A hidden issue, its comment, a mismatched pair and a made-up id are one 404, and nothing is sent."""
    hidden_comment = comment_on(client, workspace, f"issues/{hidden_issue.issue_id}")
    sign_in(client, GUEST)

    answers = [
        report(client, workspace, target_kind="issue", target_id=hidden_issue.issue_id),
        report(client, workspace, target_kind="issue", target_id="01JB00000000000000000000ZZ"),
        report(client, workspace, target_kind="comment", target_id=hidden_comment, issue_id=hidden_issue.issue_id),
        report(client, workspace, target_kind="comment", target_id=hidden_comment, issue_id=issue.issue_id),
        report(client, workspace, target_kind="comment", target_id=hidden_comment, document_id=issue.issue_id),
        report(client, workspace, target_kind="comment", target_id=hidden_comment),
    ]

    assert [answer.status_code for answer in answers] == [404] * len(answers)
    assert len({answer.json()["error_code"] for answer in answers}) == 1
    assert recorder.sent == []


def test_someone_outside_the_workspace_cannot_report(
    client: TestClient, workspace: str, issue: Any, recorder: Any
) -> None:
    """A stranger and a signed-out caller are refused before anything is read."""
    sign_in(client, "01JB000000000000000000STRG")
    stranger = report(client, workspace, target_kind="issue", target_id=issue.issue_id)
    sign_out(client)
    signed_out = report(client, workspace, target_kind="issue", target_id=issue.issue_id)

    assert stranger.status_code in {403, 404}
    assert signed_out.status_code == 401
    assert recorder.sent == []


def test_an_api_key_cannot_report(
    client: TestClient, repositories: Any, workspace: str, issue: Any, recorder: Any
) -> None:
    """A member's own key is refused whatever its scopes, since a report speaks for a person."""
    from webbpulse.identity.api_keys import mint as mint_key

    secret = mint_key(
        user_id=MEMBER,
        tenant_id=workspace,
        scopes=API_KEY_SCOPES,
        name="A member key",
        store=repositories.api_keys,
        created_by=MEMBER,
    ).plaintext
    sign_out(client)

    response = client.post(
        f"/api/workspaces/{workspace}/reports",
        json={"target_kind": "issue", "target_id": issue.issue_id},
        headers={"Authorization": f"Bearer {secret}"},
    )

    assert response.status_code == 403, response.text
    assert response.json()["error_code"] == "INSUFFICIENT_SCOPE"
    assert recorder.sent == []


@pytest.fixture
def rate_limits_table(workspace: str) -> None:
    """The rate limit table, without which the limiter allows every request."""
    from webbpulse.dynamodb import table_name
    from webbpulse.ratelimit import RATE_LIMIT_TABLE

    from app.common.db.dynamo.client import get_client
    from app.common.db.dynamo.tables import RATE_LIMITS

    get_client().create_table(**RATE_LIMITS.create_table_request(table_name(RATE_LIMIT_TABLE)))


@pytest.mark.usefixtures("rate_limits_table")
def test_reports_are_limited_per_person(client: TestClient, workspace: str, issue: Any, recorder: Any) -> None:
    """One person is stopped at the hourly limit and pointed at the address, and another is not."""
    sign_in(client, MEMBER)
    for _ in range(REPORTS_PER_HOUR):
        assert report(client, workspace, target_kind="issue", target_id=issue.issue_id).status_code == 204

    refused = report(client, workspace, target_kind="issue", target_id=issue.issue_id)
    sign_in(client, GUEST)
    other = report(client, workspace, target_kind="issue", target_id=issue.issue_id)

    assert refused.status_code == 429
    assert refused.json()["error_code"] == "REPORT_LIMIT_REACHED"
    assert SUPPORT in refused.json()["message"]
    assert other.status_code == 204
    assert len(recorder.sent) == REPORTS_PER_HOUR + 1


def test_a_report_that_was_not_sent_says_so(client: TestClient, workspace: str, issue: Any) -> None:
    """With no mail going out the caller gets a 503 and never a success."""
    reset_email_sender(None)
    sign_in(client, MEMBER)

    response = report(client, workspace, target_kind="issue", target_id=issue.issue_id)

    assert response.status_code == 503
    assert response.json()["error_code"] == "REPORT_NOT_SENT"


def test_the_workspace_never_learns_who_reported(
    client: TestClient,
    repositories: Any,
    workspace: str,
    issue: Any,
    recorder: Any,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """No activity is written, and the log line names neither the reporter nor the reason."""
    before = repositories.activity.list_for_issue(workspace, issue.issue_id).items
    sign_in(client, MEMBER)

    with caplog.at_level(logging.INFO, logger="app.domains.discussion.content_reports"):
        assert (
            report(client, workspace, target_kind="issue", target_id=issue.issue_id, reason="private words").status_code
            == 204
        )

    assert repositories.activity.list_for_issue(workspace, issue.issue_id).items == before
    [line] = [record for record in caplog.records if record.name == "app.domains.discussion.content_reports"]
    assert MEMBER not in str(line.__dict__)
    assert "private words" not in str(line.__dict__)


@pytest.mark.parametrize(
    "payload",
    [
        {"target_kind": "project", "target_id": "x"},
        {"target_kind": "issue", "target_id": ""},
        {"target_kind": "issue", "target_id": "x", "reason": "a" * 2001},
    ],
)
def test_a_malformed_report_is_unprocessable(client: TestClient, workspace: str, payload: "dict[str, str]") -> None:
    """An unknown kind, an empty id and an overlong reason are each a 422."""
    sign_in(client, MEMBER)

    assert report(client, workspace, **payload).status_code == 422
