"""The staging access gate's signed cookies on a WebSocket `$connect`.

The cookies are minted here the way the gate's login Lambda mints them: a custom
policy with no whitespace, signed RSA PKCS #1 v1.5 over SHA-1, both in CloudFront's
safe base64 alphabet. The CloudFront public key lookup is the one faked boundary.
"""

from __future__ import annotations

import base64
import json
from typing import Any

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.core.config import settings
from app.domains.integrations.realtime import gate as gate_module
from app.domains.integrations.realtime import websocket
from app.domains.integrations.realtime.gate import GateCookieCheck, default_gate, parse_cookies
from tests.domains.integrations.conftest import MEMBER, WORKSPACE
from tests.domains.integrations.test_realtime import connect_event, verifier

KEY_PAIR_ID = "K1GATEKEYPAIR"
"""The gate's CloudFront public key id."""

COOKIE_DOMAIN = "staging.standupless.dev"
"""The domain the gate scopes its cookies to."""

NOW = 1_800_000_000
"""The fixed clock every check runs at."""

GATE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
"""The gate's signing key."""

OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
"""A key that is not the gate's, such as a parent domain's gate."""


def public_pem(key: rsa.RSAPrivateKey) -> str:
    """The PEM public half of a private key.

    Args:
        key: The private key.

    Returns:
        The SubjectPublicKeyInfo PEM text.
    """
    return (
        key.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode()
    )


def safe_b64(payload: bytes) -> str:
    """Encode bytes in CloudFront's safe base64 alphabet.

    Args:
        payload: The bytes to encode.

    Returns:
        Base64 with `+`, `=` and `/` replaced by `-`, `_` and `~`.
    """
    return base64.b64encode(payload).decode().replace("+", "-").replace("=", "_").replace("/", "~")


def signed_pair(
    key: rsa.RSAPrivateKey = GATE_KEY, domain: str = COOKIE_DOMAIN, expires: int = NOW + 3600
) -> tuple[str, str]:
    """A policy and signature cookie pair, as the gate's login Lambda issues them.

    Args:
        key: The key to sign with.
        domain: The cookie domain the policy's resource names.
        expires: The policy's `AWS:EpochTime`.

    Returns:
        The encoded policy and the encoded signature.
    """
    policy = json.dumps(
        {
            "Statement": [
                {"Resource": f"https://*{domain}/*", "Condition": {"DateLessThan": {"AWS:EpochTime": expires}}}
            ]
        },
        separators=(",", ":"),
    ).encode()
    signature = key.sign(policy, padding.PKCS1v15(), hashes.SHA1())  # nosec B303
    return safe_b64(policy), safe_b64(signature)


def cookie_header(policy: str, signature: str, key_pair_id: str = KEY_PAIR_ID) -> str:
    """The three gate cookies as one `Cookie` header value.

    Args:
        policy: The encoded policy.
        signature: The encoded signature.
        key_pair_id: The key pair id cookie's value.

    Returns:
        The header value.
    """
    return f"CloudFront-Policy={policy}; CloudFront-Signature={signature}; CloudFront-Key-Pair-Id={key_pair_id}"


def with_cookie(event: dict[str, Any], header: str) -> dict[str, Any]:
    """A copy of a WebSocket event carrying one `Cookie` header.

    Args:
        event: The event.
        header: The header value.

    Returns:
        The event with the header added.
    """
    return {**event, "headers": {"Cookie": header}}


class FakeKeys:
    """Answers the gate's public key by id and counts the lookups."""

    def __init__(self, keys: dict[str, str] | None = None) -> None:
        """Hold the given ids and PEMs.

        Args:
            keys: Key pair ids mapped to PEM public keys.
        """
        self.keys = keys if keys is not None else {KEY_PAIR_ID: public_pem(GATE_KEY)}
        self.calls = 0

    def __call__(self, key_pair_id: str) -> str:
        """Answer the PEM for an id, raising for an unknown one.

        Args:
            key_pair_id: The id to look up.

        Returns:
            The PEM public key.

        Raises:
            KeyError: The id is unknown.
        """
        self.calls += 1
        return self.keys[key_pair_id]


def check(keys: FakeKeys | None = None) -> GateCookieCheck:
    """A gate check on the fixed clock.

    Args:
        keys: The public key lookup, a fresh one by default.

    Returns:
        The check.
    """
    return GateCookieCheck(KEY_PAIR_ID, COOKIE_DOMAIN, keys if keys is not None else FakeKeys(), clock=lambda: NOW)


def test_valid_gate_cookies_admit_a_connect() -> None:
    """The gate's own unexpired cookies for its domain admit the socket."""
    assert check().admits(with_cookie(connect_event("c-1", MEMBER), cookie_header(*signed_pair())))


@pytest.mark.parametrize(
    "header",
    [
        pytest.param("", id="no cookies"),
        pytest.param(cookie_header(*signed_pair(), key_pair_id="K-OTHER"), id="another key pair id"),
        pytest.param(cookie_header(*signed_pair(key=OTHER_KEY)), id="signed by another key"),
        pytest.param(cookie_header(*signed_pair(expires=NOW - 1)), id="expired"),
        pytest.param(cookie_header(*signed_pair(domain="standupless.dev")), id="another domain"),
        pytest.param(
            cookie_header(signed_pair(expires=NOW + 7200)[0], signed_pair()[1]),
            id="policy swapped under a signature",
        ),
        pytest.param(cookie_header("not~base64!", "x"), id="garbage"),
        pytest.param(f"CloudFront-Signature={signed_pair()[1]}; CloudFront-Key-Pair-Id={KEY_PAIR_ID}", id="no policy"),
    ],
)
def test_anything_but_the_gates_valid_cookies_is_refused(header: str) -> None:
    """Missing, foreign, expired, misdirected, tampered or malformed cookies refuse the socket."""
    event = with_cookie(connect_event("c-1", MEMBER), header) if header else connect_event("c-1", MEMBER)
    assert not check().admits(event)


