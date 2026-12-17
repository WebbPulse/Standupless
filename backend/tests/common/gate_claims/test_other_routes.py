"""Every guarded route outside the dedicated domains resolves a caller from gate claims."""

from __future__ import annotations

import pytest

from tests.common.gate_claims.clients import GateClients
from tests.common.gate_claims.routes import DEDICATED_DOMAINS, assert_resolves_a_caller, guarded_routes


@pytest.mark.parametrize(
    ("domain", "method", "path"), guarded_routes(excluding=DEDICATED_DOMAINS), ids=lambda value: str(value)
)
def test_a_guarded_route_resolves_a_caller_from_gate_claims(
    gate_clients: GateClients, domain: str, method: str, path: str
) -> None:
    """One guarded non-dedicated route answers something other than 401 to gate-shaped claims."""
    assert_resolves_a_caller(gate_clients[domain], method, path)
