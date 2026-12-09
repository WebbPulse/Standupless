"""The cipher builder every product secret was sealed with before `PurposeEnvelope`, kept verbatim.

Values already stored were written by this exact code, so tests seal with it and
open with the module under test to prove nothing at rest needs rewriting.
"""

from __future__ import annotations

import hashlib

from webbpulse.identity.crypto import SealedSecret, SecretMasterKeyCipher
from webbpulse.security import expand_key

MASTER = "dGVzdC1zaWduaW5nLWtleS1ub3QtYS1yZWFsLW9uZQ=="
"""The `WEBHOOK_SIGNING_KEY` the integration and agent profile tests run with."""


def legacy_cipher(master: str, key_info: bytes) -> SecretMasterKeyCipher:
    """The cipher a module's `_cipher()` builder returned before the envelope.

    Args:
        master: The environment's `WEBHOOK_SIGNING_KEY`.
        key_info: The module's `KEY_INFO`.

    Returns:
        The cipher, keyed exactly as the old builder keyed it.
    """
    return SecretMasterKeyCipher(expand_key(hashlib.sha256(master.encode()).digest(), key_info, 32))


def legacy_seal(plaintext: bytes, *, key_info: bytes, seal_purpose: str, context: str) -> SealedSecret:
    """Seal one value the way the old builder and its call site did.

    Args:
        plaintext: The bytes to seal.
        key_info: The module's `KEY_INFO`.
        seal_purpose: The module's `SEAL_PURPOSE`.
        context: What the call site passed as `user_id`.

    Returns:
        The sealed value, in the `secret-hkdf-v1` scheme.
    """
    return legacy_cipher(MASTER, key_info).seal(plaintext, user_id=context, purpose=seal_purpose)


class LegacyEnvelope:
    """Stands in for a module's envelope so its own write path seals with the old builder.

    Lets a test save through a module's public functions exactly as a deployed
    function did before the envelope, then read back through the new code.
    """

    def __init__(self, key_info: bytes, seal_purpose: str) -> None:
        """Bind to one module's legacy derivation.

        Args:
            key_info: The module's `KEY_INFO`.
            seal_purpose: The module's `SEAL_PURPOSE`.
        """
        self._key_info = key_info
        self._seal_purpose = seal_purpose

    def seal(self, plaintext: bytes, *, context: str) -> SealedSecret:
        """Seal with the old builder.

        Args:
            plaintext: The bytes to seal.
            context: What the value is bound to.

        Returns:
            The sealed value, in the `secret-hkdf-v1` scheme.
        """
        return legacy_seal(plaintext, key_info=self._key_info, seal_purpose=self._seal_purpose, context=context)
