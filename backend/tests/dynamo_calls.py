"""Count the DynamoDB API calls a block of code makes, for read-budget tests.

Patches the botocore client method every boto3 client and resource call goes
through, so the count covers repositories, batch helpers and paginators alike,
on any thread, without knowing which table or repository the code under test
uses. moto answers underneath, so a call is counted exactly once whether it
succeeds or not.
"""

from __future__ import annotations

import threading
from collections import Counter
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from botocore.client import BaseClient


@dataclass
class DynamoCalls:
    """The DynamoDB operations seen while a `count_dynamo_calls` block ran, by operation name."""

    operations: Counter[str] = field(default_factory=Counter)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def record(self, operation: str) -> None:
        """Count one call of `operation`, safely from any thread.

        Args:
            operation: The DynamoDB API operation name, such as `Query`.
        """
        with self._lock:
            self.operations[operation] += 1

    @property
    def total(self) -> int:
        """Every DynamoDB call made in the block."""
        return sum(self.operations.values())

    def snapshot(self) -> Mapping[str, int]:
        """A copy of the per-operation counts, for an assertion message.

        Returns:
            The operation names mapped to how often each was called.
        """
        with self._lock:
            return dict(self.operations)


@contextmanager
def count_dynamo_calls() -> Iterator[DynamoCalls]:
    """Count every DynamoDB API call made inside the block, from any thread.

    Yields:
        The live tally, complete once the block exits.
    """
    calls = DynamoCalls()
    original = BaseClient._make_api_call  # pyright: ignore[reportPrivateUsage]

    def counting(client: BaseClient, operation_name: str, api_params: Mapping[str, Any]) -> Any:
        """Record a DynamoDB call, then make it as botocore would have."""
        if client.meta.service_model.service_name == "dynamodb":
            calls.record(operation_name)
        return original(client, operation_name, api_params)

    BaseClient._make_api_call = counting  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]
    try:
        yield calls
    finally:
        BaseClient._make_api_call = original  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]
