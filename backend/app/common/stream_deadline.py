"""The time a stream consumer has left, so a batch stops before Lambda kills it.

A consumer that runs into its function timeout fails the whole invocation: every
record it already finished is redelivered and done again, and after the mapping's
retries the batch is discarded. A consumer that stops starting records a little
before the deadline instead answers success with the records it did not reach in
`batchItemFailures`, and the mapping resumes from the first of them.

The Lambda Web Adapter forwards the invocation's context as JSON in the
`x-amzn-lambda-context` header, whose `deadline` is the epoch millisecond the
function is killed at. A router dependency reads it into a context variable before
the shared stream route runs, because that route's signature is the package's and
hands the handler only the event. Without the header, as under a test client, the
budget is a fixed span from the start of the batch instead.
"""

from __future__ import annotations

import json
import logging
import time
from contextvars import ContextVar
from typing import Any, Callable, Final, Mapping, Protocol

from fastapi import APIRouter, Depends, Request
from webbpulse.events import batch_item_failures, event_records, record_id, register_stream_consumer
from webbpulse.http import LAMBDA_CONTEXT_HEADER

_log = logging.getLogger(__name__)

RESERVE_SECONDS: Final = 8.0
"""Time kept back before the function deadline, for the record in flight and the response."""

FALLBACK_BUDGET_SECONDS: Final = 20.0
"""The budget when no deadline header arrived, short of the consumers' 29 second timeout."""


class Expiring(Protocol):
    """Anything that can say whether a batch's time is spent."""

    def expired(self) -> bool:
        """Whether no new record should be started."""
        ...


class DeadlineReached(Exception):
    """Raised by a record handler that stopped partway because the batch's time is spent."""


class Deadline:
    """A point on the monotonic clock after which a batch starts no new record."""

    def __init__(self, seconds: float, *, clock: Callable[[], float] = time.monotonic) -> None:
        """Start a budget of `seconds` from now.

        Args:
            seconds: How long the batch may keep starting records; zero or less is already spent.
            clock: Monotonic seconds, injectable for tests.
        """
        self._clock = clock
        self._ends_at = clock() + seconds

    def expired(self) -> bool:
        """Whether the budget is spent."""
        return self._clock() >= self._ends_at


def deadline_from_context(
    raw: str | None,
    *,
    now: Callable[[], float] = time.time,
    clock: Callable[[], float] = time.monotonic,
) -> Deadline:
    """The batch deadline the adapter's Lambda context header implies, less the reserve.

    Args:
        raw: The `x-amzn-lambda-context` header value, or None when absent.
        now: Wall-clock epoch seconds, injectable for tests.
        clock: Monotonic seconds the returned deadline runs on, injectable for tests.

    Returns:
        A deadline `RESERVE_SECONDS` short of the function's, or the fallback budget
        when the header is missing or carries no usable deadline.
    """
    deadline_ms = _deadline_ms(raw)
    if deadline_ms is None:
        return Deadline(FALLBACK_BUDGET_SECONDS, clock=clock)
    return Deadline(deadline_ms / 1000.0 - now() - RESERVE_SECONDS, clock=clock)


def _deadline_ms(raw: str | None) -> float | None:
    """The `deadline` of a Lambda context header, or None when it has none."""
    if not raw:
        return None
    try:
        context: Any = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(context, Mapping):
        return None
    value: Any = context.get("deadline")
    if isinstance(value, bool) or not isinstance(value, int | float) or value <= 0:
        return None
    return float(value)


_current: ContextVar[Deadline | None] = ContextVar("stream_deadline", default=None)


async def capture_deadline(request: Request) -> None:
    """Router dependency: hold this invocation's deadline for the stream handler.

    Async so it runs in the request's own context, where the endpoint that follows
    reads the variable back.
    """
    _current.set(deadline_from_context(request.headers.get(LAMBDA_CONTEXT_HEADER)))


def current_deadline() -> Deadline:
    """The deadline `capture_deadline` held for this invocation, or a fresh fallback budget."""
    held = _current.get()
    return held if held is not None else Deadline(FALLBACK_BUDGET_SECONDS)


RecordHandler = Callable[[Mapping[str, Any]], None]
"""Handles one stream record, raising to have it retried."""


def handle_records_until(
    event: Mapping[str, Any],
    handler: RecordHandler,
    deadline: Expiring,
    *,
    log_event: str,
) -> dict[str, list[dict[str, str]]]:
    """Run `handler` per record until the deadline, reporting the rest for retry.

    A record whose handler raises is named in `batchItemFailures` as the shared
    `handle_records` does. Once `deadline` has expired no further record is
    started, and every record not yet handled is named too, so the mapping resumes
    from the first unfinished record rather than redoing the finished ones. A long
    record may watch the deadline itself and raise `DeadlineReached` to stop partway,
    which defers it and every record after it in the same way.

    Args:
        event: The Lambda event carrying the batch's `Records`.
        handler: Called once per record.
        deadline: Checked before each record.
        log_event: The structured `event` name of the batch summary log line.

    Returns:
        The `ReportBatchItemFailures` envelope naming failed and unstarted records.
    """
    records = event_records(event)
    failures: list[str] = []
    handled = 0
    deferred = 0
    for index, record in enumerate(records):
        try:
            if deadline.expired():
                raise DeadlineReached
            handler(record)
        except DeadlineReached:
            remaining = records[index:]
            deferred = len(remaining)
            failures.extend(record_id(item) for item in remaining)
            break
        except Exception:
            _log.exception(
                "Handling a stream record failed; the event source mapping will retry it.",
                extra={"event": f"{log_event}.record_failed", "record_id": record_id(record)},
            )
            failures.append(record_id(record))
        else:
            handled += 1

    _log.info(
        "Handled a stream batch.",
        extra={
            "event": log_event,
            "records": len(records),
            "handled": handled,
            "failed": len(failures) - deferred,
            "deferred": deferred,
        },
    )
    return batch_item_failures(failures)


def deadline_stream_router(handler: RecordHandler, *, log_event: str) -> APIRouter:
    """A stream consumer's router that runs `handler` per record until the invocation's deadline.

    Mounted at the root with no API prefix, because the Lambda Web Adapter posts the
    invocation to its own pass-through path.

    Args:
        handler: Called once per record, raising to have it retried.
        log_event: The structured `event` name of the batch summary log line.

    Returns:
        A router whose stream route answers the `ReportBatchItemFailures` envelope.
    """
    router = APIRouter(dependencies=[Depends(capture_deadline)])

    def consume(event: Mapping[str, Any]) -> Mapping[str, list[dict[str, str]]]:
        """Handle one batch until the deadline `capture_deadline` held."""
        return handle_records_until(event, handler, current_deadline(), log_event=log_event)

    register_stream_consumer(router, consume, per_record=False, log_event=log_event)
    return router
