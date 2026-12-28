"""The deployed functions' environment: what Terraform leaves to code, and the headroom check it runs.

`terraform/lambda_env_budget` holds the check and its own `terraform test`. These read
the root's files as text, the way `test_backend_role_grants.py` does, and hold the wiring
that test cannot see: every function reaches the check, and a variable Terraform stopped
passing is one the code derives (STUP-1337).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.common.core.config import PRODUCTION_HOST, Settings

TERRAFORM = Path(__file__).resolve().parents[3] / "terraform"

DERIVED_VARIABLES = (
    "DEBUG",
    "IDENTITY_JWKS_URL",
    "IDENTITY_PRODUCT_NAME",
    "IDENTITY_RP_NAME",
    "IDENTITY_FRONTEND_BASE_URL",
    "IDENTITY_MCP_LOGIN_URL",
    "IDENTITY_MCP_INCLUDE_GRANTED_SCOPES",
    "IDENTITY_EMAIL_FROM",
    "IDENTITY_SES_CONFIGURATION_SET",
    "IDENTITY_REGISTRATION_ENABLED",
    "IDENTITY_REGISTRATION_ATTRIBUTES",
    "IDENTITY_TOTP_CIPHER",
    "IDENTITY_WEBAUTHN_ORIGINS",
    "IDENTITY_OAUTH_REDIRECT_URIS",
)


def _source(name: str) -> str:
    """The text of one Terraform file, skipping when the tree is not present.

    Args:
        name: The file's path under `terraform/`.

    Returns:
        The file's text.
    """
    path = TERRAFORM / name
    if not path.exists():
        pytest.skip(f"terraform/{name} is not present")
    return path.read_text()


@pytest.mark.parametrize("name", DERIVED_VARIABLES)
def test_terraform_does_not_pass_a_variable_the_code_derives(name: str) -> None:
    """A derived setting stays out of the shared environment, where it would only cost headroom."""
    assert not re.search(rf"\b{name}\s*=", _source("lambda_domains.tf"))


@pytest.mark.parametrize("name", ["API_URL", "ALLOWED_ORIGINS", "IDENTITY_SUPPORT_EMAIL"])
def test_a_host_the_code_cannot_derive_is_still_passed(name: str) -> None:
    """An environment off the product's own domain names its hosts, since code knows only that domain."""
    source = _source("lambda_domains.tf")
    fallbacks = re.findall(r"local\.lambda_domain_hosts_derived \? \{\} : \{(.*?)\}(?:,| :)", source, re.S)

    assert f'lambda_domain_hosts_derived = local.custom_domain && var.domain_name == "{PRODUCTION_HOST}"' in source
    assert len(re.findall(rf"\b(?<!_){name}\s*=", source)) == 1
    assert any(re.search(rf"\b{name}\s*=", block) for block in fallbacks)


@pytest.mark.parametrize(
    ("environment", "frontend", "api"),
    [
        ("staging", "https://staging.standupless.dev", "https://api.staging.standupless.dev"),
        ("production", "https://standupless.dev", "https://api.standupless.dev"),
    ],
)
def test_a_deployed_function_derives_the_api_origin(
    monkeypatch: pytest.MonkeyPatch, environment: str, frontend: str, api: str
) -> None:
    """Without `API_URL` or `DEBUG`, links point at the environment's own API and debug is off."""
    for name in ("API_URL", "DEBUG", "ALLOWED_ORIGINS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("APP_ENVIRONMENT", environment)
    monkeypatch.setenv("RESOURCE_PREFIX", f"standupless-{environment}")
    monkeypatch.setenv("FRONTEND_URL", frontend)

    built = Settings(_env_file=None)  # pyright: ignore[reportCallIssue]

    assert built.api_base_url == api
    assert built.DEBUG is False
    assert frontend in built.allowed_origins_list


def test_every_function_reaches_the_headroom_check() -> None:
    """The domain functions and all three backend functions are measured, workers over the API's environment."""
    source = _source("lambda_env_budget.tf")

    assert "for name in keys(local.lambda_domains)" in source
    assert "merge(local.lambda_api_adapter_environment, local.backend_environment.api)" in source
    for worker in re.findall(
        r"environment_variables\s*= local\.backend_environment\.(\w+)", _source("lambda_backend.tf")
    ):
        if worker != "api":
            assert f"merge(local.backend_environment.api, local.backend_environment.{worker})" in source


def test_the_check_keeps_512_bytes_of_lambdas_limit() -> None:
    """The root takes the module's defaults, which are Lambda's limit and the agreed margin."""
    variables = _source("lambda_env_budget/variables.tf")
    defaults = dict(re.findall(r'variable "(\w+)" \{[^}]*?default\s*= (\d+)', variables))

    assert defaults == {"limit_bytes": "4096", "margin_bytes": "512"}
    assert "_bytes" not in _source("lambda_env_budget.tf")
