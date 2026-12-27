"""The search consumer: keeps the term projection matching the issues and comments tables.

For each record it computes the term set of the new image and of the old one and
writes only the difference, so editing one word of a long body costs two rows
rather than a rewrite of the issue's whole term set. A REMOVE deletes every term of
the old image, because a deleted issue that stayed findable would be worse than one
that was never indexed.

An issue is posted under at most `TERM_CAP` words and `PREFIX_CAP` word
prefixes, title terms first, with stopwords left out. Terms that leave the text are also deleted from the wider
`legacy_terms` set, so postings written before the cap and the stopwords existed
are cleaned up as their issue is edited or removed, without a backfill. An edit's
postings go in batched writes, and nothing is read before a write. A batch stops
starting records once the invocation's deadline nears and hands the rest back for
retry, so a slow batch never times out and redoes the records it had finished.

Idempotency needs nothing extra. Writing a term is a put of a row whose whole
content is its key and deleting one tolerates absence, so replaying a record
converges on the same state. Nothing here is incremented.

Postings are filed under the issue's team, so an issue that moved to another
team has every old posting deleted from the old team's partition and its whole
term set written under the new one, rather than a difference. A comment on a
document has no team, so it is filed under the workspace's `DOCUMENT_COMMENTS`
slot instead.
"""

from __future__ import annotations

import logging
from typing import Any, Mapping

from fastapi import APIRouter, Depends
from webbpulse.events import deserialize_image, register_stream_consumer

from app.common.api.dependencies.repositories import Repositories
from app.common.composition.consumers import CONSUMERS
from app.common.db.dynamo.search_index import DOCUMENT_COMMENTS, comment_doc, comment_terms, issue_terms, legacy_terms
from app.common.stream_deadline import Expiring, capture_deadline, current_deadline, handle_records_until
from app.common.trash_stream import live_view

_log = logging.getLogger(__name__)

_GRANT = CONSUMERS["views-search-consumer"]
"""The tables this consumer's function is granted, which every record is handled within."""


def _text(image: Mapping[str, Any], name: str) -> str:
    """One attribute of a stream image as a string, empty when absent or null."""
    value = image.get(name)
    return str(value).strip() if value is not None else ""


def _identity(new_image: Mapping[str, Any], old_image: Mapping[str, Any]) -> tuple[str, str, str]:
    """The workspace, team and issue a record is about, from either image.

    A REMOVE carries no new image, so the old one is read as the fallback rather
    than the record being skipped: that is exactly the case the projection has to
    clean up after.
    """
    for image in (new_image, old_image):
        workspace_id = _text(image, "workspace_id")
        team_id = _text(image, "team_id")
        issue_id = _text(image, "issue_id")
        if workspace_id and team_id and issue_id:
            return workspace_id, team_id, issue_id
    return "", "", ""


def _move_postings(
    repositories: Repositories,
    workspace_id: str,
    old_team_id: str,
    team_id: str,
    issue_id: str,
    new_image: Mapping[str, Any],
    old_image: Mapping[str, Any],
) -> None:
    """Refile an issue that moved team: every old posting goes, every new term is written under the new team."""
    repositories.search_index.apply(
        workspace_id,
        old_team_id,
        issue_id,
        appeared=set(),
        departed=issue_terms(old_image) | legacy_terms(old_image),
    )
    repositories.search_index.apply(
        workspace_id,
        team_id,
        issue_id,
        appeared=issue_terms(new_image),
        departed=set(),
    )
    for comment in repositories.comments.iter_for_issue(workspace_id, issue_id):
        terms = comment_terms({"body": comment.body})
        doc = comment_doc(comment.comment_id, issue_id)
        repositories.search_index.apply(workspace_id, old_team_id, doc, appeared=set(), departed=terms)
        repositories.search_index.apply(workspace_id, team_id, doc, appeared=terms, departed=set())
    _log.info(
        "Refiled a moved issue in the search projection.",
        extra={"event": "views.search.move", "workspace_id": workspace_id, "issue_id": issue_id},
    )


def _is_comment(new_image: Mapping[str, Any], old_image: Mapping[str, Any]) -> bool:
    """Whether a record comes from the comments table, which alone carries a comment id."""
    return bool(_text(new_image, "comment_id") or _text(old_image, "comment_id"))


def _comment_team(repositories: Repositories, workspace_id: str, issue_id: str, fallback: str) -> str:
    """The team an issue is in now, or the comment row's own team when the issue is gone."""
    issue = repositories.issues.get(workspace_id, issue_id)
    return issue.team_id if issue is not None else fallback


