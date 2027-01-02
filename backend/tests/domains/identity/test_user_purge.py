"""The users-table stream purge the identity package router mounts.

Drives the package's stream route over the stores this product's glue builds, because
the value under test is the wiring: a store left out of the glue is a table the purge
silently skips, and for `api-keys`, which has no TTL, that is a key left behind forever.
"""

from __future__ import annotations

import base64
from typing import Any, Iterator, Mapping

import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from fastapi.testclient import TestClient

from tests.domains.helpers import MEMBER, OWNER
from tests.domains.identity.test_oauth_server import client, identity_environment, oauth_tables

__all__ = ["client", "identity_environment", "oauth_tables"]

WORKSPACE = "01JB00000000000000000000W1"

APPLE_REVOKE_URL = "https://appleid.apple.com/auth/revoke"

APPLE_REFRESH_TOKEN = "stored-apple-token"

MASTER_KEY = b"0123456789abcdef0123456789abcdef"


class AppleStub:
    """The HTTP client the package posts to Apple with, answering each revoke as told."""

    def __init__(self) -> None:
        """Start with no call made and every revoke accepted."""
        self.status = 200
        self.error = ""
        self.posts: list[tuple[str, dict[str, str]]] = []

    def post_form(self, url: str, *, data: Mapping[str, str], headers: Mapping[str, str]) -> Any:
        """Record the form and answer with the configured status and error code."""
        from webbpulse.identity.oauth import HttpResponse

        self.posts.append((url, dict(data)))
        return HttpResponse(status_code=self.status, json_body={"error": self.error} if self.error else None)

    def get_json(self, url: str, *, headers: Mapping[str, str]) -> Any:
        """Refuse a read, since a purge makes none."""
        raise AssertionError(f"unexpected read of {url}")


@pytest.fixture
def apple(monkeypatch: pytest.MonkeyPatch) -> Iterator[AppleStub]:
    """Configure Sign in with Apple the way a deployment does, with Apple itself stubbed.

    Requested ahead of `client`, so the router is built with these variables in place.
    """
    key = ec.generate_private_key(ec.SECP256R1())
    pem = key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode("ascii")
    for name, value in {
        "IDENTITY_APPLE_CLIENT_ID": "com.example.web",
        "IDENTITY_APPLE_TEAM_ID": "TEAM123456",
        "IDENTITY_APPLE_KEY_ID": "KEY1234567",
        "IDENTITY_TOTP_CIPHER": "secret",
        "IDENTITY_TOTP_MASTER_KEY": base64.b64encode(MASTER_KEY).decode("ascii"),
        "OAUTH_APPLE_CLIENT_SECRET": pem,
    }.items():
        monkeypatch.setenv(name, value)
    stub = AppleStub()
    monkeypatch.setattr("webbpulse.identity.oauth.HttpxClient", lambda: stub)
    yield stub


def _link_apple(user_id: str) -> Any:
    """Link an Apple account holding a sealed refresh token, returning the link store."""
    from webbpulse.identity.crypto import SecretMasterKeyCipher
    from webbpulse.identity.oauth import PROVIDER_TOKEN_PURPOSE, OAuthLinkRecord

    from app.common.core.config import settings
    from app.domains.identity.package_glue import build_identity_stores

    links = build_identity_stores(settings).require_oauth_links()
    sealed = SecretMasterKeyCipher(MASTER_KEY).seal(
        APPLE_REFRESH_TOKEN.encode("ascii"), user_id=user_id, purpose=PROVIDER_TOKEN_PURPOSE
    )
    links.put(
        OAuthLinkRecord(
            provider_subject=f"apple#{user_id}",
            provider="apple",
            subject=user_id,
            user_id=user_id,
            linked_at="2026-09-01T00:00:00Z",
            provider_token=sealed,
        )
    )
    return links


def _key(user_id: str) -> Any:
    """A personal API key record for one user."""
    from webbpulse.identity.api_keys import ApiKeyRecord

    return ApiKeyRecord(
        key_hash=f"hash-{user_id}",
        key_id=f"key-{user_id}",
        user_id=user_id,
        tenant_id=WORKSPACE,
        name="laptop",
        prefix="sl_test",
        scopes=("issues:read",),
        created_at="2026-09-01T00:00:00Z",
    )


def _remove_record(user_id: str) -> dict[str, Any]:
    """The `REMOVE` record the users-table stream sends when a users row is deleted."""
    return {
        "eventID": f"remove-{user_id}",
        "eventName": "REMOVE",
        "eventSource": "aws:dynamodb",
        "dynamodb": {"Keys": {"id": {"S": user_id}}},
    }


def test_purging_a_deleted_user_deletes_their_api_keys(client: TestClient, repositories: Any) -> None:
    """The purged user's keys are gone and another user's key is untouched."""
    from webbpulse.events import events_path

    repositories.api_keys.put(_key(MEMBER))
    repositories.api_keys.put(_key(OWNER))

    response = client.post(events_path(), json={"Records": [_remove_record(MEMBER)]})

    assert response.status_code == 200, response.text
    assert response.json() == {"batchItemFailures": []}
    assert repositories.api_keys.list_for_user(MEMBER) == []
    assert [record.key_id for record in repositories.api_keys.list_for_user(OWNER)] == [f"key-{OWNER}"]


def test_purging_a_deleted_user_revokes_their_apple_token(apple: AppleStub, client: TestClient) -> None:
    """Deleting an account ends its Apple grant with the stored token, as App Store review requires."""
    from webbpulse.events import events_path

    links = _link_apple(MEMBER)

    response = client.post(events_path(), json={"Records": [_remove_record(MEMBER)]})

    assert response.json() == {"batchItemFailures": []}
    assert [url for url, _ in apple.posts] == [APPLE_REVOKE_URL]
    form = apple.posts[0][1]
    assert form["client_id"] == "com.example.web"
    assert form["client_secret"].count(".") == 2
    assert form["token"] == APPLE_REFRESH_TOKEN
    assert form["token_type_hint"] == "refresh_token"
    assert links.list_for_user(MEMBER) == []


@pytest.mark.parametrize("error", ["invalid_grant", "invalid_client"])
def test_a_revoke_apple_refuses_still_purges_the_user(
    apple: AppleStub, client: TestClient, caplog: pytest.LogCaptureFixture, error: str
) -> None:
    """A refusal is logged with Apple's error code, and the link is deleted without a retry."""
    from webbpulse.events import events_path

    apple.status = 400
    apple.error = error
    links = _link_apple(MEMBER)

    with caplog.at_level("WARNING"):
        response = client.post(events_path(), json={"Records": [_remove_record(MEMBER)]})

    assert response.json() == {"batchItemFailures": []}
    assert len(apple.posts) == 1
    assert links.list_for_user(MEMBER) == []
    refused = [r for r in caplog.records if getattr(r, "event", "") == "oauth.provider_token_revoke_failed"]
    assert [(getattr(r, "status", 0), getattr(r, "error", "")) for r in refused] == [(400, error)]
