"""Registration answers a taken address exactly as it answers a new one.

The register route refuses a session to every address until it is confirmed, so a new
address and one that already has an account get the same 403 `EMAIL_VERIFICATION_REQUIRED`
and the same body. A difference in either would tell an anonymous caller which addresses
have accounts.
"""

from __future__ import annotations

from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient

from app.common.composition.domains import DOMAINS
from app.common.composition.wiring import build_domain_app

IDENTITY_ENVIRONMENT = {
    "IDENTITY_ISSUER": "http://identity.test/api/auth",
    "IDENTITY_AUDIENCE": "standupless",
    "IDENTITY_ENVIRONMENT": "test",
    "IDENTITY_SIGNER": "local",
    "IDENTITY_SIGNING_KEY_ARNS": '["arn:aws:kms:us-west-2:000000000000:key/test-signing-key"]',
}
REGISTER_PATH = "/api/auth/register"
REQUEST_ID = "sec-53-register"


@pytest.fixture
def identity_tables(dynamo_tables: None, rate_limits_table: None) -> Iterator[None]:
    """The identity package's own tables, beside the product tables the domain carries."""
    from webbpulse.identity.api_keys import API_KEYS_TABLE
    from webbpulse.identity.oauth import OAUTH_LINKS_TABLE
    from webbpulse.identity.share_tokens import SHARE_TOKENS_TABLE
    from webbpulse.identity.storage import TABLES

    from app.common.core.config import settings
    from app.common.db.dynamo.client import get_client

    already = {API_KEYS_TABLE, SHARE_TOKENS_TABLE, OAUTH_LINKS_TABLE}
    client = get_client()
    for spec in TABLES:
        if spec.logical_name in already:
            continue
        client.create_table(**spec.create_table_request(settings.dynamodb_table_prefix))
    yield


@pytest.fixture
def identity(identity_tables: None, repositories: Any, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """A client for the deployed identity application, bound to the mocked tables."""
    from app.common.api.dependencies.repositories import bind_repositories
    from app.common.core.config import settings

    for key, value in IDENTITY_ENVIRONMENT.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(settings, "IDENTITY_ISSUER", IDENTITY_ENVIRONMENT["IDENTITY_ISSUER"], raising=False)
    app = build_domain_app(DOMAINS["identity"])
    bind_repositories(app, repositories)
    with TestClient(app) as client:
        yield client


def _register(client: TestClient, email: str, password: str) -> Any:
    """Post one registration under a fixed request id, so the two bodies can be compared whole.

    Args:
        client: The identity application's client.
        email: The address to register.
        password: The password to register it with.

    Returns:
        The route's response.
    """
    return client.post(
        REGISTER_PATH,
        json={"email": email, "password": password, "attributes": {"display_name": "New"}},
        headers={"X-Request-ID": REQUEST_ID},
    )


def test_a_taken_address_gets_the_same_answer_as_a_new_one(identity: TestClient) -> None:
    """The second registration of one address is indistinguishable from the first."""
    first = _register(identity, "new@example.com", "a long first password")
    second = _register(identity, "new@example.com", "another long password")

    assert first.status_code == 403, first.text
    assert first.json()["error_code"] == "EMAIL_VERIFICATION_REQUIRED"
    assert second.status_code == first.status_code
    assert second.json() == first.json()
    assert "set-cookie" not in first.headers
    assert "set-cookie" not in second.headers
