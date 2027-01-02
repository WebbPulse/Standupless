"""The daily sweep that reports attachment objects no row names.

An upload puts its object in the bucket before the commit call records a row, so
an upload nobody commits leaves an object no workspace is charged for. So does a
deleted attachment, because the bucket keeps the newest superseded version of
every object. This consumer counts both. It only reports: it never deletes, and
its function's role holds no S3 delete, so a wrong answer here costs a log line
and not a customer's file.

One message is one pass over the bucket's version listing, a page at a time. A
pass that spends its time budget queues the next one with the listing's own
markers and the running totals, so memory stays bounded by one page and a large
bucket takes several invocations. The last pass logs the one report line.

Every object falls in exactly one family:

- `workspaces/<workspace>/issues/<issue>/<upload>/<filename>` is an attachment,
  in use when a row in that issue's partition names the key.
- `icons/...` in a shape `app.common.icons` writes is always in use. Four tables
  name icons and committing one already clears its owner's leftovers, so reading
  those tables here would widen the grant to find very little.
- `exports/` and `imports/` expire on their own and are skipped.
- Anything else is unknown. It is reported apart and never called abandoned.
"""

from __future__ import annotations

import json
import logging
import re
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any, Final, Iterable, Mapping, Protocol

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field
from webbpulse.events import EventEnvelope, enqueue, register_stream_consumer

from app.common.api.dependencies.repositories import Repositories
from app.common.composition.consumers import CONSUMERS
from app.common.core.config import settings
from app.common.db.dynamo.base import utc_now
from app.common.icons import ICON_KEY_PATTERN
from app.common.stream_deadline import Deadline, Expiring

_log = logging.getLogger(__name__)

CONSUMER_NAME: Final = "discussion-sweep-consumer"

EVENT_NAME: Final = "attachments.sweep"

REPORT_EVENT: Final = "attachments.sweep.report"
"""The `event` field of the one line each finished sweep logs."""

SAFE_AGE: Final = timedelta(hours=48)
"""How old an object must be to count, far past the hour an upload ticket stays committable."""

PASS_SECONDS: Final = 720.0
"""How long one pass starts new listing pages, well short of the function's 900 second timeout."""

MAX_PASSES: Final = 12
"""How many passes one sweep may take.

Lambda stops a function that keeps feeding its own queue after about 16 rounds, so
the sweep stops itself first and reports what it covered with `complete` false.
"""

PAGE_SIZE: Final = 1000

SAMPLE_LIMIT: Final = 20

UNKNOWN_PREFIX_LIMIT: Final = 10

OTHER_PREFIX: Final = "other"

EXPIRING_PREFIXES: Final = ("exports/", "imports/")
"""Prefixes the bucket's lifecycle rules already expire after seven days."""

_ID = r"[A-Za-z0-9_-]{1,64}"

ATTACHMENT_KEY_PATTERN: Final = re.compile(
    rf"workspaces/(?P<workspace>{_ID})/issues/(?P<issue>{_ID})/(?P<upload>{_ID})/.+", re.DOTALL
)
"""The shape `app.common.db.dynamo.attachments.object_key` writes."""

_PRINTABLE_PREFIX = re.compile(r"[a-z0-9_-]{1,32}")


class VersionLister(Protocol):
    """The one S3 call the sweep makes."""

    def list_object_versions(self, **kwargs: Any) -> Mapping[str, Any]:
        """One page of a bucket's object versions."""
        ...


class Tally(BaseModel):
    """How many object versions fell in one class, and the bytes they hold."""

    objects: int = 0
    size_bytes: int = 0

    def add(self, size_bytes: int) -> None:
        """Count one more version.

        Args:
            size_bytes: The version's size.
        """
        self.objects += 1
        self.size_bytes += size_bytes


