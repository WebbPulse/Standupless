"""Commands that take an id answer after one read, and list commands read one page unless asked for all."""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
import respx
from typer.testing import CliRunner

from tests.conftest import WS, invoke, make_issue

pytestmark = pytest.mark.usefixtures("logged_in")

PROJECT_ID = "01MA1EXVZWKD1GMJP4GXR6Q9W0"
INITIATIVE_ID = "01MA1H0EWE05D2VEG5GXD79VQZ"
PROJECT: dict[str, Any] = {
    "project_id": PROJECT_ID,
    "name": "Launch",
    "status": "in_progress",
    "team_ids": [],
    "counts": {},
}
INITIATIVE: dict[str, Any] = {
    "initiative_id": INITIATIVE_ID,
    "name": "Grow",
    "status": "active",
    "project_count": 1,
    "project_ids": [PROJECT_ID],
    "counts": {},
}


def _paged(key: str, rows: list[dict[str, Any]]) -> Any:
    """A side effect that answers `rows` across two pages, so a full read costs two requests.

    Args:
        key: The list's key in the response body.
        rows: Every row the endpoint holds.

    Returns:
        A respx side effect answering the first half, then the rest once the cursor comes back.
    """

    def answer(request: httpx.Request) -> httpx.Response:
        """Answer one page by the request's cursor.

        Args:
            request: The incoming request.

        Returns:
            The page the cursor names.
        """
        cursor = parse_qs(request.url.query.decode()).get("cursor")
        half = len(rows) // 2
        if cursor:
            return httpx.Response(200, json={key: rows[half:], "next_cursor": None})
        return httpx.Response(200, json={key: rows[:half], "next_cursor": "page-2"})

    return answer


def _filler_projects() -> list[dict[str, Any]]:
    """Projects that take two pages to read, with the wanted one on the second.

    Returns:
        The rows the projects endpoint holds.
    """
    others = [{**PROJECT, "project_id": f"pr-{n}", "name": f"Other {n}"} for n in range(3)]
    return [*others, PROJECT]


def test_project_view_by_id_reads_the_project_once(runner: CliRunner, api: respx.MockRouter) -> None:
    """An id reads the project directly, without listing every project."""
    listed = api.get(f"/api/workspaces/{WS}/projects").mock(side_effect=_paged("projects", _filler_projects()))
    read = api.get(f"/api/workspaces/{WS}/projects/{PROJECT_ID}").respond(json=PROJECT)
    result = invoke(runner, "project", "view", PROJECT_ID, "--json")
    assert result.exit_code == 0, result.output
    assert '"Launch"' in result.stdout
    assert listed.call_count == 0
    assert read.call_count == 1


def test_project_view_by_name_still_resolves_through_the_list(runner: CliRunner, api: respx.MockRouter) -> None:
    """A name falls back to the full list, so a miss stays authoritative."""
    listed = api.get(f"/api/workspaces/{WS}/projects").mock(side_effect=_paged("projects", _filler_projects()))
    api.get(f"/api/workspaces/{WS}/projects/{PROJECT_ID}").respond(json=PROJECT)
    result = invoke(runner, "project", "view", "launch", "--json")
    assert result.exit_code == 0, result.output
    assert listed.call_count == 2


def test_id_shaped_name_falls_back_to_the_list_on_a_miss(runner: CliRunner, api: respx.MockRouter) -> None:
    """A name that only looks like an id is found by name after the direct read misses."""
    odd_name = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    named = {**PROJECT, "name": odd_name}
    missed = api.get(f"/api/workspaces/{WS}/projects/{odd_name}").respond(
        404, json={"error_code": "NOT_FOUND", "message": "No such project."}
    )
    api.get(f"/api/workspaces/{WS}/projects").respond(json={"projects": [named]})
    api.get(f"/api/workspaces/{WS}/projects/{PROJECT_ID}").respond(json=named)
    result = invoke(runner, "project", "view", odd_name, "--json")
    assert result.exit_code == 0, result.output
    assert missed.call_count == 1


def test_unknown_id_is_a_clean_error(runner: CliRunner, api: respx.MockRouter) -> None:
    """An id nothing has is reported as no match, after the list confirms it."""
    api.get(f"/api/workspaces/{WS}/projects/{PROJECT_ID}").respond(404, json={"message": "No such project."})
    api.get(f"/api/workspaces/{WS}/projects").respond(json={"projects": []})
    result = invoke(runner, "project", "view", PROJECT_ID)
    assert result.exit_code != 0
    assert "No project matches" in result.output


def test_issue_list_project_filter_by_id_skips_the_project_list(runner: CliRunner, api: respx.MockRouter) -> None:
    """`--project <id>` costs one project read rather than every page of projects."""
    listed = api.get(f"/api/workspaces/{WS}/projects").mock(side_effect=_paged("projects", _filler_projects()))
    api.get(f"/api/workspaces/{WS}/projects/{PROJECT_ID}").respond(json=PROJECT)
    issues = api.get(f"/api/workspaces/{WS}/issues").respond(json={"issues": []})
    result = invoke(runner, "issue", "list", "--project", PROJECT_ID)
    assert result.exit_code == 0, result.output
    assert listed.call_count == 0
    assert parse_qs(issues.calls.last.request.url.query.decode())["project_id"] == [PROJECT_ID]


