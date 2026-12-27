"""The staging access gate's signed cookies, checked on a WebSocket `$connect`.

Staging puts every host behind the shared `staging-access-gate` module. Its login
Lambda signs four CloudFront cookies, `CloudFront-Policy`, `CloudFront-Signature`,
`CloudFront-Key-Pair-Id` and `CloudFront-Hash-Algorithm`, scoped to the staging apex so that every host under it
receives them, `realtime.staging.<domain>` included. The HTTP API's authorizer
admits a request only when those cookies verify, and this module applies the same
test to a socket before the identity token is looked at:

- one `CloudFront-Key-Pair-Id` value is the gate's own key pair id;
- every `CloudFront-Hash-Algorithm` value is one CloudFront knows, SHA1 or SHA256,
  and one of them is SHA256; an absent value means SHA1, as it does to CloudFront;
- one policy and signature pair verifies as RSA PKCS #1 v1.5 over SHA-256 with
  that key, both in CloudFront's safe base64 alphabet;
- the policy's resource is `https://*<cookie domain>/*` and its `AWS:EpochTime`
  is still in the future.

The key pair id comes from the module's output through the function's environment,
and the public key is read from CloudFront by that id at run time and remembered per
id, so a rotated signing key is picked up by the apply that publishes its new id.

The authorizer still verifies SHA1, but the gate has signed only SHA256 since
platform-modules 2.89.0, so a SHA1 set is recognised here and never verified: it
cannot admit a socket, and it does not spoil a SHA256 set beside it. Each refusal is
logged at INFO with its reason. Nothing here logs a cookie value or a key.
"""

from __future__ import annotations

import base64
import json
import logging
import threading
import time
from collections.abc import Callable, Mapping
from typing import Any, Literal

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from app.common.core.config import settings

_log = logging.getLogger(__name__)

KEY_PAIR_ID_COOKIE = "CloudFront-Key-Pair-Id"
"""The cookie naming the CloudFront public key the session was signed for."""

POLICY_COOKIE = "CloudFront-Policy"
"""The cookie carrying the signed custom policy."""

SIGNATURE_COOKIE = "CloudFront-Signature"
"""The cookie carrying the policy's signature."""

HASH_ALGORITHM_COOKIE = "CloudFront-Hash-Algorithm"
"""The cookie naming the hash the signature was made with; absent means SHA1."""

KNOWN_HASH_ALGORITHMS = frozenset({"SHA1", "SHA256"})
"""The `CloudFront-Hash-Algorithm` values CloudFront and the HTTP authorizer recognise."""

VERIFIED_HASH_ALGORITHM = "SHA256"
"""The one algorithm a signature is verified under; the gate no longer signs SHA1."""

DenialReason = Literal[
    "no_gate_key_pair_id",
    "no_policy_or_signature",
    "sha1_only",
    "unknown_hash_algorithm",
    "public_key_unavailable",
    "no_valid_signed_pair",
]
"""Why a `$connect` was refused, as logged."""

MAX_VALUES_PER_COOKIE = 4
"""How many values of one cookie name are tried, the same bound the HTTP authorizer keeps."""

PublicKeyFetcher = Callable[[str], str]
"""Answers the PEM public key CloudFront holds for a key pair id, or raises."""


def _cloudfront_safe_b64decode(value: str) -> bytes:
    """Decode CloudFront's base64 alphabet, where `-`, `_` and `~` stand for `+`, `=` and `/`.

    Args:
        value: The encoded cookie value.

    Returns:
        The decoded bytes.

    Raises:
        binascii.Error: The value is not base64 once translated.
    """
    standard = value.replace("-", "+").replace("_", "=").replace("~", "/")
    return base64.b64decode(standard, validate=True)


def _cookie_headers(event: Mapping[str, Any]) -> list[str]:
    """Every `Cookie` header value a `$connect` event carries, from either header map.

    Args:
        event: The API Gateway WebSocket event.

    Returns:
        The raw header values, possibly empty.
    """
    values: list[str] = []
    multi = event.get("multiValueHeaders")
    if isinstance(multi, Mapping):
        for name, entries in multi.items():
            if str(name).lower() == "cookie" and isinstance(entries, list):
                values.extend(str(entry) for entry in entries if entry is not None)
    headers = event.get("headers")
    if not values and isinstance(headers, Mapping):
        for name, entry in headers.items():
            if str(name).lower() == "cookie" and entry is not None:
                values.append(str(entry))
    return values


def parse_cookies(event: Mapping[str, Any]) -> dict[str, list[str]]:
    """Collect every value per cookie name, keeping duplicates up to a small bound.

    A gate on a parent domain can put a second set of the same three names on the
    request, so each name maps to the distinct values seen, in order.

    Args:
        event: The API Gateway WebSocket event.

    Returns:
        Cookie names mapped to their distinct values.
    """
    cookies: dict[str, list[str]] = {}
    for header in _cookie_headers(event):
        for pair in header.split(";"):
            name, separator, value = pair.partition("=")
            name = name.strip()
            if not separator or not name:
                continue
            seen = cookies.setdefault(name, [])
            value = value.strip()
            if value not in seen and len(seen) < MAX_VALUES_PER_COOKIE:
                seen.append(value)
    return cookies


def cloudfront_public_key(key_pair_id: str) -> str:
    """Read the PEM public key CloudFront holds for a key pair id.

    Args:
        key_pair_id: The CloudFront public key id the gate signs with.

    Returns:
        The PEM encoded public key.

    Raises:
        botocore.exceptions.ClientError: CloudFront refused or does not know the id.
    """
    import boto3

    client: Any = boto3.client("cloudfront")
    response: Mapping[str, Any] = client.get_public_key(Id=key_pair_id)
    return str(response["PublicKey"]["PublicKeyConfig"]["EncodedKey"])