class SweepState(BaseModel):
    """One sweep's position and running totals, carried from pass to pass on the queue.

    The defaults are a sweep that has not started, which is what the schedule's
    empty payload reads as. An unexpected field is refused, so a malformed message
    parks in the dead-letter queue instead of starting a second sweep.
    """

    model_config = ConfigDict(extra="forbid")

    passes: int = 0
    key_marker: str = ""
    version_marker: str = ""
    scanned: Tally = Field(default_factory=Tally)
    in_use: Tally = Field(default_factory=Tally)
    recent: Tally = Field(default_factory=Tally)
    abandoned: Tally = Field(default_factory=Tally)
    abandoned_superseded: Tally = Field(default_factory=Tally)
    unknown: Tally = Field(default_factory=Tally)
    skipped: Tally = Field(default_factory=Tally)
    delete_markers: int = 0
    abandoned_sample: list[str] = Field(default_factory=list)
    unknown_prefixes: list[str] = Field(default_factory=list)


class _Candidate(BaseModel):
    """One attachment object version old enough to judge."""

    key: str
    upload: str
    size_bytes: int
    superseded: bool


def _unknown_prefix(key: str) -> str:
    """The first segment of an unrecognised key, or `other` when it could hold somebody's words."""
    head, slash, _ = key.partition("/")
    return head if slash and _PRINTABLE_PREFIX.fullmatch(head) else OTHER_PREFIX


def _record_unknown(state: SweepState, key: str, size_bytes: int) -> None:
    """Count one object of no known family, naming its prefix while there is room."""
    state.unknown.add(size_bytes)
    prefix = _unknown_prefix(key)
    if prefix not in state.unknown_prefixes and len(state.unknown_prefixes) < UNKNOWN_PREFIX_LIMIT:
        state.unknown_prefixes.append(prefix)


def _judge_issue(
    repositories: Repositories, state: SweepState, workspace_id: str, issue_id: str, candidates: list[_Candidate]
) -> None:
    """Split one issue's objects into those a row names and those none does."""
    wanted = {candidate.key for candidate in candidates}
    named = {key for key in repositories.attachments.iter_object_keys(workspace_id, issue_id) if key in wanted}
    for candidate in candidates:
        if candidate.key in named:
            state.in_use.add(candidate.size_bytes)
            continue
        state.abandoned.add(candidate.size_bytes)
        if candidate.superseded:
            state.abandoned_superseded.add(candidate.size_bytes)
        sample = f"workspaces/{workspace_id}/issues/{issue_id}/{candidate.upload}"
        if sample not in state.abandoned_sample and len(state.abandoned_sample) < SAMPLE_LIMIT:
            state.abandoned_sample.append(sample)


def count_page(
    repositories: Repositories, state: SweepState, versions: Iterable[Mapping[str, Any]], *, cutoff: datetime
) -> None:
    """Add one listing page to the totals.

    The rows are read after the objects were listed and with a strongly consistent
    read, so a commit that landed before the listing is always seen.

    Args:
        repositories: The bundle the attachment rows are read through.
        state: The running totals, updated in place.
        versions: The page's `Versions` entries.
        cutoff: Attachment objects written after this are too new to judge.
    """
    issues: defaultdict[tuple[str, str], list[_Candidate]] = defaultdict(list)
    for version in versions:
        key = str(version["Key"])
        size_bytes = int(version.get("Size") or 0)
        state.scanned.add(size_bytes)
        if key.startswith(EXPIRING_PREFIXES):
            state.skipped.add(size_bytes)
        elif ICON_KEY_PATTERN.fullmatch(key):
            state.in_use.add(size_bytes)
        elif (match := ATTACHMENT_KEY_PATTERN.fullmatch(key)) is None:
            _record_unknown(state, key, size_bytes)
        elif version["LastModified"] > cutoff:
            state.recent.add(size_bytes)
        else:
            issues[match["workspace"], match["issue"]].append(
                _Candidate(
                    key=key,
                    upload=match["upload"],
                    size_bytes=size_bytes,
                    superseded=not version.get("IsLatest", True),
                )
            )
    for (workspace_id, issue_id), candidates in issues.items():
        _judge_issue(repositories, state, workspace_id, issue_id, candidates)


