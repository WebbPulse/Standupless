"""Authorizer-context claims are refused once their `exp` has passed.

The gateway authorizer caches its result per Authorization header, so a JWT presented
shortly before its `exp` keeps publishing its claims after the token has expired. The
package reader, `webbpulse.identity.claims.identity_claims`, refuses such claims and
fails closed when they carry no numeric `exp` at all. These tests hold this product's
routes to that behaviour through the reader they import and the resolvers built on it.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi import HTTPException
from starlette.requests import Request
from webbpulse.http import REQUEST_CONTEXT_HEADER
from webbpulse.identity import claims as package_claims
from webbpulse.identity.claims import GATE_CLAIMS_KEY

from app.common.api.dependencies import authz
from app.common.api.dependencies.identity_claims import (
    UNAUTHENTICATED_DETAIL,
    identity_claims,
    identity_subject,
)
from tests.domains.helpers import MEMBER

NOW = 1_800_000_000

KEY_CLAIMS = {"sub": MEMBER, "api_key": True}


@pytest.fixture
def frozen_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin the wall clock the package reader compares `exp` against to `NOW`.

    Args:
        monkeypatch: The pytest monkeypatch fixture.
    """
    monkeypatch.setattr(package_claims.time, "time", lambda: float(NOW))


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


@pytest.mark.parametrize("build", [_native, _gate])
@pytest.mark.parametrize(
    ("exp", "refused"),
    [
        (NOW - 1, True),
        (NOW, True),
        (NOW + 1, False),
        (str(NOW - 1), True),
        (str(NOW), True),
        (str(NOW + 300), False),
        (f" {NOW + 300} ", False),
        (f"{NOW + 300}.5", True),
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
@pytest.mark.usefixtures("frozen_clock")
def test_an_exp_that_is_past_or_unreadable_is_refused(build: Any, exp: Any, refused: bool) -> None:
    """Claims are trusted only while a numeric `exp` is strictly in the future."""
    assert (identity_claims(build(exp=exp)) is None) is refused


@pytest.mark.parametrize("build", [_native, _gate])
@pytest.mark.usefixtures("frozen_clock")
def test_a_missing_exp_is_refused(build: Any) -> None:
    """Claims with no `exp` cannot be shown unexpired, so they are refused."""
    assert identity_claims(build()) is None


@pytest.mark.parametrize("build", [_native, _gate])
@pytest.mark.usefixtures("frozen_clock")
def test_an_exp_in_the_future_is_accepted(build: Any) -> None:
    """Unexpired claims come back coerced, `exp` an integer."""
    claims = identity_claims(build(exp=str(NOW + 300)))

    assert claims is not None
    assert claims["sub"] == MEMBER
    assert claims["exp"] == NOW + 300


@pytest.mark.usefixtures("frozen_clock")
def test_authz_refuses_expired_authorizer_claims_with_the_unauthenticated_401() -> None:
    """`_claims`, which every guarded route resolves through, answers 401."""
    with pytest.raises(HTTPException) as raised:
        authz._claims(_native(exp=str(NOW - 60)))

    assert raised.value.status_code == 401
    assert raised.value.detail == UNAUTHENTICATED_DETAIL


@pytest.mark.usefixtures("frozen_clock")
def test_authz_refuses_authorizer_claims_without_exp() -> None:
    """A context that names a subject but no `exp` is a 401, not a signed in caller."""
    with pytest.raises(HTTPException) as raised:
        authz._claims(_native(email_verified="true"))

    assert raised.value.status_code == 401


@pytest.mark.parametrize("build", [_native, _gate])
@pytest.mark.usefixtures("frozen_clock")
def test_a_session_keeps_the_exp_its_authorizer_published(build: Any) -> None:
    """A signed in caller's claims carry the token's own `exp` through `_claims`."""
    claims = authz._claims(build(exp=str(NOW + 900), email_verified="true"))

    assert claims["sub"] == MEMBER
    assert claims["exp"] == NOW + 900


@pytest.mark.usefixtures("frozen_clock")
def test_bearer_claims_answer_none_for_expired_claims() -> None:
    """The MCP path answers `None` rather than raising, and does not revive the caller."""
    assert authz._bearer_claims(_native(exp=str(NOW - 60))) is None


@pytest.mark.usefixtures("frozen_clock")
def test_identity_subject_reads_expired_claims_as_no_subject() -> None:
    """An optional auth route falls back to verifying the token, which refuses it too."""
    assert identity_subject(_native(exp=str(NOW - 60))) == ""
    assert identity_subject(_native(exp=str(NOW + 60))) == MEMBER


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
