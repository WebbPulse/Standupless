"""The upload sweep's entrypoint, run as its own Lambda function.

Same image as the `discussion` routes, a different command. It stays its own
function rather than a worker alias because its narrow grant is the point: the
shared worker role is a union that may delete attachment objects, and this one may
only list them and read the rows that name them.
"""

from typing import TYPE_CHECKING

from app.common.composition.consumers import CONSUMERS
from app.common.composition.wiring import Domain, domain_entrypoint

if TYPE_CHECKING:  # pragma: no cover
    from fastapi import APIRouter

GRANT = CONSUMERS["discussion-sweep-consumer"]

DOMAIN = Domain(
    name="discussion-sweep-consumer",
    title="Standupless upload sweep consumer",
    load_routers=lambda: [],
    load_unprefixed_routers=lambda _settings: _routers(),
    repositories=GRANT.repositories,
    read_repositories=GRANT.read_repositories,
)
"""A descriptor carrying this function's own grant and only its consumer's route."""


def _routers() -> "list[APIRouter]":
    """The sweep consumer's router alone."""
    from app.domains.discussion.consumers.sweep import build_router

    return [build_router()]


build_app, main = domain_entrypoint(DOMAIN)


if __name__ == "__main__":
    main()
