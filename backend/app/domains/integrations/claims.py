"""How long a claim on an outbound GitHub or Slack write holds."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

PENDING_STALE: Final = timedelta(seconds=165)
"""How old a `pending` claim must be before another job may take it over.

Longer than the events worker's 150 second timeout, so the job that holds a stale claim
is dead and two jobs never write at once. Shorter than the 180 second visibility timeout
of the queues that carry these jobs, so the first redelivery can take over from a job
that claimed soon after it started.
"""
