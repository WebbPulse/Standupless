"""The identity settings a deployed function derives from the product settings rather than reading."""

from __future__ import annotations

import base64
from typing import Self

import pytest
from botocore.config import Config
from webbpulse.identity.email import SES_READ_TIMEOUT, EmailMessage

from app.common.core.config import Settings
from app.domains.identity.package_glue import build_email_sender, build_identity_settings, derived_identity_fields

ISSUER = "https://api.staging.standupless.dev/api/auth"


def product_settings(monkeypatch: pytest.MonkeyPatch, environment: str, *, prefix: bool = True) -> Settings:
    """The product settings of a function in `environment`, deployed unless `prefix` is off."""
    for name in ("FRONTEND_URL", "RESOURCE_PREFIX", "EMAIL_FROM", "SES_CONFIGURATION_SET", "DEBUG"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("APP_ENVIRONMENT", environment)
    monkeypatch.setenv("IDENTITY_ISSUER", ISSUER)
    monkeypatch.setenv("EMAIL_FROM", f"no-reply@{environment}.test")
    monkeypatch.setenv("SES_CONFIGURATION_SET", f"standupless-{environment}")
    if prefix:
        monkeypatch.setenv("RESOURCE_PREFIX", f"standupless-{environment}")
    return Settings(_env_file=None)  # pyright: ignore[reportCallIssue]


@pytest.fixture(autouse=True)
def _no_identity_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    """Clear every identity variable a derived field could be overridden by."""
    for field in derived_fields():
        monkeypatch.delenv(f"IDENTITY_{field.upper()}", raising=False)


def derived_fields() -> tuple[str, ...]:
    """Every field `derived_identity_fields` can fill."""
    return (
        "environment",
        "product_name",
        "rp_name",
        "frontend_base_url",
        "mcp_login_url",
        "webauthn_origins",
        "support_email",
        "totp_cipher",
        "mcp_include_granted_scopes",
        "email_from",
        "ses_configuration_set",
        "oauth_redirect_uris",
        "apple_notification_audiences",
    )


def set_required_identity_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    """Set the identity variables the package needs and no product setting derives."""
    monkeypatch.setenv("IDENTITY_AUDIENCE", "standupless-staging-api")
    monkeypatch.setenv("IDENTITY_SIGNER", "local")
    monkeypatch.setenv("IDENTITY_TOTP_MASTER_KEY", base64.b64encode(bytes(32)).decode())
    monkeypatch.setenv("IDENTITY_SIGNING_KEY_ARNS", '["arn:aws:kms:us-west-2:000000000000:key/test-signing-key"]')


class RecordingSesClient:
    """An SES client that keeps each request instead of sending it."""

    def __init__(self) -> None:
        """Start with no requests."""
        self.requests: list[dict[str, object]] = []
        self.read_timeouts: list[float] = []

    def build(self, service: str, *, region_name: str | None = None, config: Config | None = None) -> Self:
        """Stand in for `boto3.client`, keeping how long the client would wait for an answer."""
        self.read_timeouts.append((config or Config()).read_timeout)
        return self

    def send_email(self, **request: object) -> dict[str, str]:
        """Record one request and answer as SES does."""
        self.requests.append(request)
        return {"MessageId": "message-1"}


def test_staging_derives_its_identity_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    """Staging derives the values Terraform used to set from the staging site, issuer and mail settings."""
    derived = derived_identity_fields(product_settings(monkeypatch, "staging"))

    assert derived == {
        "environment": "staging",
        "product_name": "Standupless",
        "rp_name": "Standupless",
        "frontend_base_url": "https://staging.standupless.dev",
        "mcp_login_url": "https://staging.standupless.dev/login",
        "webauthn_origins": ["https://staging.standupless.dev"],
        "support_email": "support@staging.standupless.dev",
        "totp_cipher": "secret",
        "mcp_include_granted_scopes": True,
        "email_from": "no-reply@staging.test",
        "ses_configuration_set": "standupless-staging",
        "oauth_redirect_uris": [f"{ISSUER}/oauth/callback"],
        "apple_notification_audiences": ["dev.standupless.app.staging"],
    }


def test_production_derives_the_production_site(monkeypatch: pytest.MonkeyPatch) -> None:
    """Production derives its own origin, support address and Apple notification audience."""
    derived = derived_identity_fields(product_settings(monkeypatch, "production"))

    assert derived["environment"] == "production"
    assert derived["frontend_base_url"] == "https://standupless.dev"
    assert derived["webauthn_origins"] == ["https://standupless.dev"]
    assert derived["support_email"] == "support@standupless.dev"
    assert derived["apple_notification_audiences"] == ["dev.standupless.app"]


def test_an_identity_variable_wins_over_its_derived_value(monkeypatch: pytest.MonkeyPatch) -> None:
    """A field whose `IDENTITY_*` variable is set, even empty, is left to the package to read."""
    settings = product_settings(monkeypatch, "staging")
    monkeypatch.setenv("IDENTITY_TOTP_CIPHER", "kms")
    monkeypatch.setenv("IDENTITY_SUPPORT_EMAIL", "")

    derived = derived_identity_fields(settings)

    assert "totp_cipher" not in derived
    assert "support_email" not in derived
    assert derived["product_name"] == "Standupless"


def test_a_fully_named_environment_derives_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """With every `IDENTITY_*` variable still set beside the prefix, the package reads them all itself."""
    settings = product_settings(monkeypatch, "staging")
    for field in derived_fields():
        monkeypatch.setenv(f"IDENTITY_{field.upper()}", "explicit")

    assert derived_identity_fields(settings) == {}


def test_without_a_prefix_nothing_is_derived(monkeypatch: pytest.MonkeyPatch) -> None:
    """A local run and the test suite keep the package's own defaults."""
    assert derived_identity_fields(product_settings(monkeypatch, "staging", prefix=False)) == {}


def test_the_built_settings_carry_the_derived_values(monkeypatch: pytest.MonkeyPatch) -> None:
    """`build_identity_settings` hands the derived values to the package, below its variables."""
    settings = product_settings(monkeypatch, "staging")
    set_required_identity_variables(monkeypatch)
    monkeypatch.setenv("IDENTITY_RP_NAME", "Override")

    built = build_identity_settings(settings)

    assert built.environment == "staging"
    assert built.product_name == "Standupless"
    assert built.rp_name == "Override"
    assert built.totp_cipher == "secret"
    assert built.mcp_include_granted_scopes is True
    assert built.webauthn_origins == ["https://staging.standupless.dev"]
    assert built.oauth_redirect_uris == [f"{ISSUER}/oauth/callback"]
    assert built.apple_notification_audiences == ["dev.standupless.app.staging"]
    assert built.registration_attributes == ["display_name"]


def test_account_mail_goes_out_under_the_product_name(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verification and reset mail shows the product name beside the sending address."""
    settings = product_settings(monkeypatch, "staging")
    set_required_identity_variables(monkeypatch)
    client = RecordingSesClient()
    monkeypatch.setattr("boto3.client", client.build)
    monkeypatch.setattr("app.common.email.cap.capped", lambda sender: sender)

    build_email_sender(build_identity_settings(settings)).send(
        EmailMessage(to="person@example.com", subject="Subject", text="Text", html="<p>Text</p>")
    )

    assert [request["FromEmailAddress"] for request in client.requests] == ["Standupless <no-reply@staging.test>"]
    assert client.read_timeouts == [SES_READ_TIMEOUT]