def run_pass(
    repositories: Repositories,
    client: VersionLister,
    bucket: str,
    state: SweepState,
    *,
    deadline: Expiring,
    now: datetime,
    page_size: int,
) -> bool:
    """Walk the bucket from the state's markers until its end or the deadline.

    Args:
        repositories: The bundle the attachment rows are read through.
        client: The S3 client to list with.
        bucket: The attachments bucket.
        state: The sweep's position and totals, updated in place.
        deadline: Checked between pages, so at least one page is always read.
        now: The moment object ages are measured from.
        page_size: The most versions one listing page holds.

    Returns:
        Whether the listing reached its end.
    """
    cutoff = now - SAFE_AGE
    state.passes += 1
    while True:
        markers = {"KeyMarker": state.key_marker} if state.key_marker else {}
        if state.version_marker:
            markers["VersionIdMarker"] = state.version_marker
        page = client.list_object_versions(Bucket=bucket, MaxKeys=page_size, **markers)
        count_page(repositories, state, page.get("Versions") or [], cutoff=cutoff)
        state.delete_markers += len(page.get("DeleteMarkers") or [])
        if not page.get("IsTruncated"):
            return True
        state.key_marker = str(page["NextKeyMarker"])
        state.version_marker = str(page.get("NextVersionIdMarker") or "")
        if deadline.expired():
            return False


def report(state: SweepState, *, complete: bool) -> None:
    """Log the sweep's one result line, which names no file and no customer content.

    Args:
        state: The finished totals.
        complete: Whether the whole bucket was covered.
    """
    _log.info(
        "Swept the attachments bucket for objects no row names. Nothing was deleted.",
        extra={
            "event": REPORT_EVENT,
            "complete": complete,
            "passes": state.passes,
            "scanned": state.scanned.objects,
            "scanned_bytes": state.scanned.size_bytes,
            "in_use": state.in_use.objects,
            "in_use_bytes": state.in_use.size_bytes,
            "recent": state.recent.objects,
            "recent_bytes": state.recent.size_bytes,
            "abandoned": state.abandoned.objects,
            "abandoned_bytes": state.abandoned.size_bytes,
            "abandoned_superseded": state.abandoned_superseded.objects,
            "abandoned_superseded_bytes": state.abandoned_superseded.size_bytes,
            "unknown": state.unknown.objects,
            "unknown_bytes": state.unknown.size_bytes,
            "skipped": state.skipped.objects,
            "skipped_bytes": state.skipped.size_bytes,
            "delete_markers": state.delete_markers,
            "abandoned_sample": state.abandoned_sample,
            "unknown_prefixes": state.unknown_prefixes,
        },
    )


def _state(record: Mapping[str, Any]) -> SweepState:
    """The sweep one SQS record starts or resumes, raising on a body of any other shape."""
    envelope = json.loads(str(record.get("body", "")))
    return SweepState.model_validate(envelope["payload"])


def handle_record(repositories: Repositories, record: Mapping[str, Any]) -> None:
    """Run one pass, then report the sweep or queue its next pass.

    Args:
        repositories: The bundle the attachment rows are read through.
        record: The SQS record naming where to start.
    """
    state = _state(record)
    bucket = settings.ATTACHMENTS_BUCKET.strip()
    queue_url = settings.UPLOAD_SWEEP_QUEUE_URL.strip()
    if not bucket:
        _log.warning("No attachments bucket is set, so nothing was swept.", extra={"event": "attachments.sweep.off"})
        return
    import boto3

    client = boto3.client("s3", region_name=settings.AWS_REGION or None)
    complete = run_pass(
        repositories, client, bucket, state, deadline=Deadline(PASS_SECONDS), now=utc_now(), page_size=PAGE_SIZE
    )
    if complete or state.passes >= MAX_PASSES or not queue_url:
        report(state, complete=complete)
        return
    enqueue(queue_url, EventEnvelope(name=EVENT_NAME, payload=state.model_dump()))


def build_router(repositories: Repositories | None = None) -> APIRouter:
    """The sweep consumer's router, mounted at the root with no API prefix.

    Args:
        repositories: The bundle to read through, or None for this function's own grant.

    Returns:
        A router serving only the queue's pass-through route.
    """
    bundle = repositories if repositories is not None else CONSUMERS[CONSUMER_NAME].bundle()
    router = APIRouter()

    def consume(record: Mapping[str, Any]) -> None:
        """Handle one record against the sweep's bundle."""
        handle_record(bundle, record)

    register_stream_consumer(router, consume, log_event="attachments.sweep.batch")
    return router
