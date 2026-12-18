"""Every guarded route still refuses a caller carrying no claims at all."""

from __future__ import annotations

from tests.common.gate_claims.clients import GateClients
from tests.common.gate_claims.routes import MEMBER, UNAUTHORIZED, fill, guarded_routes
from tests.domains.helpers import sign_in_through_gate, sign_out


def test_the_same_routes_answer_401_without_any_claims(gate_clients: GateClients) -> None:
    """A guarded route still refuses a caller carrying no claims at all.

    Without this the claim-shape cases pass for the wrong reason: a route that
    stopped requiring a caller would never answer 401 to anything, and the
    parametrised case would read that as the gate shape working.
    """
    refused = 0
    for domain, method, path in guarded_routes():
        client = gate_clients[domain]
        sign_out(client)
        response = client.request(method, fill(path), json={})
        sign_in_through_gate(client, MEMBER)
        if response.status_code == UNAUTHORIZED:
            refused += 1

    total = len(guarded_routes())
    assert refused == total, f"only {refused} of {total} guarded routes refused an anonymous caller"
