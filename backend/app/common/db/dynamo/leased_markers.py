"""Work markers a scheduled run claims for a while, and deletes only once the work is done.

A marker names one piece of pending work, such as a window of notifications to
mail. Deleting it before the work would lose the work when Lambda kills the run in
between, so a claim is a lease instead: it stamps the marker with the claimer's
token and an expiry, and the marker is deleted after the work. A run that is killed
leaves its marker behind, and the first run after the lease expires takes it over.

Work that joins a marker while it is claimed sets `reopened`, which the claim had
cleared. Finishing a reopened marker frees it rather than deleting it, so the
next run picks up what the claimer may not have seen.

Every claim counts as an attempt and each lease but the final one is longer than the last, so work
that keeps failing, or keeps killing its run, waits longer between tries without
its failure having to be recorded. Waiting markers are passed over when the due
ones are read, so they never take the place of healthy work. A marker out of
attempts is set aside in a partition of its own, where the table's TTL drops it.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from itertools import islice
from typing import Any, Final, Iterable, Mapping

from boto3.dynamodb.conditions import Attr, ConditionBase
from webbpulse.dynamodb import ConditionFailed, Repository

from app.common.claim_lifetime import CLAIM_LIFETIME

CLAIM_LEASE: Final = CLAIM_LIFETIME
"""How long a first claim holds.

It runs from the start of the flush, not from the claim, and still outlasts the worker
the flush runs on, so no live run ever loses its claim. It is also longer than the one
minute schedule, so a marker whose work kills the run is passed over by the next tick
and cannot hold up everything behind it.
"""

RETRY_DELAYS: Final = tuple(timedelta(minutes=minutes) for minutes in (3, 5, 8, 16, 32, 64))
"""How long each claim between the first and the last holds, which is the wait before the next try.

About two hours in all, so work outlives a short outage of a service it needs.
"""

MAX_ATTEMPTS: Final = len(RETRY_DELAYS) + 2
"""How many times a marker is claimed before it is set aside."""

MARKER_SCAN: Final = 1000
"""The most markers one read goes through, so a pile of waiting ones costs a bounded read."""

_TOKEN = "claim_token"

_UNTIL = "claimed_until"

_REOPENED = "reopened"

_ATTEMPTS = "attempts"

_ASIDE_SUFFIX = "#failed"


def attempts_of(item: Mapping[str, Any]) -> int:
    """How many times a marker has been claimed, which is none for one written before claims were counted."""
    return int(item.get(_ATTEMPTS) or 0)


def _lease(attempts: int) -> timedelta:
    """How long the next claim of a marker already claimed `attempts` times holds.

    The last one has no retry to wait for, so it holds no longer than the first.
    """
    return RETRY_DELAYS[attempts - 1] if 1 <= attempts <= len(RETRY_DELAYS) else CLAIM_LEASE


class LeasedMarkers:
    """Opens, claims, finishes and sets aside the markers of one table."""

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

    def ready(self, condition: ConditionBase, now: datetime, *, limit: int) -> list[Mapping[str, Any]]:
        """The first markers with no live claim at `now`, at most `limit` of them.

        Args:
            condition: The key condition naming the markers' partition and, if any, their range.
            now: The moment leases are checked at.
            limit: The most markers to answer.
        """
        stamp = int(now.timestamp())
        items: Iterable[Mapping[str, Any]] = self._repository.iter_query(condition, consistent=True)
        free = (item for item in islice(items, MARKER_SCAN) if int(item.get(_UNTIL) or 0) <= stamp)
        return list(islice(free, limit))

    def claim(self, key: Mapping[str, str], token: str, now: datetime, attempts: int) -> bool:
        """Lease one marker to `token`, counting the attempt.

        The attempt is counted here rather than when it fails, so a run Lambda kills counts.

        Args:
            key: The marker's full primary key.
            token: Unique to this claimer, and needed to finish the claim.
            now: The moment the lease runs from.
            attempts: How many claims the marker had when it was read, which sets how long this one holds.

        Returns:
            Whether the marker was there with no live claim on it.
        """
        stamp = int(now.timestamp())
        try:
            self._repository.update(
                key,
                update_expression="SET #token = :token, #until = :until REMOVE #reopened ADD #attempts :one",
                expression_names={
                    "#token": _TOKEN,
                    "#until": _UNTIL,
                    "#reopened": _REOPENED,
                    "#attempts": _ATTEMPTS,
                },
                expression_values={
                    ":token": token,
                    ":until": stamp + int(_lease(attempts).total_seconds()),
                    ":one": 1,
                },
                condition=Attr("notification_id").exists() & (Attr(_UNTIL).not_exists() | Attr(_UNTIL).lte(stamp)),
            )
        except ConditionFailed:
            return False
        return True

    def finish(self, key: Mapping[str, str], token: str) -> None:
        """Delete a marker whose work is done, or free it for a fresh start when more work joined meanwhile.

        Args:
            key: The marker's full primary key.
            token: The token it was claimed with; a marker since claimed by another is left alone.
        """
        try:
            self._repository.delete(key, condition=Attr(_TOKEN).eq(token) & Attr(_REOPENED).not_exists())
        except ConditionFailed:
            self._reset(key, token)

    def _reset(self, key: Mapping[str, str], token: str) -> None:
        """Free a marker and forget its attempts, unless another has claimed it since."""
        try:
            self._repository.update(
                key,
                update_expression="REMOVE #token, #until, #attempts",
                expression_names={"#token": _TOKEN, "#until": _UNTIL, "#attempts": _ATTEMPTS},
                condition=Attr(_TOKEN).eq(token),
            )
        except ConditionFailed:
            pass

    def set_aside(self, key: Mapping[str, str], now: datetime) -> bool:
        """Move a marker that is out of attempts to its partition's failed one, where nothing claims it.

        The copy is written first, so a run killed in between moves it again. Work that
        joins later opens a new marker with its own attempts.

        Args:
            key: The marker's full primary key.
            now: The moment its last claim is checked at.

        Returns:
            Whether this call moved it.
        """
        item = self._repository.get(key, consistent=True)
        if item is None:
            return False
        self._repository.put({**item, "ws_user": f"{key['ws_user']}{_ASIDE_SUFFIX}"})
        try:
            self._repository.delete(
                key, condition=Attr(_ATTEMPTS).gte(MAX_ATTEMPTS) & Attr(_UNTIL).lte(int(now.timestamp()))
            )
        except ConditionFailed:
            return False
        return True
