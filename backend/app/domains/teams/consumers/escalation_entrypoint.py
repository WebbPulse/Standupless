"""The teams escalation consumer's entrypoint, run as its own Lambda function.

Same image as the `teams` routes, a different command. EventBridge Scheduler
invokes it once per pending escalation step, and no gateway route reaches it, so
it serves the consumer route and the root probes and nothing else.
"""

from typing import TYPE_CHECKING

from app.common.composition.consumers import CONSUMERS
from app.common.composition.wiring import Domain, domain_entrypoint

if TYPE_CHECKING:  # pragma: no cover
    from fastapi import APIRouter

GRANT = CONSUMERS["teams-escalation-consumer"]

DOMAIN = Domain(
    name="teams-escalation-consumer",
    title="Standupless teams escalation consumer",
    load_routers=lambda: [],
    load_unprefixed_routers=lambda _settings: _routers(),
    repositories=GRANT.repositories,
    read_repositories=GRANT.read_repositories,
)
"""A descriptor carrying this function's own grant and only its consumer's route."""


def _routers() -> "list[APIRouter]":
    """The escalation consumer's router alone."""
    from app.domains.teams.consumers.escalation import build_router

    return [build_router()]


build_app, main = domain_entrypoint(DOMAIN)


if __name__ == "__main__":
    main()
