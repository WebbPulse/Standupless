"""Re-sign an access token with a key the issuer never published.

The result differs from a genuine token only in its signature: the header, `kid`
included, and the claims are kept byte for byte. A verifier that refuses it can only
have refused the signature.
"""

from __future__ import annotations

import base64

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

KEY_SIZE = 2048

PUBLIC_EXPONENT = 65537


def with_forged_signature(token: str) -> str:
    """The same RS256 token, signed by a throwaway key instead of the issuer's.

    Args:
        token: A genuine compact JWT of three segments.

    Returns:
        A compact JWT with the original header and claims and a signature that is well
        formed but does not verify against the issuer's key.

    Raises:
        ValueError: The token is not three segments.
    """
    segments = token.split(".")
    if len(segments) != 3:
        raise ValueError("The token is not a compact JWT of three segments.")
    signed = ".".join(segments[:2])
    key = rsa.generate_private_key(public_exponent=PUBLIC_EXPONENT, key_size=KEY_SIZE)
    signature = key.sign(signed.encode("ascii"), padding.PKCS1v15(), hashes.SHA256())
    encoded = base64.urlsafe_b64encode(signature).rstrip(b"=").decode("ascii")
    return f"{signed}.{encoded}"