class GateCookieCheck:
    """Admits a `$connect` only when it carries this gate's valid signed cookies."""

    def __init__(
        self,
        key_pair_id: str,
        cookie_domain: str,
        fetch_public_key: PublicKeyFetcher = cloudfront_public_key,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Bind the check to one gate.

        Args:
            key_pair_id: The gate's CloudFront public key id.
            cookie_domain: The domain the gate scopes its cookies to, such as
                `staging.standupless.dev`.
            fetch_public_key: Reads the PEM public key for a key pair id.
            clock: The current time in epoch seconds.
        """
        self._key_pair_id = key_pair_id
        self._expected_resource = f"https://*{cookie_domain}/*"
        self._fetch_public_key = fetch_public_key
        self._clock = clock
        self._public_key: rsa.RSAPublicKey | None = None
        self._lock = threading.Lock()

    def _key(self) -> rsa.RSAPublicKey | None:
        """The gate's public key, read once and remembered, or None when it cannot be read.

        Returns:
            The RSA public key, or None when the fetch failed or the key is not RSA.
        """
        with self._lock:
            if self._public_key is None:
                try:
                    loaded = serialization.load_pem_public_key(self._fetch_public_key(self._key_pair_id).encode())
                except Exception:
                    _log.warning(
                        "The staging gate public key could not be read; WebSocket connects are refused.",
                        exc_info=True,
                        extra={"event": "integrations.realtime.gate_key_unavailable"},
                    )
                    return None
                if not isinstance(loaded, rsa.RSAPublicKey):
                    _log.warning(
                        "The staging gate public key is not an RSA key; WebSocket connects are refused.",
                        extra={"event": "integrations.realtime.gate_key_unavailable"},
                    )
                    return None
                self._public_key = loaded
            return self._public_key

    def _pair_valid(self, key: rsa.RSAPublicKey, policy_cookie: str, signature_cookie: str) -> bool:
        """Whether one policy and signature pair is this gate's, for its domain, and unexpired.

        Args:
            key: The gate's public key.
            policy_cookie: A `CloudFront-Policy` value.
            signature_cookie: A `CloudFront-Signature` value.

        Returns:
            True when the signature verifies and the policy admits this domain now.
        """
        try:
            policy = _cloudfront_safe_b64decode(policy_cookie)
            signature = _cloudfront_safe_b64decode(signature_cookie)
            key.verify(signature, policy, padding.PKCS1v15(), hashes.SHA256())
            statements = json.loads(policy.decode()).get("Statement") or []
        except (InvalidSignature, ValueError, AttributeError):
            return False
        if not isinstance(statements, list) or not statements or not isinstance(statements[0], Mapping):
            return False
        statement: Mapping[str, Any] = statements[0]
        if statement.get("Resource") != self._expected_resource:
            return False
        condition = statement.get("Condition")
        less_than = condition.get("DateLessThan") if isinstance(condition, Mapping) else None
        expires = less_than.get("AWS:EpochTime") if isinstance(less_than, Mapping) else None
        return isinstance(expires, int) and not isinstance(expires, bool) and expires > int(self._clock())

    def admits(self, event: Mapping[str, Any]) -> bool:
        """Whether the `$connect` event carries this gate's valid signed cookies.

        Args:
            event: The API Gateway WebSocket event.

        Returns:
            True when one key pair id is the gate's, the hash algorithm values name SHA256
            and nothing CloudFront does not know, and one policy and signature pair verifies.
        """
        reason = self._denial(parse_cookies(event))
        if reason is None:
            return True
        _log.info(
            "A WebSocket connect was refused by the staging gate: %s.",
            reason,
            extra={"event": "integrations.realtime.gate_denied", "reason": reason},
        )
        return False

    def _denial(self, cookies: Mapping[str, list[str]]) -> DenialReason | None:
        """Why these cookies do not admit a socket, or None when they do.

        Args:
            cookies: Cookie names mapped to their distinct values.

        Returns:
            The reason for refusing, or None to admit.
        """
        if self._key_pair_id not in cookies.get(KEY_PAIR_ID_COOKIE, []):
            return "no_gate_key_pair_id"
        policies = cookies.get(POLICY_COOKIE, [])
        signatures = cookies.get(SIGNATURE_COOKIE, [])
        if not policies or not signatures:
            return "no_policy_or_signature"
        algorithms = cookies.get(HASH_ALGORITHM_COOKIE, [])
        if not all(algorithm in KNOWN_HASH_ALGORITHMS for algorithm in algorithms):
            return "unknown_hash_algorithm"
        if VERIFIED_HASH_ALGORITHM not in algorithms:
            return "sha1_only"
        key = self._key()
        if key is None:
            return "public_key_unavailable"
        if any(self._pair_valid(key, policy, signature) for policy in policies for signature in signatures):
            return None
        return "no_valid_signed_pair"


_default_check: GateCookieCheck | None = None


def default_gate() -> GateCookieCheck | None:
    """The process's gate check, or None where this environment has no staging gate.

    Returns:
        The check bound to `REALTIME_GATE_KEY_PAIR_ID` and `REALTIME_GATE_COOKIE_DOMAIN`,
        or None when either is empty.
    """
    global _default_check
    key_pair_id = settings.REALTIME_GATE_KEY_PAIR_ID.strip()
    cookie_domain = settings.REALTIME_GATE_COOKIE_DOMAIN.strip()
    if not key_pair_id or not cookie_domain:
        return None
    if _default_check is None:
        _default_check = GateCookieCheck(key_pair_id, cookie_domain)
    return _default_check
