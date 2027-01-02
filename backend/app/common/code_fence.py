"""The fence around a Markdown code block, long enough that the code cannot close it."""

from __future__ import annotations

import re

_RUN = re.compile(r"`+")


def code_fence(code: str) -> str:
    """The backticks to write above and below some code.

    Args:
        code: The text of the block.

    Returns:
        One backtick more than the longest run in the code, and never fewer than three.
    """
    longest = max((len(run) for run in _RUN.findall(code)), default=0)
    return "`" * max(3, longest + 1)