def _handle_comment(
    repositories: Repositories, record: Mapping[str, Any], new_image: Mapping[str, Any], old_image: Mapping[str, Any]
) -> None:
    """Bring one comment's postings in line with its body, a difference like an issue's."""
    image = new_image or old_image
    workspace_id = _text(image, "workspace_id")
    issue_id = _text(image, "issue_id")
    comment_id = _text(image, "comment_id")
    row_team = _text(image, "team_id")
    document_id = _text(image, "document_id")
    if not workspace_id or not issue_id or not comment_id or not (row_team or document_id):
        return
    removed = str(record.get("eventName", "")).upper() == "REMOVE"
    wanted = set() if removed else comment_terms(new_image)
    held = comment_terms(old_image)
    appeared = wanted - held
    departed = held - wanted
    if not appeared and not departed:
        return
    team_id = DOCUMENT_COMMENTS if document_id else _comment_team(repositories, workspace_id, issue_id, row_team)
    repositories.search_index.apply(
        workspace_id, team_id, comment_doc(comment_id, issue_id), appeared=appeared, departed=departed
    )
    _log.info(
        "Updated the comment search projection.",
        extra={
            "event": "views.search.comment",
            "workspace_id": workspace_id,
            "issue_id": issue_id,
            "added": len(appeared),
            "removed": len(departed),
        },
    )


def handle_record(repositories: Repositories, record: Mapping[str, Any]) -> None:
    """Bring one issue's postings in line with what the record says it now holds.

    An issue moving into the trash drops its postings and a restore adds them back.
    Raising puts this record alone into `batchItemFailures`, so a transient failure
    retries the record rather than the whole batch.
    """
    repositories = _GRANT.narrow(repositories)
    seen = live_view(record)
    if seen is None:
        return
    record = seen
    new_image = deserialize_image(record, "NewImage")
    old_image = deserialize_image(record, "OldImage")
    if _is_comment(new_image, old_image):
        _handle_comment(repositories, record, new_image, old_image)
        return

    workspace_id, team_id, issue_id = _identity(new_image, old_image)
    if not workspace_id or not team_id or not issue_id:
        return

    removed = str(record.get("eventName", "")).upper() == "REMOVE"
    wanted = set() if removed else issue_terms(new_image)
    held = issue_terms(old_image)

    old_team_id = _text(old_image, "team_id")
    if not removed and old_team_id and old_team_id != team_id:
        _move_postings(repositories, workspace_id, old_team_id, team_id, issue_id, new_image, old_image)
        return

    appeared = wanted - held
    departed = (held - wanted) | (legacy_terms(old_image) - (set() if removed else legacy_terms(new_image)))
    if not appeared and not departed:
        return

    repositories.search_index.apply(
        workspace_id,
        team_id,
        issue_id,
        appeared=appeared,
        departed=departed,
    )

    _log.info(
        "Updated the search projection.",
        extra={
            "event": "views.search.index",
            "workspace_id": workspace_id,
            "issue_id": issue_id,
            "added": len(appeared),
            "removed": len(departed),
        },
    )


def build_router(repositories: Repositories | None = None) -> APIRouter:
    """The search consumer's router, mounted at the root with no API prefix.

    Unprefixed for the same reason the notify consumer is: the adapter posts to its
    own pass-through path, outside `/api`. The router's dependency captures the
    invocation's deadline, so a batch stops short of the function timeout.
    """
    bundle = repositories if repositories is not None else _GRANT.bundle()
    router = APIRouter(dependencies=[Depends(capture_deadline)])

    def consume(event: Mapping[str, Any]) -> Mapping[str, list[dict[str, str]]]:
        """Handle one batch against this domain's bundle, until the deadline."""
        return handle_batch(bundle, event, current_deadline())

    register_stream_consumer(router, consume, per_record=False, log_event="views.search.batch")
    return router


def handle_batch(
    repositories: Repositories, event: Mapping[str, Any], deadline: Expiring
) -> dict[str, list[dict[str, str]]]:
    """Handle one stream batch record by record, stopping once `deadline` has expired.

    Args:
        repositories: The consumer's repository bundle.
        event: The Lambda event carrying the batch's `Records`.
        deadline: Checked before each record; once expired, every record not yet
            handled is returned for retry rather than started.

    Returns:
        The `ReportBatchItemFailures` envelope naming failed and unstarted records.
    """
    return handle_records_until(
        event, lambda record: handle_record(repositories, record), deadline, log_event="views.search.batch"
    )
