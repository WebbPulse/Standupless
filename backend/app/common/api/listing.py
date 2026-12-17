"""The total a list response carries beside its page, in the shape the shared listing envelope settles.

Every list answers `total` and `total_is_lower_bound` on its first page: an
exact total with the flag clear, a floor with it set, which a client shows as
"N+", or no total at all when the read cannot say. Later pages leave `total`
null, because the client already holds it. This is the field pair
`webbpulse.listing.PagedResponse` (PLAT-743) carries, kept here behind
`ListTotalFields` and `ListTotal` until that release lands, so moving to it
changes one import.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from pydantic import BaseModel, Field


@dataclass(frozen=True)
class ListTotal:
    """How many items a whole list holds, as far as the read can tell.

    Attributes:
        total: The count, or `None` when the read cannot say.
        lower_bound: Whether `total` is a floor rather than the exact count.
    """

    total: Optional[int]
    lower_bound: bool = False


UNKNOWN_TOTAL = ListTotal(total=None, lower_bound=False)
"""The total of a page that does not carry one, such as any page after the first."""


def page_total(loaded: int, has_more: bool) -> ListTotal:
    """The total one first page can vouch for on its own: exact when it is the last page, a floor otherwise.

    Args:
        loaded: How many items the page holds.
        has_more: Whether a cursor to a further page came with it.

    Returns:
        The page's size, flagged as a floor while more pages follow.
    """
    return ListTotal(total=loaded, lower_bound=has_more)


class ListTotalFields(BaseModel):
    """The two total fields a list response carries beside its page."""

    total: Optional[int] = Field(
        default=None,
        description="How many items the whole list holds, on the first page only; null when unknown.",
    )
    total_is_lower_bound: bool = Field(
        default=False,
        description='Whether `total` is a floor, shown as "N+", rather than the exact count.',
    )

    def with_total(self, counted: ListTotal) -> None:
        """Set both fields from one `ListTotal`.

        Args:
            counted: The total to carry.
        """
        self.total = counted.total
        self.total_is_lower_bound = counted.lower_bound and counted.total is not None
