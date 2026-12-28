"""Reading a whole number out of untrusted text without trusting its length.

`int()` raises on more than 4300 digits, and DynamoDB cannot store a number of 39
or more, so text from a webhook, a header, a cursor or a form is read here with
the most digits its field can hold. Issue keys and pull request citations use
`KEY_NUMBER` in `issue_key_search`, which also refuses a leading zero.
"""

from __future__ import annotations

ID_DIGITS = 19
"""The most digits an id from another service has: enough for any signed 64-bit integer."""


def bounded_int(text: str, max_digits: int) -> int | None:
    """A run of decimal digits as an integer, or `None` when it is not one of a readable length.

    Args:
        text: The text to read, which must be digits and nothing else.
        max_digits: The most digits accepted, leading zeros included.

    Returns:
        The number, or `None` for empty text, anything but decimal digits, or too many of them.
    """
    if len(text) > max_digits or not text.isdecimal():
        return None
    return int(text)
