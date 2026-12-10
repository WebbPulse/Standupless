"""The agent session commands: an issue's sessions, the workspace list, view, create, activity and update."""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import parse_qs

import pytest
import respx
from typer.testing import CliRunner

from tests.conftest import WS, invoke, make_issue

pytestmark = pytest.mark.usefixtures("logged_in")

SESSION: dict[str, Any] = {
    "id": "as-1",
    "workspace_id": WS,
    "issue_id": "is-12",
    "agent_id": "u-ada",
    "creator_id": "u-me",
    "state": "active",
    "plan": [{"content": "Fix it", "status": "in_progress"}],
    "external_urls": [{"label": "Run log", "url": "https://example.com/run"}],
    "created_at": "2026-12-10T00:00:00Z",
    "updated_at": "2026-12-10T00:01:00Z",
}

ACTION: dict[str, Any] = {
    "id": "aa-1",
    "session_id": "as-1",
    "issue_id": "is-12",
    "author_id": "u-ada",
    "actor_kind": "app",
    "content": {"type": "action", "action": "Searching", "parameter": "auth", "result": "3 files"},
    "ephemeral": False,
    "created_at": "2026-12-10T00:01:00Z",
}


def _json(route: respx.Route) -> Any:
    """The JSON body of the route's last request."""
    return json.loads(route.calls.last.request.content)


def test_issue_sessions_lists_the_issues_sessions(runner: CliRunner, api: respx.MockRouter) -> None:
    """Each session shows its id, its agent by name and its state."""
    api.get(f"/api/workspaces/{WS}/issues/by-key/ENG-12").respond(json=make_issue())
    api.get(f"/api/workspaces/{WS}/issues/is-12/agent-sessions").respond(json={"items": [SESSION]})
    result = invoke(runner, "issue", "sessions", "ENG-12")
    assert result.exit_code == 0, result.output
    assert "as-1" in result.output
    assert "Ada" in result.output
    assert "active" in result.output


def test_agent_session_list_filters_by_agent_and_state(runner: CliRunner, api: respx.MockRouter) -> None:
    """The agent resolves to its id and both filters reach the query."""
    route = api.get(f"/api/workspaces/{WS}/agent-sessions").respond(json={"items": [SESSION], "next_cursor": None})
    result = invoke(runner, "agent-session", "list", "--agent", "ada@example.com", "--state", "awaiting_input")
    assert result.exit_code == 0, result.output
    query = parse_qs(route.calls.last.request.url.query.decode())
    assert query["agent_id"] == ["u-ada"]
    assert query["state"] == ["awaiting_input"]


def test_agent_session_create_names_the_agent(runner: CliRunner, api: respx.MockRouter) -> None:
    """A person opens a session for a named agent on the issue."""
    api.get(f"/api/workspaces/{WS}/issues/by-key/ENG-12").respond(json=make_issue())
    route = api.post(f"/api/workspaces/{WS}/issues/is-12/agent-sessions").respond(201, json=SESSION)
    result = invoke(runner, "agent-session", "create", "ENG-12", "--agent", "Ada")
    assert result.exit_code == 0, result.output
    assert _json(route) == {"agent_id": "u-ada"}
    assert "as-1" in result.output


def test_agent_session_view_shows_plan_links_and_activities(runner: CliRunner, api: respx.MockRouter) -> None:
    """The view prints the plan, the links and each activity's action, parameter and result."""
    api.get(f"/api/workspaces/{WS}/agent-sessions/as-1").respond(json=SESSION)
    api.get(f"/api/workspaces/{WS}/agent-sessions/as-1/activities").respond(
        json={"items": [ACTION], "next_cursor": None}
    )
    result = invoke(runner, "agent-session", "view", "as-1")
    assert result.exit_code == 0, result.output
    assert "[in_progress] Fix it" in result.output
    assert "Run log: https://example.com/run" in result.output
    assert "Searching auth -> 3 files" in result.output


def test_agent_session_view_json_carries_the_activities(runner: CliRunner, api: respx.MockRouter) -> None:
    """`--json` prints the session with its activities folded in."""
    api.get(f"/api/workspaces/{WS}/agent-sessions/as-1").respond(json=SESSION)
    api.get(f"/api/workspaces/{WS}/agent-sessions/as-1/activities").respond(
        json={"items": [ACTION], "next_cursor": None}
    )
    result = invoke(runner, "agent-session", "view", "as-1", "--json")
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["activities"] == [ACTION]


