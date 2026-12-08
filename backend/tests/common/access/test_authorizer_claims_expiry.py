"""Authorizer-context claims are refused once their `exp` has passed.

The gateway authorizer caches its result per Authorization header, so a JWT presented
shortly before its `exp` keeps publishing its claims after the token has expired. The
backend trusts those claims without verifying the token again, so it has to check the
expiry itself, and it fails closed when the claims carry no readable `exp` at all.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi import HTTPException
from starlette.requests import Request
from webbpulse.http import REQUEST_CONTEXT_HEADER
from webbpulse.identity.claims import GATE_CLAIMS_KEY

from app.common.api.dependencies import authz
from app.common.api.dependencies.identity_claims import (
    UNAUTHENTICATED_DETAIL,
    ExpiredAuthorizerClaims,
    claims_expired,
    identity_claims,
    identity_subject,
)
from tests.domains.helpers import MEMBER

NOW = 1_800_000_000

KEY_CLAIMS = {"sub": MEMBER, "api_key": True}


def _request(context: Any, bearer: str | None = None) -> Request:
    """A bare request carrying `context` as the adapter's request context header.

    Args:
        context: The request context to encode.
        bearer: A bearer credential to present, if any.

    Returns:
        The request.
    """
    headers = {REQUEST_CONTEXT_HEADER: json.dumps(context)}
    if bearer:
        headers["authorization"] = f"Bearer {bearer}"
    raw = [(name.lower().encode(), value.encode()) for name, value in headers.items()]
    return Request({"type": "http", "method": "GET", "path": "/", "headers": raw, "query_string": b""})


def _native(**claims: Any) -> Request:
    """A request whose native JWT authorizer published `claims`.

    Args:
        **claims: The claims, as the gateway publishes them.

    Returns:
        The request.
    """
    return _request({"authorizer": {"jwt": {"claims": {"sub": MEMBER, **claims}}}})


def _gate(**claims: Any) -> Request:
    """A request whose staging gate published `claims` JSON encoded.

    Args:
        **claims: The claims, as the gate publishes them.

    Returns:
        The request.
    """
    encoded = json.dumps({"sub": MEMBER, **claims})
    return _request({"authorizer": {"lambda": {GATE_CLAIMS_KEY: encoded}}})


@pytest.mark.parametrize(
    ("exp", "expired"),
    [
        (NOW - 1, True),
        (NOW, True),
        (NOW + 1, False),
        (str(NOW - 1), True),
        (str(NOW), True),
        (str(NOW + 300), False),
        (f" {NOW + 300} ", False),
        (f"{NOW + 300}.5", False),
        (float(NOW + 300), False),
        ("soon", True),
        ("", True),
        ("inf", True),
        ("nan", True),
        (True, True),
        (None, True),
        ([NOW + 300], True),
    ],
)
def test_claims_expired_reads_exp_robustly_and_fails_closed(exp: Any, expired: bool) -> None:
    """An `exp` at or before now, or one that will not read, is expired."""
    assert claims_expired({"exp": exp}, now=NOW) is expired


def test_claims_without_exp_are_expired() -> None:
    """Both authorizers always publish `exp`, so its absence is refused."""
    assert claims_expired({"sub": MEMBER}, now=NOW) is True


def test_claims_expired_defaults_to_the_wall_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """With no `now`, the check reads `time.time()`."""
    import app.common.api.dependencies.identity_claims as module

    monkeypatch.setattr(module.time, "time", lambda: float(NOW))

    assert claims_expired({"exp": NOW}) is True
    assert claims_expired({"exp": NOW + 1}) is False


@pytest.mark.parametrize("build", [_native, _gate])
def test_an_exp_in_the_past_is_a_401(build: Any) -> None:
    """Claims a cached authorizer result kept publishing after `exp` are refused."""
    with pytest.raises(ExpiredAuthorizerClaims) as raised:
        identity_claims(build(exp=str(NOW - 60)), now=NOW)

    assert raised.value.status_code == 401
    assert raised.value.detail == UNAUTHENTICATED_DETAIL


@pytest.mark.parametrize("build", [_native, _gate])
def test_an_exp_exactly_now_is_a_401(build: Any) -> None:
    """A token is no longer valid at the second its `exp` names."""
    with pytest.raises(ExpiredAuthorizerClaims):
        identity_claims(build(exp=str(NOW)), now=NOW)


@pytest.mark.parametrize("build", [_native, _gate])
def test_an_exp_in_the_future_is_accepted(build: Any) -> None:
    """Unexpired claims come back coerced, `exp` an integer."""
    claims = identity_claims(build(exp=str(NOW + 300)), now=NOW)

    assert claims is not None
    assert claims["sub"] == MEMBER
    assert claims["exp"] == NOW + 300


def test_an_integer_exp_is_read_the_same_as_a_string() -> None:
    """The gate may publish a number where the native authorizer publishes a string."""
    assert identity_claims(_gate(exp=NOW + 300), now=NOW) is not None
    with pytest.raises(ExpiredAuthorizerClaims):
        identity_claims(_gate(exp=NOW), now=NOW)


@pytest.mark.parametrize("build", [_native, _gate])
def test_a_missing_exp_is_a_401(build: Any) -> None:
    """Claims with no `exp` cannot be shown unexpired, so they are refused."""
    with pytest.raises(ExpiredAuthorizerClaims):
        identity_claims(build(), now=NOW)


def test_the_401_is_the_same_http_exception_routes_raise() -> None:
    """A route that lets the refusal propagate answers the ordinary unauthenticated 401."""
    with pytest.raises(HTTPException) as raised:
        identity_claims(_native(exp="1"))

    assert raised.value.status_code == 401
    assert raised.value.detail == authz.UNAUTHENTICATED_DETAIL


def test_authz_refuses_expired_authorizer_claims() -> None:
    """`_claims`, which every guarded route resolves through, answers 401."""
    with pytest.raises(HTTPException) as raised:
        authz._claims(_native(exp="1"))

    assert raised.value.status_code == 401
    assert raised.value.detail == UNAUTHENTICATED_DETAIL


def test_authz_accepts_unexpired_authorizer_claims() -> None:
    """`_claims` hands unexpired authorizer claims straight through."""
    claims = authz._claims(_native(exp="99999999999", email_verified="true"))

    assert claims["sub"] == MEMBER


def test_bearer_claims_refuse_expired_claims_without_trying_other_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The MCP path answers `None` rather than raising, and verifies nothing else."""

    def _unreachable(*_args: Any, **_kwargs: Any) -> Any:
        """Fail the test if another credential is tried."""
        raise AssertionError("expired authorizer claims fell through to another credential")

    monkeypatch.setattr(authz, "_api_key_claims", _unreachable)
    monkeypatch.setattr(authz, "_mcp_token_claims", _unreachable)

    assert authz._bearer_claims(_native(exp="1")) is None


def test_identity_subject_reads_expired_claims_as_no_subject() -> None:
    """An optional auth route falls back to verifying the token, which refuses it too."""
    assert identity_subject(_native(exp="1")) == ""
    assert identity_subject(_native(exp="99999999999")) == MEMBER


def test_a_passed_through_api_key_context_still_reaches_key_verification(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A `wpk_` request the authorizer passed through carries no claims to check.

    Its context holds only `auth_source`, so there is no `exp` to refuse and the key
    is verified against its stored hash, exactly as before.
    """
    seen: list[Request] = []

    def _verified(request: Request, _repositories: Any = None) -> Any:
        """Record the call and answer as a verified key."""
        seen.append(request)
        return KEY_CLAIMS

    monkeypatch.setattr(authz, "_api_key_claims", _verified)
    request = _request({"authorizer": {"lambda": {"auth_source": "api_key"}}}, bearer="wpk_example")

    assert identity_claims(request) is None
    assert authz._claims(request) is KEY_CLAIMS
    assert seen == [request]
