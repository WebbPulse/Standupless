"""A merge reaches its links even when reading the merged commits from GitHub fails.

Driven from the signed webhook route through the queue into the consumer, the path a
real merge takes, because the failure this pins sat between the two: the receiver
queued the merge, and the consumer gave it back on a rate limited commit read before
any link was written.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from webbpulse.integrations.github import GitHubRateLimited

from app.common.db.dynamo.team_config import Transition, new_config_id, transition_key
from app.domains.integrations.consumers import events
from tests.domains.integrations.conftest import (
    INSTALLATION_ID,
    REPOSITORY_FULL_NAME,
    REPOSITORY_ID,
    TEAM,
    WEBHOOK_SECRET,
    WORKSPACE,
    PullRequestCommits,
    sqs_record,
)

PATH = "/api/github/webhooks"


def _github_time(seconds_ago: int) -> str:
    """A GitHub `updated_at` a few seconds in the past.

    Args:
        seconds_ago: How long before now.

    Returns:
        The time in GitHub's ISO 8601 shape.
    """
    return (datetime.now(UTC) - timedelta(seconds=seconds_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _pull_request_delivery(action: str, *, merged: bool, updated_at: str) -> dict[str, Any]:
    """A `pull_request` delivery body for `ABC-1`, as GitHub sends it.

    Args:
        action: The delivery's action.
        merged: Whether the pull request is merged.
        updated_at: The pull request's own `updated_at`.

    Returns:
        The delivery body.
    """
    return {
        "action": action,
        "installation": {"id": int(INSTALLATION_ID)},
        "repository": {"id": int(REPOSITORY_ID), "full_name": REPOSITORY_FULL_NAME},
        "pull_request": {
            "number": 7,
            "node_id": "PR_node",
            "title": "ABC-1 a change",
            "body": "",
            "state": "closed" if merged else "open",
            "merged": merged,
            "draft": False,
            "updated_at": updated_at,
            "html_url": "https://github.com/WebbPulse/standupless/pull/7",
            "head": {"ref": "work", "sha": "deadbeef", "repo": {"full_name": REPOSITORY_FULL_NAME}},
            "base": {"ref": "staging", "sha": "cafebabe"},
            "user": {"login": "someone", "id": 4242},
            "author_association": "MEMBER",
        },
    }


def _deliver(client: TestClient, enqueued: list[tuple[str, Any]], payload: dict[str, Any], delivery: str) -> Any:
    """Post one signed delivery to the route and answer the SQS record it queued.

    Args:
        client: The integrations application client.
        enqueued: The captured queue writes.
        payload: The delivery body.
        delivery: The `X-GitHub-Delivery` id.

    Returns:
        The queued envelope as the consumer receives it.
    """
    body = json.dumps(payload).encode()
    response = client.post(
        PATH,
        content=body,
        headers={
            "X-Hub-Signature-256": "sha256=" + hmac.new(WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest(),
            "X-GitHub-Event": "pull_request",
            "X-GitHub-Delivery": delivery,
            "Content-Type": "application/json",
        },
    )
    assert response.status_code == 202
    envelope = enqueued[-1][1]
    return sqs_record(envelope.payload, occurred_at=envelope.occurred_at.isoformat())


@pytest.fixture
def on_staging(repositories: Any, workspace: str) -> str:
    """A `pr_merged` rule for `staging` on the seeded team, so a merge reads its commits.

    Returns:
        The status the rule moves an issue to.
    """
    statuses = repositories.team_config.list_statuses(workspace, TEAM)
    status_id = next(status.status_id for status in statuses if status.category == "started")
    transition_id = new_config_id()
    repositories.team_config.create_transition(
        Transition(
            workspace_id=WORKSPACE,
            config_key=transition_key(TEAM, transition_id),
            team_id=TEAM,
            transition_id=transition_id,
            trigger="pr_merged",
            status_id=status_id,
            branch_pattern="staging",
        )
    )
    return status_id


def _link_state(repositories: Any, issue_id: str) -> str:
    """The one link's stored pull request state.

    Args:
        repositories: The repositories.
        issue_id: The linked issue.

    Returns:
        The link's `pr_state`.
    """
    links = repositories.github.list_links_for_issue(WORKSPACE, issue_id).items
    assert len(links) == 1
    return str(links[0]["pr_state"])


def test_a_merge_whose_commit_read_is_rate_limited_still_marks_the_link_merged(
    client: TestClient,
    repositories: Any,
    installed: str,
    issue: Any,
    on_staging: str,
    enqueued: list[tuple[str, Any]],
    pr_commits: PullRequestCommits,
) -> None:
    """The merge is recorded before the record goes back, and the retry still moves the issue."""
    opened = _deliver(
        client, enqueued, _pull_request_delivery("synchronize", merged=False, updated_at=_github_time(10)), "d-sync"
    )
    merge = _deliver(
        client, enqueued, _pull_request_delivery("closed", merged=True, updated_at=_github_time(1)), "d-merge"
    )
    events.handle_record(repositories, opened)
    assert _link_state(repositories, issue.issue_id) == "open"

    pr_commits.error = GitHubRateLimited("GET /pulls/7/commits answered 403")
    with pytest.raises(GitHubRateLimited):
        events.handle_record(repositories, merge)

    assert _link_state(repositories, issue.issue_id) == "merged"
    summary = repositories.issues.read_pull_request_summary(WORKSPACE, issue.issue_id)
    assert summary is not None and summary[0] is not None
    assert [entry.state for entry in summary[0].pull_requests] == ["merged"]

    pr_commits.error = None
    events.handle_record(repositories, merge)

    assert _link_state(repositories, issue.issue_id) == "merged"
    moved = repositories.issues.get(WORKSPACE, issue.issue_id)
    assert moved is not None
    assert moved.status_id == on_staging


def test_a_late_open_delivery_does_not_reopen_a_merge_settled_before_its_retry(
    client: TestClient,
    repositories: Any,
    installed: str,
    issue: Any,
    on_staging: str,
    enqueued: list[tuple[str, Any]],
    pr_commits: PullRequestCommits,
) -> None:
    """A synchronize handled after the settled merge, as SQS may order them, leaves the link merged."""
    opened = _deliver(
        client, enqueued, _pull_request_delivery("opened", merged=False, updated_at=_github_time(20)), "d-open"
    )
    synchronize = _deliver(
        client, enqueued, _pull_request_delivery("synchronize", merged=False, updated_at=_github_time(10)), "d-sync"
    )
    merge = _deliver(
        client, enqueued, _pull_request_delivery("closed", merged=True, updated_at=_github_time(1)), "d-merge"
    )
    events.handle_record(repositories, opened)

    pr_commits.error = GitHubRateLimited("GET /pulls/7/commits answered 403")
    with pytest.raises(GitHubRateLimited):
        events.handle_record(repositories, merge)
    events.handle_record(repositories, synchronize)

    assert _link_state(repositories, issue.issue_id) == "merged"
