"""The four notification emails a written inbox row goes out as.

What these hold is the part a reader sees: the subject is the issue key and title,
the body names the actor and links into the SPA, and a title carrying markup
cannot escape the HTML part.
"""

from __future__ import annotations

import time

import pytest

from app.common.core.config import settings
from app.domains.views.email import (
    CALLOUT_BLOCK,
    EXCERPT_LIMIT,
    EXCERPT_SOURCE_LIMIT,
    MARKDOWN_IMAGE,
    QUOTE_PREFIX,
    excerpt,
    issue_url,
    render_notification,
)

KINDS = ("assigned", "mentioned", "commented", "status_changed")


def render(**overrides: object) -> object:
    """One rendered notification, with sensible defaults for what a test ignores."""
    values: "dict[str, object]" = {
        "kind": "assigned",
        "to": "member@example.com",
        "actor_name": "Olive Owner",
        "issue_key": "ABC-123",
        "issue_title": "The bug",
        "workspace_slug": "acme",
    }
    values.update(overrides)
    return render_notification(**values)  # type: ignore[arg-type]


@pytest.mark.parametrize("kind", KINDS)
def test_every_kind_renders_both_parts(kind: str) -> None:
    """All four kinds mail, because all four write an inbox row."""
    message = render(kind=kind)
    assert message.subject == "[ABC-123] The bug"
    assert message.text.strip()
    assert message.html.strip().startswith("<!doctype html>")
    assert message.tags == {"purpose": "notification", "kind": kind}


@pytest.mark.parametrize(
    ("kind", "phrase"),
    [
        ("assigned", "assigned this issue to you"),
        ("mentioned", "mentioned you in a comment"),
        ("commented", "commented on this issue"),
        ("status_changed", "changed the status"),
    ],
)
def test_each_kind_says_what_happened(kind: str, phrase: str) -> None:
    """The headline is the whole reason four templates exist rather than one."""
    message = render(kind=kind)
    assert phrase in message.text
    assert phrase in message.html
    assert "Olive Owner" in message.text


def test_the_body_links_into_the_frontend() -> None:
    """The link is built from the setting, never from a request host."""
    message = render()
    expected = f"{settings.frontend_base_url}/w/acme/issues/ABC-123"
    assert expected in message.text
    assert expected in message.html


def test_a_missing_slug_still_gives_a_working_link() -> None:
    """A workspace that cannot be read is a link problem, not a reason to withhold."""
    assert issue_url("", "ABC-1") == f"{settings.frontend_base_url}/workspaces"


def test_a_comment_excerpt_is_carried() -> None:
    """A comment notification that showed no comment would say nothing useful."""
    message = render(kind="commented", comment_excerpt="Looks wrong to me")
    assert "Looks wrong to me" in message.text
    assert "Looks wrong to me" in message.html


def test_an_issue_notification_carries_no_empty_quote() -> None:
    """An assignment has no comment, so the excerpt block is absent rather than blank."""
    assert 'class="wp-rule-fill wp-gmail-keep"' not in render(kind="assigned").html
    assert 'class="wp-rule-fill wp-gmail-keep"' in render(kind="commented", comment_excerpt="Looks wrong to me").html


def test_a_long_comment_is_cut() -> None:
    """A pasted stack trace must not become the message."""
    trimmed = excerpt("x" * (EXCERPT_LIMIT + 50))
    assert len(trimmed) == EXCERPT_LIMIT + 3
    assert trimmed.endswith("...")


def test_a_callout_reads_as_its_kind_and_text() -> None:
    """The stored alert marker is editor syntax, so a reader sees the callout's kind."""
    assert excerpt("> [!WARNING]\n> Deploys pause\n>\n> at noon.\n\nThanks") == (
        "Warning: Deploys pause at noon. Thanks"
    )
    assert excerpt("> [!caution] Hot") == "Danger: Hot"
    assert excerpt("> [!NOTE]") == "Note"
    assert excerpt("> plain quote") == "> plain quote"


def test_markup_in_a_title_cannot_escape_the_html_part() -> None:
    """The title is user input, so the one escape in the renderer is what holds."""
    message = render(issue_title="<script>alert(1)</script>")
    assert "<script>" not in message.html
    assert "&lt;script&gt;" in message.html