def test_agent_session_activity_posts_a_thought(runner: CliRunner, api: respx.MockRouter) -> None:
    """A thought carries its body and the ephemeral flag."""
    route = api.post(f"/api/workspaces/{WS}/agent-sessions/as-1/activities").respond(201, json=ACTION)
    result = invoke(runner, "agent-session", "activity", "as-1", "--type", "thought", "--body", "Hm", "--ephemeral")
    assert result.exit_code == 0, result.output
    assert _json(route) == {"content": {"type": "thought", "body": "Hm"}, "ephemeral": True}


def test_agent_session_activity_posts_an_action_and_a_signal(runner: CliRunner, api: respx.MockRouter) -> None:
    """An action sends its action, parameter and result; a prompt's `continue` signal is spelled as the API does."""
    route = api.post(f"/api/workspaces/{WS}/agent-sessions/as-1/activities").respond(201, json=ACTION)
    action = invoke(
        runner,
        "agent-session",
        "activity",
        "as-1",
        "--type",
        "action",
        "--action",
        "Searching",
        "--parameter",
        "auth",
        "--result",
        "3 files",
    )
    assert action.exit_code == 0, action.output
    assert _json(route) == {
        "content": {"type": "action", "action": "Searching", "parameter": "auth", "result": "3 files"},
        "ephemeral": False,
    }
    prompt = invoke(
        runner, "agent-session", "activity", "as-1", "--type", "prompt", "--body", "Go", "--signal", "continue"
    )
    assert prompt.exit_code == 0, prompt.output
    assert _json(route) == {"content": {"type": "prompt", "body": "Go"}, "ephemeral": False, "signal": "continue"}


def test_agent_session_activity_surfaces_a_refusal(runner: CliRunner, api: respx.MockRouter) -> None:
    """A person recording agent activity is refused by the server and the CLI exits non-zero."""
    api.post(f"/api/workspaces/{WS}/agent-sessions/as-1/activities").respond(
        403, json={"detail": {"message": "Forbidden", "error_code": "FORBIDDEN"}}
    )
    result = invoke(runner, "agent-session", "activity", "as-1", "--type", "thought", "--body", "No")
    assert result.exit_code != 0


def test_agent_session_update_replaces_the_plan_and_links(runner: CliRunner, api: respx.MockRouter) -> None:
    """Steps and links are sent whole and in order; a clear sends an empty list."""
    route = api.patch(f"/api/workspaces/{WS}/agent-sessions/as-1").respond(json=SESSION)
    result = invoke(
        runner,
        "agent-session",
        "update",
        "as-1",
        "--step",
        "completed:Read",
        "--step",
        "in_progress:Fix it",
        "--url",
        "Run log=https://example.com/run",
    )
    assert result.exit_code == 0, result.output
    assert _json(route) == {
        "plan": [{"status": "completed", "content": "Read"}, {"status": "in_progress", "content": "Fix it"}],
        "external_urls": [{"label": "Run log", "url": "https://example.com/run"}],
    }
    cleared = invoke(runner, "agent-session", "update", "as-1", "--clear-urls")
    assert cleared.exit_code == 0, cleared.output
    assert _json(route) == {"external_urls": []}


def test_agent_session_update_refuses_a_bad_step_or_nothing(runner: CliRunner, api: respx.MockRouter) -> None:
    """A step without a known status, or no change at all, is refused before any request."""
    route = api.patch(f"/api/workspaces/{WS}/agent-sessions/as-1").respond(json=SESSION)
    bad = invoke(runner, "agent-session", "update", "as-1", "--step", "doing:Fix")
    empty = invoke(runner, "agent-session", "update", "as-1")
    assert bad.exit_code != 0
    assert "STATUS:TEXT" in bad.output
    assert empty.exit_code != 0
    assert not route.called


def test_issue_edit_sets_and_clears_the_delegate(runner: CliRunner, api: respx.MockRouter) -> None:
    """`--delegate` delegates the issue to a member, and `none` takes it back."""
    api.get(f"/api/workspaces/{WS}/issues/by-key/ENG-12").respond(json=make_issue())
    route = api.patch(f"/api/workspaces/{WS}/issues/is-12").respond(json=make_issue())
    delegated = invoke(runner, "issue", "edit", "ENG-12", "--delegate", "Ada")
    assert delegated.exit_code == 0, delegated.output
    assert _json(route) == {"delegate_id": "u-ada"}
    cleared = invoke(runner, "issue", "edit", "ENG-12", "--delegate", "none")
    assert cleared.exit_code == 0, cleared.output
    assert _json(route) == {"delegate_id": None}
