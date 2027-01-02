"""Jira's document format as Markdown: code that holds fences of its own."""

from __future__ import annotations

import pytest

from app.domains.integrations.jira_adf import to_markdown


@pytest.mark.parametrize("ticks", [3, 4, 5])
def test_code_holding_a_fence_stays_in_one_block(ticks: int) -> None:
    """The fence written around the code is longer than the one inside it."""
    inner = "`" * ticks
    code = f"{inner}\nx\n{inner}"
    document = {
        "type": "doc",
        "content": [
            {"type": "codeBlock", "attrs": {"language": "md"}, "content": [{"type": "text", "text": code}]},
            {"type": "paragraph", "content": [{"type": "text", "text": "after"}]},
        ],
    }
    fence = "`" * (ticks + 1)
    assert to_markdown(document) == f"{fence}md\n{code}\n{fence}\n\nafter"
