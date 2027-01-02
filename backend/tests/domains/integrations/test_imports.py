"""The issue import routes and the paged job behind them.

With no queue configured an import runs inline, so most tests start one and read
the finished issues straight back. The queued tests point the setting at a queue
and capture what is enqueued, then drive the consumer page by page. What these
tests watch: the dry run reports per-row problems and writes nothing, an import
writes new keys with the source key kept and the bulk marker stamped, statuses
map by name then by category, assignees match by email, unknown labels are made
on the team, a page run twice writes each issue once, a page that keeps failing
fails the job, one import runs per workspace, only an owner or admin may
import at all, and a parent column links sub-issues in a pass after every row is
written, warning on a parent it cannot find and linking nothing twice. The
Asana, Shortcut and Pivotal Tracker presets and a Trello board's JSON import
from a fixture export each, over the routes and over MCP.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable, Iterator

import pytest
from fastapi.testclient import TestClient
from webbpulse.audit import AuditQuery

from app.common import issue_import
from app.common.csv_import import MAX_CELL_BYTES
from app.common.db.dynamo.base import utc_now
from app.common.db.dynamo.team_config import Label, label_key
from app.domains.integrations.consumers import import_jobs
from app.domains.integrations.mcp.transport import INSUFFICIENT_SCOPE
from tests.domains.helpers import ADMIN, GUEST, MEMBER, OWNER, sign_in
from tests.domains.integrations.conftest import TEAM, WORKSPACE, sqs_record
from tests.domains.integrations.issue_cap_helpers import assert_import_stopped, assert_room_refused
from tests.domains.integrations.test_mcp import tool
from tests.domains.integrations.test_mcp_tools import answer, mint_for, refusal

BUCKET = "standupless-test-imports"

QUEUE = "https://sqs.us-west-2.amazonaws.com/1/issue-import"

CSV = (
    "Issue key,Summary,Status,Priority,Assignee,Labels,Labels,Created,Description\n"
    "PROJ-1,Fix login,In Progress,High,member@example.com,Bug,web,01/Sep/26 9:00 AM,Broken\n"
    "PROJ-2,Write docs,Closed,Low,nobody@example.com,docs,,,\n"
    "PROJ-3,,To Do,,,,,,\n"
    "PROJ-4,Plan launch,Waiting on legal,whenever,,bug,,,\n"
)


@pytest.fixture
def bucket(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """A live moto S3 bucket with the attachments setting pointed at it and no import queue."""
    import boto3
    from moto import mock_aws
    from webbpulse.storage import reset_client_cache

    from app.common.core.config import settings

    reset_client_cache()
    with mock_aws():
        boto3.client("s3", region_name="us-west-2").create_bucket(
            Bucket=BUCKET,
            CreateBucketConfiguration={"LocationConstraint": "us-west-2"},
        )
        monkeypatch.setattr(settings, "ATTACHMENTS_BUCKET", BUCKET, raising=False)
        monkeypatch.setattr(settings, "AWS_REGION", "us-west-2", raising=False)
        monkeypatch.setattr(settings, "ISSUE_IMPORT_QUEUE_URL", "", raising=False)
        yield BUCKET
    reset_client_cache()


@pytest.fixture
def queued(monkeypatch: pytest.MonkeyPatch, bucket: str, enqueued: list[tuple[str, Any]]) -> list[tuple[str, Any]]:
    """An import queue configured, with every page message captured instead of sent."""
    from app.common.core.config import settings

    monkeypatch.setattr(settings, "ISSUE_IMPORT_QUEUE_URL", QUEUE, raising=False)
    return enqueued


@pytest.fixture
def bug_label(repositories: Any, workspace: str) -> Label:
    """A label the team already has, named in a different case than the file uses."""
    return repositories.team_config.create_label(
        Label(
            workspace_id=workspace,
            config_key=label_key(TEAM, "01JB0000000000000000LABL01"),
            team_id=TEAM,
            label_id="01JB0000000000000000LABL01",
            name="BUG",
            color="#d64545",
        )
    )


FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "imports"


def fixture(name: str) -> str:
    """One fixture export's text."""
    return (FIXTURES / name).read_text(encoding="utf-8")


def body(csv: str = CSV, **fields: Any) -> dict[str, Any]:
    """The request both the dry run and the import take."""
    return {"team_id": TEAM, "preset": "jira", "csv": csv, "file_name": "jira.csv", **fields}


def imported(repositories: Any, import_id: str, line: int) -> Any:
    """The issue one line of one import became, or `None`."""
    return repositories.issues.get(WORKSPACE, issue_import.row_issue_id(import_id, line))


def team_issues(repositories: Any) -> list[Any]:
    """Every issue in the team."""
    return list(repositories.issues.list_for_team(WORKSPACE, TEAM, limit=100).items)


def status_name(repositories: Any, status_id: str) -> str:
    """The name of one of the team's statuses."""
    statuses = repositories.team_config.list_statuses(WORKSPACE, TEAM)
    return next(status.name for status in statuses if status.status_id == status_id)


