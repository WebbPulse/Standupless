"""The forged token the identity authorizer's e2e case sends is wrong in its signature alone."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

AUDIENCE = "test-api"


def _load_forged_token() -> ModuleType:
    """Load `e2e/forged_token.py` by path, since `e2e/` is not a package on the test path.

    Returns:
        The loaded module.
    """
    path = Path(__file__).resolve().parents[2] / "e2e" / "forged_token.py"
    spec = importlib.util.spec_from_file_location("forged_token_under_test", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


with_forged_signature = _load_forged_token().with_forged_signature


@pytest.fixture(scope="module")
def issuer_key() -> rsa.RSAPrivateKey:
    """The issuer's signing key, generated for this module."""
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(scope="module")
def genuine(issuer_key: rsa.RSAPrivateKey) -> str:
    """A token the issuer really signed."""
    return jwt.encode({"sub": "someone", "aud": AUDIENCE}, issuer_key, algorithm="RS256", headers={"kid": "real"})


def test_the_header_and_claims_are_kept(genuine: str) -> None:
    """Only the last segment changes, so the key id and every claim are the genuine ones."""
    forged = with_forged_signature(genuine)
    assert forged.split(".")[:2] == genuine.split(".")[:2]
    assert jwt.get_unverified_header(forged) == {"alg": "RS256", "typ": "JWT", "kid": "real"}


def test_the_issuers_key_refuses_the_signature(genuine: str, issuer_key: rsa.RSAPrivateKey) -> None:
    """The genuine token verifies and the forged one fails on its signature."""
    public = issuer_key.public_key()
    assert jwt.decode(genuine, public, algorithms=["RS256"], audience=AUDIENCE)["sub"] == "someone"
    with pytest.raises(jwt.InvalidSignatureError):
        jwt.decode(with_forged_signature(genuine), public, algorithms=["RS256"], audience=AUDIENCE)


def test_a_malformed_token_is_refused() -> None:
    """Something that is not a compact JWT is an error rather than a strange request."""
    with pytest.raises(ValueError, match="three segments"):
        with_forged_signature("not-a-token")
