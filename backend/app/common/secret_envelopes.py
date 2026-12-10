"""The envelope every product secret sealed under `WEBHOOK_SIGNING_KEY` is built from.

Each kind of secret, a Slack bot token, a GitLab access token, a channel webhook
URL, an import's API key or an agent profile version, gets a `PurposeEnvelope` of
its own from here, so the derivation and the purpose naming live in one place.
New values are written with the library's `purpose-hkdf-v1` scheme, which runs the
master through HKDF-Extract under `standupless/<purpose>`. Values written before it
carry the `secret-hkdf-v1` scheme in their row and still open through the
`LegacyExpandedKey` each caller names, so nothing stored is rewritten.
"""

from __future__ import annotations

from typing import Final

from pydantic import SecretStr
from webbpulse.identity.crypto import LegacyExpandedKey, PurposeEnvelope

ENVELOPE_PREFIX: Final = "standupless/"
"""Prepended to every purpose to form its HKDF info, keeping it apart from other products' purposes."""


def master_key_envelope(master: str, purpose: str, *, legacy_key_info: bytes, legacy_purpose: str) -> PurposeEnvelope:
    """An envelope that writes the current scheme for one purpose and still opens the old one.

    Args:
        master: The environment's `WEBHOOK_SIGNING_KEY`, already checked to be set.
        purpose: The purpose name, such as `slack-bot-token`.
        legacy_key_info: The HKDF-Expand info the purpose's old cipher builder used.
        legacy_purpose: The `purpose` the old builder sealed and opened with.

    Returns:
        The envelope.
    """
    return PurposeEnvelope.for_purpose(
        SecretStr(master),
        purpose,
        prefix=ENVELOPE_PREFIX,
        legacy=LegacyExpandedKey(key_info=legacy_key_info, seal_purpose=legacy_purpose),
    )
