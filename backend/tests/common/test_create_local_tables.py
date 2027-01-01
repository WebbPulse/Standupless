"""The local stack gets every table a deployed one has, the rate limiter's included."""

from __future__ import annotations

from typing import Any

from app.common.db.dynamo.client import get_client, reset_clients, table_name
from app.common.db.dynamo.tables import RATE_LIMITS
from scripts.create_local_tables import create_product_tables


def test_the_local_stack_creates_the_rate_limits_table(dynamodb_resource: Any) -> None:
    """Sign-in and mail are refused when the limiter has no table, so a local stack needs it."""
    reset_clients()
    client = get_client()

    create_product_tables(client, set())

    assert table_name(RATE_LIMITS) in client.list_tables()["TableNames"]
    reset_clients()
