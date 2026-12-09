"""Read the authorizer's identity claims, and verify a Bearer token where there are none.

Reading the claims is `webbpulse.identity.claims`, re-exported here so routes keep
one import. What stays is the product's own fallback: a real verification against
the identity issuer's published keys.

Claims reach a domain function only through the authorizer context, and the gateway
publishes them only for the route keys it enforces a token on. An optional auth route
is never one of those, so without this fallback every signed in caller on those routes
would read as anonymous.
"""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Mapping
from typing import Any, Optional

from fastapi import HTTPException, Request, status
from webbpulse.identity import (
    JwksVerifier,
    bearer_credential,
    cached_verifier,
    clear_verifier_cache,
    verified_bearer_subject,
)
from webbpulse.identity.claims import (
    GATE_CLAIMS_KEY,
    AuthorizerClaims,
    ClaimsUnavailable,
    gate_claims,
    read_authorizer_claims,
)

__all__ = [
    "GATE_CLAIMS_KEY",
    "UNAUTHENTICATED_DETAIL",
    "ExpiredAuthorizerClaims",
    "bearer_credential",
    "claims_expired",
    "clear_verifier_cache",
    "identity_claims",
    "identity_subject",
    "require_identity_subject",
    "verify_bearer_subject",
    "verify_mcp_bearer_claims",
]

logger = logging.getLogger(__name__)

UNAUTHENTICATED_DETAIL = {"error_code": "NOT_AUTHENTICATED", "message": "Sign in first."}


class ExpiredAuthorizerClaims(HTTPException):
    """A 401 for authorizer claims whose `exp` has passed or cannot be read.

    An `HTTPException`, so a route that lets it propagate answers the same 401 shape as
    any other unauthenticated caller, while a caller that must answer `None` instead of
    raising can catch this type alone.
    """

    def __init__(self) -> None:
        """Build the 401 carrying the module's unauthenticated detail."""
        super().__init__(status_code=status.HTTP_401_UNAUTHORIZED, detail=dict(UNAUTHENTICATED_DETAIL))


def claims_expired(claims: Mapping[str, Any], *, now: float | None = None) -> bool:
    """Whether claims are past their `exp`, failing closed on a missing or unreadable one.

    The gateway authorizer caches its result per Authorization header, so its claims can
    outlive the token they came from. Both the native JWT authorizer and the staging gate
    always publish `exp`, as a string, so a missing or malformed value is refused rather
    than trusted.

    Args:
        claims: The claims to check, coerced or as the gateway sent them.
        now: The current epoch seconds, defaulting to `time.time()`.

    Returns:
        True when `exp` is absent, unreadable, not finite, or at or before `now`.
    """
    expires_at = _epoch_seconds(claims.get("exp"))
    if expires_at is None:
        return True
    moment = time.time() if now is None else now
    return expires_at <= moment


