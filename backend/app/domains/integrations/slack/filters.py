"""Which Slack events are worth claiming, decided from the event alone.

The Events API receiver asks these before it claims or queues anything, so the
stream of ordinary channel messages the bot sees costs no write. They read only
the event, so this module imports nothing but the standard library and the
lightweight Slack ingress can use them before the application is built.
"""

from __future__ import annotations

from typing import Any, Mapping

THREAD_REPLY_SUBTYPES = frozenset({"", "thread_broadcast", "file_share"})
"""Message subtypes a person writes; joins, edits, deletes and app posts are left alone."""

TOP_LEVEL_SUBTYPES = frozenset({"", "file_share"})
"""Message subtypes a person writes as a new message; joins, edits, deletes and broadcasts are left alone."""


def _from_bot(event: Mapping[str, Any]) -> bool:
    """Whether a bot or an app posted the message.

    Args:
        event: The `message` event.

    Returns:
        True when the event carries any bot or app marker.
    """
    return bool(event.get("bot_id") or event.get("bot_profile") or event.get("app_id"))


def thread_reply_wanted(event: Mapping[str, Any]) -> bool:
    """Whether a `message` event is a person's reply in a thread, the only kind that crosses.

    Args:
        event: The event from the Events API envelope.

    Returns:
        True for a person's reply inside an existing thread.
    """
    if event.get("type") != "message":
        return False
    if str(event.get("subtype") or "") not in THREAD_REPLY_SUBTYPES:
        return False
    if _from_bot(event):
        return False
    thread_ts = str(event.get("thread_ts") or "")
    ts = str(event.get("ts") or "")
    return bool(thread_ts) and bool(ts) and thread_ts != ts and bool(event.get("user"))


def message_wanted(event: Mapping[str, Any]) -> bool:
    """Whether a `message` event is a person's new top-level message in a channel.

    Thread replies, edits, deletes, joins and other subtypes, bot and app posts
    and direct messages are all left alone.

    Args:
        event: The event from the Events API envelope.

    Returns:
        True for a person's new top-level message in a public or private channel.
    """
    if event.get("type") != "message":
        return False
    if str(event.get("subtype") or "") not in TOP_LEVEL_SUBTYPES:
        return False
    if _from_bot(event):
        return False
    if event.get("hidden"):
        return False
    channel_id = str(event.get("channel") or "")
    if not channel_id.startswith(("C", "G")) or event.get("channel_type") == "im":
        return False
    ts = str(event.get("ts") or "")
    thread_ts = str(event.get("thread_ts") or "")
    if not ts or (thread_ts and thread_ts != ts):
        return False
    return bool(event.get("user"))


def reaction_wanted(event: Mapping[str, Any]) -> bool:
    """Whether a `reaction_added` event is on a message at all.

    Args:
        event: The event from the Events API envelope.

    Returns:
        True when the reaction names an emoji on a message with a channel and timestamp.
    """
    item = event.get("item") or {}
    if not isinstance(item, Mapping) or item.get("type") != "message":
        return False
    return bool(item.get("channel")) and bool(item.get("ts")) and bool(event.get("reaction"))


def event_wanted(event: Any) -> bool:
    """Whether an `event_callback`'s event could lead to any work at all.

    A `message` is wanted only as a thread reply or a new top-level message, and a
    `reaction_added` only on a message. Every other event type is wanted, since its
    handler decides for itself.

    Args:
        event: The envelope's `event` value, which Slack sends as an object.

    Returns:
        False when the event can be acknowledged without claiming or queuing it.
    """
    if not isinstance(event, Mapping):
        return True
    kind = event.get("type")
    if kind == "message":
        return thread_reply_wanted(event) or message_wanted(event)
    if kind == "reaction_added":
        return reaction_wanted(event)
    return True