def test_a_parent_gates_second_set_neither_admits_nor_refuses() -> None:
    """A foreign set beside the gate's own still admits; the foreign set alone does not."""
    own_policy, own_signature = signed_pair()
    other_policy, other_signature = signed_pair(key=OTHER_KEY)
    both = (
        f"CloudFront-Policy={other_policy}; CloudFront-Signature={other_signature}; "
        f"CloudFront-Key-Pair-Id=K-PARENT; "
        f"CloudFront-Policy={own_policy}; CloudFront-Signature={own_signature}; CloudFront-Key-Pair-Id={KEY_PAIR_ID}"
    )
    assert check().admits(with_cookie(connect_event("c-1", MEMBER), both))
    assert not check().admits(
        with_cookie(connect_event("c-1", MEMBER), cookie_header(other_policy, other_signature, "K-PARENT"))
    )


def test_cookies_are_read_from_multi_value_headers() -> None:
    """A `$connect` that delivers its cookies in `multiValueHeaders` is read the same way."""
    policy, signature = signed_pair()
    event = {
        **connect_event("c-1", MEMBER),
        "multiValueHeaders": {
            "cookie": [
                f"CloudFront-Policy={policy}",
                f"CloudFront-Signature={signature}; CloudFront-Key-Pair-Id={KEY_PAIR_ID}",
            ]
        },
    }
    assert parse_cookies(event)["CloudFront-Key-Pair-Id"] == [KEY_PAIR_ID]
    assert check().admits(event)


def test_the_public_key_is_read_once_and_remembered() -> None:
    """Many connects cost one CloudFront lookup."""
    keys = FakeKeys()
    gate = check(keys)
    event = with_cookie(connect_event("c-1", MEMBER), cookie_header(*signed_pair()))
    assert gate.admits(event)
    assert gate.admits(event)
    assert keys.calls == 1


def test_no_lookup_is_made_for_a_connect_without_the_gates_key_pair_id() -> None:
    """A socket with no gate cookies is refused before CloudFront is asked anything."""
    keys = FakeKeys()
    assert not check(keys).admits(connect_event("c-1", MEMBER))
    assert keys.calls == 0


def test_an_unreadable_public_key_refuses_and_is_tried_again() -> None:
    """A failed lookup fails closed, and a later connect looks the key up again."""
    keys = FakeKeys({})
    gate = check(keys)
    event = with_cookie(connect_event("c-1", MEMBER), cookie_header(*signed_pair()))
    assert not gate.admits(event)
    keys.keys[KEY_PAIR_ID] = public_pem(GATE_KEY)
    assert gate.admits(event)
    assert keys.calls == 2


def test_connect_without_gate_cookies_is_refused_before_the_token(repositories: Any, workspace: str) -> None:
    """A member with a good token but no gate session gets a 403 and no connection row."""
    response = websocket.handle_event(repositories, connect_event("c-1", MEMBER), verifier, gate=check())

    assert response["statusCode"] == 403
    assert repositories.realtime_connections.list_for_workspace(WORKSPACE) == []


def test_connect_with_gate_cookies_goes_on_to_the_token(repositories: Any, workspace: str) -> None:
    """With the gate's cookies the usual token and membership checks decide."""
    event = with_cookie(connect_event("c-1", MEMBER), cookie_header(*signed_pair()))
    assert websocket.handle_event(repositories, event, verifier, gate=check())["statusCode"] == 200

    bad_token = with_cookie(connect_event("c-2", "nobody", WORKSPACE), cookie_header(*signed_pair()))
    bad_token["queryStringParameters"] = {"token": "forged", "workspace_id": WORKSPACE}
    assert websocket.handle_event(repositories, bad_token, verifier, gate=check())["statusCode"] == 401


def test_the_route_applies_the_gate_its_factory_builds(repositories: Any, workspace: str) -> None:
    """The pass-through route refuses a connect without cookies when the gate is configured."""
    app = FastAPI()
    app.include_router(websocket.build_router(repositories, verifier, gate_factory=check))
    with TestClient(app) as client:
        refused = client.post("/events", json=connect_event("c-1", MEMBER))
        admitted = client.post("/events", json=with_cookie(connect_event("c-2", MEMBER), cookie_header(*signed_pair())))

    assert refused.json() == {"statusCode": 403}
    assert admitted.json() == {"statusCode": 200}


def test_no_gate_settings_means_no_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    """Outside staging the settings are empty and connects are not gated."""
    monkeypatch.setattr(gate_module, "_default_check", None)
    monkeypatch.setattr(settings, "REALTIME_GATE_KEY_PAIR_ID", "")
    monkeypatch.setattr(settings, "REALTIME_GATE_COOKIE_DOMAIN", COOKIE_DOMAIN)
    assert default_gate() is None


def test_gate_settings_build_one_check(monkeypatch: pytest.MonkeyPatch) -> None:
    """With both settings the process builds one check and keeps it."""
    monkeypatch.setattr(gate_module, "_default_check", None)
    monkeypatch.setattr(settings, "REALTIME_GATE_KEY_PAIR_ID", KEY_PAIR_ID)
    monkeypatch.setattr(settings, "REALTIME_GATE_COOKIE_DOMAIN", COOKIE_DOMAIN)
    first = default_gate()
    assert first is not None
    assert default_gate() is first
