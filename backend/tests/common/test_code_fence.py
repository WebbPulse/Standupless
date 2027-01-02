"""The fence around a code block is always longer than any run of backticks inside it."""

from __future__ import annotations

import pytest

from app.common.code_fence import code_fence


@pytest.mark.parametrize(
    ("code", "length"),
    [("", 3), ("x", 3), ("a `b` c", 3), ("``", 3), ("```", 4), ("````\nx\n```", 5), ("a ````` b", 6), ("~~~~", 3)],
)
def test_the_fence_outruns_the_code(code: str, length: int) -> None:
    """Three backticks unless the code holds as many, then one more than its longest run."""
    assert code_fence(code) == "`" * length
