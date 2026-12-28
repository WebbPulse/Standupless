"""Report at startup whether `SECRET_KEY` is a value this public repository publishes.

The CI workflow and the test suites carry throwaway keys in plain text, so a deployed
environment holding one of them would sign tokens anyone can forge. The report is a
single yes, no or could not check: nothing derived from the key itself is ever logged.
"""

from __future__ import annotations

import hmac
import logging
from collections.abc import Callable
from typing import Final, Literal

logger = logging.getLogger(__name__)

STARTUP_CHECK_EVENT: Final = "startup.secret_key_checked"
"""The fixed event name a log query finds the result by."""

COULD_NOT_CHECK: Final = "could_not_check"
"""The result when no key is set or the check failed, so a `false` always means a real key was compared."""

type SecretKeyCheckResult = bool | Literal["could_not_check"]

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


def _check(read_secret_key: Callable[[], str]) -> SecretKeyCheckResult:
    """The check's result, with every failure reduced to the one fixed value.

    The exception is dropped on purpose, because its message could quote the key.

    Args:
        read_secret_key: Returns the configured secret, or `""` when none is set.

    Returns:
        Whether the key is a published literal, or `COULD_NOT_CHECK` when no key is set
        or anything raised.
    """
    try:
        secret_key = read_secret_key()
        return is_known_secret_key(secret_key) if secret_key else COULD_NOT_CHECK
    except Exception:
        return COULD_NOT_CHECK


def log_secret_key_check(read_secret_key: Callable[[], str]) -> None:
    """Log one event saying whether the configured key is a published literal.

    Never raises for a key it cannot read or compare, so startup continues either way.
    Each branch names its own constant, so no value computed from the key reaches the logger.

    Args:
        read_secret_key: Returns the configured secret, or `""` when none is set.
    """
    result = _check(read_secret_key)
    outcome: SecretKeyCheckResult
    if result is True:
        outcome = True
    elif result is False:
        outcome = False
    else:
        outcome = COULD_NOT_CHECK
    logger.info(
        "secret key checked against known literals",
        extra={"event": STARTUP_CHECK_EVENT, "secret_key_known_literal": outcome},
    )
