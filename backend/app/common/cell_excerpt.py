"""The short form of an imported value that a row problem quotes.

A cell can be as large as the CSV reader accepts, and its row problem is stored
with the import job and shown to the reader, so a message quotes only a prefix.
"""

from __future__ import annotations

CELL_EXCERPT_LIMIT = 80
"""The most characters of a cell a row problem quotes, before the ellipsis."""

CELL_SOURCE_LIMIT = 1024
"""The most characters of a cell read to build its excerpt."""


def cell_excerpt(value: str) -> str:
    """One cell cut to `CELL_EXCERPT_LIMIT`, with an ellipsis when it was cut.

    Whitespace runs read as one space, as they do in the email excerpt, and only
    the first `CELL_SOURCE_LIMIT` characters are read.

    Args:
        value: The cell to quote, of any length.

    Returns:
        The whole cell on one line when it is short, else its start and an ellipsis.
    """
    collapsed = " ".join(value[:CELL_SOURCE_LIMIT].split())
    if len(collapsed) <= CELL_EXCERPT_LIMIT and len(value) <= CELL_SOURCE_LIMIT:
        return collapsed
    return collapsed[:CELL_EXCERPT_LIMIT].rstrip() + "..."
