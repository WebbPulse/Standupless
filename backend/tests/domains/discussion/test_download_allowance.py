"""The monthly download cap on the routes that hand out an attachment's URL.

A Free workspace may download 1 GiB a month while Pro is on sale. These tests shrink the
limit so one small upload matters, and hold that reading goes on, that admins hear before
the cap, and that nothing at all is counted while Pro is off or the plan has no cap.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Iterator
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from app.common import plan_limits
from app.common.core.config import settings
from app.common.db.dynamo.client import get_client, table_name
from app.common.db.dynamo.tables import RATE_LIMITS
from app.common.download_allowance import WARNING_KIND, download_allowance, reset_download_allowance
from app.common.media_tokens import MEDIA_TOKEN_WINDOW_SECONDS, media_tokens_expire_at, mint_media_token
from tests.domains.discussion.test_attachment_content import content_url, media_tokens
from tests.domains.discussion.test_attachments import upload
from tests.domains.helpers import ADMIN, MEMBER, OWNER, sign_in, sign_out


@pytest.fixture
def pro_on_sale(monkeypatch: pytest.MonkeyPatch, repositories: Any) -> Iterator[None]:
    """Pro on sale, over a moto `rate-limits` table of its own."""
    monkeypatch.setattr(settings, "BILLING_ENABLED", True)
    monkeypatch.setattr(settings, "BILLING_PRO_ENABLED", True)
    client = get_client()
    name = table_name(RATE_LIMITS)
    if name not in client.list_tables()["TableNames"]:
        client.create_table(**RATE_LIMITS.create_table_request(name))
    reset_download_allowance()
    yield
    reset_download_allowance()


def limit_files(monkeypatch: pytest.MonkeyPatch, files: float, size: int) -> None:
    """Set the Free plan's month to a number of files of one size."""
    monkeypatch.setattr(plan_limits, "PRO_ERA_FREE_MONTHLY_DOWNLOAD_BYTES", int(files * size))


def stored_file(client: TestClient, workspace: str, issue_id: str) -> tuple[str, int]:
    """Upload one file as a member, answering its id and size."""
    sign_in(client, MEMBER)
    created = upload(client, workspace, issue_id)
    return created["attachment_id"], created["size_bytes"]


def download(client: TestClient, workspace: str, issue_id: str, attachment_id: str) -> Any:
    """Ask for one download URL."""
    return client.get(
        f"/api/workspaces/{workspace}/attachments/{attachment_id}/download", params={"issue_id": issue_id}
    )


def warnings(repositories: Any, workspace: str, user_id: str) -> list[str]:
    """The download warnings one member's inbox holds."""
    rows = repositories.inbox.list(workspace, user_id).items
    return [row["issue_title"] for row in rows if row["kind"] == WARNING_KIND]


