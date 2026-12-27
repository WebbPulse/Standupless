"""Reading whole numbers out of untrusted text with a limit on their length."""

from __future__ import annotations

import pytest

from app.common.bounded_digits import ID_DIGITS, bounded_int


@pytest.mark.parametrize(
    ("text", "expected"),
    [("0", 0), ("007", 7), ("9" * ID_DIGITS, int("9" * ID_DIGITS)), (str(2**63 - 1), 2**63 - 1)],
)
def test_a_run_of_digits_within_the_limit_is_its_number(text: str, expected: int) -> None:
    """Leading zeros and the largest 64-bit id are read."""
    assert bounded_int(text, ID_DIGITS) == expected


@pytest.mark.parametrize("text", ["", " 1", "-1", "1.0", "x", "²", "1" * (ID_DIGITS + 1), "1" * 4301])
def test_anything_else_is_none_rather_than_an_error(text: str) -> None:
    """Text that is not digits, digits `int` cannot read, and an oversized run all answer `None`."""
    assert bounded_int(text, ID_DIGITS) is None
