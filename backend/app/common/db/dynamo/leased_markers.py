"""Work markers a scheduled run claims for a while, and deletes only once the work is done.

A marker names one piece of pending work, such as a window of notifications to
mail. Deleting it before the work would lose the work when Lambda kills the run in
between, so a claim is a lease instead: it stamps the marker with the claimer's
token and an expiry, and the marker is deleted after the work. A run that is killed
leaves its marker behind, and the first run after the lease expires takes it over.

Work that joins a marker while it is claimed sets `reopened`, which the claim had
cleared. Finishing a reopened marker releases it rather than deleting it, so the
next run picks up what the claimer may not have seen.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Final, Mapping

from boto3.dynamodb.conditions import Attr
from webbpulse.dynamodb import ConditionFailed, Repository

CLAIM_LEASE: Final = timedelta(seconds=90)
"""How long a claim holds.

Longer than the consumer's 29 second timeout, so no live run ever loses its claim,
and longer than the one minute schedule, so a marker whose work kills the run is
passed over by the next tick and cannot hold up everything behind it.
"""

_TOKEN = "claim_token"

_UNTIL = "claimed_until"

_REOPENED = "reopened"


class LeasedMarkers:
    """Opens, claims, finishes and releases the markers of one table."""

    def __init__(self, repository: Repository) -> None:
        """Share the table's package repository."""
        self._repository = repository

    def open(self, key: Mapping[str, str], attributes: Mapping[str, Any]) -> None:
        """Write a marker, or note new work on one already there without disturbing its claim.

        Args:
            key: The marker's full primary key.
            attributes: What the marker carries besides its key.
        """
        self._repository.set_attributes(key, {**attributes, _REOPENED: True}, return_values="NONE")

    def claim(self, key: Mapping[str, str], token: str, now: datetime) -> bool:
        """Lease one marker to `token`.

        Args:
            key: The marker's full primary key.
            token: Unique to this claimer, and needed to finish or release the claim.
            now: The moment the lease runs from.

        Returns:
            Whether the marker was there with no live claim on it.
        """
        stamp = int(now.timestamp())
        try:
            self._repository.update(
                key,
                update_expression="SET #token = :token, #until = :until REMOVE #reopened",
                expression_names={"#token": _TOKEN, "#until": _UNTIL, "#reopened": _REOPENED},
                expression_values={":token": token, ":until": stamp + int(CLAIM_LEASE.total_seconds())},
                condition=Attr("notification_id").exists() & (Attr(_UNTIL).not_exists() | Attr(_UNTIL).lte(stamp)),
            )
        except ConditionFailed:
            return False
        return True

    def finish(self, key: Mapping[str, str], token: str) -> None:
        """Delete a marker whose work is done, or release it when more work joined meanwhile.

        Args:
            key: The marker's full primary key.
            token: The token it was claimed with; a marker since claimed by another is left alone.
        """
        try:
            self._repository.delete(key, condition=Attr(_TOKEN).eq(token) & Attr(_REOPENED).not_exists())
        except ConditionFailed:
            self.release(key, token)

    def release(self, key: Mapping[str, str], token: str) -> None:
        """Give up a claim, so the next run retries the work at once.

        Args:
            key: The marker's full primary key.
            token: The token it was claimed with; a marker since claimed by another is left alone.
        """
        try:
            self._repository.update(
                key,
                update_expression="REMOVE #token, #until",
                expression_names={"#token": _TOKEN, "#until": _UNTIL},
                condition=Attr(_TOKEN).eq(token),
            )
        except ConditionFailed:
            pass
