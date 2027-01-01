"""Shared fixtures: a moto backed DynamoDB and the clients the route tests drive.

Every table the product declares is created in moto, alongside the two identity
module tables it stores credentials in, so a repository under test runs its real
query against a real index rather than a stub that cannot fail the way DynamoDB
does. The `api-keys` and `share-tokens` specs come from the package itself, which
is the same source the deployed identity module provisions from, so both are
exercised against the indexes they actually query.

Only those two, and not the rest of `webbpulse.identity.storage.TABLES`: the
product reaches no other identity table, and a suite that needs the authorization
server's own creates them in its own fixture rather than finding them already
there.

The moto lifecycle and the fake AWS credentials come from `webbpulse.testing`
rather than being hand rolled here. What stays local is the part the package has
no equivalent for: the product's own `TABLES` loop, because `create_table`
upstream shapes only a hash key, a range key and a TTL while most of these tables
carry secondary indexes and two carry streams, and the reset of this product's
own memoised resource in `app.common.db.dynamo.client`.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from webbpulse.testing import CheckedKey

pytest_plugins = ["webbpulse.testing"]

os.environ["TESTING"] = "true"
os.environ["ENABLE_RATE_LIMITING"] = "false"
os.environ.setdefault("SECRET_KEY", "test-secret-key-not-a-real-one")
os.environ.setdefault("APP_ENVIRONMENT", "development")


@pytest.fixture(autouse=True)
def _primary_keys_only(primary_keys_only: list[CheckedKey]) -> list[CheckedKey]:
    """Hold every moto call to DynamoDB's rule that a key names exactly the table's primary key.

    moto accepts a `GetItem`, `UpdateItem` or `DeleteItem` key that also carries secondary
    index attributes, which real DynamoDB rejects with a `ValidationException`, so without
    this guard such a bug passes here and fails only once deployed.
    """
    return primary_keys_only


@pytest.fixture
def dynamo_tables(dynamodb_resource: Any) -> Iterator[None]:
    """Every declared table, plus the three identity ones, live in moto for one test.

    `dynamodb_resource` opens the mock and resets the package's resource cache on
    both sides. This product memoises a resource of its own, so it is dropped here
    too, on the way in and out, or a repository built in one test would hold a
    resource pointing at another test's mock. The project and initiative order
    backfills, the team updated index, the status sort backfill and the document recency backfill are
    marked done, as in a migrated environment, so the project, initiative,
    issue and workspace document lists read their indexes.
    """
    from webbpulse.identity.api_keys import API_KEY_TABLE
    from webbpulse.identity.share_tokens import SHARE_TOKEN_TABLE
    from webbpulse.identity.storage import TABLES as IDENTITY_TABLES

    from app.common.core.config import settings
    from app.common.db.dynamo.client import get_client, reset_clients, table_name
    from app.common.db.dynamo.documents import DocumentRepository
    from app.common.db.dynamo.issues import IssueRepository
    from app.common.db.dynamo.planning import PlanningRepository
    from app.common.db.dynamo.tables import TABLES
    from app.common.issue_keys import clear as clear_issue_keys

    reset_clients()
    clear_issue_keys()
    client = get_client()
    for spec in TABLES:
        client.create_table(**spec.create_table_request(table_name(spec)))
    oauth_links = next(spec for spec in IDENTITY_TABLES if spec.logical_name == "oauth-links")
    for identity_spec in (API_KEY_TABLE, SHARE_TOKEN_TABLE, oauth_links):
        client.create_table(**identity_spec.create_table_request(settings.dynamodb_table_prefix))
    planning = PlanningRepository()
    planning.mark_project_order_ready()
    planning.mark_initiative_order_ready()
    planning.mark_blocked_by_ready()
    issues = IssueRepository()
    issues.mark_team_updated_ready()
    issues.mark_status_sort_ready()
    DocumentRepository().mark_recency_ready()
    yield
    reset_clients()
    clear_issue_keys()


@pytest.fixture
def rate_limits_table(dynamo_tables: None, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The `rate-limits` table, which a limiter that fails closed needs to allow any request.

    `dynamo_tables` leaves it out because no product repository owns it. The package
    names the table from `DYNAMODB_TABLE_PREFIX`, which every deployed function sets.
    """
    from app.common.core.config import settings
    from app.common.db.dynamo.client import get_client, table_name
    from app.common.db.dynamo.tables import RATE_LIMITS

    monkeypatch.setenv("DYNAMODB_TABLE_PREFIX", settings.dynamodb_table_prefix)
    get_client().create_table(**RATE_LIMITS.create_table_request(table_name(RATE_LIMITS)))
    yield


@pytest.fixture
def repositories(dynamo_tables: None) -> Any:
    """A bundle carrying every repository, against the mocked tables."""
    from app.common.api.dependencies.repositories import ALL_REPOSITORY_NAMES, build_bundle

    return build_bundle(ALL_REPOSITORY_NAMES, name="tests")