def test_the_dry_run_reports_every_row_and_writes_nothing(
    client: TestClient, repositories: Any, workspace: str, bucket: str, bug_label: Label
) -> None:
    """The admin sees the mapping, the status landing places, new labels and each row's problems."""
    sign_in(client, ADMIN)

    response = client.post(f"/api/workspaces/{WORKSPACE}/imports/preview", json=body())

    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview["total_rows"] == 4
    assert preview["importable_rows"] == 3
    assert preview["mapping"]["source_key"] == "Issue key"
    assert preview["new_labels"] == ["docs", "web"]
    statuses = {(row["source"], row["status_name"]) for row in preview["statuses"]}
    assert statuses == {("In Progress", "In Progress"), ("Closed", "Done"), ("Waiting on legal", "Backlog")}
    problems = {(problem["row"], problem["field"], problem["severity"]) for problem in preview["problems"]}
    assert (3, "assignee", "warning") in problems
    assert (4, "title", "error") in problems
    assert (5, "status", "warning") in problems
    assert (5, "priority", "warning") in problems
    first = preview["rows"][0]
    assert first["assignee_id"] == MEMBER
    assert first["source_key"] == "PROJ-1"
    assert team_issues(repositories) == []
    assert [label.name for label in repositories.team_config.list_labels(WORKSPACE, TEAM)] == ["BUG"]


def test_the_dry_run_quotes_only_the_start_of_a_huge_cell(client: TestClient, workspace: str, bucket: str) -> None:
    """A status, assignee or estimate filling the largest cell is quoted as a short prefix in its row problem."""
    sign_in(client, ADMIN)
    huge = "x" * MAX_CELL_BYTES
    csv = f"Summary,Status,Assignee,Story points\nFix login,{huge},{huge},{huge}\n"

    response = client.post(f"/api/workspaces/{WORKSPACE}/imports/preview", json=body(csv))

    assert response.status_code == 200, response.text
    problems = {problem["field"]: problem["message"] for problem in response.json()["problems"]}
    assert set(problems) == {"status", "assignee", "estimate"}
    assert all(len(message) < 200 and f"'{'x' * 80}...'" in message for message in problems.values())


def test_an_import_writes_new_keys_and_keeps_the_source_key(
    client: TestClient, repositories: Any, workspace: str, bucket: str, bug_label: Label
) -> None:
    """Each importable row becomes an issue in the team, marked as imported."""
    sign_in(client, ADMIN)

    response = client.post(f"/api/workspaces/{WORKSPACE}/imports", json=body())

    assert response.status_code == 202, response.text
    job = response.json()
    assert job["status"] == "completed"
    assert job["total_rows"] == 4
    assert job["processed_rows"] == 4
    assert job["created_count"] == 3
    assert job["skipped_count"] == 1
    assert job["labels_created"] == 2
    import_id = job["import_id"]

    first = imported(repositories, import_id, 2)
    assert first.key == "ABC-1"
    assert first.title == "Fix login"
    assert first.external_ref == "PROJ-1"
    assert first.import_batch_id == import_id
    assert first.priority == "high"
    assert first.assignee_id == MEMBER
    assert first.body == "Broken"
    assert first.created_at.isoformat().startswith("2026-09-01T09:00")
    assert status_name(repositories, first.status_id) == "In Progress"
    labels = {label.label_id: label.name for label in repositories.team_config.list_labels(WORKSPACE, TEAM)}
    assert [labels[label_id] for label_id in first.label_ids] == ["BUG", "web"]

    second = imported(repositories, import_id, 3)
    assert second.key == "ABC-2"
    assert second.assignee_id is None
    assert status_name(repositories, second.status_id) == "Done"

    assert imported(repositories, import_id, 4) is None
    fourth = imported(repositories, import_id, 5)
    assert fourth.key == "ABC-3"
    assert status_name(repositories, fourth.status_id) == "Backlog"
    assert len(team_issues(repositories)) == 3


def test_the_assignee_is_subscribed_and_the_requester_hears_once(
    client: TestClient, repositories: Any, workspace: str, bucket: str
) -> None:
    """An import tells its requester in the inbox rather than notifying per issue."""
    sign_in(client, ADMIN)

    import_id = client.post(f"/api/workspaces/{WORKSPACE}/imports", json=body()).json()["import_id"]

    first = imported(repositories, import_id, 2)
    assert repositories.subscriptions.user_ids(WORKSPACE, first.issue_id) == [MEMBER]
    inbox = [dict(row) for row in repositories.inbox.list(WORKSPACE, ADMIN).items]
    assert [(row["kind"], row["issue_key"]) for row in inbox] == [("import_ready", import_id)]
    assert inbox[0]["issue_title"] == "Imported 3 issues into Abc"
    assert [dict(row) for row in repositories.inbox.list(WORKSPACE, MEMBER).items] == []


