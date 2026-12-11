"""Who last wrote a project's or an initiative's description, and whether a person or an agent did.

A client that reads instructions out of a description, such as an agent's
standing directive, trusts them only when a human member wrote them last, so
the reads answer the editor, their kind and the client the edit came through.

The editor is stamped on the row with a digest of the text they left. Any write
that changes the text without stamping a new editor, such as an importer's
re-run, leaves the digest behind, so the read answers no editor at all rather
than naming someone for words they did not write. A row written before the
editor was recorded has no digest and reads the same way: an unknown author.
The write side, which stamps the editor, is `description_editor_writes`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Optional, Protocol

from app.common.body_versions import body_version
from app.common.change_source import ChangeSource
from app.common.db.dynamo.planning import EditorKind, Initiative, Project

_SOURCES: dict[str, ChangeSource] = {
    "web": "web",
    "mcp": "mcp",
    "cli": "cli",
    "api": "api",
    "github": "github",
    "system": "system",
    "email": "email",
    "slack": "slack",
}
"""Every change source by its stored name, so a free string narrows to a known one."""


@dataclass(frozen=True)
class DescriptionEditor:
    """The last recorded edit of a description, true of the text the row holds now.

    Attributes:
        user_id: Who wrote the text.
        kind: Whether that account is a person's or an agent's.
        edited_at: When they wrote it.
        source: The client the edit came through, when it was recorded.
    """

    user_id: str
    kind: EditorKind
    edited_at: datetime
    source: Optional[ChangeSource]


def change_source(value: Optional[str]) -> Optional[ChangeSource]:
    """A stored or request source narrowed to a known change source.

    Args:
        value: The source as a free string, or `None`.

    Returns:
        The matching change source, or `None` for a missing or unknown one.
    """
    return _SOURCES.get(value) if value else None


def description_editor(row: Project | Initiative) -> Optional[DescriptionEditor]:
    """The recorded editor of the row's description, when the record is of the text it holds now.

    Args:
        row: A stored project or initiative.

    Returns:
        The editor, or `None` when no edit was recorded or the text changed since
        without one, which a client treats as an unknown author.
    """
    if (
        row.description_updated_by is None
        or row.description_updated_at is None
        or row.description_editor_kind is None
        or row.description_digest != body_version(row.description)
    ):
        return None
    return DescriptionEditor(
        user_id=row.description_updated_by,
        kind=row.description_editor_kind,
        edited_at=row.description_updated_at,
        source=row.description_updated_source,
    )


class EditedDescriptionRead(Protocol):
    """A project or initiative read carrying who last wrote its description."""

    description_updated_by: Optional[str]
    description_updated_at: Optional[datetime]
    description_updated_by_kind: Optional[EditorKind]
    description_updated_source: Optional[ChangeSource]


def description_editor_json(read: EditedDescriptionRead) -> dict[str, Optional[str]]:
    """The description's editor fields of one read, as the MCP tools answer them.

    Args:
        read: A project or initiative read.

    Returns:
        The four `description_updated_*` fields, the time in ISO form, each null
        when no edit of the current text was recorded.
    """
    return {
        "description_updated_by": read.description_updated_by,
        "description_updated_at": read.description_updated_at.isoformat() if read.description_updated_at else None,
        "description_updated_by_kind": read.description_updated_by_kind,
        "description_updated_source": read.description_updated_source,
    }
