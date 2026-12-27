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
postings go in batched writes, and no posting is read before a write. A batch stops
starting records once the invocation's deadline nears and hands the rest back for
retry, so a slow batch never times out and redoes the records it had finished.

Idempotency needs nothing extra. Writing a term is a put of a row whose whole
content is its key and deleting one tolerates absence, so replaying a record
converges on the same state. Nothing here is incremented.

Postings are filed under the issue's team, so an issue that moved to another
team has every old posting deleted from the old team's partition and its whole
term set written under the new one, rather than a difference. Its comments follow
one at a time, and a move the deadline cuts off is handed back with its place
saved, so the retry finishes it instead of starting over. A comment on a
document has no team, so it is filed under the workspace's `DOCUMENT_COMMENTS`
slot instead.

Projects, initiatives and documents come from the planning table's stream and
are filed under the workspace's `PLANNING` slot, a difference like an issue's.
A document is also posted under its parent's name, read when the document is
written, and a renamed project or initiative refiles that name on each of its
documents, so a query split between a document and its parent's name is still
answered from postings.
"""

from __future__ import annotations

import logging
from typing import Any, Mapping

from fastapi import APIRouter, Depends
from webbpulse.events import deserialize_image, record_id, register_stream_consumer

from app.common.api.dependencies.repositories import Repositories
from app.common.composition.consumers import CONSUMERS
from app.common.db.dynamo.documents import DOCUMENT
from app.common.db.dynamo.planning import INITIATIVE, PROJECT, is_current_project, is_initiative
from app.common.db.dynamo.search_index import (
    DOCUMENT_COMMENTS,
    PLANNING,
    comment_doc,
    comment_terms,
    document_doc,
    document_own_terms,
    initiative_terms,
    issue_terms,
    legacy_terms,
    parent_name_terms,
    project_terms,
)
from app.common.stream_deadline import (
    DeadlineReached,
    Expiring,
    capture_deadline,
    current_deadline,
    handle_records_until,
)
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
    *,
    move_id: str,
    deadline: Expiring | None,
) -> None:
    """Refile an issue that moved team: every old posting goes, every new term is written under the new team.

    Comments are refiled in id order, and the deadline is checked before each. A
    move that runs out of time saves the last comment it finished, and the retry
    of the same record carries on after it.

    Args:
        repositories: The consumer's repository bundle.
        workspace_id: The workspace the issue is in.
        old_team_id: The team the issue left.
        team_id: The team the issue is in now.
        issue_id: The issue that moved.
        new_image: The issue after the move.
        old_image: The issue before the move.
        move_id: The two teams and the stream record's identifier, the same on every
            retry and shared by no other move.
        deadline: The batch's deadline, or `None` to run to the end.

    Raises:
        DeadlineReached: When the deadline expired with comments still to refile.
    """
    index = repositories.search_index
    resume_after = index.move_progress(workspace_id, issue_id, move_id)
    if resume_after is None:
        index.apply(
            workspace_id,
            old_team_id,
            issue_id,
            appeared=set(),
            departed=issue_terms(old_image) | legacy_terms(old_image),
        )
        index.apply(workspace_id, team_id, issue_id, appeared=issue_terms(new_image), departed=set())
    finished = resume_after
    for comment in repositories.comments.iter_for_issue(workspace_id, issue_id):
        if resume_after is not None and comment.comment_id <= resume_after:
            continue
        if deadline is not None and deadline.expired():
            if finished is not None and finished != resume_after:
                index.save_move_progress(workspace_id, issue_id, move_id, finished)
            raise DeadlineReached
        terms = comment_terms({"body": comment.body})
        doc = comment_doc(comment.comment_id, issue_id)
        index.apply(workspace_id, old_team_id, doc, appeared=set(), departed=terms)
        index.apply(workspace_id, team_id, doc, appeared=terms, departed=set())
        finished = comment.comment_id
    if resume_after is not None:
        index.clear_move_progress(workspace_id, issue_id, move_id)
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


def _is_planning(new_image: Mapping[str, Any], old_image: Mapping[str, Any]) -> bool:
    """Whether a record comes from the planning table, which alone keys its rows by `planning_key`."""
    return bool(_text(new_image, "planning_key") or _text(old_image, "planning_key"))


def _named_terms(image: Mapping[str, Any]) -> set[str]:
    """The postings one project or initiative image holds, none for a row that is neither."""
    if not image:
        return set()
    if is_current_project(image):
        return project_terms(_text(image, "name"), _text(image, "description"))
    if is_initiative(image):
        return initiative_terms(_text(image, "name"), _text(image, "description"))
    return set()


def _document_terms(image: Mapping[str, Any]) -> set[str]:
    """The postings of one document image's own text, none when there is no image."""
    if not image:
        return set()
    terms = image.get("terms")
    held = [str(term) for term in terms] if isinstance(terms, (list, set, tuple)) else []
    return document_own_terms(_text(image, "title"), held)