def test_issue_view_names_the_project_with_one_read(runner: CliRunner, api: respx.MockRouter) -> None:
    """The issue view reads its one project rather than listing them all."""
    api.get(f"/api/workspaces/{WS}/issues/by-key/ENG-12").respond(json=make_issue(project_id=PROJECT_ID))
    api.get(f"/api/workspaces/{WS}/issues/is-12/comments").respond(json={"comments": []})
    listed = api.get(f"/api/workspaces/{WS}/projects").mock(side_effect=_paged("projects", _filler_projects()))
    read = api.get(f"/api/workspaces/{WS}/projects/{PROJECT_ID}").respond(json=PROJECT)
    result = invoke(runner, "issue", "view", "ENG-12")
    assert result.exit_code == 0, result.output
    assert "Launch" in result.stdout
    assert listed.call_count == 0
    assert read.call_count == 1


def test_project_list_reads_one_page_by_default(runner: CliRunner, api: respx.MockRouter) -> None:
    """`project list` asks for one page of 50, and `--all` follows every cursor."""
    listed = api.get(f"/api/workspaces/{WS}/projects").mock(side_effect=_paged("projects", _filler_projects()))
    result = invoke(runner, "project", "list", "--json")
    assert result.exit_code == 0, result.output
    assert parse_qs(listed.calls[0].request.url.query.decode())["limit"] == ["50"]
    every = invoke(runner, "project", "list", "--all", "--json")
    assert every.exit_code == 0, every.output
    assert parse_qs(listed.calls[2].request.url.query.decode())["limit"] == ["100"]
    assert PROJECT_ID in every.stdout


def test_project_list_limit_stops_after_one_page(runner: CliRunner, api: respx.MockRouter) -> None:
    """A limit the first page fills never asks for the second."""
    listed = api.get(f"/api/workspaces/{WS}/projects").mock(side_effect=_paged("projects", _filler_projects()))
    result = invoke(runner, "project", "list", "--limit", "2", "--json")
    assert result.exit_code == 0, result.output
    assert listed.call_count == 1


def test_initiative_list_reads_one_page_by_default(runner: CliRunner, api: respx.MockRouter) -> None:
    """`initiative list` asks for one page of 50, and `--all` follows every cursor."""
    rows = [{**INITIATIVE, "initiative_id": f"in-{n}", "name": f"I{n}"} for n in range(4)]
    listed = api.get(f"/api/workspaces/{WS}/initiatives").mock(side_effect=_paged("initiatives", rows))
    result = invoke(runner, "initiative", "list", "--limit", "2", "--json")
    assert result.exit_code == 0, result.output
    assert listed.call_count == 1
    default = invoke(runner, "initiative", "list", "--json")
    assert default.exit_code == 0, default.output
    assert parse_qs(listed.calls[1].request.url.query.decode())["limit"] == ["50"]
    every = invoke(runner, "initiative", "list", "--all", "--json")
    assert every.exit_code == 0, every.output
    assert "in-3" in every.stdout


def test_initiative_view_by_id_reads_its_projects_server_side(runner: CliRunner, api: respx.MockRouter) -> None:
    """An initiative id reads the initiative once and only its own projects."""
    initiatives = api.get(f"/api/workspaces/{WS}/initiatives").respond(json={"initiatives": [INITIATIVE]})
    read = api.get(f"/api/workspaces/{WS}/initiatives/{INITIATIVE_ID}").respond(json=INITIATIVE)
    projects = api.get(f"/api/workspaces/{WS}/projects").respond(json={"projects": [PROJECT]})
    result = invoke(runner, "initiative", "view", INITIATIVE_ID)
    assert result.exit_code == 0, result.output
    assert "Launch" in result.stdout
    assert initiatives.call_count == 0
    assert read.call_count == 1
    assert projects.call_count == 1
    assert parse_qs(projects.calls.last.request.url.query.decode())["initiative_id"] == [INITIATIVE_ID]


def test_agent_session_view_reads_one_page_of_activity(runner: CliRunner, api: respx.MockRouter) -> None:
    """The session view reads one page of activity by default and says when there is more."""
    session = {
        "id": "as-1",
        "issue_id": "is-12",
        "state": "active",
        "plan": [],
        "external_urls": [],
        "created_at": "2026-09-01T00:00:00Z",
        "updated_at": "2026-09-01T00:00:00Z",
    }
    action = {"id": "ac-1", "kind": "thought", "content": {"body": "Thinking."}, "created_at": "2026-09-01T00:00:00Z"}
    api.get(f"/api/workspaces/{WS}/agent-sessions/as-1").respond(json=session)
    activities = api.get(f"/api/workspaces/{WS}/agent-sessions/as-1/activities").mock(
        side_effect=_paged("items", [action, action, action, action])
    )
    result = invoke(runner, "agent-session", "view", "as-1", "--limit", "2", "--json")
    assert result.exit_code == 0, result.output
    assert activities.call_count == 1
    every = invoke(runner, "agent-session", "view", "as-1", "--all", "--json")
    assert every.exit_code == 0, every.output
    assert activities.call_count == 3


