"""Building the identity application reads no secret; the first use that needs one does.

A single API function builds every domain on a cold start, so a domain that read its
secrets while being built would make every request's cold start pay for them. The
OAuth client secrets and the single sign-on cipher are therefore loaded on first use,
and whether single sign-on mounts follows configuration alone.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from webbpulse.identity import SealedSecret
from webbpulse.identity.crypto import SecretMasterKeyCipher

from app.common.core.config import settings
from app.domains.identity.package_glue import OAUTH_SECRET_KEYS, build_router, build_sso_cipher

ARN = "arn:aws:secretsmanager:us-west-2:000000000000:secret:test"
MASTER_KEY = base64.b64encode(b"k" * 32).decode("ascii")
SSO_START_PATH = "/api/auth/sso/start"
PROVIDERS_PATH = "/api/auth/oauth/providers"
IDENTITY_ENVIRONMENT = {
    "IDENTITY_ISSUER": "http://identity.test/api/auth",
    "IDENTITY_AUDIENCE": "standupless",
    "IDENTITY_ENVIRONMENT": "test",
    "IDENTITY_SIGNER": "local",
    "IDENTITY_SIGNING_KEY_ARNS": '["arn:aws:kms:us-west-2:000000000000:key/test-signing-key"]',
}


@dataclass
class SecretReads:
    """Records every app secret read and answers each with the same stored values."""

    stored: dict[str, str]
    arns: list[str | None] = field(default_factory=list)

    def __call__(self, arn: str | None, **_: object) -> dict[str, str]:
        """Record the read and return a copy of the stored values.

        Args:
            arn: The secret ARN the caller asked for.
            **_: The client and region keywords the real reader accepts.

        Returns:
            The stored values.
        """
        self.arns.append(arn)
        return dict(self.stored)


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Configure the identity package, with no secret ARN, master key or provider secret."""
    for name, value in IDENTITY_ENVIRONMENT.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("APP_SECRETS_ARN", raising=False)
    monkeypatch.delenv("IDENTITY_TOTP_MASTER_KEY", raising=False)
    monkeypatch.setattr(settings, "APP_SECRETS_ARN", "", raising=False)
    for key in OAUTH_SECRET_KEYS.values():
        monkeypatch.delenv(key, raising=False)


@pytest.fixture
def reads(monkeypatch: pytest.MonkeyPatch) -> SecretReads:
    """An app secret holding a Google client secret and the master key, with every read counted."""
    recorder = SecretReads({"OAUTH_GOOGLE_CLIENT_SECRET": "google-value", "mfa_master_key": MASTER_KEY})
    monkeypatch.setattr("webbpulse.security.app_secrets", recorder)
    return recorder


def build_identity_app() -> FastAPI:
    """An application carrying the identity router exactly as the identity domain mounts it.

    Returns:
        The built application.
    """
    app = FastAPI()
    app.include_router(build_router(settings))
    return app


def mounts_sso(app: FastAPI) -> bool:
    """Whether the application declares the single sign-on start route.

    Args:
        app: The application to inspect.

    Returns:
        True when the OpenAPI document carries the single sign-on start path.
    """
    return SSO_START_PATH in app.openapi()["paths"]


def test_building_the_identity_app_reads_no_secret(
    monkeypatch: pytest.MonkeyPatch, dynamo_tables: None, reads: SecretReads
) -> None:
    """With an app secret configured, the build still performs no Secrets Manager read."""
    monkeypatch.setenv("APP_SECRETS_ARN", ARN)

    app = build_identity_app()

    assert mounts_sso(app)
    assert reads.arns == []


def test_the_first_oauth_secret_use_loads_the_app_secret_once(
    monkeypatch: pytest.MonkeyPatch, dynamo_tables: None, reads: SecretReads
) -> None:
    """Listing providers needs the client secret, which is read once and then kept."""
    monkeypatch.setenv("APP_SECRETS_ARN", ARN)
    monkeypatch.setenv("IDENTITY_GOOGLE_CLIENT_ID", "google-client")
    app = build_identity_app()
    assert reads.arns == []

    with TestClient(app) as client:
        first = client.get(PROVIDERS_PATH)
        second = client.get(PROVIDERS_PATH)

    assert first.status_code == 200
    assert [provider["id"] for provider in first.json()["providers"]] == ["google"]
    assert second.json() == first.json()
    assert reads.arns == [ARN]


def test_the_sso_cipher_resolves_its_key_on_first_use_only(monkeypatch: pytest.MonkeyPatch, reads: SecretReads) -> None:
    """Building the cipher reads nothing; sealing and opening read the master key once."""
    monkeypatch.setenv("APP_SECRETS_ARN", ARN)

    cipher = build_sso_cipher()
    assert reads.arns == []

    sealed: SealedSecret = cipher.seal(b"client-secret", user_id="connection-1")
    opened = cipher.open(sealed, user_id="connection-1")

    assert opened == b"client-secret"
    assert reads.arns == [ARN]
    assert SecretMasterKeyCipher(base64.b64decode(MASTER_KEY)).open(sealed, user_id="connection-1") == opened


@pytest.mark.parametrize(
    ("variable", "value", "mounted"),
    [
        (None, "", False),
        ("APP_SECRETS_ARN", ARN, True),
        ("IDENTITY_TOTP_MASTER_KEY", MASTER_KEY, True),
    ],
)
def test_the_sso_mount_follows_configuration(
    monkeypatch: pytest.MonkeyPatch,
    dynamo_tables: None,
    reads: SecretReads,
    variable: str | None,
    value: str,
    mounted: bool,
) -> None:
    """Single sign-on mounts when a master key source is configured, without reading it."""
    if variable is not None:
        monkeypatch.setenv(variable, value)

    app = build_identity_app()

    assert mounts_sso(app) is mounted
    assert reads.arns == []
