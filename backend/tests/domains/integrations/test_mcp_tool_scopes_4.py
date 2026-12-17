"""Scope refusal for slice 4 of the sorted MCP tools."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.common.db.dynamo.api_keys import API_KEY_SCOPES, LEGACY_SCOPE_ALIASES
from app.domains.integrations.mcp.tools import TOOLS_BY_NAME
from app.domains.integrations.mcp.transport import INSUFFICIENT_SCOPE
from tests.domains.helpers import OWNER
from tests.domains.integrations.mcp_tool_helpers import SCOPE_PARTS, mint_for, tool_names_part
from tests.domains.integrations.test_mcp import tool


@pytest.mark.parametrize("name", tool_names_part(3, SCOPE_PARTS))
def test_every_tool_refuses_a_credential_without_its_scope(
    client: TestClient, repositories: Any, workspace: str, name: str
) -> None:
    """A key carrying every scope but the tool's own, and its legacy alias, is refused."""
    needed = TOOLS_BY_NAME[name].scopes
    withheld = set(needed) | {LEGACY_SCOPE_ALIASES[scope] for scope in needed if scope in LEGACY_SCOPE_ALIASES}
    secret = mint_for(repositories, OWNER, tuple(scope for scope in API_KEY_SCOPES if scope not in withheld))

    body = tool(client, secret, name, {}).json()

    assert body["error"]["code"] == INSUFFICIENT_SCOPE
    assert set(needed) <= set(body["error"]["data"]["required"])