def test_starting_an_import_is_recorded_in_the_audit_log(
    client: TestClient, repositories: Any, workspace: str, bucket: str
) -> None:
    """The admin who started an import, the file and the target team land in the workspace audit log."""
    sign_in(client, ADMIN)

    import_id = client.post(f"/api/workspaces/{WORKSPACE}/imports", json=body()).json()["import_id"]

    [row] = repositories.audit.list_events(WORKSPACE, AuditQuery(action="import.started")).events
    assert row.actor.id == ADMIN
    assert row.target.type == "import"
    assert row.target.id == import_id
    assert row.target.label == "jira.csv"
    assert row.after == {"team_id": TEAM, "preset": "jira", "total_rows": 4}


def test_a_finished_import_reads_back_with_its_problems(client: TestClient, workspace: str, bucket: str) -> None:
    """The job keeps its row problems for the detail view and leaves them out of the list."""
    sign_in(client, OWNER)
    import_id = client.post(f"/api/workspaces/{WORKSPACE}/imports", json=body()).json()["import_id"]

    detail = client.get(f"/api/workspaces/{WORKSPACE}/imports/{import_id}")
    listing = client.get(f"/api/workspaces/{WORKSPACE}/imports")

    assert detail.status_code == 200
    assert detail.json()["problem_count"] == len(detail.json()["problems"]) > 0
    assert listing.status_code == 200
    [item] = listing.json()["items"]
    assert item["import_id"] == import_id
    assert item["problems"] == []
    assert item["problem_count"] == detail.json()["problem_count"]
    assert client.get(f"/api/workspaces/{WORKSPACE}/imports/01JB00000000000000000NOPE").status_code == 404


def test_a_mapping_override_is_honoured(client: TestClient, repositories: Any, workspace: str, bucket: str) -> None:
    """The admin can point a field at another column, or unmap it."""
    sign_in(client, ADMIN)
    csv = "Name,Summary,Status\nFrom name,From summary,Done\n"

    job = client.post(
        f"/api/workspaces/{WORKSPACE}/imports",
        json=body(csv, preset="generic", mapping={"title": "Name", "status": None}),
    ).json()

    issue = imported(repositories, job["import_id"], 2)
    assert issue.title == "From name"
    assert status_name(repositories, issue.status_id) == "Backlog"


@pytest.mark.parametrize(
    ("csv", "mapping"),
    [
        ("Status\nDone\n", None),
        ("Title\nOne\n", {"title": "Missing"}),
        (",\n", None),
    ],
)
@pytest.mark.parametrize("route", ["imports", "imports/preview"])
def test_a_file_that_cannot_be_imported_is_a_422(
    client: TestClient, workspace: str, bucket: str, csv: str, mapping: Any, route: str
) -> None:
    """No title column, a column the file lacks, or no header row is refused before anything is written."""
    sign_in(client, ADMIN)

    response = client.post(f"/api/workspaces/{WORKSPACE}/{route}", json=body(csv, preset="generic", mapping=mapping))

    assert response.status_code == 422, response.text


@pytest.mark.parametrize("subject", [MEMBER, GUEST])
def test_only_an_owner_or_admin_may_import(
    client: TestClient, repositories: Any, workspace: str, bucket: str, subject: str
) -> None:
    """Every import route is refused to members and guests."""
    sign_in(client, subject)

    assert client.post(f"/api/workspaces/{WORKSPACE}/imports/preview", json=body()).status_code == 403
    assert client.post(f"/api/workspaces/{WORKSPACE}/imports", json=body()).status_code == 403
    assert client.get(f"/api/workspaces/{WORKSPACE}/imports").status_code == 403
    assert client.get(f"/api/workspaces/{WORKSPACE}/imports/anything").status_code == 403
    assert team_issues(repositories) == []


def test_an_unknown_team_is_a_404(client: TestClient, workspace: str, bucket: str) -> None:
    """A team id that is not in the workspace reads as missing."""
    sign_in(client, ADMIN)

    response = client.post(f"/api/workspaces/{WORKSPACE}/imports", json=body(team_id="01JB0000000000000000NOTEAM"))

    assert response.status_code == 404


def test_a_second_import_waits_for_the_first(
    client: TestClient, workspace: str, bucket: str, queued: list[tuple[str, Any]]
) -> None:
    """One import runs per workspace at a time."""
    sign_in(client, ADMIN)
    first = client.post(f"/api/workspaces/{WORKSPACE}/imports", json=body())

    second = client.post(f"/api/workspaces/{WORKSPACE}/imports", json=body())

    assert first.status_code == 202
    assert first.json()["status"] == "queued"
    assert second.status_code == 409
    assert second.json()["error_code"] == "CONFLICT"


