"""Comment list, create, edit and delete, shared by the comment routes and the MCP tools.

Held in `common` because the integrations image may not import another domain's
code, and a comment an agent adds must carry the same mentions, reply depth,
subscriptions and issue backlinks as one a person adds, or the inbox would treat
the two differently.
"""

from __future__ import annotations

from typing import Literal, Optional, get_args

from webbpulse.dynamodb import encode_start_key

from app.common import discussion_rules
from app.common.agent_session_triggers import on_comment_created, on_comment_edited
from app.common.api.dependencies.authz import AuthzContext
from app.common.api.dependencies.repositories import Repositories
from app.common.api.pagination import resume_key
from app.common.comment_posting import conflict, post_comment
from app.common.core.constants import ISSUE_BODY_MAX_BYTES
from app.common.db.dynamo.comments import Comment, CommentAnchor, as_comment
from app.common.issue_mentions import record_issue_mentions
from app.common.issue_rules import load_visible_issue, not_found, unprocessable
from app.common.mentions import mentioned_user_ids

CommentOrder = Literal["oldest", "newest"]

COMMENT_ORDERS: tuple[str, ...] = get_args(CommentOrder)
"""The orders a thread can be read in, oldest first being the default."""


def thread_scope(workspace_id: str, parent_id: str, order: CommentOrder) -> str:
    """The cursor scope of one thread read in one order.

    A newest-first cursor carries its own scope, so a cursor from one order cannot
    resume a read in the other and skip or repeat comments.

    Args:
        workspace_id: The workspace the thread lives in.
        parent_id: The issue or document the thread hangs off.
        order: The order the thread is read in.

    Returns:
        The scope the thread's cursors are signed with.
    """
    scope = f"comments:{workspace_id}:{parent_id}"
    return scope if order == "oldest" else f"{scope}:newest"


__all__ = [
    "COMMENT_ORDERS",
    "CommentOrder",
    "comment_page",
    "conflict",
    "create_comment",
    "delete_comment",
    "edit_comment",
    "load_comment",
    "thread_scope",
    "update_comment",
]


def comment_page(
    repositories: Repositories,
    context: AuthzContext,
    issue_id: str,
    *,
    cursor: Optional[str],
    limit: int,
    order: CommentOrder = "oldest",
) -> tuple[list[Comment], Optional[str]]:
    """One page of a visible issue's thread, and the cursor to the next.

    Args:
        repositories: The request's repository bundle.
        context: The caller.
        issue_id: The issue whose thread is read.
        cursor: Where the previous page of the same order stopped.
        limit: The most comments to answer.
        order: `oldest` first, the default, or `newest` first.

    Returns:
        The page's comments in the order asked, and the next cursor or `None`.
    """
    load_visible_issue(repositories, context, issue_id)
    scope = thread_scope(context.workspace_id, issue_id, order)
    page = repositories.comments.list_for_issue(
        context.workspace_id,
        issue_id,
        limit=limit,
        start_key=resume_key(cursor, scope),
        newest_first=order == "newest",
    )
    return [as_comment(item) for item in page.items], encode_start_key(page.last_evaluated_key, scope=scope)


def create_comment(
    repositories: Repositories,
    context: AuthzContext,
    issue_id: str,
    body: str,
    *,
    parent_comment_id: Optional[str] = None,
    attachment_ids: Optional[list[str]] = None,
    anchor: Optional[CommentAnchor] = None,
) -> Comment:
    """Add a comment to an issue as `post_comment` does, then let any agent it reaches react.

    A person's comment that mentions an agent opens a session for it, and a
    person's reply in a session's thread prompts that session.
    """
    created = post_comment(
        repositories,
        context,
        issue_id,
        body,
        parent_comment_id=parent_comment_id,
        attachment_ids=attachment_ids,
        anchor=anchor,
    )
    on_comment_created(repositories, context, created)
    return created


def edit_comment(repositories: Repositories, context: AuthzContext, comment: Comment, body: str) -> Comment:
    """Rewrite one comment's body, re-extracting its mentions, and answer the stored comment.

    Only what the edit adds is news: the people it newly mentions are subscribed,
    and the notify consumer pings them alone off the stream record, while the
    issues it newly names get a backlink, and an agent it newly mentions gets a
    session. Someone already mentioned is not subscribed again, so an edit never
    undoes their unsubscribing.
    """
    mentions = mentioned_user_ids(repositories, context.workspace_id, body)
    updated = repositories.comments.edit(context.workspace_id, comment.issue_id, comment.comment_id, body, mentions)
    if updated is None:
        raise not_found()

    added = [user_id for user_id in mentions if user_id not in comment.mentions]
    repositories.subscriptions.subscribe_many(
        context.workspace_id, comment.issue_id, comment.team_id, added, "mentioned"
    )
    issue = repositories.issues.get(context.workspace_id, comment.issue_id)
    if issue is not None:
        record_issue_mentions(
            repositories, context, issue, comment.body, body, place="comment", comment_id=comment.comment_id
        )
    on_comment_edited(repositories, context, comment, updated)
    return updated


def load_comment(repositories: Repositories, context: AuthzContext, issue_id: str, comment_id: str) -> Comment:
    """One comment of a visible issue, or a 404.

    The issue is loaded first, so a comment on an issue the caller cannot see is
    the same 404 as one that never existed and the comment id itself leaks nothing.
    """
    discussion_rules.load_visible_issue(repositories, context, issue_id)
    comment = repositories.comments.get(context.workspace_id, issue_id, comment_id)
    if comment is None:
        raise discussion_rules.not_found()
    return comment


def update_comment(
    repositories: Repositories, context: AuthzContext, issue_id: str, comment_id: str, body: str
) -> Comment:
    """Rewrite one's own comment on an issue, or a 404 or 403, answering the stored comment.

    The author alone, not a team admin: rewriting someone else's words is a
    different act from removing them, and only the second has a moderation case.
    """
    if not body.strip():
        raise unprocessable("body must not be empty")
    if len(body.encode("utf-8")) > ISSUE_BODY_MAX_BYTES:
        raise unprocessable(f"body must be at most {ISSUE_BODY_MAX_BYTES} bytes")
    comment = load_comment(repositories, context, issue_id, comment_id)
    if not discussion_rules.may_edit_comment(context, comment):
        raise discussion_rules.forbidden()
    return edit_comment(repositories, context, comment, body)


def delete_comment(repositories: Repositories, context: AuthzContext, issue_id: str, comment_id: str) -> None:
    """Remove one comment on an issue, reparenting its replies and dropping its reactions.

    The author or an admin of the issue's current team. The replies are
    reparented to the thread root rather than deleted with it, so removing a
    comment never takes someone else's words with it, and the reactions go because
    nothing but this comment's id names their partition.
    """
    issue = discussion_rules.load_visible_issue(repositories, context, issue_id)
    comment = load_comment(repositories, context, issue_id, comment_id)
    if not discussion_rules.may_delete_comment(repositories, context, comment, issue.team_id):
        raise discussion_rules.forbidden()

    for reply in repositories.comments.iter_for_issue(context.workspace_id, issue_id):
        if reply.parent_comment_id == comment_id:
            repositories.comments.clear_parent(context.workspace_id, issue_id, reply.comment_id)

    repositories.reactions.delete_for_target(context.workspace_id, comment_id)
    repositories.comments.delete(context.workspace_id, issue_id, comment_id)
