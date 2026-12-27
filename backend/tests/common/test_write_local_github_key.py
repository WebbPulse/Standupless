"""The throwaway local GitHub App key the e2e stack signs App JWTs with."""

from __future__ import annotations

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from scripts.write_local_github_key import generate_key


def test_generated_key_is_a_pkcs8_rsa_key_of_at_least_3072_bits() -> None:
    """The key loads as PKCS#8 RSA and meets the 3072 bit minimum."""
    pem = generate_key()
    assert pem.startswith("-----BEGIN PRIVATE KEY-----")
    key = serialization.load_pem_private_key(pem.encode(), password=None)
    assert isinstance(key, rsa.RSAPrivateKey)
    assert key.key_size >= 3072