def test_a_spent_month_refuses_files_and_still_reads_the_issue(
    client: TestClient,
    workspace: str,
    issue: Any,
    attachments_bucket: str,
    pro_on_sale: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Both routes share one month, and the token read says when files open again."""
    attachment_id, size = stored_file(client, workspace, issue.issue_id)
    limit_files(monkeypatch, 2, size)
    token = media_tokens(client, workspace, issue.issue_id)[attachment_id]

    assert download(client, workspace, issue.issue_id, attachment_id).status_code == 200
    embedded = client.get(content_url(workspace, attachment_id, token), follow_redirects=False)
    assert embedded.status_code == 302

    for refused in (
        download(client, workspace, issue.issue_id, attachment_id),
        client.get(content_url(workspace, attachment_id, token), follow_redirects=False),
    ):
        assert refused.status_code == 403, refused.text
        assert refused.headers["cache-control"] == "no-store"
        body = refused.json()
        assert body["error_code"] == "PLAN_LIMIT_REACHED"
        assert body["details"]["resource"] == "downloads"
        assert body["details"]["limit"] == 2 * size
        assert datetime.fromisoformat(body["details"]["resets_at"]) > datetime.now(timezone.utc)

    media = client.get(f"/api/workspaces/{workspace}/attachments/media", params={"issue_id": issue.issue_id})
    assert media.status_code == 200
    assert media.json()["downloads_blocked_until"] is not None
    assert media.json()["tokens"]
    listed = client.get(f"/api/workspaces/{workspace}/attachments", params={"issue_id": issue.issue_id})
    assert listed.status_code == 200


def test_a_file_larger_than_what_is_left_still_opens(
    client: TestClient,
    workspace: str,
    issue: Any,
    attachments_bucket: str,
    pro_on_sale: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Anything left admits one more file, and then the month is spent."""
    attachment_id, size = stored_file(client, workspace, issue.issue_id)
    limit_files(monkeypatch, 1.5, size)

    answers = [download(client, workspace, issue.issue_id, attachment_id).status_code for _ in range(3)]

    assert answers == [200, 200, 403]


def test_only_owners_and_admins_are_warned_once(
    client: TestClient,
    workspace: str,
    issue: Any,
    repositories: Any,
    attachments_bucket: str,
    pro_on_sale: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The download that passes 80% tells the admins, and later ones say nothing more."""
    attachment_id, size = stored_file(client, workspace, issue.issue_id)
    limit_files(monkeypatch, 5, size)

    for _ in range(3):
        download(client, workspace, issue.issue_id, attachment_id)
    assert warnings(repositories, workspace, OWNER) == []

    for _ in range(3):
        download(client, workspace, issue.issue_id, attachment_id)

    for user_id in (OWNER, ADMIN):
        [title] = warnings(repositories, workspace, user_id)
        assert "80%" in title
    assert warnings(repositories, workspace, MEMBER) == []


def test_a_warning_that_cannot_be_stored_never_costs_the_download(
    client: TestClient,
    workspace: str,
    issue: Any,
    attachments_bucket: str,
    pro_on_sale: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The reader who passes the mark still gets the file."""
    attachment_id, size = stored_file(client, workspace, issue.issue_id)
    limit_files(monkeypatch, 1, size)

    def explode(*args: Any, **kwargs: Any) -> None:
        """Stand in for an inbox write that fails."""
        raise RuntimeError("no inbox")

    monkeypatch.setattr("app.common.download_allowance.Notification", explode)

    assert download(client, workspace, issue.issue_id, attachment_id).status_code == 200


@pytest.mark.parametrize("case", ["switch off", "business"])
def test_an_uncapped_workspace_counts_nothing(
    client: TestClient,
    workspace: str,
    issue: Any,
    repositories: Any,
    attachments_bucket: str,
    pro_on_sale: None,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
) -> None:
    """With Pro off, or on a plan without a cap, downloads never touch the counter."""
    attachment_id, size = stored_file(client, workspace, issue.issue_id)
    limit_files(monkeypatch, 1, size)
    if case == "switch off":
        monkeypatch.setattr(settings, "BILLING_PRO_ENABLED", False)
    else:
        monkeypatch.setattr(plan_limits, "plan_of", lambda _: "business")

    assert [download(client, workspace, issue.issue_id, attachment_id).status_code for _ in range(3)] == [200] * 3
    assert download_allowance().used(workspace) == 0
    usage = client.get(f"/api/workspaces/{workspace}/attachments/usage").json()
    assert usage["downloads"] is None


def test_usage_reports_the_month(
    client: TestClient, workspace: str, issue: Any, attachments_bucket: str, pro_on_sale: None
) -> None:
    """The usage read carries what was downloaded, the limit and the reset."""
    attachment_id, size = stored_file(client, workspace, issue.issue_id)
    download(client, workspace, issue.issue_id, attachment_id)

    usage = client.get(f"/api/workspaces/{workspace}/attachments/usage").json()["downloads"]

    assert usage["used_bytes"] == size
    assert usage["limit_bytes"] == plan_limits.GIB
    assert usage["resets_at"]


def test_a_counter_that_cannot_be_reached_lets_the_file_through(
    client: TestClient, workspace: str, issue: Any, attachments_bucket: str, pro_on_sale: None
) -> None:
    """A missing table costs the count and not the reader."""
    attachment_id, _ = stored_file(client, workspace, issue.issue_id)
    get_client().delete_table(TableName=table_name(RATE_LIMITS))

    assert download(client, workspace, issue.issue_id, attachment_id).status_code == 200
    usage = client.get(f"/api/workspaces/{workspace}/attachments/usage")
    assert usage.status_code == 200
    assert usage.json()["downloads"] is None


def test_the_content_url_is_stable_inside_a_window_so_the_browser_reuses_the_file(
    client: TestClient, workspace: str, issue: Any, attachments_bucket: str
) -> None:
    """Every mint in a window answers one token, and the next window another with time to spare."""
    start = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)
    late = start + timedelta(seconds=MEDIA_TOKEN_WINDOW_SECONDS - 1)
    after = start + timedelta(seconds=MEDIA_TOKEN_WINDOW_SECONDS)

    first = mint_media_token("ws", "issue", "file", now=start)

    assert mint_media_token("ws", "issue", "file", now=late) == first
    assert mint_media_token("ws", "issue", "file", now=after) != first
    assert media_tokens_expire_at(late) - late > timedelta(minutes=45)

    attachment_id, _ = stored_file(client, workspace, issue.issue_id)
    token = media_tokens(client, workspace, issue.issue_id)[attachment_id]
    sign_out(client)
    response = client.get(content_url(workspace, attachment_id, token), follow_redirects=False)
    query = parse_qs(urlparse(response.headers["location"]).query)
    assert query["response-cache-control"] == ["private, max-age=840"]
    assert int(query["X-Amz-Expires"][0]) > 840
