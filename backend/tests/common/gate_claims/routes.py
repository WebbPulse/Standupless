"""The guarded route table and the request each claim-shape case sends."""

from __future__ import annotations

import json
import re
from collections.abc import Collection
from pathlib import Path

from fastapi.testclient import TestClient

from tests.domains.helpers import MEMBER

CONTRACT = Path(__file__).parent.parent / "route_contract.json"

INTERNAL = "internal"

PUBLIC = "public"

UNAUTHORIZED = 401

WORKSPACE = "01JB0000000000000000000GTW"

TEAM = "01JB0000000000000000000GTP"

ISSUE = "01JB0000000000000000000GTI"

PLACEHOLDER = "01JB00000000000000000PLCH"
"""What every path parameter other than the workspace id is filled with.

A guarded route reads the workspace id from the path and the caller from the
claims before it looks at anything else, so the remaining parameters only have to
be well formed. A row that does not exist gives a 404, which is the route working.
"""

DEDICATED_DOMAINS: frozenset[str] = frozenset({"planning", "integrations", "teams", "views", "workspaces"})
"""Domains whose routes each have a module of their own; every other domain shares one."""

Route = tuple[str, str, str]


def guarded_routes(
    only: Collection[str] | None = None, excluding: Collection[str] = (), part: tuple[int, int] | None = None
) -> list[Route]:
    """Every route that requires a caller, as domain, method and path.

    Public and internal routes are left out: neither reads claims, so neither can
    show a claim-shape regression.

    Args:
        only: When given, keep only the routes of these domains.
        excluding: Domains whose routes are left out.
        part: When given as `(index, parts)`, keep only that contiguous slice of
            the selected routes, so one domain can span several modules. The
            slices of every index together hold each route exactly once.

    Returns:
        The guarded routes, in contract order.
    """
    rows = json.loads(CONTRACT.read_text())
    routes = [
        (str(row["domain"]), str(row["method"]), str(row["path"]))
        for row in rows
        if str(row["auth"]) not in (INTERNAL, PUBLIC)
        and (only is None or str(row["domain"]) in only)
        and str(row["domain"]) not in excluding
    ]
    if part is None:
        return routes
    index, parts = part
    return routes[index * len(routes) // parts : (index + 1) * len(routes) // parts]


def fill(path: str) -> str:
    """One contract path with every parameter filled, the workspace by the seeded one.

    Args:
        path: A contract path with `{name}` parameters.

    Returns:
        The path with each parameter replaced by a well formed id.
    """

    def _substitute(match: re.Match[str]) -> str:
        """The value for one path parameter."""
        name = match.group(1)
        if name == "workspace_id":
            return WORKSPACE
        if name == "team_id":
            return TEAM
        if name == "issue_id":
            return ISSUE
        if name == "user_id":
            return MEMBER
        return PLACEHOLDER

    return re.sub(r"\{(\w+)\}", _substitute, path)


def assert_resolves_a_caller(client: TestClient, method: str, path: str) -> None:
    """Assert one guarded route answers something other than 401 to gate-shaped claims.

    A 401 here means the route could not find the caller in the claims the staging
    authorizer publishes, which is the whole class of failure this package exists
    for. Anything else, including a 403 on a capability this member does not hold,
    is the claims having been read.

    Args:
        client: A client for the route's domain, signed in through the gate.
        method: The route's HTTP method.
        path: The route's contract path.

    Raises:
        AssertionError: The route answered 401.
    """
    response = client.request(method, fill(path), json={})

    assert response.status_code != UNAUTHORIZED, (
        f"{method} {path} answered 401 to the staging gate's claim shape, so the deployed "
        f"authorizer's claims are not being read on it: {response.text[:300]}"
    )
