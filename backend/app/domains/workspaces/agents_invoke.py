"""The agents consumer's one route: an agent change MCP asked for, run under this function's own grant.

The integrations function invokes this function directly, with no gateway in
between, so the route sits at the adapter's pass-through path and answers a gateway
request with a 404. `app.common.agent_updates.handle_invocation` does the work: it
verifies the caller's bearer itself and trusts nothing else in the event.
"""

from __future__ import annotations

from typing import Any, Mapping

from fastapi import APIRouter
from webbpulse.events import register_stream_consumer

from app.common.agent_updates import handle_invocation
from app.common.api.dependencies.repositories import Repositories
from app.common.composition.consumers import CONSUMERS

GRANT = CONSUMERS["workspaces-agents-consumer"]


def build_router(repositories: Repositories | None = None) -> APIRouter:
    """The consumer's router, at the pass-through path with no API prefix.

    Args:
        repositories: The bundle to serve from; the function's own grant by default.
            Passing one in is what lets a test drive the consumer against moto's tables.

    Returns:
        The router.
    """
    bundle = repositories if repositories is not None else GRANT.bundle()
    router = APIRouter()

    def consume(event: Mapping[str, Any]) -> Mapping[str, Any]:
        """Run one agent change against this function's bundle."""
        return handle_invocation(GRANT.narrow(bundle), event)

    register_stream_consumer(router, consume, per_record=False, log_event="workspaces.agents.invoke")
    return router
