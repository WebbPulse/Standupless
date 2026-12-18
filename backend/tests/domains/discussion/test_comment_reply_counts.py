"""Stored reply counts: a thread renders its counts from the page it reads, and every write keeps them exact."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.common.db.dynamo.comments import Comment, as_comment_item, build_comment
from scripts.backfill_comment_reply_counts import run as backfill
from tests.domains.discussion.conftest import TEAM
from tests.domains.discussion.test_document_comments import planning_client, seed_document
from tests.domains.helpers import MEMBER, sign_in

__all__ = ["planning_client"]


class QueryCounter:
    """Counts the DynamoDB queries the comments table answers."""

    def __init__(self) -> None:
        """Start at zero."""
        self.calls = 0


@pytest.fixture
def queries(repositories: Any, monkeypatch: pytest.MonkeyPatch) -> Iterator[QueryCounter]:
    """Count every query against the comments table, a page of an `iter_query` included."""
    counter = QueryCounter()
    table = repositories.comments._repository
    original = table.query

    def counted(*args: Any, **kwargs: Any) -> Any:
        """Count one query and run it."""
        counter.calls += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(table, "query", counted)
    yield counter


def post(client: TestClient, workspace: str, issue_id: str, **payload: Any) -> "dict[str, Any]":
    """Create one comment through the route, failing loudly on a refusal."""
    body: "dict[str, Any]" = {"body": "A comment"}
    body.update(payload)
    response = client.post(f"/api/workspaces/{workspace}/issues/{issue_id}/comments", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def read_one(client: TestClient, workspace: str, issue_id: str, comment_id: str) -> "dict[str, Any]":
    """Read one comment through the route."""
    response = client.get(f"/api/workspaces/{workspace}/comments/{comment_id}", params={"issue_id": issue_id})
    assert response.status_code == 200, response.text
    return response.json()


def seed_thread(repositories: Any, workspace: str, issue_id: str, replies: int) -> Comment:
    """One root with `replies` replies, written through the repository as a person's comments are."""
    root = repositories.comments.create(build_comment(workspace, issue_id, TEAM, MEMBER, "Root"))
    for index in range(replies):
        repositories.comments.create(
            build_comment(workspace, issue_id, TEAM, MEMBER, f"Reply {index}", parent_comment_id=root.comment_id)
        )
    return root


def put_legacy(repositories: Any, comment: Comment) -> None:
    """Store a comment the way a release before stored counts did, with no count on it."""
    item = as_comment_item(comment)
    item.pop("reply_count", None)
    item.pop("reply_count_exact", None)
    repositories.comments._repository.put(item)


def test_listing_reads_only_the_requested_page(
    client: TestClient, workspace: str, issue: Any, repositories: Any, queries: QueryCounter
) -> None:
    """A page of a long thread costs one query, and its root still counts every reply."""
    root = seed_thread(repositories, workspace, issue.issue_id, 120)
    sign_in(client, MEMBER)
    queries.calls = 0

    response = client.get(f"/api/workspaces/{workspace}/issues/{issue.issue_id}/comments", params={"limit": 10})

    assert response.status_code == 200, response.text
    by_id = {row["comment_id"]: row for row in response.json()["comments"]}
    assert by_id[root.comment_id]["reply_count"] == 120
    assert queries.calls == 1


def test_counts_follow_reply_create_and_delete(
    client: TestClient, workspace: str, issue: Any, queries: QueryCounter
) -> None:
    """Each reply raises its parent's count and each delete lowers it, with no thread read."""
    sign_in(client, MEMBER)
    root = post(client, workspace, issue.issue_id, body="Root")
    first = post(client, workspace, issue.issue_id, body="One", parent_comment_id=root["comment_id"])
    post(client, workspace, issue.issue_id, body="Two", parent_comment_id=root["comment_id"])
    assert read_one(client, workspace, issue.issue_id, root["comment_id"])["reply_count"] == 2

    deleted = client.delete(
        f"/api/workspaces/{workspace}/comments/{first['comment_id']}", params={"issue_id": issue.issue_id}
    )
    assert deleted.status_code == 204, deleted.text
    queries.calls = 0

    assert read_one(client, workspace, issue.issue_id, root["comment_id"])["reply_count"] == 1
    assert queries.calls == 0


