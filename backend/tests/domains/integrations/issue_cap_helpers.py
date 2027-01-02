"""What the importer and inbound tests share about a workspace at its issue cap."""

from __future__ import annotations

from typing import Any, Mapping

from tests.domains.helpers import ADMIN
from tests.domains.integrations.conftest import WORKSPACE

NOTICE_KIND = "issue_limit_reached"


def limit_sentence(limit: int) -> str:
    """What the plan says when a workspace is full."""
    return f"This workspace has reached its limit of {limit} issues. Archive or delete issues to make room."


def notices(repositories: Any, kind: str = NOTICE_KIND, user_id: str = ADMIN) -> list[Mapping[str, Any]]:
    """One person's inbox rows of one kind."""
    return [row for row in repositories.inbox.list(WORKSPACE, user_id).items if row["kind"] == kind]


def assert_room_refused(response: Any, limit: int) -> None:
    """The response is the plan's refusal for issues."""
    assert response.status_code == 403, response.text
    answer = response.json()
    detail = answer.get("detail", answer)
    assert detail["error_code"] == "PLAN_LIMIT_REACHED"
    assert detail["details"] == {"resource": "issues", "limit": limit, "plan": "free"}


def assert_import_stopped(repositories: Any, job: Mapping[str, Any], limit: int, *, kept: int) -> None:
    """The import ended at the cap with its reason first, its kept issues counted, and one notice sent."""
    assert (job["status"], job["error"], job["created_count"]) == ("failed", "PLAN_LIMIT_REACHED", kept)
    assert job["problems"][0]["field"] == "limit"
    assert job["problems"][0]["message"].startswith("This workspace has reached its limit")
    assert repositories.issues.count_live(WORKSPACE) == limit
    used = repositories.counters.plan_usage(WORKSPACE, "issues")
    assert used is not None
    assert used.used == limit
    [notice] = notices(repositories, "import_failed")
    assert notice["issue_title"].startswith("Import stopped at the workspace's issue limit after ")
