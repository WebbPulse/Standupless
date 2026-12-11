"""Storing one new comment on an issue, with everything a new comment carries.

Split from `comment_writes` so agent sessions can post their agent's replies into
a thread without importing the agent session triggers that `comment_writes` runs,
which import agent sessions in turn.
"""

from __future__ import annotations

from typing import Optional

from fastapi import HTTPException, status
from webbpulse.dynamodb import ConditionFailed

from app.common.api.dependencies.authz import AuthzContext
from app.common.api.dependencies.repositories import Repositories
from app.common.db.dynamo.comments import Comment, CommentAnchor, build_comment
from app.common.issue_mentions import record_issue_mentions
from app.common.issue_rules import load_visible_issue, not_found, require_team_member, unprocessable
from app.common.mentions import mentioned_user_ids
from app.common.thread_resolution import reopen_on_reply
from app.common.triage_wake import wake_on_activity


def conflict(message: str) -> HTTPException:
    """A 409 carrying the product's error envelope."""
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={"error_code": "CONFLICT", "message": message},
    )


def post_comment(
    repositories: Repositories,
    context: AuthzContext,
    issue_id: str,
    body: str,
    *,
    parent_comment_id: Optional[str] = None,
    attachment_ids: Optional[list[str]] = None,
    anchor: Optional[CommentAnchor] = None,
) -> Comment:
    """Add a comment to an issue, extracting its mentions on the way in, without reacting to it as a prompt.

    Agent sessions post their agent's replies through this directly, so an agent's
    own words never come back to it as a prompt; everything else goes through
    `comment_writes.create_comment`, which adds that reaction.

    A reply may only hang off a root comment: nesting past one level is a 409
    rather than a silent reparent, because the contract makes `reply_count` a count
    of direct replies and a deeper thread would make it a tree walk.

    The inbox rows the mentions produce are written by the `views` notify consumer
    off this table's stream, so the request path does no notification work. The
    author and everyone mentioned are subscribed to the issue here, which is what
    makes the next comment on it reach them. Every issue the body names by key
    gets a "mentioned in" backlink.

    Every named attachment must already be on this issue. The lookup is keyed by
    the issue's own partition, so an id from another issue or workspace is refused
    the same way as one that never existed.

    A reply to a resolved thread reopens it, so new discussion is never hidden
    under a collapsed thread.

    A comment from anyone but the person who snoozed the issue in triage ends the
    snooze, so new activity brings it back to the inbox.

    `anchor` pins a new thread to a passage of the description. A reply belongs to
    its root's passage, so one carrying its own anchor is a 422.
    """
    if anchor is not None and parent_comment_id:
        raise unprocessable("A reply cannot be pinned to a passage")
    issue = load_visible_issue(repositories, context, issue_id)
    require_team_member(repositories, context, issue.team_id)

    parent: Optional[Comment] = None
    if parent_comment_id:
        parent = repositories.comments.get(context.workspace_id, issue_id, parent_comment_id)
        if parent is None:
            raise not_found()
        if parent.parent_comment_id:
            raise conflict("Replies are one level deep")

    attachments = list(attachment_ids or [])
    if attachments:
        held = repositories.attachments.get_many(context.workspace_id, issue_id, attachments)
        if any(attachment_id not in held for attachment_id in attachments):
            raise unprocessable("Every attachment must belong to this issue")

    mentions = mentioned_user_ids(repositories, context.workspace_id, body)
    comment = build_comment(
        context.workspace_id,
        issue_id,
        issue.team_id,
        context.user_id,
        body,
        parent_comment_id=parent_comment_id,
        mentions=mentions,
        attachment_ids=attachments,
        source=context.source,
        anchor=anchor,
    )
    try:
        created = repositories.comments.create(comment)
    except ConditionFailed as exc:
        raise conflict("That comment already exists") from exc

    if parent is not None:
        reopen_on_reply(repositories, parent, context.user_id, source=context.source)
    wake_on_activity(repositories, issue, context.user_id)

    subscriptions = repositories.subscriptions
    subscriptions.subscribe(context.workspace_id, issue_id, issue.team_id, context.user_id, "commenter")
    subscriptions.subscribe_many(context.workspace_id, issue_id, issue.team_id, mentions, "mentioned")
    record_issue_mentions(repositories, context, issue, None, body, place="comment", comment_id=created.comment_id)
    return created
