"""Targeted text replacements applied to a stored body, so a small fix need not resend the whole text.

An issue description, a document body and a comment all take the same `edits`
list: each edit names an `old_text` that must occur exactly once in the body as
it stands when that edit runs, and the `new_text` that replaces it. The edits
run in order and all or none land, so the caller's save is one write, one
version and one notification, as a full-body save would be.

The save is guarded on the body the edits were applied to. A `base_body_version`
the caller sends must match it, and the write that follows is conditioned on it,
so a teammate's edit landing in between is refused rather than overwritten.
"""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from app.common.body_versions import body_changed, body_version, is_stale
from app.common.issue_rules import unprocessable


class TextEdit(BaseModel):
    """One replacement: the text to find, exactly once, and what to put in its place."""

    model_config = ConfigDict(extra="forbid")

    old_text: str = Field(min_length=1, description="Text that occurs exactly once in the body")
    new_text: str = Field(description="The text to put in its place; empty deletes old_text")


TEXT_EDITS = TypeAdapter(list[TextEdit])
"""Validates an untrusted `edits` argument into the edits it names."""


def apply_text_edits(body: str, edits: list[TextEdit]) -> str:
    """Apply each edit in order to the body as the edits before it left it.

    Args:
        body: The stored body the edits are written against.
        edits: The replacements, applied in order.

    Returns:
        The body with every edit applied.

    Raises:
        HTTPException: A 422 when the list is empty, or naming the first edit whose
            `old_text` occurs other than exactly once and how many times it does.
    """
    if not edits:
        raise unprocessable("edits must name at least one replacement")
    text = body
    for index, edit in enumerate(edits):
        matches = text.count(edit.old_text)
        if matches != 1:
            raise unprocessable(
                f"edits[{index}].old_text occurs {matches} times in the body as it stands at that edit; "
                "it must occur exactly once. Nothing was written"
            )
        text = text.replace(edit.old_text, edit.new_text, 1)
    return text


def edited_body(current: Optional[str], edits: list[TextEdit], base: Optional[str]) -> tuple[str, str]:
    """The body a save of `edits` writes and the version that save must be guarded on.

    Args:
        current: The body as stored now.
        edits: The replacements to apply to it.
        base: The `base_body_version` the caller sent, if any.

    Returns:
        The new body, and the version of `current` to send as the save's
        `base_body_version`.

    Raises:
        HTTPException: The stale-save 409 with the current body when `base` no
            longer matches it, or the 422 `apply_text_edits` raises.
    """
    stored = current or ""
    if is_stale(base, stored):
        raise body_changed(stored)
    return apply_text_edits(stored, edits), body_version(stored)
