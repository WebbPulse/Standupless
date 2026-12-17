"""Half 1 of the guarded integrations routes resolve a caller from the staging gate's claim shape."""

from __future__ import annotations

import pytest

from tests.common.gate_claims.clients import GateClients
from tests.common.gate_claims.routes import assert_resolves_a_caller, guarded_routes


@pytest.mark.parametrize(
    ("domain", "method", "path"), guarded_routes(only={"integrations"}, part=(0, 2)), ids=lambda value: str(value)
)
def test_a_guarded_route_resolves_a_caller_from_gate_claims(
    gate_clients: GateClients, domain: str, method: str, path: str
) -> None:
    """One guarded integrations route answers something other than 401 to gate-shaped claims."""
    assert_resolves_a_caller(gate_clients[domain], method, path)