def test_markup_in_a_comment_cannot_escape_the_html_part() -> None:
    """A comment body is markdown from a person, so it is escaped the same way."""
    message = render(kind="commented", comment_excerpt="<img onerror=x>")
    assert "<img onerror" not in message.html
    assert "&lt;img onerror=x&gt;" in message.html


def test_a_nameless_actor_still_reads_as_a_sentence() -> None:
    """A user row that is gone leaves no name, and the mail still has to make sense."""
    assert "Someone assigned this issue to you." in render(actor_name="").text


def test_no_em_dashes_anywhere() -> None:
    """House style, held here rather than in review."""
    for kind in KINDS:
        message = render(kind=kind, comment_excerpt="a comment")
        assert "—" not in message.text
        assert "—" not in message.html
        assert "—" not in message.subject


def test_an_embedded_image_reads_as_a_label() -> None:
    """The content URL needs a token an email cannot carry, so embeds become labels."""
    body = "See ![shot.png](/api/workspaces/w/attachments/a/content?issue_id=i) and ![](/x?media=video) here"
    assert excerpt(body) == "See [Image: shot.png] and [Video] here"


@pytest.mark.parametrize(
    ("body", "shown"),
    [
        ('![a](/x "A title")', "[Image: a]"),
        ("![a](/x_(1).png)", "[Image: a]"),
        ("![a [draft](/x)", "[Image: a [draft]"),
        ("![one](/1)![two](/2)", "[Image: one][Image: two]"),
        ("![ left open ![b](/x)", "![ left open [Image: b]"),
        ("![a]() and ![b", "![a]() and ![b"),
    ],
)
def test_image_markdown_becomes_its_label(body: str, shown: str) -> None:
    """Titles, brackets and parentheses are part of an embed, and an unfinished one stays as typed."""
    assert excerpt(body) == shown


def test_an_embed_the_source_cut_falls_inside_still_reads_as_a_label() -> None:
    """An inline image longer than the source limit never shows its address."""
    assert excerpt(f"See ![shot](data:image/png;base64,{'A' * EXCERPT_SOURCE_LIMIT})") == "See [Image: shot]..."


def test_text_past_the_source_limit_is_marked_as_cut() -> None:
    """A body whose opening collapses to little still says there was more."""
    assert excerpt("Hi" + " " * EXCERPT_SOURCE_LIMIT + "there") == "Hi..."


NEAR_MISSES = [
    "![](",
    "![",
    "![a](b",
    "![a](b ",
    '![a](b "',
    '![a](b "c" ',
    "![a](b(",
    "![a](b(c)",
    "<![CDATA[",
    "> [!NOTE]\n",
    "> [!NOTE",
    ">",
    " ",
]
"""Openings that never finish, each of which a pattern could rescan the rest of the body from."""


def _fill(unit: str, length: int) -> str:
    """`unit` repeated to exactly `length` characters."""
    return (unit * (length // len(unit) + 1))[:length]


@pytest.mark.parametrize("unit", NEAR_MISSES)
def test_the_longest_comment_is_excerpted_quickly(unit: str) -> None:
    """One comment at the size limit cannot hold up the consumer every workspace shares."""
    body = _fill(unit, 65_536)
    started = time.perf_counter()
    excerpt(body)
    assert time.perf_counter() - started < 0.5


def _pattern_seconds(body: str) -> float:
    """The least CPU time of ten runs of every excerpt pattern over the whole of `body`.

    Args:
        body: The text to run the patterns over.

    Returns:
        Seconds of this thread's CPU time, so time spent descheduled is left out.
    """
    best = float("inf")
    for _ in range(10):
        started = time.thread_time()
        for pattern in (MARKDOWN_IMAGE, CALLOUT_BLOCK, QUOTE_PREFIX):
            pattern.sub("", body)
        best = min(best, time.thread_time() - started)
        if best > 0.5:
            break
    return best


@pytest.mark.parametrize("unit", NEAR_MISSES)
def test_the_excerpt_patterns_grow_linearly(unit: str) -> None:
    """The patterns are linear by themselves: 16 times the text costs far less than 256 times as much."""
    short = _pattern_seconds(_fill(unit, 4_096))
    long = _pattern_seconds(_fill(unit, 65_536))
    ratio = long / max(short, 0.0001)

    assert long < 0.5 and ratio < 64, f"{long:.4f}s at 64 KB, {ratio:.1f}x the time at 4 KB"