CYCLE_ID = "01MA1HNC9ANEE7Z0SKD1QPTSA8"
CYCLE: dict[str, Any] = {
    "cycle_id": CYCLE_ID,
    "team_id": "team-1",
    "name": "Cycle 7",
    "status": "active",
    "cancelled": False,
    "counts": {},
    "created_at": "2026-09-01T00:00:00Z",
    "created_by": "u-1",
    "start_date": "2026-09-01",
    "end_date": "2026-09-14",
}


def test_issue_list_cycle_filter_by_id_skips_the_cycle_list(runner: CliRunner, api: respx.MockRouter) -> None:
    """`--cycle <id>` costs one cycle read rather than every page of the team's cycles."""
    listed = api.get(f"/api/workspaces/{WS}/cycles").mock(side_effect=_paged("cycles", [CYCLE, CYCLE]))
    read = api.get(f"/api/workspaces/{WS}/cycles/{CYCLE_ID}").respond(json=CYCLE)
    issues = api.get(f"/api/workspaces/{WS}/issues").respond(json={"issues": []})
    result = invoke(runner, "issue", "list", "--team", "ENG", "--cycle", CYCLE_ID)
    assert result.exit_code == 0, result.output
    assert listed.call_count == 0
    assert read.call_count == 1
    assert parse_qs(issues.calls.last.request.url.query.decode())["cycle_id"] == [CYCLE_ID]


def test_a_cycle_id_missing_from_the_server_falls_back_to_the_list(runner: CliRunner, api: respx.MockRouter) -> None:
    """A cycle the direct read cannot find is still looked for by name in the team's list."""
    api.get(f"/api/workspaces/{WS}/cycles/{CYCLE_ID}").respond(404, json={"message": "No such cycle."})
    listed = api.get(f"/api/workspaces/{WS}/cycles").respond(json={"cycles": []})
    result = invoke(runner, "issue", "list", "--team", "ENG", "--cycle", CYCLE_ID)
    assert result.exit_code != 0
    assert listed.call_count == 1
    assert "No cycle matches" in result.output


def test_issue_view_names_the_cycle_with_one_read(runner: CliRunner, api: respx.MockRouter) -> None:
    """The issue view reads its one cycle rather than listing the team's cycles."""
    api.get(f"/api/workspaces/{WS}/issues/by-key/ENG-12").respond(json=make_issue(cycle_id=CYCLE_ID))
    api.get(f"/api/workspaces/{WS}/issues/is-12/comments").respond(json={"comments": []})
    listed = api.get(f"/api/workspaces/{WS}/cycles").mock(side_effect=_paged("cycles", [CYCLE, CYCLE]))
    read = api.get(f"/api/workspaces/{WS}/cycles/{CYCLE_ID}").respond(json=CYCLE)
    result = invoke(runner, "issue", "view", "ENG-12")
    assert result.exit_code == 0, result.output
    assert "Cycle 7" in result.stdout
    assert listed.call_count == 0
    assert read.call_count == 1


def test_agent_session_view_reads_the_newest_page_and_prints_it_in_order(
    runner: CliRunner, api: respx.MockRouter
) -> None:
    """The session view asks for the newest activities and lists them oldest of those first."""
    session = {
        "id": "as-1",
        "issue_id": "is-12",
        "agent_id": "u-agent",
        "state": "active",
        "plan": [],
        "external_urls": [],
        "created_at": "2026-09-01T00:00:00Z",
        "updated_at": "2026-09-01T00:00:00Z",
    }
    newest = [
        {
            "id": f"ac-{n}",
            "ephemeral": False,
            "content": {"type": "thought", "body": f"Step {n}."},
            "created_at": "2026-09-01T00:00:00Z",
        }
        for n in (9, 8)
    ]
    api.get(f"/api/workspaces/{WS}/agent-sessions/as-1").respond(json=session)
    activities = api.get(f"/api/workspaces/{WS}/agent-sessions/as-1/activities").respond(
        json={"items": newest, "next_cursor": "older"}
    )
    result = invoke(runner, "agent-session", "view", "as-1", "--limit", "2")
    assert result.exit_code == 0, result.output
    assert activities.call_count == 1
    assert parse_qs(activities.calls.last.request.url.query.decode())["order"] == ["newest"]
    assert result.stdout.index("Step 8.") < result.stdout.index("Step 9.")
    assert "Showing the latest 2 activities" in result.stdout
