"""The `aud` values Apple account notifications may carry, as Terraform sets them per environment."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from webbpulse.identity.settings import IdentitySettings

from app.common.core.config import PRODUCTION_APP_ID, STAGING_APP_ID

TERRAFORM = Path(__file__).resolve().parents[3] / "terraform"


def terraform_source(name: str) -> str:
    """The text of one Terraform file, skipping when the tree is not present."""
    path = TERRAFORM / name
    if not path.exists():
        pytest.skip(f"terraform/{name} is not present")
    return path.read_text()


def tfvar(environment: str, name: str) -> str:
    """The string value `environment`'s tfvars file gives `name`."""
    match = re.search(rf'^{name}\s*= "([^"]*)"$', terraform_source(f"env/{environment}.tfvars"), re.MULTILINE)
    assert match is not None, f"{name} is not set for {environment}"
    return match.group(1)


@pytest.mark.parametrize(
    ("environment", "app_id", "services_id"),
    [
        ("staging", STAGING_APP_ID, "dev.standupless.web.staging"),
        ("production", PRODUCTION_APP_ID, "dev.standupless.web"),
    ],
)
def test_each_environment_accepts_its_app_id_and_services_id(
    monkeypatch: pytest.MonkeyPatch, environment: str, app_id: str, services_id: str
) -> None:
    """The identity package reads the environment's own App ID and Services ID as audiences."""
    audiences = [tfvar(environment, "oauth_apple_app_id"), tfvar(environment, "oauth_apple_client_id")]
    monkeypatch.setenv("IDENTITY_ISSUER", "https://api.standupless.test")
    monkeypatch.setenv("IDENTITY_AUDIENCE", "standupless-test")
    monkeypatch.setenv("IDENTITY_SIGNING_KEY_ARNS", json.dumps(["arn:aws:kms:us-west-2:111111111111:key/test"]))
    monkeypatch.setenv("IDENTITY_APPLE_NOTIFICATION_AUDIENCES", json.dumps(audiences))

    settings = IdentitySettings()  # pyright: ignore[reportCallIssue]

    assert settings.apple_notification_audiences == [app_id, services_id]


def test_the_identity_function_is_given_both_audiences() -> None:
    """Terraform encodes the audiences as the JSON list the identity package parses."""
    assert re.search(
        r"IDENTITY_APPLE_NOTIFICATION_AUDIENCES\s+= "
        r"jsonencode\(compact\(\[var\.oauth_apple_app_id, var\.oauth_apple_client_id\]\)\)\n",
        terraform_source("lambda_domains.tf"),
    )
