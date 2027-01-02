"""The claim an outbound GitHub or Slack write takes, so two jobs never make it twice."""

from __future__ import annotations

from typing import Final

from app.common.claim_lifetime import CLAIM_LIFETIME

PENDING_STALE: Final = CLAIM_LIFETIME
"""How old a `pending` claim must be before another job may take it over."""


class ClaimHeld(RuntimeError):
    """Another attempt holds the claim on an outbound write, so this job must run again later.

    The holder may be running, or may have failed after it claimed. Raising keeps
    the job on its queue until the claim is released by success or goes stale,
    where returning would drop the write with the failed attempt.
    """
