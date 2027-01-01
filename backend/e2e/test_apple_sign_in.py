"""Sign in with Apple up to Apple's own page, driven against the deployed stage.

No run holds an Apple account, so a sign-in can never be completed here. What the run can
prove is the half Standupless owns: the public discovery route offers Apple, and starting a
sign-in sends the browser to Apple with this stage's Services ID, its registered return URL
and the form post response mode Apple requires once a name or an email address is asked for.
A stage that offers no Apple, such as the local stack, skips.
"""

from __future__ import annotations

from typing import Any, Final
from urllib.parse import parse_qs, urlsplit

import pytest

WRITES = pytest.mark.e2e_writes

PROVIDERS_PATH: Final = "/api/auth/oauth/providers"
"""The public route naming the providers a stage offers."""

START_PATH: Final = "/api/auth/oauth/apple/start"
"""Where a browser begins a sign-in with Apple."""

CALLBACK_PATH: Final = "/api/auth/oauth/callback"
"""The path of the return URL registered with Apple, on the stage's own API host."""

PRODUCTION_SERVICES_ID: Final = "dev.standupless.web"
"""The Services ID production signs in with."""

STAGING_SERVICES_ID: Final = "dev.standupless.web.staging"
"""The Services ID staging signs in with."""


@pytest.fixture
def apple_provider(anon: Any, e2e_env: Any) -> dict[str, Any]:
    """Apple's row in the discovery answer, required of every deployed stage.

    Args:
        anon: The unauthenticated API client.
        e2e_env: The run's environment.

    Returns:
        The provider row the sign-in page renders its button from.
    """
    response = anon.get(PROVIDERS_PATH)
    assert response.status_code == 200, f"/oauth/providers answered {response.status_code}."
    rows = [row for row in response.json()["providers"] if row["id"] == "apple"]
    if not rows and e2e_env.is_local:
        pytest.skip("the local stack has no Apple credentials.")
    assert rows, "the stage stopped offering Sign in with Apple."
    return rows[0]


class TestAppleSignIn:
    """Discovery and the redirect to Apple."""

    def test_discovery_offers_apple(self, apple_provider: dict[str, Any]) -> None:
        """The sign-in page names the button from this row, so its label is Apple's own."""
        assert apple_provider["display_name"] == "Apple", apple_provider

    @WRITES
    def test_start_redirects_to_apple(self, anon: Any, e2e_env: Any, apple_provider: dict[str, Any]) -> None:
        """Starting a sign-in reaches Apple with this stage's identifiers and no others.

        Writes one state row, which expires on its own after ten minutes.
        """
        del apple_provider
        response = anon.get(START_PATH)
        assert response.status_code in (302, 303, 307), (
            f"starting a sign-in answered {response.status_code}: {response.text[:300]}"
        )
        target = urlsplit(response.headers["location"])
        assert (target.scheme, target.hostname, target.path) == ("https", "appleid.apple.com", "/auth/authorize")

        query = {name: values[0] for name, values in parse_qs(target.query).items()}
        expected_client = PRODUCTION_SERVICES_ID if e2e_env.is_production else STAGING_SERVICES_ID
        assert query.get("client_id") == expected_client, query.get("client_id")
        assert query.get("redirect_uri") == f"{e2e_env.api_base_url.rstrip('/')}{CALLBACK_PATH}"
        assert query.get("response_mode") == "form_post", query.get("response_mode")
        assert query.get("response_type") == "code", query.get("response_type")
        assert set(query.get("scope", "").split()) == {"name", "email"}, query.get("scope")
        assert query.get("state"), "the redirect carries no state."
