"""The identity authorizer production runs, against the staging-only test API.

Every route of the staging product API sits behind the access gate's authorizer, so the
shared suite's token cases exercise the gate. Production runs a different function, the
http-api module's own identity authorizer. `terraform/staging_identity_api.tf` puts that
function in front of one route on an API of its own, and this module proves on real
Lambda that it admits a valid token and refuses each kind of bad one.

Each refusal is checked in the authorizer's log as well as by its status, because a 403
alone would also come from a function that fails to start and denies everything.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import pytest
from forged_token import with_forged_signature
from webbpulse.e2e.access_log import logs_client
from webbpulse.e2e.client import E2EClient
from webbpulse.http import ROUTE_KEY_HEADER

ROUTE_PATH = "/api/auth/health"

ROUTE_KEY = f"GET {ROUTE_PATH}"

WRONG_AUDIENCE = "https://e2e.invalid/not-this-audience"

LOG_WAIT_SECONDS = 120.0

LOG_POLL_SECONDS = 5.0

CLOCK_MARGIN_MILLISECONDS = 5_000

pytestmark = [pytest.mark.e2e_writes, pytest.mark.xdist_group("identity_authorizer")]


@pytest.fixture(scope="module")
def identity_api(e2e_env: Any, request: pytest.FixtureRequest) -> E2EClient:
    """An anonymous client for the test API, without the access gate's header.

    Args:
        e2e_env: The stage under test.
        request: The requesting test, used to build a boto3 session on staging only.

    Returns:
        A client whose base URL is the address Terraform published for the suite.
    """
    if e2e_env.environment != "staging":
        pytest.skip("only staging has the identity authorizer test API")
    ssm = request.getfixturevalue("boto3_session").client("ssm")
    parameter = ssm.get_parameter(Name="/standupless-staging/e2e/identity-api-endpoint")
    return E2EClient(base_url=parameter["Parameter"]["Value"])


@pytest.fixture(scope="module")
def authorizer_logged(identity_api: E2EClient, request: pytest.FixtureRequest) -> Callable[[str, int], bool]:
    """Whether the authorizer logged a reason after a given time, waiting for delivery.

    Args:
        identity_api: Requested so that no log client is built where the API does not exist.
        request: The requesting test, for the boto3 session.

    Returns:
        A function of the reason and the earliest event time in epoch milliseconds.
    """
    del identity_api
    client = logs_client(request.getfixturevalue("boto3_session"))

    def _logged(reason: str, since_ms: int) -> bool:
        """Poll the authorizer's log until the reason appears or the wait runs out."""
        deadline = time.monotonic() + LOG_WAIT_SECONDS
        while True:
            token: str | None = None
            while True:
                page = client.filter_log_events(
                    logGroupName="/aws/lambda/standupless-staging-identity-probe-identity-authorizer",
                    startTime=since_ms,
                    filterPattern=f'"{reason}"',
                    **({"nextToken": token} if token else {}),
                )
                if page.get("events"):
                    return True
                token = page.get("nextToken")
                if not token:
                    break
            if time.monotonic() >= deadline:
                return False
            time.sleep(LOG_POLL_SECONDS)

    return _logged


def _valid(mint: Callable[..., str]) -> str:
    """A fresh token this stage's own key signed."""
    return mint()


def _expired(mint: Callable[..., str]) -> str:
    """A genuine token whose expiry passed about an hour ago."""
    return mint(expires_in=1, now=int(time.time()) - 3600)


def _wrong_audience(mint: Callable[..., str]) -> str:
    """A genuine token minted for another audience."""
    return mint(audience=WRONG_AUDIENCE)


def _wrongly_signed(mint: Callable[..., str]) -> str:
    """A fresh token with the real key id and another key's signature."""
    return with_forged_signature(mint())


def _missing(mint: Callable[..., str]) -> None:
    """No token at all."""
    del mint


def test_a_valid_token_reaches_the_function(identity_api: E2EClient, minted_token: Callable[..., str]) -> None:
    """A token signed by this stage's key is admitted and the identity function answers."""
    response = identity_api.with_token(_valid(minted_token)).request("GET", ROUTE_PATH)
    assert response.status_code == 200, f"a valid token answered {response.status_code}"
    assert response.headers.get(ROUTE_KEY_HEADER) == ROUTE_KEY


@pytest.mark.parametrize(
    ("make_token", "reason"),
    [
        pytest.param(_expired, "access token rejected: expired or no exp", id="expired"),
        pytest.param(_wrong_audience, "access token rejected: wrong audience", id="wrong-audience"),
        pytest.param(_wrongly_signed, "access token rejected: signature does not verify", id="wrongly-signed"),
        pytest.param(_missing, "no bearer token was presented", id="missing"),
    ],
)
def test_a_bad_token_is_refused_for_its_own_reason(
    identity_api: E2EClient,
    minted_token: Callable[..., str],
    authorizer_logged: Callable[[str, int], bool],
    make_token: Callable[[Callable[..., str]], str | None],
    reason: str,
) -> None:
    """The authorizer answers 403 before the function runs, and logs why.

    Args:
        identity_api: The client for the test API.
        minted_token: Mints a token with this stage's signing key.
        authorizer_logged: Looks a reason up in the authorizer's log.
        make_token: Builds the bad token, or `None` to send no token.
        reason: What the authorizer logs when it refuses this token.
    """
    since_ms = int(time.time() * 1000) - CLOCK_MARGIN_MILLISECONDS
    response = identity_api.with_token(make_token(minted_token)).request("GET", ROUTE_PATH)
    assert response.status_code == 403, f"this token answered {response.status_code}"
    assert ROUTE_KEY_HEADER not in response.headers, "the request reached the identity function"
    assert authorizer_logged(reason, since_ms), f"the authorizer never logged {reason!r}"