def _epoch_seconds(value: Any) -> float | None:
    """Read a NumericDate claim from an int, float or numeric string.

    Args:
        value: The raw claim value.

    Returns:
        The epoch seconds, or `None` when the value is missing, boolean, non-numeric or
        not finite.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        try:
            number = float(value.strip())
        except ValueError:
            return None
    else:
        return None
    return number if math.isfinite(number) else None


def _published_claims(request: Request) -> AuthorizerClaims | None:
    """Whatever claims an authorizer published, expired or not.

    Reads the native JWT authorizer's claims first and the staging gate's second, without
    the package's own expiry filter, so `identity_claims` can tell expired claims, which
    it refuses with a 401, from no claims at all.

    Args:
        request: The incoming request.

    Returns:
        The coerced claims, or `None` when no authorizer published any.
    """
    try:
        return read_authorizer_claims(request)
    except ClaimsUnavailable:
        gate = gate_claims(request)
        return None if gate is None else AuthorizerClaims(gate)


def identity_claims(request: Request, *, now: float | None = None) -> AuthorizerClaims | None:
    """The gateway authorizer's claims for this request, refused once they have expired.

    The one place this product reads authorizer-context claims. The package reader
    trusts whatever the gateway published, and a cached authorizer result keeps
    publishing a token's claims after its `exp`, so the expiry is checked here before
    anything relies on them.

    Args:
        request: The incoming request.
        now: The current epoch seconds, defaulting to `time.time()`.

    Returns:
        The claims, or `None` when no authorizer published any.

    Raises:
        ExpiredAuthorizerClaims: The claims carry an `exp` at or before `now`, or none
            that can be read.
    """
    claims = _published_claims(request)
    if claims is not None and claims_expired(claims, now=now):
        raise ExpiredAuthorizerClaims()
    return claims


def identity_subject(request: Request) -> str:
    """The `sub` from this request's unexpired authorizer claims, or `""`.

    Expired claims read as no subject rather than raising, so an optional auth route
    falls back to verifying the presented token, which refuses it the same way.

    Args:
        request: The incoming request.

    Returns:
        The subject, or `""` when no unexpired claims carry one.
    """
    try:
        claims = identity_claims(request)
    except ExpiredAuthorizerClaims:
        return ""
    if claims is None:
        return ""
    return str(claims.get("sub", "") or "")


def verify_bearer_subject(request: Request) -> str:
    """The `sub` of a Bearer identity token verified in this process, or `""`.

    A real verification: signature, issuer, audience, expiry and not-before, through
    `webbpulse.identity.verified_bearer_subject`. Every failure answers `""` rather than
    raising, so a bad or expired token on an optional auth route is an anonymous caller
    and not an error.
    """
    return verified_bearer_subject(request, _verifier())


def caller_subject(request: Request) -> str:
    """The verified `sub` of whoever is asking, or `""` for nobody.

    Prefers the gateway authorizer's already-checked claims and falls back to
    verifying the presented token here.
    """
    subject = identity_subject(request)
    if subject:
        return subject
    return verify_bearer_subject(request)


def require_identity_subject(request: Request) -> str:
    """The caller's `sub`, or a 401. The dependency an authenticated route names."""
    from fastapi import HTTPException, status

    subject = caller_subject(request)
    if not subject:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"error_code": "NOT_AUTHENTICATED", "message": "Sign in first."},
        )
    return subject


def verify_mcp_bearer_claims(request: Request) -> Optional[Any]:
    """The verified claims of an MCP access token on this request, or `None`.

    An MCP token is an ordinary product access token with two differences that matter
    here. Its `aud` is the RFC 8707 resource, which is the MCP endpoint's own URL rather
    than `IDENTITY_AUDIENCE`, so it is verified against `IDENTITY_MCP_RESOURCE_URL`. And
    the gateway route for `/api/mcp` carries `authorization_type = "NONE"` so the endpoint
    can answer the discovery challenge itself, which means no authorizer ever runs and the
    signature has to be checked in this process.

    Verification is the package's `JwksVerifier` over the issuer's published key set:
    RS256, `iss`, `aud`, `exp` and `nbf`, with no KMS grant. Every failure answers `None`
    rather than raising, because the caller turns a refusal into the challenge response and
    must not be able to tell a forged token from an expired one.
    """
    presented = bearer_credential(request)
    if not presented:
        return None

    verifier = _mcp_verifier()
    if verifier is None:
        return None
    try:
        claims = verifier.verify(presented)
    except Exception:
        logger.debug("An MCP access token did not verify.", exc_info=True)
        return None

    return AuthorizerClaims(claims)


def _identity_settings() -> Optional[Any]:
    """The product settings, or `None` on a function whose environment cannot build them."""
    try:
        from app.common.core.config import settings

        return settings
    except Exception:
        logger.debug("No identity settings on this function.", exc_info=True)
        return None


def _mcp_verifier() -> Optional[JwksVerifier]:
    """The shared verifier for an MCP token, its audience the MCP resource, or `None`.

    Separate from `_verifier` because the two check different audiences against the same
    issuer. `cached_verifier` keeps one instance per issuer, audience and key set URI for
    the life of the execution environment.
    """
    settings = _identity_settings()
    if settings is None:
        return None
    return cached_verifier(
        settings.IDENTITY_ISSUER,
        settings.IDENTITY_MCP_RESOURCE_URL,
        jwks_uri=settings.IDENTITY_JWKS_URL,
    )


def _verifier() -> Optional[JwksVerifier]:
    """The shared verifier for a product identity token, or `None` where none can be built.

    A domain function holds only the issuer and the audience, so it verifies against
    the issuer's published key set and needs no KMS grant.
    """
    settings = _identity_settings()
    if settings is None:
        return None
    return cached_verifier(
        settings.IDENTITY_ISSUER,
        settings.IDENTITY_AUDIENCE,
        jwks_uri=settings.IDENTITY_JWKS_URL,
    )
