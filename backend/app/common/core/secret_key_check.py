"""Report at startup whether `SECRET_KEY` is a value this public repository publishes.

The CI workflow and the test suites carry throwaway keys in plain text, so a deployed
environment holding one of them would sign tokens anyone can forge. The report is a
single yes or no: nothing derived from the key itself is ever logged.
"""

from __future__ import annotations

import hmac
import logging
from typing import Final

logger = logging.getLogger(__name__)

SECRET_KEY_CHECK_EVENT: Final = "startup.secret_key_checked"
"""The fixed event name a log query finds the result by."""

KNOWN_SECRET_KEY_LITERALS: Final[tuple[str, ...]] = (
    "test-secret-key-for-ci",
    "e2e-local-stack-secret-key",
    "e2e-openapi-build-only",
    "test-secret-key-not-a-real-one",
)
"""Every `SECRET_KEY` value committed to this repository, for CI, e2e and the unit suite."""


def is_known_secret_key(secret_key: str) -> bool:
    """Whether a key equals any published literal, compared in constant time.

    Every literal is compared even after a match, so timing names no literal.

    Args:
        secret_key: The configured application secret.

    Returns:
        True when the key is one of `KNOWN_SECRET_KEY_LITERALS`.
    """
    candidate = secret_key.encode()
    matches = [hmac.compare_digest(candidate, literal.encode()) for literal in KNOWN_SECRET_KEY_LITERALS]
    return any(matches)


def log_secret_key_check(secret_key: str) -> None:
    """Log one event saying whether the configured key is a published literal.

    An unset key logs nothing, so a `false` always means a real value was compared.
    Startup continues either way.

    Args:
        secret_key: The configured application secret, or `""` when none is set.
    """
    if not secret_key:
        return
    logger.info(
        "secret key checked against known literals",
        extra={"event": SECRET_KEY_CHECK_EVENT, "secret_key_known_literal": is_known_secret_key(secret_key)},
    )
