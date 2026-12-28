"""The recurring issue MCP tools' reading of the arguments an agent sends."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.domains.helpers import MEMBER
from tests.domains.integrations.conftest import TEAM, WORKSPACE
from tests.domains.integrations.mcp_isolation import recurring
from tests.domains.integrations.test_mcp import tool
from tests.domains.integrations.test_mcp_tools import mint_for, refusal


@pytest.mark.parametrize("weekday", ["1" * 39, "1" * 4301, "²"])
def test_an_unreadable_weekday_is_refused_by_name(
    client: TestClient, repositories: Any, workspace: str, weekday: str
) -> None:
    """A weekday too long to read, or no decimal number, is refused like an unknown day."""
    seeded = recurring.seed(repositories, WORKSPACE, TEAM)
    secret = mint_for(repositories, MEMBER, ("teams:read", "teams:write"))

    refused = refusal(
        tool(client, secret, "update_recurring_issue", {"team_id": TEAM, **seeded, "weekdays": [weekday]})
    )

    assert "weekday" in refused