def _parent_name(repositories: Repositories, workspace_id: str, parent_kind: str, parent_id: str) -> str | None:
    """The current name of a document's parent, or `None` when it is gone."""
    if parent_kind == PROJECT:
        project = repositories.planning.get_project(workspace_id, parent_id)
        return project.name if project is not None else None
    if parent_kind == INITIATIVE:
        initiative = repositories.planning.get_initiative(workspace_id, parent_id)
        return initiative.name if initiative is not None else None
    if parent_kind == "team":
        team = repositories.teams.get(workspace_id, parent_id)
        return team.name if team is not None else None
    return None


def _handle_document(
    repositories: Repositories,
    workspace_id: str,
    removed: bool,
    new_image: Mapping[str, Any],
    old_image: Mapping[str, Any],
) -> None:
    """Bring one document's postings in line with its text, and post its parent's current name on it.

    The parent's name is written again on every write, a put of rows already
    there, so a document written while its parent was being renamed converges on
    the new name at its next edit. A removed document drops the name its parent
    holds now; one whose parent is gone keeps those postings, which search turns
    away when the document is no longer there.
    """
    image = new_image or old_image
    document_id = _text(image, "document_id")
    parent_kind = _text(image, "parent_kind")
    parent_id = _text(image, "parent_id")
    if not document_id or not parent_kind or not parent_id:
        return
    wanted = set() if removed else _document_terms(new_image)
    held = _document_terms(old_image)
    name = _parent_name(repositories, workspace_id, parent_kind, parent_id)
    lent = parent_name_terms(name) if name is not None else set()
    appeared = set() if removed else (wanted - held) | lent
    departed = (held - wanted) | (lent if removed else set())
    if not appeared and not departed:
        return
    repositories.search_index.apply(
        workspace_id, PLANNING, document_doc(document_id, parent_kind, parent_id), appeared=appeared, departed=departed
    )


def _refile_parent_name(
    repositories: Repositories, workspace_id: str, parent_kind: str, parent_id: str, old_name: str, new_name: str
) -> None:
    """Move every document of a renamed parent from the old name's postings to the new name's."""
    before = parent_name_terms(old_name)
    after = parent_name_terms(new_name)
    if before == after:
        return
    for document in repositories.documents.list_for_parent(workspace_id, parent_kind, parent_id):
        repositories.search_index.apply(
            workspace_id,
            PLANNING,
            document_doc(document.document_id, parent_kind, parent_id),
            appeared=after - before,
            departed=before - after,
        )


def _handle_planning(
    repositories: Repositories, record: Mapping[str, Any], new_image: Mapping[str, Any], old_image: Mapping[str, Any]
) -> None:
    """Bring one project, initiative or document's postings in line with the record, ignoring other planning rows."""
    image = new_image or old_image
    workspace_id = _text(image, "workspace_id")
    kind = _text(image, "kind")
    if not workspace_id:
        return
    removed = str(record.get("eventName", "")).upper() == "REMOVE"
    if kind == DOCUMENT:
        _handle_document(repositories, workspace_id, removed, new_image, old_image)
        return
    if kind == PROJECT:
        entity_id = _text(image, "project_id")
    elif kind == INITIATIVE:
        entity_id = _text(image, "initiative_id")
    else:
        return
    if not entity_id:
        return
    wanted = set() if removed else _named_terms(new_image)
    held = _named_terms(old_image)
    if wanted != held:
        repositories.search_index.apply(
            workspace_id, PLANNING, entity_id, appeared=wanted - held, departed=held - wanted
        )
    old_name = _text(old_image, "name")
    new_name = _text(new_image, "name")
    if old_image and not removed and old_name != new_name:
        _refile_parent_name(repositories, workspace_id, kind, entity_id, old_name, new_name)
    _log.info(
        "Updated the planning search projection.",
        extra={"event": "views.search.planning", "workspace_id": workspace_id, "kind": kind},
    )


def handle_record(repositories: Repositories, record: Mapping[str, Any], deadline: Expiring | None = None) -> None:
    """Bring one issue's postings in line with what the record says it now holds.

    An issue moving into the trash drops its postings and a restore adds them back.
    Raising puts this record alone into `batchItemFailures`, so a transient failure
    retries the record rather than the whole batch.

    Args:
        repositories: The consumer's repository bundle.
        record: The stream record.
        deadline: Checked between the comments of a team move; `None` never stops one.

    Raises:
        DeadlineReached: When a team move ran out of time and needs a retry to finish.
    """
    repositories = _GRANT.narrow(repositories)
    seen = live_view(record)
    if seen is None:
        return
    record = seen
    new_image = deserialize_image(record, "NewImage")
    old_image = deserialize_image(record, "OldImage")
    if _is_planning(new_image, old_image):
        _handle_planning(repositories, record, new_image, old_image)
        return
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
        _move_postings(
            repositories,
            workspace_id,
            old_team_id,
            team_id,
            issue_id,
            new_image,
            old_image,
            move_id=f"{old_team_id}#{team_id}#{record_id(record)}",
            deadline=deadline,
        )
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
        deadline: Checked before each record and between the comments of a team
            move; once expired, every record not yet finished is returned for retry.

    Returns:
        The `ReportBatchItemFailures` envelope naming failed and unfinished records.
    """
    return handle_records_until(
        event, lambda record: handle_record(repositories, record, deadline), deadline, log_event="views.search.batch"
    )
