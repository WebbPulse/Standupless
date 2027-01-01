"""The upload sweep: what it calls in use, abandoned or unknown, how it resumes, and that it deletes nothing.

The objects live in a versioned moto bucket like the deployed one, and the rows are
written through the repository the upload's commit call uses.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Mapping

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.composition.consumers import CONSUMERS
from app.common.core.config import settings
from app.common.db.dynamo.attachments import build_attachment, object_key
from app.common.db.dynamo.base import utc_now
from app.common.icons import ICON_KEY_PATTERN
from app.common.stream_deadline import Deadline
from app.domains.discussion.consumers import sweep
from app.domains.discussion.consumers.sweep import SweepState, Tally
from tests.domains.discussion.conftest import BUCKET, put_object

WORKSPACE = "01JB00000000000000000000WS"

ISSUE = "01JB0000000000000000000IS1"

QUEUE_URL = "https://sqs.test/upload-sweep"

BODY = b"12345"

ICON_ID = "a" * 22

LATER = timedelta(days=3)

TERRAFORM = Path(__file__).resolve().parents[4] / "terraform"


def s3() -> Any:
    """An S3 client inside the bucket fixture's mock."""
    import boto3

    return boto3.client("s3", region_name="us-west-2")


@pytest.fixture
def bucket(attachments_bucket: str) -> str:
    """The moto bucket, versioned the way the deployed one is."""
    s3().put_bucket_versioning(Bucket=attachments_bucket, VersioningConfiguration={"Status": "Enabled"})
    return attachments_bucket


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> "list[dict[str, Any]]":
    """Every message body the sweep queues, with the queue configured."""
    bodies: "list[dict[str, Any]]" = []

    def capture(url: str, envelope: Any) -> None:
        """Keep the body SQS would have been handed."""
        assert url == QUEUE_URL
        bodies.append(json.loads(envelope.to_json()))

    monkeypatch.setattr(settings, "UPLOAD_SWEEP_QUEUE_URL", QUEUE_URL, raising=False)
    monkeypatch.setattr(sweep, "enqueue", capture)
    return bodies


def upload(upload_id: str, *, issue_id: str = ISSUE, filename: str = "secret plan.png") -> str:
    """Put one attachment object, answering with its key."""
    key = object_key(WORKSPACE, issue_id, upload_id, filename)
    put_object(key, BODY)
    return key


def commit(repositories: Any, key: str, *, issue_id: str = ISSUE) -> Any:
    """Record the row that names an uploaded object."""
    return repositories.attachments.create(
        build_attachment(WORKSPACE, issue_id, "team", "file", "secret plan.png", "user", s3_key=key, size_bytes=5)
    )


def narrowed(repositories: Any) -> Any:
    """The bundle cut down to what the deployed function may read."""
    return CONSUMERS[sweep.CONSUMER_NAME].narrow(repositories)


def run(repositories: Any, *, now: "datetime | None" = None, page_size: int = 1000) -> SweepState:
    """One whole sweep, three days after the objects were written unless told otherwise."""
    state = SweepState()
    complete = sweep.run_pass(
        narrowed(repositories),
        s3(),
        BUCKET,
        state,
        deadline=Deadline(600),
        now=now or utc_now() + LATER,
        page_size=page_size,
    )
    assert complete
    return state


def versions() -> "list[tuple[str, str]]":
    """Every object version and delete marker the bucket holds."""
    page = s3().list_object_versions(Bucket=BUCKET)
    return sorted((v["Key"], v["VersionId"]) for v in [*page.get("Versions", []), *page.get("DeleteMarkers", [])])


def test_an_uncommitted_upload_is_abandoned_and_a_committed_one_is_not(repositories: Any, bucket: str) -> None:
    """Only the row tells the two apart, since their keys have one shape."""
    commit(repositories, upload("kept"))
    upload("dropped")

    state = run(repositories)

    assert state.scanned == Tally(objects=2, size_bytes=10)
    assert state.in_use == Tally(objects=1, size_bytes=5)
    assert state.abandoned == Tally(objects=1, size_bytes=5)
    assert state.abandoned_superseded == Tally()
    assert state.abandoned_sample == [f"workspaces/{WORKSPACE}/issues/{ISSUE}/dropped"]


def test_a_row_on_another_issue_does_not_claim_the_object(repositories: Any, bucket: str) -> None:
    """A row is looked for in the partition its key names, which is where every writer puts it."""
    upload("dropped")
    commit(repositories, upload("dropped", issue_id="other"), issue_id="other")

    state = run(repositories)

    assert (state.in_use.objects, state.abandoned.objects) == (1, 1)


