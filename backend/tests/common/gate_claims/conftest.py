"""The seeded tenant and gate-signed clients every claim-shape case runs against."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from tests.common.gate_claims.clients import GateClients
from tests.common.gate_claims.routes import TEAM, WORKSPACE
from tests.domains.helpers import (
    MEMBER,
    add_member,
    add_team_member,
    make_team,
    make_user,
    make_workspace,
)


@pytest.fixture
def gate_clients(repositories: Any) -> Iterator[GateClients]:
    """Per-domain clients, all bound to one seeded tenant and signed in through the gate.

    The caller is a member of the workspace and of the team, which is the ordinary
    signed in caller whose 401 was the bug.

    Args:
        repositories: The bundle carrying every repository.

    Yields:
        The clients, built per domain on first use.
    """
    make_user(repositories, MEMBER, "member@example.com", "A Member")
    make_workspace(repositories, WORKSPACE, "gate", MEMBER)
    add_member(repositories, WORKSPACE, MEMBER, "member")
    make_team(repositories, WORKSPACE, TEAM, "GTE")
    add_team_member(repositories, WORKSPACE, TEAM, MEMBER, "admin")

    clients = GateClients(repositories)
    yield clients
    clients.close()
