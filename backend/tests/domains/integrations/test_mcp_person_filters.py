"""The person filters of `list_issues` answer every match, however many issues the person holds.

An agent reads a null cursor as the end of the list, so a read cut short by the
keyed read cap looked exactly like a complete answer.
"""

from __future__ import annotations

from typing import Any, Optional

import pytest
from fastapi.testclient import TestClient

from app.common import issue_keyed_reads
from tests.domains.helpers import MEMBER
from tests.domains.integrations.conftest import TEAM, WORKSPACE, seed_issue
from tests.domains.integrations.test_mcp import mint, tool
from tests.domains.integrations.test_mcp_tools import answer


@pytest.mark.parametrize("person", ["creator_id", "assignee_id"])
def test_triage_filtered_to_a_prolific_person_lists_every_match(
    client: TestClient, workspace: str, repositories: Any, monkeypatch: pytest.MonkeyPatch, person: str
) -> None:
    """The triage issues of a person past the keyed read cap are all reached by following the cursor."""
    monkeypatch.setattr(issue_keyed_reads, "KEYED_READ_CAP", 3)
    waiting: set[str] = set()
    for number in range(1, 13):
        issue_id = f"01JB0000000000000000000P{number:02d}"
        seed_issue(repositories, WORKSPACE, TEAM, issue_id, "ABC", number)
        in_triage = number > 6
        row = repositories.issues.get(WORKSPACE, issue_id)
        repositories.issues.replace(
            row.model_copy(update={"created_by": MEMBER, "assignee_id": MEMBER, "in_triage": in_triage})
        )
        if in_triage:
            waiting.add(issue_id)
    secret = mint(repositories, MEMBER, ("issues:read",))

    listed: list[str] = []
    cursor: Optional[str] = None
    while True:
        arguments: dict[str, Any] = {"team_id": TEAM, "status_id": "triage", person: "me", "limit": 4}
        if cursor is not None:
            arguments["cursor"] = cursor
        page = answer(tool(client, secret, "list_issues", arguments))
        listed += [row["issue_id"] for row in page["issues"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break

    assert len(listed) == len(waiting)
    assert set(listed) == waiting
