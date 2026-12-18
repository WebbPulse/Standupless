"""Workspace home route: the focus groups, the pull requests on them and the inbox.

The properties worth holding are that each assigned issue lands in exactly one
focus group, that only open pull requests on the caller's open issues show, and
that the home answers only the caller's own sections.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from fastapi.testclient import TestClient

from app.common.db.dynamo.issues import PullRequestSummary, PullRequestSummaryEntry
from tests.domains.helpers import MEMBER, OWNER, sign_in
from tests.domains.views.conftest import seed_issue


def home(client: TestClient, workspace: str, **params: Any) -> "dict[str, Any]":
    """Read the home, failing loudly on a refusal."""
    response = client.get(f"/api/workspaces/{workspace}/views/home", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_focus_puts_each_assigned_issue_in_one_group(
    client: TestClient, issues_client: TestClient, workspace: str, statuses: Any
) -> None:
    """Overdue work needs attention, started work is in progress, unstarted is next, finished is gone."""
    sign_in(issues_client, OWNER)
    yesterday = (date.today() - timedelta(days=2)).isoformat()
    late = seed_issue(
        issues_client,
        workspace,
        title="Late",
        assignee_id=OWNER,
        due_date=yesterday,
        status_id=statuses["started"].status_id,
    )
    started = seed_issue(
        issues_client, workspace, title="Started", assignee_id=OWNER, status_id=statuses["started"].status_id
    )
    unstarted = seed_issue(
        issues_client,
        workspace,
        title="Next",
        assignee_id=OWNER,
        priority="high",
        status_id=statuses["unstarted"].status_id,
    )
    seed_issue(issues_client, workspace, title="Done", assignee_id=OWNER, status_id=statuses["completed"].status_id)
    seed_issue(issues_client, workspace, title="Theirs", assignee_id=MEMBER, status_id=statuses["started"].status_id)

    sign_in(client, OWNER)
    focus = home(client, workspace)["focus"]

    assert [item["issue"]["id"] for item in focus["attention"]] == [late["id"]]
    assert focus["attention"][0]["reasons"] == ["overdue"]
    assert [issue["id"] for issue in focus["in_progress"]] == [started["id"]]
    assert [issue["id"] for issue in focus["up_next"]] == [unstarted["id"]]
    assert focus["open_count"] == 3
    assert focus["attention_count"] == 1
    assert focus["in_progress_count"] == 1
    assert focus["up_next_count"] == 1
    assert focus["truncated"] is False


def test_inbox_and_empty_sections_answer_on_a_quiet_workspace(client: TestClient, workspace: str) -> None:
    """A workspace with nothing in it still answers every section, empty."""
    sign_in(client, MEMBER)
    payload = home(client, workspace, tz="America/Los_Angeles")

    assert payload["inbox"] == {"unread_count": 0, "items": []}
    assert payload["focus"]["open_count"] == 0
    assert payload["pull_requests"] == []
    assert set(payload) == {"generated_at", "today", "focus", "inbox", "pull_requests"}


def test_an_unknown_timezone_is_refused(client: TestClient, workspace: str) -> None:
    """A zone name the zone database does not know is a 422, not a silent UTC."""
    sign_in(client, OWNER)
    response = client.get(f"/api/workspaces/{workspace}/views/home", params={"tz": "Mars/Olympus"})

    assert response.status_code == 422


def link_pull_requests(repositories: Any, workspace: str, issue_id: str, *entries: PullRequestSummaryEntry) -> None:
    """Store a pull request summary on one issue, as the GitHub consumer would."""
    summary = PullRequestSummary(count=len(entries), pull_requests=list(entries))
    assert repositories.issues.set_pull_request_summary(workspace, issue_id, summary, expected_revision=0)


def pull_request(number: int, state: str, **fields: Any) -> PullRequestSummaryEntry:
    """One pull request summary entry in acme/api."""
    return PullRequestSummaryEntry(
        repository_full_name="acme/api",
        number=number,
        title=f"PR {number}",
        url=f"https://github.com/acme/api/pull/{number}",
        state=state,
        **fields,
    )


def test_pull_requests_list_open_ones_on_the_callers_open_issues(
    client: TestClient, issues_client: TestClient, repositories: Any, workspace: str, statuses: Any
) -> None:
    """Open and draft pull requests show once each, changes requested first; merged, done and others' do not."""
    sign_in(issues_client, OWNER)
    mine = seed_issue(
        issues_client, workspace, title="Mine", assignee_id=OWNER, status_id=statuses["started"].status_id
    )
    also = seed_issue(
        issues_client, workspace, title="Also", assignee_id=OWNER, status_id=statuses["started"].status_id
    )
    done = seed_issue(
        issues_client, workspace, title="Done", assignee_id=OWNER, status_id=statuses["completed"].status_id
    )
    theirs = seed_issue(
        issues_client, workspace, title="Theirs", assignee_id=MEMBER, status_id=statuses["started"].status_id
    )
    link_pull_requests(
        repositories,
        workspace,
        mine["id"],
        pull_request(1, "open", review_state="approved", ci_state="success"),
        pull_request(2, "merged"),
        pull_request(3, "draft"),
    )
    link_pull_requests(
        repositories,
        workspace,
        also["id"],
        pull_request(4, "open", review_state="changes_requested"),
        pull_request(1, "open", review_state="approved"),
    )
    link_pull_requests(repositories, workspace, done["id"], pull_request(5, "open"))
    link_pull_requests(repositories, workspace, theirs["id"], pull_request(6, "open"))

    sign_in(client, OWNER)
    rows = home(client, workspace)["pull_requests"]

    assert [row["pull_request"]["number"] for row in rows] == [4, 1, 3]
    assert rows[0]["issue"]["id"] == also["id"]
    assert rows[1]["pull_request"]["review_state"] == "approved"
    sign_in(client, MEMBER)
    assert [row["pull_request"]["number"] for row in home(client, workspace)["pull_requests"]] == [6]
