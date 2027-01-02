"""How long a claim on work that must not run twice holds before another run may take it.

A claim is only safe to take over once the run that holds it cannot still be going.
Lambda kills a run at its function's timeout, so every claim a background consumer takes
lasts a little longer than the slowest function those consumers run on.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Final

CLAIM_LIFETIME: Final = timedelta(seconds=165)
"""How long a background run's claim holds.

Longer than the events worker's 150 second timeout (`terraform/lambda_backend.tf`), so a
claim that has run out belongs to a run Lambda has already killed, even when the claim is
timed from the start of that run. Shorter than the 180 second visibility timeout of the
queues whose jobs take one (`terraform/sqs.tf`), so a job's first redelivery can take over.
"""
