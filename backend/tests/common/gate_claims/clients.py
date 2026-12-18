"""Per-domain clients signed in through the staging gate, built on first use."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from app.common.composition.domains import DOMAINS
from app.common.composition.wiring import build_domain_app
from tests.domains.helpers import MEMBER, sign_in_through_gate


class GateClients:
    """One client per domain, built on first use and signed in through the gate.

    Built per domain rather than from Root A because that is the application each
    deployed function runs, so a route answering here is the route answering in
    production. A case reaches one domain, so building only that one keeps each
    case from paying for every other domain's application.
    """

    def __init__(self, repositories: Any) -> None:
        """Hold the repositories each domain's application is bound to.

        Args:
            repositories: The bundle the seeded tenant lives in.
        """
        self._repositories = repositories
        self._clients: dict[str, TestClient] = {}

    def __getitem__(self, name: str) -> TestClient:
        """The signed in client for one domain, building it the first time.

        Args:
            name: A key of the domain registry.

        Returns:
            A client for that domain's application, signed in as the member.

        Raises:
            KeyError: The registry has no such domain.
        """
        if name not in self._clients:
            from app.common.api.dependencies.repositories import bind_repositories

            app = build_domain_app(DOMAINS[name])
            bind_repositories(app, self._repositories)
            client = TestClient(app)
            client.__enter__()
            sign_in_through_gate(client, MEMBER)
            self._clients[name] = client
        return self._clients[name]

    def close(self) -> None:
        """Exit every client that was built."""
        for client in self._clients.values():
            client.__exit__(None, None, None)
        self._clients.clear()