def test_resolving_and_editing_keep_the_count(client: TestClient, workspace: str, issue: Any) -> None:
    """A resolve, an unresolve and an edit answer the root with its replies still counted."""
    sign_in(client, MEMBER)
    root = post(client, workspace, issue.issue_id, body="Root")
    post(client, workspace, issue.issue_id, body="Reply", parent_comment_id=root["comment_id"])
    path = f"/api/workspaces/{workspace}/issues/{issue.issue_id}/comments/{root['comment_id']}/resolution"

    resolved = client.put(path)
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["reply_count"] == 1
    reopened = client.delete(path)
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["reply_count"] == 1
    edited = client.patch(
        f"/api/workspaces/{workspace}/comments/{root['comment_id']}",
        json={"issue_id": issue.issue_id, "body": "Root, edited"},
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["reply_count"] == 1


def test_a_legacy_thread_is_counted_once_then_read_from_its_rows(
    client: TestClient, workspace: str, issue: Any, repositories: Any, queries: QueryCounter
) -> None:
    """A row with no stored count is counted from the thread once and stamped, so the next page is one query."""
    root = build_comment(workspace, issue.issue_id, TEAM, MEMBER, "Old root")
    put_legacy(repositories, root)
    for index in range(3):
        put_legacy(
            repositories,
            build_comment(workspace, issue.issue_id, TEAM, MEMBER, f"Old {index}", parent_comment_id=root.comment_id),
        )
    sign_in(client, MEMBER)
    path = f"/api/workspaces/{workspace}/issues/{issue.issue_id}/comments"

    first = {row["comment_id"]: row for row in client.get(path).json()["comments"]}
    assert first[root.comment_id]["reply_count"] == 3
    queries.calls = 0
    second = {row["comment_id"]: row for row in client.get(path).json()["comments"]}

    assert second[root.comment_id]["reply_count"] == 3
    assert queries.calls == 1


def test_a_stamp_is_refused_once_a_reply_moved_the_tally(repositories: Any, workspace: str, issue: Any) -> None:
    """A count read before a reply landed is not recorded over the reply."""
    root = build_comment(workspace, issue.issue_id, TEAM, MEMBER, "Old root")
    put_legacy(repositories, root)
    repositories.comments.create(
        build_comment(workspace, issue.issue_id, TEAM, MEMBER, "New", parent_comment_id=root.comment_id)
    )

    assert repositories.comments.stamp_reply_count(workspace, issue.issue_id, root.comment_id, 0, seen=0) is False
    assert repositories.comments.stamp_reply_count(workspace, issue.issue_id, root.comment_id, 1, seen=1) is True
    stored = repositories.comments.get(workspace, issue.issue_id, root.comment_id)
    assert (stored.reply_count, stored.reply_count_exact) == (1, True)


def test_a_reply_to_a_missing_parent_is_still_stored(repositories: Any, workspace: str, issue: Any) -> None:
    """An import may write a reply before its parent: the reply lands and no parent row is invented."""
    reply = build_comment(
        workspace, issue.issue_id, TEAM, MEMBER, "Early", parent_comment_id="01JB0000000000000000MISSING"
    )

    repositories.comments.create(reply)

    assert repositories.comments.get(workspace, issue.issue_id, reply.comment_id) is not None
    assert repositories.comments.get(workspace, issue.issue_id, "01JB0000000000000000MISSING") is None


def test_an_imported_root_is_inexact_until_counted(repositories: Any, workspace: str, issue: Any) -> None:
    """An imported comment cannot vouch for its count, so the first read counts the thread."""
    root = build_comment(workspace, issue.issue_id, TEAM, MEMBER, "Imported").model_copy(
        update={"import_batch_id": "batch"}
    )
    stored = repositories.comments.create(root)
    assert stored.reply_count_exact is False

    counts = repositories.comments.reply_counts(workspace, issue.issue_id, [stored])

    assert counts == {root.comment_id: 0}
    assert repositories.comments.get(workspace, issue.issue_id, root.comment_id).reply_count_exact is True


def test_a_reimport_that_moves_a_reply_marks_both_parents_inexact(
    repositories: Any, workspace: str, issue: Any
) -> None:
    """Moving a reply between parents leaves neither count claiming to be exact."""
    first = seed_thread(repositories, workspace, issue.issue_id, 0)
    second = seed_thread(repositories, workspace, issue.issue_id, 0)
    reply = repositories.comments.create(
        build_comment(workspace, issue.issue_id, TEAM, MEMBER, "Moved", parent_comment_id=first.comment_id)
    )

    repositories.comments.replace_imported(reply.model_copy(update={"parent_comment_id": second.comment_id}))

    rows = [repositories.comments.get(workspace, issue.issue_id, row.comment_id) for row in (first, second)]
    assert repositories.comments.reply_counts(workspace, issue.issue_id, rows) == {
        first.comment_id: 0,
        second.comment_id: 1,
    }


def test_document_threads_read_only_the_requested_page(
    client: TestClient, planning_client: TestClient, workspace: str, queries: QueryCounter
) -> None:
    """A document's thread page is one query, with its root's replies counted."""
    document_id = seed_document(planning_client, workspace, MEMBER)
    sign_in(client, MEMBER)
    path = f"/api/workspaces/{workspace}/documents/{document_id}/comments"
    root = client.post(path, json={"body": "Root"}).json()
    for index in range(3):
        reply = client.post(path, json={"body": f"Reply {index}", "parent_comment_id": root["comment_id"]})
        assert reply.status_code == 201, reply.text
    queries.calls = 0

    response = client.get(path, params={"limit": 2})

    assert response.status_code == 200, response.text
    by_id = {row["comment_id"]: row for row in response.json()["comments"]}
    assert by_id[root["comment_id"]]["reply_count"] == 3
    assert queries.calls == 1


def test_the_backfill_stamps_legacy_rows_and_dry_run_writes_nothing(
    repositories: Any, workspace: str, issue: Any
) -> None:
    """The dry run reports what it would stamp; the real run stamps it; a second run finds nothing."""
    root = build_comment(workspace, issue.issue_id, TEAM, MEMBER, "Old root")
    put_legacy(repositories, root)
    put_legacy(
        repositories, build_comment(workspace, issue.issue_id, TEAM, MEMBER, "Old", parent_comment_id=root.comment_id)
    )
    threads = [(workspace, issue.issue_id)]

    assert backfill(repositories, threads, [workspace], dry_run=True).stamped == 2
    assert repositories.comments.get(workspace, issue.issue_id, root.comment_id).reply_count_exact is False
    assert backfill(repositories, threads, [workspace], dry_run=False).stamped == 2
    stored = repositories.comments.get(workspace, issue.issue_id, root.comment_id)
    assert (stored.reply_count, stored.reply_count_exact) == (1, True)
    assert backfill(repositories, threads, [workspace], dry_run=False).stamped == 0
