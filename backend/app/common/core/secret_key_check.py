"""Report at startup whether `SECRET_KEY` is a published value, and whether it is long enough.

The CI workflow and the test suites carry throwaway keys in plain text, so a deployed
environment holding one of them would sign tokens anyone can forge. A key shorter than
the HMAC-SHA256 output is weaker than the signatures it makes. Each answer is a yes, no or
could not check: nothing else about the key, its length included, is ever logged.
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
"""The result when no key is set or the check failed, so a yes or no always means a real key was read."""

MINIMUM_KEY_BYTES: Final = 32
"""The shortest key HS256 allows, the size of its hash output (RFC 7518, section 3.2)."""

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


def meets_minimum_length(secret_key: str) -> bool:
    """Whether a key holds at least `MINIMUM_KEY_BYTES` bytes.

    Args:
        secret_key: The configured application secret.

    Returns:
        True when the encoded key is long enough to sign with HS256.
    """
    return len(secret_key.encode()) >= MINIMUM_KEY_BYTES


def _check(read_secret_key: Callable[[], str], question: Callable[[str], bool]) -> SecretKeyCheckResult:
    """One question's answer, with every failure reduced to the one fixed value.

    The exception is dropped on purpose, because its message could quote the key. Each
    branch names its own constant, so no value computed from the key reaches the logger.

    Args:
        read_secret_key: Returns the configured secret, or `""` when none is set.
        question: The yes or no asked of the key.

    Returns:
        The answer, or `COULD_NOT_CHECK` when no key is set or anything raised.
    """
    try:
        secret_key = read_secret_key()
        if not secret_key:
            return COULD_NOT_CHECK
        if question(secret_key):
            return True
        return False
    except Exception:
        return COULD_NOT_CHECK


def log_secret_key_check(read_secret_key: Callable[[], str]) -> None:
    """Log one event saying whether the key is a published literal and whether it is long enough.

    Never raises for a key it cannot read or compare, so startup continues either way.

    Args:
        read_secret_key: Returns the configured secret, or `""` when none is set.
    """
    logger.info(
        "secret key checked against known literals and the minimum length",
        extra={
            "event": STARTUP_CHECK_EVENT,
            "known_literal": _check(read_secret_key, is_known_secret_key),
            "meets_minimum_length": _check(read_secret_key, meets_minimum_length),
        },
    )


class UnsafeSecretKeyError(RuntimeError):
    """A deployed application holds a `SECRET_KEY` that anyone could know or guess."""


def refuse_unsafe_secret_key(read_secret_key: Callable[[], str]) -> None:
    """Stop startup when the key is a published literal or shorter than the minimum.

    Only a definite answer refuses. A key that could not be read is left to the missing
    secret check, so a fault in this check alone cannot take a deployment down.

    Args:
        read_secret_key: Returns the configured secret, or `""` when none is set.

    Raises:
        UnsafeSecretKeyError: The key is published or too short. The message is fixed
            and carries nothing from the key.
    """
    if _check(read_secret_key, is_known_secret_key) is True:
        raise UnsafeSecretKeyError("SECRET_KEY is a value published in this repository")
    if _check(read_secret_key, meets_minimum_length) is False:
        raise UnsafeSecretKeyError("SECRET_KEY is shorter than the minimum length")