def test_a_deleted_attachments_surviving_version_is_abandoned(repositories: Any, bucket: str) -> None:
    """The delete leaves the newest superseded version, whose bytes the plain listing would hide."""
    key = upload("deleted")
    row = commit(repositories, key)
    repositories.attachments.delete(WORKSPACE, ISSUE, row.attachment_id)
    s3().delete_object(Bucket=BUCKET, Key=key)

    state = run(repositories)

    assert state.abandoned == Tally(objects=1, size_bytes=5)
    assert state.abandoned_superseded == Tally(objects=1, size_bytes=5)
    assert state.delete_markers == 1


def test_an_object_inside_the_safe_age_is_recent(repositories: Any, bucket: str) -> None:
    """An upload whose ticket may still commit is never called abandoned."""
    upload("fresh")

    early = run(repositories, now=utc_now() + timedelta(hours=47))
    late = run(repositories, now=utc_now() + timedelta(hours=49))

    assert (early.recent.objects, early.abandoned.objects) == (1, 0)
    assert (late.recent.objects, late.abandoned.objects) == (0, 1)


@pytest.mark.parametrize(
    "key",
    [
        f"icons/workspace/{WORKSPACE}/{ICON_ID}",
        f"icons/team/{WORKSPACE}/team/{ICON_ID}",
        f"icons/user/someone/{ICON_ID}",
        f"icons/emoji/{WORKSPACE}/{ICON_ID}",
    ],
)
def test_every_icon_family_is_in_use(repositories: Any, bucket: str, key: str) -> None:
    """Icons are named by four other tables, so none is ever reported."""
    assert ICON_KEY_PATTERN.fullmatch(key)
    put_object(key, BODY)

    state = run(repositories)

    assert (state.in_use.objects, state.abandoned.objects, state.unknown.objects) == (1, 0, 0)


def test_exports_and_imports_are_skipped(repositories: Any, bucket: str) -> None:
    """Their own lifecycle rules expire them."""
    put_object("exports/ws/one.zip", BODY)
    put_object("imports/ws/one.json", BODY)

    state = run(repositories)

    assert state.skipped == Tally(objects=2, size_bytes=10)
    assert (state.abandoned.objects, state.unknown.objects) == (0, 0)


def test_an_unrecognised_key_is_unknown_and_named_only_by_a_plain_prefix(repositories: Any, bucket: str) -> None:
    """A family this code does not know is reported apart, and no customer text is logged with it."""
    for key in (
        "avatars/someone/x",
        "icons/elsewhere/x",
        f"workspaces/{WORKSPACE}/documents/x",
        "Jane Doe's contract/x",
        "loose.png",
    ):
        put_object(key, BODY)

    state = run(repositories)

    assert state.unknown.objects == 5
    assert state.abandoned.objects == 0
    assert sorted(state.unknown_prefixes) == ["avatars", "icons", "other", "workspaces"]