def test_a_stale_import_no_longer_blocks_a_new_one(
    client: TestClient, workspace: str, bucket: str, queued: list[tuple[str, Any]]
) -> None:
    """A job that stopped moving long ago does not hold the workspace forever."""
    sign_in(client, ADMIN)
    first = client.post(f"/api/workspaces/{WORKSPACE}/imports", json=body()).json()
    job = issue_import.load_job(WORKSPACE, first["import_id"])
    assert job is not None
    stale = job.model_copy(update={"updated_at": utc_now() - issue_import.STALE_AFTER * 2})
    issue_import._s3().put_object(
        Bucket=BUCKET,
        Key=issue_import.job_key(WORKSPACE, job.import_id),
        Body=stale.model_dump_json().encode(),
    )

    assert client.post(f"/api/workspaces/{WORKSPACE}/imports", json=body()).status_code == 202


def test_the_queue_runs_an_import_a_page_at_a_time(
    client: TestClient,
    repositories: Any,
    workspace: str,
    queued: list[tuple[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each page queues the next from where it stopped, and the last one completes the job."""
    monkeypatch.setattr(issue_import, "PAGE_SIZE", 2)
    sign_in(client, ADMIN)
    import_id = client.post(f"/api/workspaces/{WORKSPACE}/imports", json=body()).json()["import_id"]
    assert [envelope.payload["cursor"] for _, envelope in queued] == [0]
    assert queued[0][0] == QUEUE

    import_jobs.handle_record(repositories, sqs_record(dict(queued[0][1].payload)))
    middle = issue_import.load_job(WORKSPACE, import_id)
    assert middle is not None
    assert (middle.status, middle.cursor, middle.created_count) == ("running", 2, 2)
    assert [envelope.payload["cursor"] for _, envelope in queued] == [0, 2]

    import_jobs.handle_record(repositories, sqs_record(dict(queued[1][1].payload)))
    done = issue_import.load_job(WORKSPACE, import_id)
    assert done is not None
    assert (done.status, done.cursor, done.created_count, done.skipped_count) == ("completed", 4, 3, 1)
    assert len(queued) == 2
    assert len(team_issues(repositories)) == 3


def test_a_duplicate_page_message_writes_nothing(
    client: TestClient, repositories: Any, workspace: str, queued: list[tuple[str, Any]]
) -> None:
    """A message for a page the cursor has moved past is dropped."""
    sign_in(client, ADMIN)
    client.post(f"/api/workspaces/{WORKSPACE}/imports", json=body())
    message = sqs_record(dict(queued[0][1].payload))

    import_jobs.handle_record(repositories, message)
    import_jobs.handle_record(repositories, message)

    assert len(team_issues(repositories)) == 3
    assert len(queued) == 1


def test_a_page_run_again_writes_each_issue_once(
    client: TestClient, repositories: Any, workspace: str, queued: list[tuple[str, Any]]
) -> None:
    """A page that wrote its issues but crashed before moving the cursor finds them on the retry."""
    sign_in(client, ADMIN)
    import_id = client.post(f"/api/workspaces/{WORKSPACE}/imports", json=body()).json()["import_id"]
    issue_import.run_page(repositories, WORKSPACE, import_id, 0)
    job = issue_import.load_job(WORKSPACE, import_id)
    assert job is not None
    issue_import.save_job(job.model_copy(update={"status": "running", "cursor": 0, "created_count": 0}))

    issue_import.run_page(repositories, WORKSPACE, import_id, 0)

    issues = team_issues(repositories)
    assert sorted(issue["key"] for issue in issues) == ["ABC-1", "ABC-2", "ABC-3"]
    assert imported(repositories, import_id, 2).key == "ABC-1"


def test_a_failing_page_raises_so_the_queue_retries_it(
    client: TestClient,
    repositories: Any,
    workspace: str,
    queued: list[tuple[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The error reaches the consumer, the attempt is counted, and the cursor stays put."""
    sign_in(client, ADMIN)
    import_id = client.post(f"/api/workspaces/{WORKSPACE}/imports", json=body()).json()["import_id"]

    def broken(*args: Any, **kwargs: Any) -> bool:
        """Fail every write."""
        raise RuntimeError("boom")

    monkeypatch.setattr(issue_import, "_write_issue", broken)

    with pytest.raises(RuntimeError):
        import_jobs.handle_record(repositories, sqs_record(dict(queued[0][1].payload)))

    job = issue_import.load_job(WORKSPACE, import_id)
    assert job is not None
    assert (job.status, job.cursor, job.page_attempts) == ("running", 0, 1)


def test_a_page_that_keeps_failing_fails_the_job(
    client: TestClient, repositories: Any, workspace: str, queued: list[tuple[str, Any]]
) -> None:
    """After the last attempt the job is failed and the requester is told."""
    sign_in(client, ADMIN)
    import_id = client.post(f"/api/workspaces/{WORKSPACE}/imports", json=body()).json()["import_id"]
    job = issue_import.load_job(WORKSPACE, import_id)
    assert job is not None
    issue_import.save_job(job.model_copy(update={"page_attempts": issue_import.MAX_PAGE_ATTEMPTS}))

    import_jobs.handle_record(repositories, sqs_record(dict(queued[0][1].payload)))

    failed = issue_import.load_job(WORKSPACE, import_id)
    assert failed is not None
    assert failed.status == "failed"
    assert failed.error == "PageRetriesExhausted"
    assert team_issues(repositories) == []
    inbox = [dict(row) for row in repositories.inbox.list(WORKSPACE, ADMIN).items]
    assert [row["kind"] for row in inbox] == ["import_failed"]


def test_a_record_without_a_page_is_ignored(repositories: Any, workspace: str, bucket: str) -> None:
    """A malformed message cannot start or stall an import."""
    import_jobs.handle_record(repositories, {"body": "not json"})
    import_jobs.handle_record(repositories, sqs_record({"workspace_id": WORKSPACE, "import_id": "x"}))

    assert team_issues(repositories) == []


def test_a_deployed_environment_without_a_queue_refuses(
    client: TestClient, workspace: str, bucket: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Production never runs a whole import inside a request."""
    from app.common.core.config import settings

    class Deployed:
        """The test settings, read as a deployed environment."""

        is_production = True

        def __getattr__(self, name: str) -> Any:
            """Every other setting as the tests set it."""
            return getattr(settings, name)

    monkeypatch.setattr(issue_import, "settings", Deployed())
    sign_in(client, ADMIN)

    response = client.post(f"/api/workspaces/{WORKSPACE}/imports", json=body())

    assert response.status_code == 503
    assert response.json()["error_code"] == "NOT_CONFIGURED"


def test_row_issue_ids_are_stable_and_distinct() -> None:
    """The same row of the same import always becomes the same id, and no two rows share one."""
    import_id = "01JB00000000000000000IMPRT"

    first = issue_import.row_issue_id(import_id, 2)

    assert first == issue_import.row_issue_id(import_id, 2)
    assert first != issue_import.row_issue_id(import_id, 3)
    assert len(first) == 26
    assert first.startswith(import_id[:10])


def test_the_first_edit_of_an_imported_issue_clears_the_marker(
    client: TestClient, repositories: Any, workspace: str, bucket: str
) -> None:
    """Once someone changes an imported issue it is announced like any other, and its source key stays."""
    sign_in(client, ADMIN)
    import_id = client.post(f"/api/workspaces/{WORKSPACE}/imports", json=body()).json()["import_id"]
    issue = imported(repositories, import_id, 2)

    repositories.issues.replace(issue.model_copy(update={"title": "Fix login for real"}))

    edited = imported(repositories, import_id, 2)
    assert edited.title == "Fix login for real"
    assert edited.import_batch_id is None
    assert edited.external_ref == "PROJ-1"


JIRA_TREE = (
    "Summary,Issue key,Issue id,Parent,Parent summary\n"
    "Login fails on Safari,PROJ-3,10003,10001,Auth epic\n"
    "Auth epic,PROJ-1,10001,,\n"
    "Reset password,PROJ-2,10002,PROJ-1,Auth epic\n"
    "Orphan,PROJ-4,10004,PROJ-99,Gone\n"
)

LINEAR_TREE = "ID,Title,Parent issue\nENG-2,Child by key,ENG-1\nENG-1,Parent,\nENG-3,Child by title,Parent\n"


def test_a_jira_import_links_sub_issues_after_every_row_is_written(
    client: TestClient, repositories: Any, workspace: str, bucket: str
) -> None:
    """A child above its parent still links, and the link keeps the bulk marker so nobody is notified."""
    sign_in(client, ADMIN)

    job = client.post(f"/api/workspaces/{WORKSPACE}/imports", json=body(JIRA_TREE)).json()

    assert job["status"] == "completed"
    assert (job["processed_rows"], job["created_count"], job["linked_count"]) == (4, 4, 2)
    import_id = job["import_id"]
    parent = imported(repositories, import_id, 3)
    first = imported(repositories, import_id, 2)
    second = imported(repositories, import_id, 4)
    assert first.parent_id == parent.issue_id
    assert second.parent_id == parent.issue_id
    assert parent.parent_id is None
    assert first.import_batch_id == import_id
    children = repositories.issues.list_children(WORKSPACE, parent.issue_id).items
    assert {child["issue_id"] for child in children} == {first.issue_id, second.issue_id}
    kinds = [row["kind"] for row in repositories.activity.list_for_issue(WORKSPACE, parent.issue_id).items]
    assert kinds.count("child_added") == 2
    inbox = [dict(row) for row in repositories.inbox.list(WORKSPACE, ADMIN).items]
    assert [row["kind"] for row in inbox] == ["import_ready"]


def test_a_parent_missing_from_the_file_is_a_row_warning(
    client: TestClient, repositories: Any, workspace: str, bucket: str
) -> None:
    """The orphan imports at the top level, and both the dry run and the job say why."""
    sign_in(client, ADMIN)

    preview = client.post(f"/api/workspaces/{WORKSPACE}/imports/preview", json=body(JIRA_TREE)).json()
    job = client.post(f"/api/workspaces/{WORKSPACE}/imports", json=body(JIRA_TREE)).json()

    assert preview["parent_links"] == 2
    assert [row["parent_row"] for row in preview["rows"]] == [3, None, 3, None]
    for problems in (preview["problems"], job["problems"]):
        [problem] = [problem for problem in problems if problem["field"] == "parent"]
        assert (problem["row"], problem["severity"]) == (5, "warning")
        assert "PROJ-99" in problem["message"]
    assert imported(repositories, job["import_id"], 5).parent_id is None


def test_a_linear_import_links_by_identifier_and_title(
    client: TestClient, repositories: Any, workspace: str, bucket: str
) -> None:
    """Linear's `Parent issue` names the parent's identifier, and a title finds it too."""
    sign_in(client, ADMIN)

    job = client.post(f"/api/workspaces/{WORKSPACE}/imports", json=body(LINEAR_TREE, preset="linear")).json()

    assert job["linked_count"] == 2
    parent = imported(repositories, job["import_id"], 3)
    assert imported(repositories, job["import_id"], 2).parent_id == parent.issue_id
    assert imported(repositories, job["import_id"], 4).parent_id == parent.issue_id


def test_the_link_pass_pages_through_the_queue_and_runs_again_safely(
    client: TestClient,
    repositories: Any,
    workspace: str,
    queued: list[tuple[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The link pages follow the write pages, and a link page run twice links each issue once."""
    monkeypatch.setattr(issue_import, "PAGE_SIZE", 2)
    sign_in(client, ADMIN)
    import_id = client.post(f"/api/workspaces/{WORKSPACE}/imports", json=body(JIRA_TREE)).json()["import_id"]

    for index in range(4):
        import_jobs.handle_record(repositories, sqs_record(dict(queued[index][1].payload)))
    assert [envelope.payload["cursor"] for _, envelope in queued] == [0, 2, 4, 6]
    done = issue_import.load_job(WORKSPACE, import_id)
    assert done is not None
    assert (done.status, done.cursor, done.processed_rows, done.linked_count) == ("completed", 8, 4, 2)

    issue_import.save_job(done.model_copy(update={"status": "running", "cursor": 4, "linked_count": 0}))
    issue_import.run_page(repositories, WORKSPACE, import_id, 4)
    issue_import.run_page(repositories, WORKSPACE, import_id, 6)

    again = issue_import.load_job(WORKSPACE, import_id)
    assert again is not None
    assert (again.status, again.linked_count) == ("completed", 2)
    parent = imported(repositories, import_id, 3)
    kinds = [row["kind"] for row in repositories.activity.list_for_issue(WORKSPACE, parent.issue_id).items]
    assert kinds.count("child_added") == 2
    assert imported(repositories, import_id, 2).import_batch_id == import_id


def test_an_issue_edited_before_the_link_pass_is_left_alone(
    client: TestClient,
    repositories: Any,
    workspace: str,
    queued: list[tuple[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Once someone changes an imported issue the link pass does not overwrite it, and says so."""
    monkeypatch.setattr(issue_import, "PAGE_SIZE", 4)
    sign_in(client, ADMIN)
    import_id = client.post(f"/api/workspaces/{WORKSPACE}/imports", json=body(JIRA_TREE)).json()["import_id"]
    import_jobs.handle_record(repositories, sqs_record(dict(queued[0][1].payload)))
    child = imported(repositories, import_id, 2)
    repositories.issues.replace(child.model_copy(update={"title": "Edited"}))

    import_jobs.handle_record(repositories, sqs_record(dict(queued[1][1].payload)))

    job = issue_import.load_job(WORKSPACE, import_id)
    assert job is not None
    assert (job.status, job.linked_count) == ("completed", 1)
    assert imported(repositories, import_id, 2).parent_id is None
    assert any(problem.row == 2 and problem.field == "parent" for problem in job.problems)


def test_a_file_import_carries_the_dates_the_export_has(
    client: TestClient, repositories: Any, workspace: str, bucket: str
) -> None:
    """Rows keep the days the export says they were started, finished and archived, not the day of the import."""
    sign_in(client, ADMIN)
    text = (
        "ID,Title,Status,Started,Completed,Canceled,Archived\n"
        "ENG-1,Shipped,Done,2026-09-02T08:00:00.000Z,2026-09-03T15:30:00.000Z,,2026-09-20T06:00:00.000Z\n"
        "ENG-2,Dropped,Canceled,,,2026-09-04T10:00:00.000Z,\n"
    )

    job = client.post(f"/api/workspaces/{WORKSPACE}/imports", json=body(text, preset="linear")).json()

    shipped, dropped = (imported(repositories, job["import_id"], line) for line in (2, 3))
    assert shipped.started_at == datetime(2026, 9, 2, 8, 0, tzinfo=UTC)
    assert shipped.completed_at == datetime(2026, 9, 3, 15, 30, tzinfo=UTC)
    assert shipped.archived_at == datetime(2026, 9, 20, 6, 0, tzinfo=UTC)
    assert (dropped.completed_at, dropped.cancelled_at) == (None, datetime(2026, 9, 4, 10, 0, tzinfo=UTC))
    assert dropped.archived_at is None


def test_an_asana_export_imports_with_completed_tasks_done(
    client: TestClient, repositories: Any, workspace: str, bucket: str
) -> None:
    """A task with a completion date lands in a completed status, and subtasks link to their parent."""
    sign_in(client, ADMIN)

    job = client.post(
        f"/api/workspaces/{WORKSPACE}/imports", json=body(fixture("asana.csv"), preset="asana", file_name="asana.csv")
    ).json()

    assert (job["status"], job["created_count"], job["linked_count"]) == ("completed", 3, 2)
    parent = imported(repositories, job["import_id"], 2)
    venue = imported(repositories, job["import_id"], 3)
    assert parent.title == "Plan the launch"
    assert parent.assignee_id == MEMBER
    assert parent.external_ref == "1205000000000001"
    assert status_name(repositories, parent.status_id) == "In Progress"
    assert status_name(repositories, venue.status_id) == "Done"
    assert venue.parent_id == parent.issue_id


@pytest.mark.parametrize(("preset", "name", "rows"), [("shortcut", "shortcut.csv", 2), ("pivotal", "pivotal.csv", 3)])
def test_shortcut_and_pivotal_exports_preview_cleanly(
    client: TestClient, workspace: str, bucket: str, preset: str, name: str, rows: int
) -> None:
    """Each tool's export maps by its preset alone and every row imports, finished ones as done."""
    sign_in(client, ADMIN)

    response = client.post(f"/api/workspaces/{WORKSPACE}/imports/preview", json=body(fixture(name), preset=preset))

    assert response.status_code == 200, response.text
    preview = response.json()
    assert (preview["total_rows"], preview["importable_rows"]) == (rows, rows)
    assert preview["rows"][0]["assignee_id"] == MEMBER
    assert preview["rows"][0]["status_name"] == "In Progress"
    assert preview["rows"][1]["status_name"] == "Done"


def test_a_trello_board_imports_cards_and_checklists(
    client: TestClient, repositories: Any, workspace: str, bucket: str
) -> None:
    """Lists become statuses, labels are made, and checklist items become sub-issues of their card."""
    sign_in(client, ADMIN)

    preview = client.post(
        f"/api/workspaces/{WORKSPACE}/imports/preview", json=body(fixture("trello.json"), preset="trello")
    ).json()
    job = client.post(
        f"/api/workspaces/{WORKSPACE}/imports",
        json=body(fixture("trello.json"), preset="trello", file_name="trello.json"),
    ).json()

    assert preview["headers"][:2] == ["Card ID", "Name"]
    assert preview["parent_links"] == 2
    assert sorted(preview["new_labels"]) == ["Marketing", "red"]
    assert (job["status"], job["total_rows"], job["created_count"], job["linked_count"]) == ("completed", 4, 4, 2)
    banners = imported(repositories, job["import_id"], 2)
    launch = imported(repositories, job["import_id"], 3)
    pick = imported(repositories, job["import_id"], 4)
    book = imported(repositories, job["import_id"], 5)
    assert status_name(repositories, banners.status_id) == "Done"
    assert status_name(repositories, launch.status_id) == "In Progress"
    assert launch.assignee_id == MEMBER
    assert status_name(repositories, pick.status_id) == "Done"
    assert (pick.parent_id, book.parent_id) == (launch.issue_id, launch.issue_id)
    assert book.assignee_id == MEMBER


def test_a_file_that_is_not_a_trello_board_is_a_422(client: TestClient, workspace: str, bucket: str) -> None:
    """The board is read before any job exists, so a bad upload starts nothing."""
    sign_in(client, ADMIN)

    response = client.post(f"/api/workspaces/{WORKSPACE}/imports", json=body("Title\nOne\n", preset="trello"))

    assert response.status_code == 422
    assert issue_import.list_jobs(WORKSPACE) == []


def test_the_mcp_tools_preview_and_import_a_file(
    client: TestClient, repositories: Any, workspace: str, bucket: str
) -> None:
    """An agent with an admin's key dry runs a file, imports it and the start is audited."""
    secret = mint_for(repositories, OWNER, ("settings:read", "settings:write", "admin"))
    arguments = {"team_id": "ABC", "preset": "shortcut", "file": fixture("shortcut.csv"), "file_name": "stories.csv"}

    preview = answer(tool(client, secret, "preview_issue_import", arguments))
    started = answer(tool(client, secret, "import_issues_from_file", arguments))
    bad_preset = refusal(tool(client, secret, "preview_issue_import", {**arguments, "preset": "monday"}))
    bad_file = refusal(tool(client, secret, "preview_issue_import", {**arguments, "preset": "trello"}))

    assert preview["importable_rows"] == 2
    assert preview["mapping"]["completed"] == "completed_at"
    assert (started["kind"], started["status"], started["created_count"]) == ("csv", "completed", 2)
    assert "preset" in bad_preset or "monday" in bad_preset
    assert "Trello" in bad_file
    assert len(team_issues(repositories)) == 2
    [row] = repositories.audit.list_events(WORKSPACE, AuditQuery(action="import.started")).events
    assert row.target.label == "stories.csv"
    assert row.after == {"team_id": TEAM, "preset": "shortcut", "total_rows": 2}


def test_a_member_key_cannot_import_a_file_over_mcp(
    client: TestClient, repositories: Any, workspace: str, bucket: str
) -> None:
    """The file tools check the same admin capability the routes do."""
    secret = mint_for(repositories, MEMBER, ("settings:read", "settings:write", "admin"))

    refused = tool(client, secret, "import_issues_from_file", {"team_id": TEAM, "file": "Title\nOne\n"})

    assert refused.json()["error"]["code"] == INSUFFICIENT_SCOPE
    assert issue_import.list_jobs(WORKSPACE) == []


def test_a_file_that_does_not_fit_under_the_issue_limit_is_refused_up_front(
    client: TestClient, repositories: Any, bucket: str, issue_cap: Callable[[int], None]
) -> None:
    """The file's rows are known before anything is written, so three rows never start against two slots."""
    issue_cap(2)
    sign_in(client, ADMIN)

    assert_room_refused(client.post(f"/api/workspaces/{WORKSPACE}/imports", json=body()), 2)

    assert team_issues(repositories) == []
    assert issue_import.list_jobs(WORKSPACE) == []


def test_a_file_that_exactly_fits_under_the_issue_limit_imports(
    client: TestClient, repositories: Any, bucket: str, issue_cap: Callable[[int], None]
) -> None:
    """Three rows take the last three slots of a workspace nothing had counted before."""
    issue_cap(3)
    sign_in(client, ADMIN)

    job = client.post(f"/api/workspaces/{WORKSPACE}/imports", json=body()).json()

    assert (job["status"], job["created_count"]) == ("completed", 3)
    assert repositories.counters.plan_usage(WORKSPACE, "issues").used == 3


ARCHIVED_ROWS = (
    "ID,Title,Status,Archived\n"
    "ENG-1,Shipped,Done,2026-09-20T06:00:00.000Z\n"
    "ENG-2,Dropped,Canceled,2026-09-21T06:00:00.000Z\n"
)
"""A file whose every row was archived at the source."""


def test_archived_rows_need_no_room_when_a_file_import_starts(
    client: TestClient, repositories: Any, bucket: str, issue_cap: Callable[[int], None]
) -> None:
    """Two archived rows and a live one fit in one slot, and two live ones do not."""
    issue_cap(1)
    sign_in(client, ADMIN)
    url = f"/api/workspaces/{WORKSPACE}/imports"

    assert_room_refused(
        client.post(url, json=body(ARCHIVED_ROWS + "ENG-3,One,Todo,\nENG-4,Two,Todo,\n", preset="linear")), 1
    )
    job = client.post(url, json=body(ARCHIVED_ROWS + "ENG-3,One,Todo,\n", preset="linear")).json()

    assert (job["status"], job["created_count"]) == ("completed", 3)
    assert repositories.issues.count_live(WORKSPACE) == 1
    assert repositories.counters.plan_usage(WORKSPACE, "issues").used == 1


def test_a_file_of_archived_rows_imports_into_a_full_workspace(
    client: TestClient, repositories: Any, bucket: str, issue_cap: Callable[[int], None]
) -> None:
    """A file with nothing live in it takes no slot, so a workspace at its limit still accepts it."""
    issue_cap(0)
    sign_in(client, ADMIN)

    job = client.post(f"/api/workspaces/{WORKSPACE}/imports", json=body(ARCHIVED_ROWS, preset="linear")).json()

    assert (job["status"], job["created_count"]) == ("completed", 2)
    assert repositories.issues.count_live(WORKSPACE) == 0


def test_a_file_import_that_loses_its_room_stops_at_the_limit(
    client: TestClient, repositories: Any, queued: list[tuple[str, Any]], issue_cap: Callable[[int], None]
) -> None:
    """A slot taken after the import started stops it at the row that no longer fits, keeping the rest."""
    issue_cap(3)
    sign_in(client, ADMIN)
    started = client.post(f"/api/workspaces/{WORKSPACE}/imports", json=body()).json()
    issue_cap(2)

    issue_import.run_page(repositories, WORKSPACE, started["import_id"], 0)

    job = client.get(f"/api/workspaces/{WORKSPACE}/imports/{started['import_id']}").json()
    assert_import_stopped(repositories, job, 2, kept=2)
    assert job["problems"][0]["row"] == 5
    assert imported(repositories, started["import_id"], 5) is None
    issue_import.run_page(repositories, WORKSPACE, started["import_id"], 0)
    assert_import_stopped(repositories, job, 2, kept=2)
