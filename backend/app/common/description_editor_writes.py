"""Stamping the caller as the editor of a project's or an initiative's description, on the writes that change it.

The read side, and why a digest of the text rides with the editor, is
`description_editors`.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional, TypeVar

from app.common.api.dependencies.authz import ActorKind, AuthzContext
from app.common.api.dependencies.repositories import Repositories
from app.common.body_versions import body_version
from app.common.db.dynamo.api_keys import is_service_subject
from app.common.db.dynamo.planning import EditorKind, Initiative, Project
from app.common.description_editors import change_source

Described = TypeVar("Described", Project, Initiative)
"""A row whose description carries an editor."""


def editor_kind(repositories: Repositories, context: AuthzContext) -> EditorKind:
    """Whether the caller is an agent rather than a person, the way activity rows classify actors.

    Args:
        repositories: The request's repositories, which read the caller's account.
        context: The caller.

    Returns:
        `app` for a workspace key's principal or an agent account, `user` otherwise.
    """
    if context.actor is ActorKind.SERVICE or is_service_subject(context.user_id):
        return "app"
    user = repositories.users.get(context.user_id)
    return "app" if user is not None and user.is_app else "user"


def stamp_editor(
    repositories: Repositories,
    context: AuthzContext,
    before: Optional[str],
    row: Described,
    now: datetime,
) -> Described:
    """The row with the caller recorded as its description's editor when the text changed.

    Args:
        repositories: The request's repositories.
        context: The caller, who becomes the editor.
        before: The description the row held before this write, `None` for a new row.
        row: The row as it will be stored.
        now: When the edit is made.

    Returns:
        The row unchanged when its description is the text it held, otherwise a
        copy naming the caller, their kind, the client and the text's digest.
    """
    if (row.description or "") == (before or ""):
        return row
    return row.model_copy(
        update={
            "description_updated_by": context.user_id,
            "description_updated_at": now,
            "description_editor_kind": editor_kind(repositories, context),
            "description_updated_source": change_source(context.source),
            "description_digest": body_version(row.description),
        }
    )