def test_an_issue_with_more_rows_than_one_read_is_walked_to_its_end(
    repositories: Any, bucket: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A capped read would call the files past the cap abandoned."""
    for index in range(5):
        commit(repositories, upload(f"up{index}"))
    reader = narrowed(repositories)
    package = reader.attachments._repository
    query = package.query
    reads: "list[Any]" = []

    def short(condition: Any, **kwargs: Any) -> Any:
        """Answer two rows at a time, as DynamoDB does at its response size cap."""
        reads.append(kwargs)
        return query(condition, **{**kwargs, "limit": 2})

    monkeypatch.setattr(package, "query", short)

    state = run(reader)

    assert (state.in_use.objects, state.abandoned.objects) == (5, 0)
    assert len(reads) == 3
    assert all(read["consistent"] for read in reads)


def test_small_listing_pages_add_up_to_the_same_totals(repositories: Any, bucket: str) -> None:
    """Paging changes how much is held at once and not the answer."""
    for index in range(7):
        key = upload(f"up{index}", issue_id=f"issue{index % 3}")
        if index % 2:
            commit(repositories, key, issue_id=f"issue{index % 3}")

    whole, paged = run(repositories), run(repositories, page_size=2)

    assert paged.model_dump(exclude={"key_marker", "version_marker"}) == whole.model_dump(
        exclude={"key_marker", "version_marker"}
    )
    assert (whole.in_use.objects, whole.abandoned.objects) == (3, 4)


def test_the_sample_is_bounded(repositories: Any, bucket: str) -> None:
    """The report stays one small log line however much is abandoned."""
    for index in range(sweep.SAMPLE_LIMIT + 5):
        upload(f"up{index:03}")

    state = run(repositories)

    assert state.abandoned.objects == sweep.SAMPLE_LIMIT + 5
    assert len(state.abandoned_sample) == sweep.SAMPLE_LIMIT


def deliver(repositories: Any, body: Mapping[str, Any]) -> "dict[str, Any]":
    """Post one SQS message to the consumer's route, answering with the batch failure envelope."""
    app = FastAPI()
    app.include_router(sweep.build_router(narrowed(repositories)))
    with TestClient(app) as client:
        response = client.post("/events", json={"Records": [{"messageId": "m1", "body": json.dumps(body)}]})
    assert response.status_code == 200, response.text
    return response.json()


def reports(caplog: pytest.LogCaptureFixture) -> "list[dict[str, Any]]":
    """The fields of every report line logged."""
    return [vars(record) for record in caplog.records if vars(record).get("event") == sweep.REPORT_EVENT]


def test_a_spent_budget_queues_the_rest_and_the_last_pass_reports_once(
    repositories: Any,
    bucket: str,
    sent: "list[dict[str, Any]]",
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Each pass resumes where the last one stopped, from the scheduled message to one full report."""
    commit(repositories, upload("up0"))
    for index in range(1, 5):
        upload(f"up{index}")
    before = versions()
    monkeypatch.setattr(sweep, "PASS_SECONDS", 0.0)
    monkeypatch.setattr(sweep, "PAGE_SIZE", 2)
    monkeypatch.setattr(sweep, "utc_now", lambda: utc_now() + LATER)

    with caplog.at_level(logging.INFO):
        assert deliver(repositories, {"name": sweep.EVENT_NAME, "payload": {}}) == {"batchItemFailures": []}
        for _ in range(2):
            assert not reports(caplog)
            deliver(repositories, sent[-1])

    (line,) = reports(caplog)
    assert len(sent) == 2
    assert line["complete"] is True
    assert line["passes"] == 3
    assert (line["scanned"], line["in_use"], line["abandoned"], line["unknown"]) == (5, 1, 4, 0)
    assert line["abandoned_bytes"] == 20
    assert "secret plan" not in json.dumps({key: str(value) for key, value in line.items()})
    assert versions() == before


def test_a_sweep_stops_itself_at_the_pass_limit(
    repositories: Any,
    bucket: str,
    sent: "list[dict[str, Any]]",
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A bucket too large for one sweep is reported as partly covered instead of looping."""
    for index in range(4):
        upload(f"up{index}")
    monkeypatch.setattr(sweep, "PASS_SECONDS", 0.0)
    monkeypatch.setattr(sweep, "PAGE_SIZE", 1)

    with caplog.at_level(logging.INFO):
        deliver(
            repositories,
            {"name": sweep.EVENT_NAME, "payload": SweepState(passes=sweep.MAX_PASSES - 1).model_dump()},
        )

    (line,) = reports(caplog)
    assert line["complete"] is False
    assert sent == []


def test_a_malformed_message_is_returned_to_the_queue(repositories: Any, bucket: str) -> None:
    """A message that is not a sweep ends in the dead-letter queue rather than starting one."""
    failed = {"batchItemFailures": [{"itemIdentifier": "m1"}]}

    assert deliver(repositories, {"name": sweep.EVENT_NAME, "payload": {"bucket": "elsewhere"}}) == failed
    assert deliver(repositories, {"name": sweep.EVENT_NAME}) == failed


def test_the_safe_age_outlasts_every_upload_window() -> None:
    """An object old enough to count can no longer be committed."""
    from app.common.icons import UPLOAD_EXPIRES_IN
    from app.common.upload_ticket import TICKET_TTL_SECONDS

    assert sweep.SAFE_AGE.total_seconds() >= 24 * max(TICKET_TTL_SECONDS, UPLOAD_EXPIRES_IN)


def test_the_sweeps_role_can_list_and_never_delete_or_read_an_object() -> None:
    """The function runs alone under a grant whose only S3 action is the version listing."""
    source = (TERRAFORM / "lambda_domains.tf").read_text()
    roles = (TERRAFORM / "lambda_backend_roles.tf").read_text()
    grants = re.findall(r'each\.key == "discussion-sweep-consumer" \? \[(.*?)\n      \] : \[\]', source, re.S)
    standalone = re.search(r"backend_standalone_functions = \[(.*?)\]", roles)
    icons = re.search(r"^  icon_object_prefixes = \{(.*?)^  \}", source, re.S | re.M)

    assert len(grants) == 1
    assert re.findall(r'"(s3:\w+)"', grants[0]) == ["s3:ListBucketVersions"]
    assert standalone and '"discussion-sweep-consumer"' in standalone.group(1)
    assert icons and "discussion-sweep-consumer" not in icons.group(1)
    for users in ("workspace_export_object_users", "issue_import_object_users", "email_intake_users"):
        listed = re.search(rf"^  {users}\s*= \[(.*?)\]", source, re.M)
        assert listed and "discussion-sweep-consumer" not in listed.group(1)
