"""The shared boto3 DynamoDB resource, and environment prefixed table lookup."""

from typing import TYPE_CHECKING, Any

import boto3

from app.common.core.config import settings
from app.common.db.dynamo.tables import WORKSPACES, TableSpec

if TYPE_CHECKING:  # pragma: no cover
    from mypy_boto3_dynamodb.client import DynamoDBClient
    from mypy_boto3_dynamodb.service_resource import DynamoDBServiceResource, Table

_resource: "DynamoDBServiceResource | None" = None


DEFAULT_REGION = "us-west-2"
"""The region every Standupless account runs in, used when nothing else names one."""


def region_name() -> str:
    """The region every AWS client of this process signs for.

    `AWS_REGION`, then `AWS_DEFAULT_REGION` through the settings alias, then the
    region of the active profile, then `DEFAULT_REGION`. Resolved here rather than
    left to boto3, whose own chain ignores `AWS_REGION`, so a script run as
    `AWS_REGION=us-west-2 python scripts/...` reaches the region it names.

    Returns:
        The region name.
    """
    region = settings.AWS_REGION
    if region and region != "auto":
        return region
    return boto3.session.Session().region_name or DEFAULT_REGION


def resource_kwargs() -> dict[str, Any]:
    """Region and endpoint overrides for the boto3 resource, omitting unset ones."""
    kwargs: dict[str, Any] = {"region_name": region_name()}
    if settings.DYNAMODB_ENDPOINT_URL:
        kwargs["endpoint_url"] = settings.DYNAMODB_ENDPOINT_URL
    return kwargs


def get_resource() -> "DynamoDBServiceResource":
    """The process-wide DynamoDB resource, built on first use."""
    global _resource
    if _resource is None:
        _resource = boto3.resource("dynamodb", **resource_kwargs())
    return _resource


def get_client() -> "DynamoDBClient":
    """The low-level DynamoDB client behind the shared resource."""
    return get_resource().meta.client


def reset_clients() -> None:
    """Drop every memoised resource, this module's and the package's, so the next call rebuilds it."""
    from webbpulse.dynamodb import reset_resource_cache

    global _resource
    _resource = None
    reset_resource_cache()


def table_name(spec: TableSpec) -> str:
    """The deployed table name for `spec`, prefixed for this environment."""
    return f"{settings.dynamodb_table_prefix}-{spec.suffix}"


def get_table(spec: TableSpec) -> "Table":
    """The boto3 Table for `spec` in this environment."""
    return get_resource().Table(table_name(spec))


def check_db_ready() -> bool:
    """Return True if DynamoDB is reachable, which is what `/ready` reports."""
    try:
        get_client().describe_table(TableName=table_name(WORKSPACES))
        return True
    except Exception:
        return False
