"""The workspaces agents consumer's entrypoint, served to direct invocations only.

It runs as its own image function today, and the worker dispatcher also routes the
`workspaces-agents` alias here. Only the integrations function invokes it, to make the
one `users` write MCP's `update_agent` needs; no gateway route and no function URL reach
it, so it serves that route and the root probes and nothing else. Its narrow grant is the
point, so it never runs as the shared worker role, which the integrations consumers use.
"""

from typing import TYPE_CHECKING

from app.common.composition.consumers import CONSUMERS
from app.common.composition.wiring import Domain, domain_entrypoint

if TYPE_CHECKING:  # pragma: no cover
    from fastapi import APIRouter

GRANT = CONSUMERS["workspaces-agents-consumer"]

DOMAIN = Domain(
    name="workspaces-agents-consumer",
    title="Standupless workspaces agents consumer",
    load_routers=lambda: [],
    load_unprefixed_routers=lambda _settings: _routers(),
    repositories=GRANT.repositories,
    read_repositories=GRANT.read_repositories,
)
"""A descriptor carrying this function's own grant and only its consumer's route."""


def _routers() -> "list[APIRouter]":
    """The agents consumer's router alone."""
    from app.domains.workspaces.agents_invoke import build_router

    return [build_router()]


build_app, main = domain_entrypoint(DOMAIN)


if __name__ == "__main__":
    main()
