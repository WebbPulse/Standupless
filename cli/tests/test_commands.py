"""Commands end to end against a mocked API: what they send and what they print."""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
import respx
from typer.testing import CliRunner

from standupless_cli.config import load_config
from tests.conftest import BASE, TEAM, WORKSPACE, WS, MemoryKeyring, invoke, make_issue

pytestmark = pytest.mark.usefixtures("logged_in")


def _query(route: respx.Route) -> dict[str, list[str]]:
    """The last request's query string as a multi-dict."""
    return parse_qs(route.calls.last.request.url.query.decode())


def _json(route: respx.Route) -> Any:
    """The last request's JSON body."""
    return json.loads(route.calls.last.request.content)


def test_issue_list_defaults_to_open_issues(runner: CliRunner, api: respx.MockRouter) -> None:
    """No status filter means open categories only, and the table resolves names."""
    route = api.get(f"/api/workspaces/{WS}/issues").respond(json={"issues": [make_issue()]})
    result = invoke(runner, "issue", "list")
    assert result.exit_code == 0, result.output
    query = _query(route)
    assert query["status_category"] == ["backlog", "unstarted", "started"]
    assert route.calls.last.request.headers["authorization"] == "Bearer wpk_test"
    assert "ENG-12" in result.stdout
    assert "Todo" in result.stdout
    assert "Ada" in result.stdout
    assert "High" in result.stdout


def test_issue_list_filters_resolve_names(runner: CliRunner, api: respx.MockRouter) -> None:
    """Team, assignee, status, label, priority and search become the API's params."""
    route = api.get(f"/api/workspaces/{WS}/issues").respond(json={"issues": []})
    result = invoke(
        runner,
        "issue",
        "list",
        "-t",
        "eng",
        "-a",
        "me",
        "-s",
        "in progress",
        "-s",
        "done",
        "-s",
        "cancelled",
        "-l",
        "bug",
        "--priority",
        "urgent",
        "-q",
        "login",
        "-L",
        "5",
    )
    assert result.exit_code == 0, result.output
    query = _query(route)
    assert query["team_id"] == ["team-1"]
    assert query["assignee_id"] == ["me"]
    assert query["status_id"] == ["st-doing", "st-done"]
    assert query["status_category"] == ["cancelled"]
    assert query["label_id"] == ["lb-bug"]
    assert query["priority"] == ["urgent"]
    assert query["q"] == ["login"]
    assert query["limit"] == ["5"]
    assert "No issues match." in result.stderr


def test_issue_list_filters_on_estimate(runner: CliRunner, api: respx.MockRouter) -> None:
    """`--estimate` repeats as any-of and `--estimate-not none` leaves out unestimated issues."""
    route = api.get(f"/api/workspaces/{WS}/issues").respond(json={"issues": []})
    result = invoke(runner, "issue", "list", "-e", "M", "--estimate", "none", "--estimate-not", "XL")
    assert result.exit_code == 0, result.output
    query = _query(route)
    assert query["estimate"] == ["M", "none"]
    assert query["estimate_not"] == ["XL"]


def test_issue_list_release_held_narrows_only_when_asked(runner: CliRunner, api: respx.MockRouter) -> None:
    """`--release-held` asks for the released, held open issues, and leaving it out sends no filter."""
    route = api.get(f"/api/workspaces/{WS}/issues").respond(json={"issues": []})
    assert invoke(runner, "issue", "list", "--release-held").exit_code == 0
    assert _query(route)["release_held"] == ["true"]
    assert invoke(runner, "issue", "list").exit_code == 0
    assert "release_held" not in _query(route)


def test_issue_list_cycle_current_and_project(runner: CliRunner, api: respx.MockRouter) -> None:
    """`--cycle current` finds the active cycle and `--project` resolves by name."""
    api.get(f"/api/workspaces/{WS}/cycles", params={"status": "active"}).respond(
        json={"cycles": [{"cycle_id": "cy-7", "name": "Cycle 7", "team_id": "team-1"}]}
    )
    api.get(f"/api/workspaces/{WS}/projects").respond(
        json={"projects": [{"project_id": "pr-1", "name": "Launch", "status": "planned"}]}
    )
    route = api.get(f"/api/workspaces/{WS}/issues").respond(json={"issues": []})
    result = invoke(runner, "issue", "list", "--cycle", "current", "--project", "launch", "--all")
    assert result.exit_code == 0, result.output
    query = _query(route)
    assert query["cycle_id"] == ["cy-7"]
    assert query["project_id"] == ["pr-1"]
    assert "status_category" not in query


def test_issue_list_all_includes_triage(runner: CliRunner, api: respx.MockRouter) -> None:
    """`--all` asks for triage issues too, while the default list leaves them out."""
    route = api.get(f"/api/workspaces/{WS}/issues").respond(json={"issues": []})
    every = invoke(runner, "issue", "list", "--all")
    assert every.exit_code == 0, every.output
    assert _query(route)["include_triage"] == ["true"]
    default = invoke(runner, "issue", "list")
    assert default.exit_code == 0, default.output
    assert "include_triage" not in _query(route)


def test_issue_list_all_help_names_triage(runner: CliRunner) -> None:
    """The `--all` help says it covers triage as well as closed issues."""
    result = invoke(runner, "issue", "list", "--help")
    assert result.exit_code == 0, result.output
    assert "triage" in result.stdout


def test_issue_list_json_carries_the_mcp_field_names(runner: CliRunner, api: respx.MockRouter) -> None:
    """Each issue in `--json` carries `issue_id` and `issue_key` beside `id` and `key`."""
    issue = make_issue(key="ENG-7")
    api.get(f"/api/workspaces/{WS}/issues").respond(json={"issues": [issue]})
    result = invoke(runner, "issue", "list", "--json")
    assert result.exit_code == 0, result.output
    [printed] = json.loads(result.stdout)
    assert printed["issue_key"] == printed["key"] == "ENG-7"
    assert printed["issue_id"] == printed["id"] == issue["id"]


def test_issue_list_follows_cursors_up_to_the_limit(runner: CliRunner, api: respx.MockRouter) -> None:
    """Pages are followed until `--limit` issues are in hand."""
    route = api.get(f"/api/workspaces/{WS}/issues").mock(
        side_effect=[
            httpx.Response(200, json={"issues": [make_issue(key="ENG-1")], "next_cursor": "c2"}),
            httpx.Response(200, json={"issues": [make_issue(key="ENG-2"), make_issue(key="ENG-3")]}),
        ]
    )
    result = invoke(runner, "issue", "list", "--json", "-L", "2")
    assert result.exit_code == 0, result.output
    assert [issue["key"] for issue in json.loads(result.stdout)] == ["ENG-1", "ENG-2"]
    assert _query(route)["cursor"] == ["c2"]


def test_issue_view_json_and_comments(runner: CliRunner, api: respx.MockRouter) -> None:
    """`--json` prints the API's issue, with comments when asked."""
    api.get(f"/api/workspaces/{WS}/issues/by-key/ENG-12").respond(json=make_issue())
    api.get(f"/api/workspaces/{WS}/issues/is-12/comments").respond(
        json={"comments": [{"comment_id": "c1", "body": "Looks good", "author": {"user_id": "u-me"}}]}
    )
    result = invoke(runner, "issue", "view", "eng-12", "--comments", "--json")
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert data["key"] == "ENG-12"
    assert data["comments"][0]["body"] == "Looks good"


def test_issue_view_reads_the_latest_comments_first(runner: CliRunner, api: respx.MockRouter) -> None:
    """`--newest --comment-limit` asks the server for the thread's tail, newest first."""
    api.get(f"/api/workspaces/{WS}/issues/by-key/ENG-12").respond(json=make_issue())
    route = api.get(f"/api/workspaces/{WS}/issues/is-12/comments").respond(
        json={"comments": [{"comment_id": "c9", "body": "Latest", "author": {"user_id": "u-me"}}], "next_cursor": "c"}
    )
    result = invoke(runner, "issue", "view", "ENG-12", "--comments", "--newest", "--comment-limit", "1", "--json")
    assert result.exit_code == 0, result.output
    assert [row["body"] for row in json.loads(result.stdout)["comments"]] == ["Latest"]
    assert _query(route)["order"] == ["newest"]
    assert _query(route)["limit"] == ["1"]
    assert route.call_count == 1


def test_issue_view_labels_comments_made_through_a_client(runner: CliRunner, api: respx.MockRouter) -> None:
    """A comment made over MCP says so, and a web comment carries no label."""
    api.get(f"/api/workspaces/{WS}/issues/by-key/ENG-12").respond(json=make_issue())
    api.get(f"/api/workspaces/{WS}/issues/is-12/comments").respond(
        json={
            "comments": [
                {"comment_id": "c1", "body": "From an agent", "author": {"display_name": "Ada"}, "source": "mcp"},
                {"comment_id": "c2", "body": "From the page", "author": {"display_name": "Bo"}, "source": "web"},
            ]
        }
    )
    result = invoke(runner, "issue", "view", "ENG-12", "--comments")
    assert result.exit_code == 0, result.output
    assert result.stdout.count("via MCP") == 1
    assert "via Web" not in result.stdout


def test_issue_view_renders_fields(runner: CliRunner, api: respx.MockRouter) -> None:
    """The human view shows status, assignee, labels, body and the web link."""
    api.get(f"/api/workspaces/{WS}/issues/by-key/ENG-12").respond(json=make_issue())
    result = invoke(runner, "issue", "view", "ENG-12")
    assert result.exit_code == 0, result.output
    for text in (
        "Fix the login page",
        "Todo",
        "Ada",
        "Bug",
        "Steps to reproduce.",
        "https://web.test/w/acme/issues/ENG-12",
    ):
        assert text in result.stdout


def test_issue_view_web_opens_the_browser(
    runner: CliRunner, api: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`--web` opens the issue page without fetching the issue."""
    opened: list[str] = []
    monkeypatch.setattr("webbrowser.open", lambda url: opened.append(url))
    result = invoke(runner, "issue", "view", "ENG-12", "--web")
    assert result.exit_code == 0, result.output
    assert opened == ["https://web.test/w/acme/issues/ENG-12"]


def test_issue_create_resolves_fields(runner: CliRunner, api: respx.MockRouter) -> None:
    """Create sends ids for the names it was given and prints the new key and link."""
    route = api.post(f"/api/workspaces/{WS}/issues").respond(json=make_issue(key="ENG-13"))
    result = invoke(
        runner,
        "issue",
        "create",
        "--title",
        "New thing",
        "-b",
        "Details",
        "-a",
        "ada@example.com",
        "-s",
        "backlog",
        "-l",
        "UI",
        "--priority",
        "low",
        "--estimate",
        "3",
        "--due",
        "2026-10-01",
    )
    assert result.exit_code == 0, result.output
    assert _json(route) == {
        "team_id": "team-1",
        "title": "New thing",
        "body": "Details",
        "assignee_id": "u-ada",
        "status_id": "st-backlog",
        "label_ids": ["lb-ui"],
        "priority": "low",
        "estimate": "3",
        "due_date": "2026-10-01",
    }
    assert "Created ENG-13" in result.stderr
    assert result.stdout.strip() == "https://web.test/w/acme/issues/ENG-13"


def test_issue_create_sends_me_for_the_server_to_resolve(runner: CliRunner, api: respx.MockRouter) -> None:
    """`me` goes to the server as is, in one create call with no lookup."""
    create = api.post(f"/api/workspaces/{WS}/issues").respond(json=make_issue(key="ENG-1", assignee_id="u-me"))
    result = invoke(runner, "issue", "create", "--title", "First", "-a", "me", "--json")
    assert result.exit_code == 0, result.output
    assert _json(create)["assignee_id"] == "me"
    printed = json.loads(result.stdout)
    assert printed["assignee_id"] == "u-me"
    assert printed["issue_key"] == printed["key"] == "ENG-1"
    assert printed["issue_id"] == printed["id"]


FORM_TEMPLATE = {
    "id": "tp-bug",
    "name": "Bug report",
    "title": "Bug: ",
    "form_fields": [
        {"key": "f1", "label": "Severity", "type": "select", "required": True, "options": [{"value": "High"}]},
        {"key": "f2", "label": "Steps", "type": "long_text", "required": False, "options": []},
        {"key": "f3", "label": "Reproduced", "type": "checkbox", "required": False, "options": []},
    ],
}


def _templates(api: respx.MockRouter) -> None:
    """A team that offers one form template."""
    api.get(f"/api/workspaces/{WS}/teams/team-1/templates").respond(
        json={"templates": [FORM_TEMPLATE], "default_template_id": None}
    )


def test_issue_create_sends_form_answers(runner: CliRunner, api: respx.MockRouter) -> None:
    """Answers name a question by key or label, and a checkbox takes yes or no."""
    _templates(api)
    route = api.post(f"/api/workspaces/{WS}/issues").respond(json=make_issue(key="ENG-14"))
    result = invoke(
        runner,
        "issue",
        "create",
        "--template",
        "bug report",
        "-A",
        "severity=High",
        "--answer",
        "f2=Open the app",
        "-A",
        "Reproduced=yes",
    )
    assert result.exit_code == 0, result.output
    sent = _json(route)
    assert sent["template_id"] == "tp-bug"
    assert sent["form_answers"] == {"f1": "High", "f2": "Open the app", "f3": True}


def test_issue_create_names_the_required_answers_a_form_needs(runner: CliRunner, api: respx.MockRouter) -> None:
    """A form left unanswered is refused before anything is sent, naming the question and the option."""
    _templates(api)
    route = api.post(f"/api/workspaces/{WS}/issues").respond(json=make_issue())
    result = invoke(runner, "issue", "create", "--template", "Bug report")
    assert result.exit_code != 0
    assert "Severity" in result.stderr
    assert "--answer" in result.stderr
    assert not route.called


def test_issue_create_refuses_answers_without_a_form(runner: CliRunner, api: respx.MockRouter) -> None:
    """An answer with no template is refused rather than dropped."""
    route = api.post(f"/api/workspaces/{WS}/issues").respond(json=make_issue())
    result = invoke(runner, "issue", "create", "--title", "X", "-A", "f1=High")
    assert result.exit_code != 0
    assert "form template" in result.stderr
    assert not route.called


def test_issue_edit_sends_me_for_the_server_to_resolve(runner: CliRunner, api: respx.MockRouter) -> None:
    """An edit to `me` patches with `me` rather than looking the user up."""
    api.get(f"/api/workspaces/{WS}/issues/by-key/ENG-12").respond(json=make_issue())
    route = api.patch(f"/api/workspaces/{WS}/issues/is-12").respond(json=make_issue(assignee_id="u-me"))
    result = invoke(runner, "issue", "edit", "ENG-12", "-a", "me")
    assert result.exit_code == 0, result.output
    assert _json(route) == {"assignee_id": "me"}


def test_issue_edit_patches_only_what_was_given(runner: CliRunner, api: respx.MockRouter) -> None:
    """Labels add and remove against the current set; unset options are left out."""
    api.get(f"/api/workspaces/{WS}/issues/by-key/ENG-12").respond(json=make_issue())
    route = api.patch(f"/api/workspaces/{WS}/issues/is-12").respond(json=make_issue())
    result = invoke(
        runner, "issue", "edit", "ENG-12", "--add-label", "UI", "--remove-label", "bug", "-a", "none", "--due", "none"
    )
    assert result.exit_code == 0, result.output
    assert _json(route) == {"label_ids": ["lb-ui"], "assignee_id": None, "due_date": None}


def test_issue_edit_delegates_and_takes_the_delegation_back(runner: CliRunner, api: respx.MockRouter) -> None:
    """`--delegate` patches only the delegate, and `none` clears it, leaving the assignee alone."""
    api.get(f"/api/workspaces/{WS}/issues/by-key/ENG-12").respond(json=make_issue())
    route = api.patch(f"/api/workspaces/{WS}/issues/is-12").respond(json=make_issue())
    result = invoke(runner, "issue", "edit", "ENG-12", "--delegate", "me")
    assert result.exit_code == 0, result.output
    assert _json(route) == {"delegate_id": "me"}
    result = invoke(runner, "issue", "edit", "ENG-12", "--delegate", "none")
    assert result.exit_code == 0, result.output
    assert _json(route) == {"delegate_id": None}


def test_issue_list_filters_on_delegate(runner: CliRunner, api: respx.MockRouter) -> None:
    """`--delegate` becomes the API's `delegate_id` filter."""
    route = api.get(f"/api/workspaces/{WS}/issues").respond(json={"issues": []})
    result = invoke(runner, "issue", "list", "--delegate", "me")
    assert result.exit_code == 0, result.output
    assert _query(route)["delegate_id"] == ["me"]


def test_issue_edit_with_nothing_to_change_fails(runner: CliRunner, api: respx.MockRouter) -> None:
    """An edit with no options is a usage error, not an empty patch."""
    api.get(f"/api/workspaces/{WS}/issues/by-key/ENG-12").respond(json=make_issue())
    result = invoke(runner, "issue", "edit", "ENG-12")
    assert result.exit_code == 1
    assert "Nothing to change" in result.stderr


def test_issue_edit_sends_an_issue_to_triage(runner: CliRunner, api: respx.MockRouter) -> None:
    """`--status triage` patches the synthetic triage status, and the issue then shows under it."""
    api.get(f"/api/workspaces/{WS}/issues/by-key/ENG-12").respond(json=make_issue())
    route = api.patch(f"/api/workspaces/{WS}/issues/is-12").respond(json=make_issue(in_triage=True))
    result = invoke(runner, "issue", "edit", "ENG-12", "--status", "Triage")
    assert result.exit_code == 0, result.output
    assert _json(route) == {"status_id": "triage"}


@pytest.mark.parametrize(("reason", "status_id"), [("completed", "st-done"), ("canceled", "st-cancel")])
def test_issue_close(runner: CliRunner, api: respx.MockRouter, reason: str, status_id: str) -> None:
    """Close moves to the first status of the matching category and can comment."""
    api.get(f"/api/workspaces/{WS}/issues/by-key/ENG-12").respond(json=make_issue())
    route = api.patch(f"/api/workspaces/{WS}/issues/is-12").respond(json=make_issue(status_id=status_id))
    comment = api.post(f"/api/workspaces/{WS}/issues/is-12/comments").respond(json={"comment_id": "c"})
    result = invoke(runner, "issue", "close", "ENG-12", "--reason", reason, "-m", "Shipped")
    assert result.exit_code == 0, result.output
    assert _json(route) == {"status_id": status_id}
    assert _json(comment) == {"body": "Shipped"}


def test_issue_reopen(runner: CliRunner, api: respx.MockRouter) -> None:
    """Reopen moves to the first unstarted status."""
    api.get(f"/api/workspaces/{WS}/issues/by-key/ENG-12").respond(json=make_issue(status_id="st-done"))
    route = api.patch(f"/api/workspaces/{WS}/issues/is-12").respond(json=make_issue())
    result = invoke(runner, "issue", "reopen", "ENG-12")
    assert result.exit_code == 0, result.output
    assert _json(route) == {"status_id": "st-todo"}
    assert "Reopened ENG-12 as Todo" in result.stderr


def test_issue_move_resolves_the_team_and_reports_the_new_key(runner: CliRunner, api: respx.MockRouter) -> None:
    """`--team` takes a key prefix, and the success line names the old and new keys."""
    ops = {"id": "team-2", "name": "Operations", "key_prefix": "OPS"}
    api.get(f"/api/workspaces/{WS}/teams").respond(json={"teams": [TEAM, ops]})
    api.get(f"/api/workspaces/{WS}/issues/by-key/ENG-12").respond(json=make_issue())
    route = api.post(f"/api/workspaces/{WS}/issues/is-12/move").respond(
        json=make_issue(key="OPS-3", team_id="team-2", number=3)
    )
    result = invoke(runner, "issue", "move", "ENG-12", "--team", "ops")
    assert result.exit_code == 0, result.output
    assert _json(route) == {"team_id": "team-2"}
    assert "Moved ENG-12 to Operations as OPS-3" in result.stderr


def test_issue_subscribe_defaults_to_the_caller(runner: CliRunner, api: respx.MockRouter) -> None:
    """With no `--user` the request names `me`, so a key needs no user lookup."""
    api.get(f"/api/workspaces/{WS}/issues/by-key/ENG-12").respond(json=make_issue())
    route = api.put(f"/api/workspaces/{WS}/issues/is-12/subscribers/me").respond(
        json={"subscribers": [], "subscribed": True}
    )
    result = invoke(runner, "issue", "subscribe", "ENG-12")
    assert result.exit_code == 0, result.output
    assert route.called
    assert "Subscribed to ENG-12" in result.stderr


def test_issue_subscribe_and_unsubscribe_a_teammate_by_name(runner: CliRunner, api: respx.MockRouter) -> None:
    """`--user` resolves a display name to the member's id and names them in the result."""
    api.get(f"/api/workspaces/{WS}/issues/by-key/ENG-12").respond(json=make_issue())
    added = api.put(f"/api/workspaces/{WS}/issues/is-12/subscribers/u-ada").respond(
        json={"subscribers": [], "subscribed": False}
    )
    removed = api.delete(f"/api/workspaces/{WS}/issues/is-12/subscribers/u-ada").respond(
        json={"subscribers": [], "subscribed": False}
    )
    result = invoke(runner, "issue", "subscribe", "ENG-12", "--user", "ada")
    assert result.exit_code == 0, result.output
    assert added.called
    assert "Subscribed Ada to ENG-12" in result.stderr

    result = invoke(runner, "issue", "unsubscribe", "ENG-12", "-u", "ada@example.com")
    assert result.exit_code == 0, result.output
    assert removed.called
    assert "Unsubscribed Ada from ENG-12" in result.stderr


def test_issue_comment_from_stdin(runner: CliRunner, api: respx.MockRouter) -> None:
    """`--body-file -` reads the comment from stdin."""
    api.get(f"/api/workspaces/{WS}/issues/by-key/ENG-12").respond(json=make_issue())
    route = api.post(f"/api/workspaces/{WS}/issues/is-12/comments").respond(json={"comment_id": "c"})
    result = invoke(runner, "issue", "comment", "ENG-12", "-F", "-", input="From a pipe\n")
    assert result.exit_code == 0, result.output
    assert _json(route) == {"body": "From a pipe\n"}


def test_issue_branch(runner: CliRunner, api: respx.MockRouter) -> None:
    """The branch name is the only thing on stdout, so it can feed `git switch -c`."""
    api.get(f"/api/workspaces/{WS}/issues/by-key/ENG-12").respond(json=make_issue())
    result = invoke(runner, "issue", "branch", "ENG-12")
    assert result.exit_code == 0, result.output
    assert result.stdout == "eng-12-fix-the-login-page\n"


@pytest.mark.parametrize(
    ("branch_format", "expected"),
    [("user_key_title", "tyler/eng-12-fix-the-login-page\n"), ("key", "eng-12\n")],
)
def test_issue_branch_follows_the_workspace_format(
    runner: CliRunner, api: respx.MockRouter, branch_format: str, expected: str
) -> None:
    """The branch format comes from the workspace, and the username one names the key's person."""
    api.get("/api/workspaces").respond(json={"workspaces": [{**WORKSPACE, "branch_format": branch_format}]})
    api.get(f"/api/workspaces/{WS}/issues/by-key/ENG-12").respond(json=make_issue())
    api.get("/api/users/me").respond(json={"id": "u-1", "email": "t@example.com", "display_name": "Tyler"})
    result = invoke(runner, "issue", "branch", "ENG-12")
    assert result.exit_code == 0, result.output
    assert result.stdout == expected


def test_bad_issue_key_is_a_clean_error(runner: CliRunner, api: respx.MockRouter) -> None:
    """A malformed key fails before any request, with a message and no traceback."""
    result = invoke(runner, "issue", "view", "login-page")
    assert result.exit_code == 1
    assert "not an issue key" in result.stderr


def test_api_errors_show_the_envelope_message(runner: CliRunner, api: respx.MockRouter) -> None:
    """The server's message and code reach the user."""
    api.get(f"/api/workspaces/{WS}/issues/by-key/ENG-99").respond(
        404, json={"success": False, "status": 404, "message": "Issue not found", "error_code": "not_found"}
    )
    result = invoke(runner, "issue", "view", "ENG-99")
    assert result.exit_code == 1
    assert "Issue not found (HTTP 404 not_found)" in result.stderr


@pytest.mark.parametrize("nested", [False, True])
def test_a_spent_month_names_the_reset_and_is_not_retried(
    runner: CliRunner, api: respx.MockRouter, nested: bool
) -> None:
    """The refusal prints its sentence and code once, whether or not `detail` wraps it."""
    message = "This workspace has used its 50,000 API requests for this month. The count starts again on 1 February."
    refusal = {"message": message, "error_code": "MONTHLY_REQUEST_LIMIT_REACHED", "details": {"limit": 50000}}
    route = api.get(f"/api/workspaces/{WS}/issues").respond(
        429, json={"detail": refusal} if nested else refusal, headers={"Retry-After": "2600000"}
    )
    result = invoke(runner, "issue", "list")
    assert result.exit_code == 1
    assert route.call_count == 1
    assert f"{message} (HTTP 429 MONTHLY_REQUEST_LIMIT_REACHED)" in " ".join(result.stderr.split())


def test_a_plan_limit_names_the_limit(runner: CliRunner, api: respx.MockRouter) -> None:
    """A plan refusal keeps the server's sentence, which names the limit and the plan."""
    message = "The Free plan includes 500 unarchived issues. Archive one or upgrade to Pro."
    api.get(f"/api/workspaces/{WS}/issues").respond(
        403, json={"message": message, "error_code": "PLAN_LIMIT_REACHED", "details": {"limit": 500, "plan": "free"}}
    )
    result = invoke(runner, "issue", "list")
    assert result.exit_code == 1
    assert f"{message} (HTTP 403 PLAN_LIMIT_REACHED)" in " ".join(result.stderr.split())


def test_team_list(runner: CliRunner, api: respx.MockRouter) -> None:
    """Teams list with their key prefix."""
    result = invoke(runner, "team", "list")
    assert result.exit_code == 0, result.output
    assert "ENG" in result.stdout
    assert "Engineering" in result.stdout


def test_team_update_turns_pull_request_label_sync_off(runner: CliRunner, api: respx.MockRouter) -> None:
    """The flag patches the team and the reply names the new state."""
    patched = api.patch(f"/api/workspaces/{WS}/teams/team-1").respond(
        json={"id": "team-1", "key_prefix": "ENG", "name": "Engineering", "sync_pr_labels": False}
    )
    result = invoke(runner, "team", "update", "-t", "ENG", "--no-sync-pr-labels")
    assert result.exit_code == 0, result.output
    assert json.loads(patched.calls[0].request.content) == {"sync_pr_labels": False}
    assert "off for ENG" in result.output


SYNC = {
    "team_id": "team-1",
    "repository_id": "42",
    "full_name": "acme/site",
    "direction": "github_to_standupless",
    "enabled": True,
    "sync_labels": True,
    "allow_public_two_way": False,
    "repository_private": False,
    "created_by": "u",
    "created_at": "2026-10-01T00:00:00Z",
    "updated_at": "2026-10-01T00:00:00Z",
}


def test_team_sync_shows_the_link(runner: CliRunner, api: respx.MockRouter) -> None:
    """With no change named the link is read and described."""
    api.get(f"/api/workspaces/{WS}/teams/team-1/github-sync").respond(json=SYNC)
    result = invoke(runner, "team", "sync", "-t", "ENG")
    assert result.exit_code == 0, result.output
    assert "GitHub to Standupless only with acme/site (public)" in result.output


def test_team_sync_says_when_there_is_no_link(runner: CliRunner, api: respx.MockRouter) -> None:
    """A 404 reads as not synced rather than an error."""
    api.get(f"/api/workspaces/{WS}/teams/team-1/github-sync").respond(404, json={"message": "Not found"})
    result = invoke(runner, "team", "sync", "-t", "ENG")
    assert result.exit_code == 0, result.output
    assert "does not sync" in result.output


def test_team_sync_allows_two_way_on_a_public_repository(runner: CliRunner, api: respx.MockRouter) -> None:
    """The flags merge over the stored link, and the reply warns the issues are public."""
    api.get(f"/api/workspaces/{WS}/teams/team-1/github-sync").respond(json=SYNC)
    saved = {**SYNC, "direction": "two_way", "allow_public_two_way": True}
    put = api.put(f"/api/workspaces/{WS}/teams/team-1/github-sync").respond(json=saved)
    result = invoke(runner, "team", "sync", "-t", "ENG", "-d", "two_way", "--allow-public-two-way")
    assert result.exit_code == 0, result.output
    assert json.loads(put.calls[0].request.content) == {
        "repository_id": "42",
        "direction": "two_way",
        "enabled": True,
        "sync_labels": True,
        "allow_public_two_way": True,
    }
    assert "anyone can read them" in result.output


def test_team_sync_needs_a_repository_to_start(runner: CliRunner, api: respx.MockRouter) -> None:
    """A team with no link cannot be changed without naming a repository."""
    api.get(f"/api/workspaces/{WS}/teams/team-1/github-sync").respond(404, json={"message": "Not found"})
    result = invoke(runner, "team", "sync", "-t", "ENG", "--pause")
    assert result.exit_code != 0


def test_team_update_makes_a_team_private(runner: CliRunner, api: respx.MockRouter) -> None:
    """`--private` patches only the privacy flag and the reply says the team is private."""
    patched = api.patch(f"/api/workspaces/{WS}/teams/team-1").respond(
        json={"id": "team-1", "key_prefix": "ENG", "name": "Engineering", "private": True}
    )
    result = invoke(runner, "team", "update", "-t", "ENG", "--private")
    assert result.exit_code == 0, result.output
    assert json.loads(patched.calls[0].request.content) == {"private": True}
    assert "ENG is now private" in result.output


def test_team_update_sets_the_timezone(runner: CliRunner, api: respx.MockRouter) -> None:
    """`--timezone` patches only the team timezone and the reply names it."""
    patched = api.patch(f"/api/workspaces/{WS}/teams/team-1").respond(
        json={"id": "team-1", "key_prefix": "ENG", "name": "Engineering", "timezone": "America/Los_Angeles"}
    )
    result = invoke(runner, "team", "update", "-t", "ENG", "--timezone", "America/Los_Angeles")
    assert result.exit_code == 0, result.output
    assert json.loads(patched.calls[0].request.content) == {"timezone": "America/Los_Angeles"}
    assert "midnight America/Los_Angeles" in result.output


def test_team_update_sets_the_estimate_settings(runner: CliRunner, api: respx.MockRouter) -> None:
    """The scale and its three toggles patch together and the reply names them."""
    patched = api.patch(f"/api/workspaces/{WS}/teams/team-1").respond(
        json={
            "id": "team-1",
            "key_prefix": "ENG",
            "name": "Engineering",
            "estimate_scale": "exponential",
            "estimate_extended": True,
            "estimate_allow_zero": False,
            "estimate_count_unestimated": True,
        }
    )
    result = invoke(
        runner,
        "team",
        "update",
        "-t",
        "ENG",
        "--estimate-scale",
        "exponential",
        "--extended",
        "--no-allow-zero",
        "--count-unestimated",
    )
    assert result.exit_code == 0, result.output
    assert json.loads(patched.calls[0].request.content) == {
        "estimate_scale": "exponential",
        "estimate_extended": True,
        "estimate_allow_zero": False,
        "estimate_count_unestimated": True,
    }
    assert "exponential, extended, unestimated count as 1 point" in result.output


SUB_TEAM = {**TEAM, "id": "team-2", "name": "Platform", "key_prefix": "PLT", "parent_team_id": "team-1"}


def test_team_list_hides_retired_teams_unless_asked(runner: CliRunner, api: respx.MockRouter) -> None:
    """Retired teams stay out of the list until `--include-retired`, which marks them."""
    retired = {**SUB_TEAM, "retired_at": "2026-10-25T00:00:00Z"}
    api.get(f"/api/workspaces/{WS}/teams").respond(json={"teams": [TEAM, retired]})
    hidden = invoke(runner, "team", "list", "--json")
    assert hidden.exit_code == 0, hidden.output
    assert [team["key_prefix"] for team in json.loads(hidden.stdout)] == ["ENG"]

    shown = invoke(runner, "team", "list", "--include-retired")
    assert shown.exit_code == 0, shown.output
    assert any("PLT" in line and "yes" in line for line in shown.stdout.splitlines())


def test_team_retire_and_unretire_post_to_the_team(runner: CliRunner, api: respx.MockRouter) -> None:
    """Both commands post to the team's retire routes and name the team in the reply."""
    retire = api.post(f"/api/workspaces/{WS}/teams/team-1/retire").respond(
        json={**TEAM, "retired_at": "2026-10-25T00:00:00Z"}
    )
    unretire = api.post(f"/api/workspaces/{WS}/teams/team-1/unretire").respond(json={**TEAM, "retired_at": None})
    retired = invoke(runner, "team", "retire", "-t", "ENG")
    assert retired.exit_code == 0, retired.output
    assert retire.called
    assert "Retired ENG" in retired.output

    restored = invoke(runner, "team", "unretire", "-t", "ENG")
    assert restored.exit_code == 0, restored.output
    assert unretire.called
    assert "Un-retired ENG" in restored.output


def test_team_list_shows_each_parent_and_filters_to_sub_teams(runner: CliRunner, api: respx.MockRouter) -> None:
    """The parent column names the parent's key, and `--parent` keeps only that team's sub-teams."""
    api.get(f"/api/workspaces/{WS}/teams").respond(json={"teams": [TEAM, SUB_TEAM]})
    listed = invoke(runner, "team", "list")
    assert listed.exit_code == 0, listed.output
    assert any("PLT" in line and "ENG" in line for line in listed.stdout.splitlines())

    narrowed = invoke(runner, "team", "list", "--parent", "ENG", "--json")
    assert narrowed.exit_code == 0, narrowed.output
    assert [team["key_prefix"] for team in json.loads(narrowed.stdout)] == ["PLT"]


def test_team_create_nests_a_team_under_its_parent_in_one_call(runner: CliRunner, api: respx.MockRouter) -> None:
    """`--parent` resolves the parent to its id and sends it with the new team, uppercasing the key."""
    created = api.post(f"/api/workspaces/{WS}/teams").respond(201, json=SUB_TEAM)
    result = invoke(runner, "team", "create", "Platform", "--key", "plt", "--parent", "ENG")
    assert result.exit_code == 0, result.output
    assert json.loads(created.calls[0].request.content) == {
        "name": "Platform",
        "key_prefix": "PLT",
        "parent_team_id": "team-1",
    }
    assert "Created PLT Platform under ENG" in result.output


def test_team_create_without_a_parent_sends_only_what_was_named(runner: CliRunner, api: respx.MockRouter) -> None:
    """A top-level team sends no parent, and `--private` and `--estimate-scale` pass through."""
    top = {**TEAM, "id": "team-3", "name": "Design", "key_prefix": "DES"}
    created = api.post(f"/api/workspaces/{WS}/teams").respond(201, json=top)
    result = invoke(
        runner, "team", "create", "Design", "-k", "DES", "--private", "--estimate-scale", "tshirt", "--json"
    )
    assert result.exit_code == 0, result.output
    assert json.loads(created.calls[0].request.content) == {
        "name": "Design",
        "key_prefix": "DES",
        "estimate_scale": "tshirt",
        "private": True,
    }
    assert json.loads(result.stdout)["key_prefix"] == "DES"


def test_team_update_moves_a_team_under_a_parent_and_back(runner: CliRunner, api: respx.MockRouter) -> None:
    """`--parent` sends the parent's id, and `none` sends an explicit null to make the team top level."""
    api.get(f"/api/workspaces/{WS}/teams").respond(json={"teams": [TEAM, {**SUB_TEAM, "parent_team_id": None}]})
    patched = api.patch(f"/api/workspaces/{WS}/teams/team-2").mock(
        side_effect=[
            httpx.Response(200, json=SUB_TEAM),
            httpx.Response(200, json={**SUB_TEAM, "parent_team_id": None}),
        ]
    )
    nested = invoke(runner, "team", "update", "-t", "PLT", "--parent", "ENG")
    assert nested.exit_code == 0, nested.output
    assert json.loads(patched.calls[0].request.content) == {"parent_team_id": "team-1"}
    assert "PLT now sits under ENG" in nested.output

    lifted = invoke(runner, "team", "update", "-t", "PLT", "--parent", "none")
    assert lifted.exit_code == 0, lifted.output
    assert json.loads(patched.calls[1].request.content) == {"parent_team_id": None}
    assert "PLT is now a top-level team" in lifted.output


def test_team_update_needs_a_change(runner: CliRunner, api: respx.MockRouter) -> None:
    """With no setting named there is nothing to send."""
    result = invoke(runner, "team", "update", "-t", "ENG")
    assert result.exit_code != 0


CYCLE_SETTINGS = {
    "team_id": "team-1",
    "enabled": True,
    "duration_weeks": 1,
    "cooldown_weeks": 0,
    "start_weekday": 0,
    "upcoming_count": 2,
    "auto_add_started": True,
    "auto_add_completed": False,
    "move_unfinished": True,
}


def test_cycle_settings_shows_the_team_settings(runner: CliRunner, api: respx.MockRouter) -> None:
    """With no flag the settings are read, not changed."""
    api.get(f"/api/workspaces/{WS}/teams/team-1/cycle-settings").respond(json=CYCLE_SETTINGS)
    result = invoke(runner, "cycle", "settings", "-t", "ENG")
    assert result.exit_code == 0, result.output
    assert "Move unfinished issues" in result.stdout
    assert "Monday" in result.stdout


def test_cycle_settings_turns_moving_unfinished_issues_off(runner: CliRunner, api: respx.MockRouter) -> None:
    """The flag patches only the setting it names."""
    patched = api.patch(f"/api/workspaces/{WS}/teams/team-1/cycle-settings").respond(
        json={**CYCLE_SETTINGS, "move_unfinished": False}
    )
    result = invoke(runner, "cycle", "settings", "-t", "ENG", "--no-move-unfinished", "--json")
    assert result.exit_code == 0, result.output
    assert json.loads(patched.calls[0].request.content) == {"move_unfinished": False}
    assert json.loads(result.stdout)["move_unfinished"] is False


def test_cycle_settings_turns_auto_adding_completed_issues_on(runner: CliRunner, api: respx.MockRouter) -> None:
    """The completed auto-add flag patches only that setting."""
    patched = api.patch(f"/api/workspaces/{WS}/teams/team-1/cycle-settings").respond(
        json={**CYCLE_SETTINGS, "auto_add_completed": True}
    )
    result = invoke(runner, "cycle", "settings", "-t", "ENG", "--auto-add-completed", "--json")
    assert result.exit_code == 0, result.output
    assert json.loads(patched.calls[0].request.content) == {"auto_add_completed": True}
    assert json.loads(result.stdout)["auto_add_completed"] is True


def test_cycle_list_and_current(runner: CliRunner, api: respx.MockRouter) -> None:
    """Cycles list per team, and `current` asks for the active one."""
    cycle = {
        "cycle_id": "cy-7",
        "name": "Cycle 7",
        "team_id": "team-1",
        "status": "active",
        "start_date": "2026-09-21",
        "end_date": "2026-10-04",
        "counts": {"done": 3, "total": 8},
    }
    active = api.get(f"/api/workspaces/{WS}/cycles", params={"status": "active"}).respond(json={"cycles": [cycle]})
    api.get(f"/api/workspaces/{WS}/cycles").respond(json={"cycles": [cycle]})
    listed = invoke(runner, "cycle", "list", "-t", "ENG")
    assert listed.exit_code == 0, listed.output
    assert "Cycle 7" in listed.stdout
    assert "3/8" in listed.stdout
    current = invoke(runner, "cycle", "current", "-t", "ENG", "--json")
    assert current.exit_code == 0, current.output
    assert json.loads(current.stdout)["cycle_id"] == "cy-7"
    assert _query(active)["team_id"] == ["team-1"]


def test_project_list_and_view(runner: CliRunner, api: respx.MockRouter, monkeypatch: pytest.MonkeyPatch) -> None:
    """Projects list, view by name, and open in the browser."""
    project = {
        "project_id": "pr-1",
        "name": "Launch",
        "status": "in_progress",
        "lead_id": "u-ada",
        "team_ids": ["team-1"],
        "counts": {"done": 1, "cancelled": 1, "total": 5},
        "description": "Ship it.",
    }
    api.get(f"/api/workspaces/{WS}/projects").respond(json={"projects": [project]})
    api.get(f"/api/workspaces/{WS}/projects/pr-1").respond(json=project)
    listed = invoke(runner, "project", "list")
    assert listed.exit_code == 0, listed.output
    assert "Launch" in listed.stdout
    assert "Ada" in listed.stdout
    assert "1/4" in listed.stdout
    viewed = invoke(runner, "project", "view", "launch")
    assert viewed.exit_code == 0, viewed.output
    assert "Ship it." in viewed.stdout
    assert "1 of 4 done" in viewed.stdout
    opened: list[str] = []
    monkeypatch.setattr("webbrowser.open", lambda url: opened.append(url))
    assert invoke(runner, "project", "view", "pr-1", "--web").exit_code == 0
    assert opened == ["https://web.test/w/acme/projects/pr-1"]


def test_initiative_list_view_and_membership(runner: CliRunner, api: respx.MockRouter) -> None:
    """Initiatives list, view with their projects, and take projects in and out by name."""
    initiative = {
        "initiative_id": "in-1",
        "name": "Grow",
        "status": "active",
        "owner_id": "u-ada",
        "project_count": 1,
        "project_ids": ["pr-1"],
        "project_health": {"at_risk": 1},
        "counts": {"done": 2, "total": 4},
    }
    project = {"project_id": "pr-1", "name": "Launch", "status": "in_progress", "team_ids": [], "counts": {}}
    listed_route = api.get(f"/api/workspaces/{WS}/initiatives").respond(json={"initiatives": [initiative]})
    api.get(f"/api/workspaces/{WS}/initiatives/in-1").respond(json=initiative)
    projects = api.get(f"/api/workspaces/{WS}/projects").respond(json={"projects": [project]})
    added = api.put(f"/api/workspaces/{WS}/initiatives/in-1/projects/pr-1").respond(json=project)
    removed = api.delete(f"/api/workspaces/{WS}/initiatives/in-1/projects/pr-1").respond(json=project)

    listed = invoke(runner, "initiative", "list", "--status", "active")
    assert listed.exit_code == 0, listed.output
    assert "Grow" in listed.stdout
    assert "Ada" in listed.stdout
    assert "2/4" in listed.stdout
    assert _query(listed_route)["status"] == ["active"]
    viewed = invoke(runner, "initiative", "view", "grow")
    assert viewed.exit_code == 0, viewed.output
    assert "1 at risk" in viewed.stdout
    assert "Launch" in viewed.stdout
    assert invoke(runner, "initiative", "add", "Grow", "launch").exit_code == 0
    assert invoke(runner, "initiative", "remove", "in-1", "pr-1").exit_code == 0
    assert added.called and removed.called
    assert invoke(runner, "project", "list", "--initiative", "Grow").exit_code == 0
    assert _query(projects)["initiative_id"] == ["in-1"]


def test_initiative_create_edit_and_post_update(runner: CliRunner, api: respx.MockRouter) -> None:
    """Create resolves the owner, edit clears fields with none, and an update carries its health."""
    initiative = {"initiative_id": "in-1", "name": "Grow", "status": "planned"}
    api.get(f"/api/workspaces/{WS}/initiatives").respond(json={"initiatives": [initiative]})
    created = api.post(f"/api/workspaces/{WS}/initiatives").respond(json=initiative)
    patched = api.patch(f"/api/workspaces/{WS}/initiatives/in-1").respond(json=initiative)
    posted = api.post(f"/api/workspaces/{WS}/initiatives/in-1/updates").respond(
        json={"update_id": "u1", "health": "at_risk", "body": "Late", "author_id": "u-ada", "created_at": "x"}
    )
    deleted = api.delete(f"/api/workspaces/{WS}/initiatives/in-1").respond(status_code=204)

    made = invoke(runner, "initiative", "create", "Grow", "--owner", "ada@example.com", "--target", "2026-12-01")
    assert made.exit_code == 0, made.output
    assert _json(created) == {"name": "Grow", "owner_id": "u-ada", "target_date": "2026-12-01"}
    edited = invoke(runner, "initiative", "edit", "Grow", "--owner", "none", "--status", "active")
    assert edited.exit_code == 0, edited.output
    assert _json(patched) == {"owner_id": None, "status": "active"}
    update = invoke(runner, "initiative", "post-update", "Grow", "Late", "--health", "at_risk")
    assert update.exit_code == 0, update.output
    assert _json(posted) == {"body": "Late", "health": "at_risk"}
    assert invoke(runner, "initiative", "delete", "Grow").exit_code == 0
    assert deleted.called


def test_document_list_view_create_edit_and_delete(runner: CliRunner, api: respx.MockRouter) -> None:
    """Documents resolve their parent by name, and edit sends only the fields given."""
    project = {"project_id": "pr-1", "name": "Launch", "status": "in_progress", "team_ids": [], "counts": {}}
    initiative = {"initiative_id": "in-1", "name": "Grow", "status": "active"}
    document = {
        "document_id": "doc-1",
        "workspace_id": WS,
        "parent_kind": "project",
        "parent_id": "pr-1",
        "parent_name": "Launch",
        "title": "Spec",
        "author_id": "u-ada",
        "updated_by": "u-ada",
        "created_at": "2026-10-10T00:00:00Z",
        "updated_at": "2026-10-10T00:00:00Z",
        "body": "Ships with ABC-1",
        "mentions": [],
    }
    api.get(f"/api/workspaces/{WS}/projects").respond(json={"projects": [project]})
    api.get(f"/api/workspaces/{WS}/initiatives").respond(json={"initiatives": [initiative]})
    listed = api.get(f"/api/workspaces/{WS}/projects/pr-1/documents").respond(json={"documents": [document]})
    created = api.post(f"/api/workspaces/{WS}/initiatives/in-1/documents").respond(json=document)
    api.get(f"/api/workspaces/{WS}/documents/doc-1").respond(json=document)
    patched = api.patch(f"/api/workspaces/{WS}/documents/doc-1").respond(json=document)
    deleted = api.delete(f"/api/workspaces/{WS}/documents/doc-1").respond(status_code=204)

    shown = invoke(runner, "document", "list", "--project", "launch")
    assert shown.exit_code == 0, shown.output
    assert "Spec" in shown.stdout
    assert "Ada" in shown.stdout
    assert listed.called
    viewed = invoke(runner, "document", "view", "doc-1")
    assert viewed.exit_code == 0, viewed.output
    assert "Ships with ABC-1" in viewed.stdout
    made = invoke(runner, "document", "create", "Spec", "--initiative", "Grow", "--body", "Draft")
    assert made.exit_code == 0, made.output
    assert _json(created) == {"title": "Spec", "body": "Draft"}
    edited = invoke(runner, "document", "edit", "doc-1", "--title", "Plan")
    assert edited.exit_code == 0, edited.output
    assert _json(patched) == {"title": "Plan"}
    assert invoke(runner, "document", "delete", "doc-1").exit_code == 0
    assert deleted.called
    both = invoke(runner, "document", "list", "--project", "launch", "--initiative", "Grow")
    assert both.exit_code != 0


def test_project_update_cadence(runner: CliRunner, api: respx.MockRouter) -> None:
    """The due state shows in the list and view, and `project cadence` patches the interval."""
    project = {
        "project_id": "pr-1",
        "name": "Launch",
        "status": "in_progress",
        "team_ids": ["team-1"],
        "counts": {},
        "update_interval_days": 7,
        "update_interval_inherited": True,
        "next_update_due_at": "2026-10-09T09:00:00+00:00",
        "update_due_state": "due",
    }
    api.get(f"/api/workspaces/{WS}/projects").respond(json={"projects": [project]})
    api.get(f"/api/workspaces/{WS}/projects/pr-1").respond(json=project)
    patched = api.patch(f"/api/workspaces/{WS}/projects/pr-1").respond(
        json={**project, "update_interval_days": 14, "update_interval_inherited": False, "update_due_state": "upcoming"}
    )

    listed = invoke(runner, "project", "list")
    viewed = invoke(runner, "project", "view", "pr-1")
    set_result = invoke(runner, "project", "cadence", "launch", "biweekly")
    inherit = invoke(runner, "project", "cadence", "launch", "inherit")
    refused = invoke(runner, "project", "cadence", "launch", "daily")

    assert "due 2026-10-09" in listed.stdout
    assert "every 7 days (workspace default)" in viewed.stdout
    assert set_result.exit_code == 0, set_result.output
    assert "every 14 days, next due 2026-10-09" in set_result.stdout
    assert json.loads(patched.calls[0].request.content) == {"update_interval_days": 14}
    assert json.loads(patched.calls[1].request.content) == {"update_interval_days": None}
    assert inherit.exit_code == 0
    assert refused.exit_code != 0


def test_project_edit_sends_the_base_body_version_and_reports_a_stale_save(
    runner: CliRunner, api: respx.MockRouter
) -> None:
    """`project edit` passes the version through, and a stale save prints the current description."""
    project = {"project_id": "pr-1", "name": "Launch", "status": "in_progress", "team_ids": ["team-1"], "counts": {}}
    api.get(f"/api/workspaces/{WS}/projects").respond(json={"projects": [project]})
    patched = api.patch(f"/api/workspaces/{WS}/projects/pr-1").mock(
        side_effect=[
            httpx.Response(200, json={**project, "description": "Mine", "body_version": "v2"}),
            httpx.Response(
                409,
                json={
                    "success": False,
                    "status": 409,
                    "message": "The description changed since you loaded it",
                    "error_code": "BODY_CHANGED",
                    "details": {"body": "Theirs", "body_version": "v3"},
                },
            ),
        ]
    )

    saved = invoke(runner, "project", "edit", "launch", "-d", "Mine", "--base-body-version", "v1")
    stale = invoke(runner, "project", "edit", "launch", "-d", "Mine again", "--base-body-version", "v1")
    empty = invoke(runner, "project", "edit", "launch", "--base-body-version", "v1")

    assert saved.exit_code == 0, saved.output
    assert json.loads(patched.calls[0].request.content) == {"description": "Mine", "base_body_version": "v1"}
    assert "Updated Launch." in saved.stderr
    assert stale.exit_code == 1
    assert "BODY_CHANGED" in stale.stderr
    assert "--base-body-version v3" in stale.stderr
    assert "Theirs" in stale.stderr
    assert empty.exit_code == 1
    assert patched.call_count == 2


def test_project_create_sends_teams_lead_initiative_and_dates(runner: CliRunner, api: respx.MockRouter) -> None:
    """`project create` resolves names to ids and sends only the fields given."""
    initiative = {"initiative_id": "in-1", "name": "Grow", "status": "active"}
    api.get(f"/api/workspaces/{WS}/initiatives").respond(json={"initiatives": [initiative]})
    created = api.post(f"/api/workspaces/{WS}/projects").respond(
        json={"project_id": "pr-9", "name": "Launch", "status": "planned", "team_ids": ["team-1"], "counts": {}}
    )

    made = invoke(
        runner,
        "project",
        "create",
        "--name",
        "Launch",
        "--team",
        "ENG",
        "--status",
        "planned",
        "--lead",
        "ada@example.com",
        "--initiative",
        "grow",
        "--start",
        "2026-10-01",
        "--target",
        "2026-12-31",
        "--target-resolution",
        "quarter",
        "--description-file",
        "-",
        input="Ship it.",
    )

    assert made.exit_code == 0, made.output
    assert _json(created) == {
        "name": "Launch",
        "team_ids": ["team-1"],
        "description": "Ship it.",
        "status": "planned",
        "lead_id": "u-ada",
        "initiative_id": "in-1",
        "start_date": "2026-10-01",
        "target_date": "2026-12-31",
        "target_date_resolution": "quarter",
    }
    assert "Created project Launch" in made.stderr
    assert "https://web.test/w/acme/projects/pr-9" in made.stdout


def test_project_create_needs_a_name_and_a_team(runner: CliRunner, api: respx.MockRouter) -> None:
    """Without --name or --team nothing is sent."""
    created = api.post(f"/api/workspaces/{WS}/projects").respond(json={})

    assert invoke(runner, "project", "create", "--team", "ENG").exit_code != 0
    assert invoke(runner, "project", "create", "--name", "Launch").exit_code != 0
    assert not created.called


def test_project_edit_dates_round_trip_into_view_json(runner: CliRunner, api: respx.MockRouter) -> None:
    """Dates and resolutions an edit sends come back unchanged from `project view --json`."""
    project: dict[str, Any] = {
        "project_id": "pr-1",
        "name": "Launch",
        "status": "in_progress",
        "team_ids": ["team-1"],
        "counts": {},
    }

    def patch(request: httpx.Request) -> httpx.Response:
        """Apply the patch to the stored project, as the API does."""
        project.update(json.loads(request.content))
        return httpx.Response(200, json=project)

    api.get(f"/api/workspaces/{WS}/projects").respond(json={"projects": [project]})
    api.get(f"/api/workspaces/{WS}/projects/pr-1").mock(side_effect=lambda _: httpx.Response(200, json=project))
    patched = api.patch(f"/api/workspaces/{WS}/projects/pr-1").mock(side_effect=patch)

    edited = invoke(
        runner,
        "project",
        "edit",
        "launch",
        "--start",
        "2026-07-01",
        "--start-resolution",
        "month",
        "--target",
        "2026-12-31",
        "--target-resolution",
        "half",
        "--health",
        "at_risk",
        "--json",
    )
    viewed = invoke(runner, "project", "view", "launch", "--json")

    assert edited.exit_code == 0, edited.output
    assert _json(patched) == {
        "health": "at_risk",
        "start_date": "2026-07-01",
        "target_date": "2026-12-31",
        "start_date_resolution": "month",
        "target_date_resolution": "half",
    }
    assert viewed.exit_code == 0, viewed.output
    shown = json.loads(viewed.stdout)
    assert json.loads(edited.stdout) == shown
    assert (shown["start_date"], shown["start_date_resolution"]) == ("2026-07-01", "month")
    assert (shown["target_date"], shown["target_date_resolution"]) == ("2026-12-31", "half")


def test_project_edit_clears_dates_lead_and_initiative(runner: CliRunner, api: respx.MockRouter) -> None:
    """The --clear- flags and `none` send nulls, and --team replaces the teams."""
    project = {"project_id": "pr-1", "name": "Launch", "status": "in_progress", "team_ids": ["team-1"], "counts": {}}
    api.get(f"/api/workspaces/{WS}/projects").respond(json={"projects": [project]})
    patched = api.patch(f"/api/workspaces/{WS}/projects/pr-1").respond(json=project)

    edited = invoke(
        runner,
        "project",
        "edit",
        "pr-1",
        "--clear-start",
        "--clear-target",
        "--lead",
        "none",
        "--initiative",
        "none",
        "--team",
        "eng",
        "--priority",
        "high",
    )

    assert edited.exit_code == 0, edited.output
    assert _json(patched) == {
        "priority": "high",
        "lead_id": None,
        "team_ids": ["team-1"],
        "initiative_id": None,
        "start_date": None,
        "target_date": None,
    }
    assert "Updated Launch." in edited.stderr


def test_project_edit_moves_open_issues_when_completing(runner: CliRunner, api: respx.MockRouter) -> None:
    """Completing with --open-issues move names the target project."""
    launch = {"project_id": "pr-1", "name": "Launch", "status": "in_progress", "team_ids": [], "counts": {}}
    later = {"project_id": "pr-2", "name": "Later", "status": "planned", "team_ids": [], "counts": {}}
    api.get(f"/api/workspaces/{WS}/projects").respond(json={"projects": [launch, later]})
    patched = api.patch(f"/api/workspaces/{WS}/projects/pr-1").respond(json=launch)

    moved = invoke(
        runner, "project", "edit", "launch", "--status", "completed", "--open-issues", "move", "--move-open-to", "later"
    )
    cancelled = invoke(runner, "project", "edit", "launch", "--status", "canceled", "--open-issues", "cancel")

    assert moved.exit_code == 0, moved.output
    assert json.loads(patched.calls[0].request.content) == {
        "status": "completed",
        "open_issues": {"action": "move", "project_id": "pr-2"},
    }
    assert cancelled.exit_code == 0, cancelled.output
    assert json.loads(patched.calls[1].request.content) == {"status": "canceled", "open_issues": {"action": "cancel"}}


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (("--start", "2026-13-01"), "is not a date; use YYYY-MM-DD"),
        (("--target", "next week"), "is not a date; use YYYY-MM-DD"),
        (("--target", "20261231"), "is not a date; use YYYY-MM-DD"),
        (("--status", "shipped"), "is not one of"),
        (("--target-resolution", "week"), "is not one of"),
        (("--health", "fine"), "is not one of"),
        (("--start", "2026-10-01", "--clear-start"), "Pass --start or --clear-start, not both."),
        (("--open-issues", "move"), "Pass --move-open-to exactly when --open-issues is move."),
        (("--move-open-to", "later"), "Pass --move-open-to exactly when --open-issues is move."),
        (("--description", "a", "--description-file", "-"), "Pass --description or --description-file, not both."),
    ],
)
def test_project_edit_rejects_bad_input_with_a_message(
    runner: CliRunner, api: respx.MockRouter, args: tuple[str, ...], message: str
) -> None:
    """Bad dates, unknown values and clashing flags fail with a message and send nothing."""
    patched = api.patch(f"/api/workspaces/{WS}/projects/pr-1").respond(json={})

    result = invoke(runner, "project", "edit", "pr-1", *args)

    assert result.exit_code != 0
    assert isinstance(result.exception, SystemExit)
    assert message in " ".join(result.output.split())
    assert not patched.called


def test_project_create_rejects_a_bad_date(runner: CliRunner, api: respx.MockRouter) -> None:
    """A bad date on create is refused before anything is sent."""
    created = api.post(f"/api/workspaces/{WS}/projects").respond(json={})

    result = invoke(runner, "project", "create", "--name", "Launch", "--team", "ENG", "--start", "2026-02-30")

    assert result.exit_code != 0
    assert isinstance(result.exception, SystemExit)
    assert "is not a date" in result.output
    assert not created.called


def test_extra_headers_are_sent(runner: CliRunner, api: respx.MockRouter, monkeypatch: pytest.MonkeyPatch) -> None:
    """Gate headers from `STANDUPLESS_EXTRA_HEADERS` go on every request."""
    monkeypatch.setenv("STANDUPLESS_EXTRA_HEADERS", '{"x-origin-verify": "gate"}')
    result = invoke(runner, "team", "list")
    assert result.exit_code == 0, result.output
    assert api.calls.last.request.headers["x-origin-verify"] == "gate"


class TestAuth:
    """Login, status and logout against the keyring and config file."""

    @pytest.fixture(autouse=True)
    def no_env_key(self, logged_in: None, monkeypatch: pytest.MonkeyPatch) -> None:
        """Auth tests exercise the keyring, so the env key and workspace are cleared."""
        monkeypatch.delenv("STANDUPLESS_API_KEY")
        monkeypatch.delenv("STANDUPLESS_WORKSPACE")

    def test_login_finds_the_bound_workspace(
        self, runner: CliRunner, memory_keyring: MemoryKeyring, api: respx.MockRouter
    ) -> None:
        """With several workspaces, the one whose teams answer is the key's."""
        other = {"id": "ws-0", "name": "Other", "slug": "other", "plan": "free", "created_at": "x"}
        api.get("/api/workspaces").respond(
            json={"workspaces": [other, {"id": WS, "name": "Acme", "slug": "acme", "plan": "free", "created_at": "x"}]}
        )
        api.get("/api/workspaces/ws-0/teams").respond(404, json={"message": "Not found"})
        api.get("/api/users/me").respond(json={"id": "u-me", "email": "me@acme.test", "display_name": "Me"})
        result = invoke(runner, "auth", "login", "--with-token", input="wpk_secret\n")
        assert result.exit_code == 0, result.output
        assert memory_keyring.store[("standupless", BASE)] == "wpk_secret"
        host = load_config()["hosts"][BASE]
        assert host == {"workspace_id": WS, "workspace_slug": "acme", "user_id": "u-me"}
        assert "Logged in to Acme" in result.stderr

        status = invoke(runner, "auth", "status", "--json")
        assert status.exit_code == 0, status.output
        assert json.loads(status.stdout)["workspace"]["slug"] == "acme"
        assert json.loads(status.stdout)["key_source"] == "keyring"

        logout = invoke(runner, "auth", "logout")
        assert logout.exit_code == 0, logout.output
        assert memory_keyring.store == {}
        assert BASE not in load_config().get("hosts", {})

    def test_login_with_a_personal_key_takes_the_single_bound_workspace(
        self, runner: CliRunner, memory_keyring: MemoryKeyring, api: respx.MockRouter
    ) -> None:
        """The server lists only the key's own workspace, so login needs no team probe."""
        api.get("/api/workspaces").respond(
            json={"workspaces": [{"id": WS, "name": "Acme", "slug": "acme", "plan": "free", "created_at": "x"}]}
        )
        teams = api.get(f"/api/workspaces/{WS}/teams").respond(json={"teams": []})
        api.get("/api/users/me").respond(json={"id": "u-me", "email": "me@acme.test", "display_name": "Me"})
        result = invoke(runner, "auth", "login", "--with-token", input="wpk_personal\n")
        assert result.exit_code == 0, result.output
        assert not teams.called
        assert load_config()["hosts"][BASE] == {"workspace_id": WS, "workspace_slug": "acme", "user_id": "u-me"}
        assert "Logged in to Acme" in result.stderr

    def test_login_naming_a_workspace_outside_the_key_is_refused(
        self, runner: CliRunner, memory_keyring: MemoryKeyring, api: respx.MockRouter
    ) -> None:
        """A workspace the key is not bound to is absent from the list, so login names the mismatch."""
        api.get("/api/workspaces").respond(
            json={"workspaces": [{"id": WS, "name": "Acme", "slug": "acme", "plan": "free", "created_at": "x"}]}
        )
        result = invoke(runner, "--workspace", "other", "auth", "login", "--with-token", input="wpk_personal\n")
        assert result.exit_code == 1
        assert "No workspace matches 'other'" in result.stderr
        assert memory_keyring.store == {}

    def test_login_with_a_workspace_key_remembers_no_user(
        self, runner: CliRunner, memory_keyring: MemoryKeyring, api: respx.MockRouter
    ) -> None:
        """A workspace key has no person, so login saves the workspace and no user id."""
        api.get("/api/workspaces").respond(
            json={"workspaces": [{"id": WS, "name": "Acme", "slug": "acme", "plan": "free", "created_at": "x"}]}
        )
        api.get("/api/users/me").respond(
            403, json={"error_code": "WORKSPACE_KEY_HAS_NO_USER", "message": "A workspace key has no user."}
        )
        result = invoke(runner, "auth", "login", "--with-token", input="wpk_workspace\n")
        assert result.exit_code == 0, result.output
        assert load_config()["hosts"][BASE] == {"workspace_id": WS, "workspace_slug": "acme"}

    def test_login_rejects_something_that_is_not_a_key(self, runner: CliRunner) -> None:
        """A pasted password or JWT is refused before any request."""
        result = invoke(runner, "auth", "login", "--with-token", input="eyJhbGciOi\n")
        assert result.exit_code == 1
        assert "keys start with wpk_" in result.stderr

    def test_commands_without_a_key_say_how_to_log_in(self, runner: CliRunner) -> None:
        """No key anywhere points the software engineer at `auth login`."""
        result = invoke(runner, "team", "list")
        assert result.exit_code == 1
        assert "standupless auth login" in result.stderr


def test_status_list_shows_color_and_icon(runner: CliRunner, api: respx.MockRouter) -> None:
    """Statuses read in board order, with default where none was chosen."""
    result = invoke(runner, "status", "list", "-t", "eng")
    assert result.exit_code == 0, result.output
    assert result.stdout.index("Backlog") < result.stdout.index("Done")
    assert "default" in result.stdout


def test_status_create_sends_color_and_icon(runner: CliRunner, api: respx.MockRouter) -> None:
    """Both fields go in the create body, validated against the API's own values."""
    route = api.post(f"/api/workspaces/{WS}/teams/team-1/statuses").respond(
        201, json={"id": "st-new", "name": "In Review", "category": "started", "position": 6}
    )
    result = invoke(
        runner, "status", "create", "In Review", "-t", "eng", "-c", "started", "--color", "green", "--icon", "half"
    )
    assert result.exit_code == 0, result.output
    assert _json(route) == {"name": "In Review", "category": "started", "color": "green", "icon": "half"}


def test_status_create_refuses_an_unknown_color(runner: CliRunner, api: respx.MockRouter) -> None:
    """A color outside the palette fails before any request."""
    result = invoke(runner, "status", "create", "X", "-t", "eng", "-c", "started", "--color", "chartreuse")
    assert result.exit_code != 0


def test_status_edit_resets_with_default(runner: CliRunner, api: respx.MockRouter) -> None:
    """`default` sends null, which clears the field back to the category default."""
    route = api.patch(f"/api/workspaces/{WS}/teams/team-1/statuses/st-doing").respond(
        json={"id": "st-doing", "name": "In Progress", "category": "started", "position": 2}
    )
    result = invoke(runner, "status", "edit", "in progress", "-t", "eng", "--color", "default", "--icon", "paused")
    assert result.exit_code == 0, result.output
    assert _json(route) == {"color": None, "icon": "paused"}


def test_status_edit_with_nothing_to_change_fails(runner: CliRunner, api: respx.MockRouter) -> None:
    """An edit that names no field is a clean error, not an empty patch."""
    result = invoke(runner, "status", "edit", "Done", "-t", "eng")
    assert result.exit_code == 1
    assert "Nothing to change" in result.stderr


WORKSPACE_STATUS = {
    "id": "st-ws",
    "name": "Review",
    "category": "started",
    "position": 3,
    "scope": "workspace",
    "hidden": False,
    "inherited_name": None,
}
WORKSPACE_LABEL = {"id": "lb-ws", "name": "Bug", "color": "#eb5757", "scope": "workspace"}


def test_status_list_needs_a_team_or_shared(runner: CliRunner, api: respx.MockRouter) -> None:
    """Neither flag, or both, is a clean error before any status request."""
    assert invoke(runner, "status", "list").exit_code == 1
    assert invoke(runner, "status", "list", "-t", "eng", "--shared").exit_code == 1


def test_status_list_shared_reads_the_workspace_set(runner: CliRunner, api: respx.MockRouter) -> None:
    """--shared lists the workspace statuses with their scope."""
    api.get(f"/api/workspaces/{WS}/statuses").respond(json={"statuses": [WORKSPACE_STATUS]})
    result = invoke(runner, "status", "list", "--shared")
    assert result.exit_code == 0, result.output
    assert "Review" in result.stdout
    assert "workspace" in result.stdout


def test_status_list_include_hidden_asks_for_hidden(runner: CliRunner, api: respx.MockRouter) -> None:
    """--include-hidden becomes the API's query flag."""
    result = invoke(runner, "status", "list", "-t", "eng", "--include-hidden")
    assert result.exit_code == 0, result.output
    request = api.calls.last.request
    assert request.url.path.endswith("/teams/team-1/statuses")
    assert parse_qs(request.url.query.decode()) == {"include_hidden": ["true"]}


def test_status_create_shared_posts_to_the_workspace(runner: CliRunner, api: respx.MockRouter) -> None:
    """A shared create goes to the workspace statuses route."""
    route = api.post(f"/api/workspaces/{WS}/statuses").respond(201, json=WORKSPACE_STATUS)
    result = invoke(runner, "status", "create", "Review", "--shared", "-c", "started")
    assert result.exit_code == 0, result.output
    assert _json(route) == {"name": "Review", "category": "started"}


def test_status_delete_shared(runner: CliRunner, api: respx.MockRouter) -> None:
    """A shared delete resolves the name in the workspace set."""
    api.get(f"/api/workspaces/{WS}/statuses").respond(json={"statuses": [WORKSPACE_STATUS]})
    route = api.delete(f"/api/workspaces/{WS}/statuses/st-ws").respond(204)
    result = invoke(runner, "status", "delete", "review", "--shared")
    assert result.exit_code == 0, result.output
    assert route.called


def test_status_delete_move_to_names_the_replacement(runner: CliRunner, api: respx.MockRouter) -> None:
    """--move-to resolves the replacement by name and sends its id as the query parameter."""
    done = {**WORKSPACE_STATUS, "id": "st-done", "name": "Done", "category": "completed"}
    api.get(f"/api/workspaces/{WS}/statuses").respond(json={"statuses": [WORKSPACE_STATUS, done]})
    route = api.delete(f"/api/workspaces/{WS}/statuses/st-ws").respond(204)
    result = invoke(runner, "status", "delete", "review", "--shared", "--move-to", "done")
    assert result.exit_code == 0, result.output
    assert parse_qs(route.calls.last.request.url.query.decode()) == {"replacement_status_id": ["st-done"]}
    assert "moved to Done" in result.output


def test_status_hide_and_rename_send_overrides(runner: CliRunner, api: respx.MockRouter) -> None:
    """Hide and rename patch the team override; clear-rename sends a null name; reset deletes it."""
    api.get(f"/api/workspaces/{WS}/teams/team-1/statuses").respond(json={"statuses": [WORKSPACE_STATUS]})
    path = f"/api/workspaces/{WS}/teams/team-1/statuses/st-ws/override"
    patch = api.patch(path).respond(json=WORKSPACE_STATUS)
    reset = api.delete(path).respond(json=WORKSPACE_STATUS)
    assert invoke(runner, "status", "hide", "Review", "-t", "eng").exit_code == 0
    assert _json(patch) == {"hidden": True}
    assert invoke(runner, "status", "rename", "Review", "QA", "-t", "eng").exit_code == 0
    assert _json(patch) == {"name": "QA"}
    assert invoke(runner, "status", "clear-rename", "Review", "-t", "eng").exit_code == 0
    assert _json(patch) == {"name": None}
    assert invoke(runner, "status", "reset", "Review", "-t", "eng").exit_code == 0
    assert reset.called


def test_label_list_for_a_team_shows_scope(runner: CliRunner, api: respx.MockRouter) -> None:
    """A team's labels list with their scope column."""
    result = invoke(runner, "label", "list", "-t", "eng")
    assert result.exit_code == 0, result.output
    assert "SCOPE" in result.stdout


def test_label_create_and_edit_shared(runner: CliRunner, api: respx.MockRouter) -> None:
    """Shared label writes go to the workspace labels routes."""
    created = api.post(f"/api/workspaces/{WS}/labels").respond(201, json=WORKSPACE_LABEL)
    api.get(f"/api/workspaces/{WS}/labels").respond(json={"labels": [WORKSPACE_LABEL]})
    edited = api.patch(f"/api/workspaces/{WS}/labels/lb-ws").respond(json=WORKSPACE_LABEL)
    assert invoke(runner, "label", "create", "Bug", "--shared", "--color", "#eb5757").exit_code == 0
    assert _json(created) == {"name": "Bug", "color": "#eb5757"}
    result = invoke(runner, "label", "edit", "bug", "--shared", "--color", "#000000")
    assert result.exit_code == 0, result.output
    assert _json(edited) == {"color": "#000000"}


def test_label_team_crud_and_overrides(runner: CliRunner, api: respx.MockRouter) -> None:
    """Team label writes and overrides reach the team routes."""
    team_label = {"id": "lb-team", "name": "Infra", "color": "#123456", "scope": "team"}
    api.get(f"/api/workspaces/{WS}/teams/team-1/labels").respond(json={"labels": [team_label, WORKSPACE_LABEL]})
    created = api.post(f"/api/workspaces/{WS}/teams/team-1/labels").respond(201, json=team_label)
    deleted = api.delete(f"/api/workspaces/{WS}/teams/team-1/labels/lb-team").respond(204)
    hidden = api.patch(f"/api/workspaces/{WS}/teams/team-1/labels/lb-ws/override").respond(json=WORKSPACE_LABEL)
    assert invoke(runner, "label", "create", "Infra", "-t", "eng", "--color", "#123456").exit_code == 0
    assert created.called
    assert invoke(runner, "label", "delete", "infra", "-t", "eng").exit_code == 0
    assert deleted.called
    assert invoke(runner, "label", "hide", "Bug", "-t", "eng").exit_code == 0
    assert _json(hidden) == {"hidden": True}


def test_issue_export_joins_every_page(runner: CliRunner, api: respx.MockRouter, tmp_path: Any) -> None:
    """Pages are fetched until the cursor runs out and written as one file, every status included."""
    route = api.get(f"/api/workspaces/{WS}/issues/export").mock(
        side_effect=[
            httpx.Response(200, json={"csv": "ID,Title\r\nENG-1,One\r\n", "rows": 1, "next_cursor": "c1"}),
            httpx.Response(200, json={"csv": "ENG-2,Two\r\n", "rows": 1, "next_cursor": None}),
        ]
    )
    target = tmp_path / "issues.csv"
    result = invoke(runner, "issue", "export", "-t", "eng", "-o", str(target))
    assert result.exit_code == 0, result.output
    assert target.read_bytes() == b"ID,Title\r\nENG-1,One\r\nENG-2,Two\r\n"
    first = parse_qs(route.calls[0].request.url.query.decode())
    assert first["team_id"] == ["team-1"]
    assert "status_category" not in first
    assert "cursor" not in first
    assert first["include_triage"] == ["true"]
    assert _query(route)["cursor"] == ["c1"]


def test_issue_export_open_leaves_triage_out(runner: CliRunner, api: respx.MockRouter) -> None:
    """--open asks for open categories only and never for triage issues."""
    route = api.get(f"/api/workspaces/{WS}/issues/export").respond(
        json={"csv": "ID\r\n", "rows": 0, "next_cursor": None}
    )
    result = invoke(runner, "issue", "export", "-t", "eng", "--open")
    assert result.exit_code == 0, result.output
    query = _query(route)
    assert query["status_category"] == ["backlog", "unstarted", "started"]
    assert "include_triage" not in query


def test_issue_export_status_triage_names_only_triage(runner: CliRunner, api: respx.MockRouter) -> None:
    """--status triage sends the synthetic triage status, which the route reads as triage issues only."""
    route = api.get(f"/api/workspaces/{WS}/issues/export").respond(
        json={"csv": "ID\r\n", "rows": 0, "next_cursor": None}
    )
    result = invoke(runner, "issue", "export", "-t", "eng", "--status", "triage")
    assert result.exit_code == 0, result.output
    query = _query(route)
    assert query["status_id"] == ["triage"]
    assert "status_category" not in query


def test_issue_export_starts_from_a_saved_view(runner: CliRunner, api: respx.MockRouter) -> None:
    """--view sends the view's own filter, team and archive setting, narrowed by any other option."""
    api.get(f"/api/workspaces/{WS}/views").respond(
        json={
            "views": [
                {
                    "view_id": "vw-1",
                    "name": "Urgent bugs",
                    "team_id": "team-1",
                    "filter": {"priority": ["urgent"], "label_id": ["lb-bug"], "q": ""},
                    "show_archived": True,
                }
            ]
        }
    )
    route = api.get(f"/api/workspaces/{WS}/issues/export").respond(
        json={"csv": "ID\r\nENG-1\r\n", "rows": 1, "next_cursor": None}
    )
    result = invoke(runner, "issue", "export", "--view", "urgent bugs", "--open")
    assert result.exit_code == 0, result.output
    assert result.stdout.splitlines() == ["ID", "ENG-1"]
    query = _query(route)
    assert query["team_id"] == ["team-1"]
    assert query["priority"] == ["urgent"]
    assert query["label_id"] == ["lb-bug"]
    assert query["include_archived"] == ["true"]
    assert query["status_category"] == ["backlog", "unstarted", "started"]
    assert "include_triage" not in query
    assert "q" not in query


def test_issue_export_keeps_a_saved_views_triage_setting(runner: CliRunner, api: respx.MockRouter) -> None:
    """--view exports what the view shows: triage only when the view itself asks for it."""
    api.get(f"/api/workspaces/{WS}/views").respond(
        json={
            "views": [
                {"view_id": "vw-1", "name": "Plain", "team_id": "team-1", "filter": {"priority": ["urgent"]}},
                {"view_id": "vw-2", "name": "Inbox", "team_id": "team-1", "filter": {"include_triage": True}},
            ]
        }
    )
    route = api.get(f"/api/workspaces/{WS}/issues/export").respond(
        json={"csv": "ID\r\n", "rows": 0, "next_cursor": None}
    )
    plain = invoke(runner, "issue", "export", "--view", "plain")
    assert plain.exit_code == 0, plain.output
    assert "include_triage" not in _query(route)
    inbox = invoke(runner, "issue", "export", "--view", "inbox")
    assert inbox.exit_code == 0, inbox.output
    assert _query(route)["include_triage"] == ["true"]


def test_issue_export_names_an_unknown_view(runner: CliRunner, api: respx.MockRouter) -> None:
    """A view that does not exist is an error, not an export of everything."""
    api.get(f"/api/workspaces/{WS}/views").respond(json={"views": []})
    result = invoke(runner, "issue", "export", "--view", "nope")
    assert result.exit_code == 1
    assert "No saved view matches" in result.output


def test_workspace_update_sets_the_accent(runner: CliRunner, api: respx.MockRouter) -> None:
    """The accent goes to the workspace PATCH as given, for the server to validate."""
    route = api.patch(f"/api/workspaces/{WS}").respond(json={**WORKSPACE, "accent_color": "#1f7ae0"})
    result = invoke(runner, "workspace", "update", "--accent-color", "#1F7AE0")
    assert result.exit_code == 0, result.output
    assert _json(route) == {"accent_color": "#1F7AE0"}
    assert "#1f7ae0" in result.output


def test_workspace_update_resets_the_accent(runner: CliRunner, api: respx.MockRouter) -> None:
    """A reset sends an explicit null, which returns the workspace to the default."""
    route = api.patch(f"/api/workspaces/{WS}").respond(json={**WORKSPACE, "accent_color": None})
    result = invoke(runner, "workspace", "update", "--reset-accent", "--json")
    assert result.exit_code == 0, result.output
    assert _json(route) == {"accent_color": None}
    assert json.loads(result.stdout)["accent_color"] is None


def test_workspace_update_changes_the_slug(runner: CliRunner, api: respx.MockRouter) -> None:
    """The new slug goes to the workspace PATCH, and the answer names it."""
    moved = {**WORKSPACE, "slug": "acme-labs", "retired_slugs": ["acme"]}
    route = api.patch(f"/api/workspaces/{WS}").respond(json=moved)
    result = invoke(runner, "workspace", "update", "--slug", "acme-labs")
    assert result.exit_code == 0, result.output
    assert _json(route) == {"slug": "acme-labs"}
    assert "acme-labs" in result.output


def test_a_retired_slug_still_names_the_workspace(
    runner: CliRunner, api: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A config or env naming the slug a workspace gave up still resolves to it."""
    monkeypatch.setenv("STANDUPLESS_WORKSPACE", "acme")
    api.get("/api/workspaces").respond(
        json={"workspaces": [{**WORKSPACE, "slug": "acme-labs", "retired_slugs": ["acme"]}]}
    )
    route = api.get(f"/api/workspaces/{WS}").respond(json={**WORKSPACE, "slug": "acme-labs"})
    result = invoke(runner, "workspace", "view")
    assert result.exit_code == 0, result.output
    assert route.called
    assert "acme-labs" in result.stdout


@pytest.mark.parametrize(
    "args", [(), ("--accent-color", "#123456", "--reset-accent")], ids=["nothing", "both accent flags"]
)
def test_workspace_update_refuses_an_unclear_change(
    runner: CliRunner, api: respx.MockRouter, args: tuple[str, ...]
) -> None:
    """Nothing to change, or a set and a reset together, is a usage error before any request."""
    route = api.patch(f"/api/workspaces/{WS}").respond(json=WORKSPACE)
    result = invoke(runner, "workspace", "update", *args)
    assert result.exit_code == 1
    assert not route.called


def test_workspace_view_shows_the_accent(runner: CliRunner, api: respx.MockRouter) -> None:
    """The view names the accent, or says the workspace uses the default."""
    api.get(f"/api/workspaces/{WS}").respond(json={**WORKSPACE, "accent_color": None})
    result = invoke(runner, "workspace", "view")
    assert result.exit_code == 0, result.output
    assert "default" in result.stdout
    assert "acme" in result.stdout


def test_issue_activity_names_the_client_and_filters(runner: CliRunner, api: respx.MockRouter) -> None:
    """History shows which client made each change and passes the source filter on."""
    api.get(f"/api/workspaces/{WS}/issues/by-key/ENG-12").respond(json=make_issue())
    route = api.get(f"/api/workspaces/{WS}/issues/is-12/activity").respond(
        json={
            "activity": [
                {
                    "activity_id": "a1",
                    "issue_id": "is-12",
                    "actor_id": "u1",
                    "actor_kind": "user",
                    "kind": "field_changed",
                    "field": "description",
                    "source": "mcp",
                    "created_at": "2026-10-07T00:00:00Z",
                }
            ],
            "next_cursor": None,
        }
    )
    result = invoke(runner, "issue", "activity", "ENG-12", "--source", "mcp")
    assert result.exit_code == 0, result.output
    assert "MCP" in result.stdout
    assert "description" in result.stdout
    assert route.calls.last.request.url.params["source"] == "mcp"


GROUP = {"id": "lb-area", "name": "Area", "color": "#123456", "scope": "team", "is_group": True}
GROUPED = {"id": "lb-web", "name": "Web", "color": "#123456", "scope": "team", "parent_id": "lb-area"}


def test_label_list_shows_each_group_before_its_labels(runner: CliRunner, api: respx.MockRouter) -> None:
    """The group column marks the group and names it beside its labels, which follow it."""
    api.get(f"/api/workspaces/{WS}/teams/team-1/labels").respond(json={"labels": [GROUPED, WORKSPACE_LABEL, GROUP]})
    result = invoke(runner, "label", "list", "-t", "eng")
    assert result.exit_code == 0, result.output
    assert "GROUP" in result.stdout
    assert result.stdout.index("lb-area") < result.stdout.index("lb-web")


def test_label_create_makes_a_group_and_a_label_inside_it(runner: CliRunner, api: respx.MockRouter) -> None:
    """--is-group makes a group, and --group names the group a new label goes in."""
    api.get(f"/api/workspaces/{WS}/teams/team-1/labels").respond(json={"labels": [GROUP]})
    created = api.post(f"/api/workspaces/{WS}/teams/team-1/labels").respond(201, json=GROUP)
    assert invoke(runner, "label", "create", "Area", "-t", "eng", "--color", "#123456", "--is-group").exit_code == 0
    assert _json(created) == {"name": "Area", "color": "#123456", "is_group": True}
    assert invoke(runner, "label", "create", "Web", "-t", "eng", "--color", "#123456", "--group", "area").exit_code == 0
    assert _json(created) == {"name": "Web", "color": "#123456", "parent_id": "lb-area"}
    refused = invoke(runner, "label", "create", "Web", "-t", "eng", "--color", "#123456", "--group", "nowhere")
    assert refused.exit_code != 0


def test_label_edit_moves_a_label_in_and_out_of_a_group(runner: CliRunner, api: respx.MockRouter) -> None:
    """--group moves a label in, --no-group takes it out, and a label is found by its path."""
    plain = {**GROUPED, "parent_id": None}
    api.get(f"/api/workspaces/{WS}/teams/team-1/labels").respond(json={"labels": [GROUP, GROUPED]})
    edited = api.patch(f"/api/workspaces/{WS}/teams/team-1/labels/lb-web").respond(json=plain)
    result = invoke(runner, "label", "edit", "Area/Web", "-t", "eng", "--no-group")
    assert result.exit_code == 0, result.output
    assert _json(edited) == {"parent_id": None}
    assert invoke(runner, "label", "edit", "web", "-t", "eng", "--group", "Area").exit_code == 0
    assert _json(edited) == {"parent_id": "lb-area"}
    assert invoke(runner, "label", "edit", "web", "-t", "eng", "--group", "Web").exit_code != 0


def test_triage_list_reads_the_teams_inbox(runner: CliRunner, api: respx.MockRouter) -> None:
    """The inbox is read for the named team and printed as the issue table."""
    route = api.get(f"/api/workspaces/{WS}/issues/triage").respond(json={"issues": [make_issue()]})
    result = invoke(runner, "triage", "list", "-t", "ENG")
    assert result.exit_code == 0, result.output
    assert _query(route)["team_id"] == ["team-1"]
    assert "ENG-12" in result.stdout


def test_triage_accept_resolves_the_status(runner: CliRunner, api: respx.MockRouter) -> None:
    """A status name is sent as its id, and the reply names where it landed."""
    api.get(f"/api/workspaces/{WS}/issues/by-key/ENG-12").respond(json=make_issue())
    route = api.post(f"/api/workspaces/{WS}/issues/is-12/triage/accept").respond(json=make_issue())
    result = invoke(runner, "triage", "accept", "ENG-12", "--status", "Todo")
    assert result.exit_code == 0, result.output
    assert _json(route) == {"status_id": "st-todo"}
    assert "Accepted ENG-12 into Todo" in result.output


def test_triage_accept_sends_a_priority_and_hints_when_none(runner: CliRunner, api: respx.MockRouter) -> None:
    """--priority rides on the accept, and an issue left with no priority gets a hint beside the answer."""
    api.get(f"/api/workspaces/{WS}/issues/by-key/ENG-12").respond(json=make_issue(priority="none"))
    route = api.post(f"/api/workspaces/{WS}/issues/is-12/triage/accept")
    route.side_effect = [
        httpx.Response(200, json=make_issue(priority="low")),
        httpx.Response(200, json=make_issue(priority="none")),
        httpx.Response(200, json=make_issue(priority="none")),
    ]
    ranked = invoke(runner, "triage", "accept", "ENG-12", "--priority", "low")
    assert ranked.exit_code == 0, ranked.output
    assert _json(route) == {"priority": "low"}
    assert "hint:" not in ranked.output
    bare = invoke(runner, "triage", "accept", "ENG-12")
    assert bare.exit_code == 0, bare.output
    assert "hint:" in bare.output and "ENG-12 has no priority" in bare.output
    scripted = invoke(runner, "triage", "accept", "ENG-12", "--json")
    assert scripted.exit_code == 0, scripted.output
    assert json.loads(scripted.stdout)["priority"] == "none"
    assert "hint:" in scripted.stderr


def test_triage_decline_and_duplicate(runner: CliRunner, api: respx.MockRouter) -> None:
    """Decline sends the reason, and duplicate sends the other issue's id."""
    api.get(f"/api/workspaces/{WS}/issues/by-key/ENG-12").respond(json=make_issue())
    api.get(f"/api/workspaces/{WS}/issues/by-key/ENG-3").respond(json=make_issue(id="iss-3", key="ENG-3"))
    declined = api.post(f"/api/workspaces/{WS}/issues/is-12/triage/decline").respond(json=make_issue())
    duplicate = api.post(f"/api/workspaces/{WS}/issues/is-12/triage/duplicate").respond(json=make_issue())
    assert invoke(runner, "triage", "decline", "ENG-12", "-r", "Out of scope").exit_code == 0
    assert _json(declined) == {"reason": "Out of scope"}
    result = invoke(runner, "triage", "duplicate", "ENG-12", "--of", "ENG-3")
    assert result.exit_code == 0, result.output
    assert _json(duplicate) == {"duplicate_of_id": "iss-3"}


def test_triage_snooze_takes_a_duration_or_clear(runner: CliRunner, api: respx.MockRouter) -> None:
    """A duration becomes a moment, --clear sends null, and neither is refused."""
    api.get(f"/api/workspaces/{WS}/issues/by-key/ENG-12").respond(json=make_issue())
    route = api.post(f"/api/workspaces/{WS}/issues/is-12/triage/snooze").respond(json=make_issue())
    assert invoke(runner, "triage", "snooze", "ENG-12", "--for", "2d").exit_code == 0
    assert _json(route)["until"]
    assert invoke(runner, "triage", "snooze", "ENG-12", "--clear").exit_code == 0
    assert _json(route) == {"until": None}
    assert invoke(runner, "triage", "snooze", "ENG-12").exit_code != 0
    assert invoke(runner, "triage", "snooze", "ENG-12", "--for", "soon").exit_code != 0


def test_triage_enable_patches_the_switch(runner: CliRunner, api: respx.MockRouter) -> None:
    """Enable turns the team's triage inbox on."""
    route = api.patch(f"/api/workspaces/{WS}/teams/team-1/triage-settings").respond(
        json={"team_id": "team-1", "enabled": True, "updated_at": None}
    )
    result = invoke(runner, "triage", "enable", "-t", "ENG")
    assert result.exit_code == 0, result.output
    assert _json(route) == {"enabled": True}
    assert "Triage is on for ENG" in result.output


def test_insights_groups_and_draws_bars(runner: CliRunner, api: respx.MockRouter) -> None:
    """Options become the insights params, and each group and segment is a table row."""
    route = api.get(f"/api/workspaces/{WS}/views/insights").respond(
        json={
            "team_ids": ["team-1"],
            "group_by": "assignee",
            "segment_by": "priority",
            "measure": "points",
            "total": 8,
            "issue_count": 3,
            "groups": [
                {
                    "key": "u-ada",
                    "label": "Ada",
                    "value": 5,
                    "issue_count": 2,
                    "segments": [{"key": "high", "label": "High", "value": 5, "issue_count": 2}],
                },
                {"key": None, "label": "No assignee", "value": 3, "issue_count": 1, "segments": []},
            ],
            "truncated": True,
            "row_cap": 2000,
        }
    )
    result = invoke(
        runner, "insights", "-t", "eng", "-g", "assignee", "--segment-by", "priority", "-m", "points", "--open"
    )
    assert result.exit_code == 0, result.output
    query = _query(route)
    assert query["team_id"] == ["team-1"]
    assert query["group_by"] == ["assignee"]
    assert query["segment_by"] == ["priority"]
    assert query["measure"] == ["points"]
    assert query["status_category"] == ["backlog", "unstarted", "started"]
    assert "Ada" in result.stdout
    assert "No assignee" in result.stdout
    assert "High" in result.stdout
    assert "8 points over 3 issues" in result.stdout
    assert "first 2000 issues" in result.stderr


CHANNEL = {
    "channel_id": "ch-1",
    "team_id": "team-1",
    "provider": "slack",
    "label": "#eng",
    "events": ["issue_created", "issue_completed"],
    "enabled": True,
    "url_hint": "hooks.slack.com/…abcd",
    "created_by": "u-1",
    "created_at": "2026-10-07T00:00:00Z",
    "updated_at": "2026-10-07T00:00:00Z",
}


RELEASE = {
    "release_id": "01J0000000000000000000REL1",
    "team_id": "team-1",
    "workspace_id": WS,
    "name": "2026.10.07-1a2b3c4",
    "version": None,
    "source": "api",
    "sha": "1a2b3c4d5e",
    "repository": "acme/app",
    "issue_count": 1,
    "stages": [{"stage_id": "production", "name": "Production", "reached_at": "2026-10-07T00:00:00Z", "source": "api"}],
    "current_stage": {
        "stage_id": "production",
        "name": "Production",
        "reached_at": "2026-10-07T00:00:00Z",
        "source": "api",
    },
    "created_at": "2026-10-07T00:00:00Z",
    "updated_at": "2026-10-07T00:00:00Z",
}

CHANNELS_PATH = f"/api/workspaces/{WS}/teams/team-1/webhooks/channels"


def test_channel_list_shows_the_masked_url_and_never_the_full_one(runner: CliRunner, api: respx.MockRouter) -> None:
    """The table carries the hint, the provider, the events and the state."""
    api.get(CHANNELS_PATH).respond(json=[CHANNEL])
    result = invoke(runner, "channel", "list", "-t", "ENG")
    assert result.exit_code == 0, result.output
    assert "#eng" in result.stdout
    assert "abcd" in result.stdout
    assert "on" in result.stdout


def test_channel_add_reads_the_url_from_stdin(runner: CliRunner, api: respx.MockRouter) -> None:
    """The URL comes from stdin, not an argument, and the events go as given."""
    created = api.post(CHANNELS_PATH).respond(201, json=CHANNEL)
    result = invoke(
        runner,
        "channel",
        "add",
        "-t",
        "ENG",
        "--label",
        "#eng",
        "-e",
        "issue_created",
        "--url-stdin",
        input="https://hooks.slack.com/services/T0/B0/abcd\n",
    )
    assert result.exit_code == 0, result.output
    assert _json(created) == {
        "url": "https://hooks.slack.com/services/T0/B0/abcd",
        "label": "#eng",
        "events": ["issue_created"],
    }


def test_channel_add_refuses_an_unknown_event(runner: CliRunner, api: respx.MockRouter) -> None:
    """A typo in an event name fails before anything is sent."""
    result = invoke(runner, "channel", "add", "-t", "ENG", "-e", "issue_deleted", "--url-stdin", input="x\n")
    assert result.exit_code == 1
    assert "issue_deleted" in result.output


def test_channel_edit_finds_the_channel_by_label(runner: CliRunner, api: respx.MockRouter) -> None:
    """Edit resolves the label to an id and patches only what was asked."""
    api.get(CHANNELS_PATH).respond(json=[CHANNEL])
    patched = api.patch(f"{CHANNELS_PATH}/ch-1").respond(json={**CHANNEL, "enabled": False})
    result = invoke(runner, "channel", "edit", "#ENG", "-t", "ENG", "--off")
    assert result.exit_code == 0, result.output
    assert _json(patched) == {"enabled": False}


def test_channel_test_reports_a_failure_with_exit_1(runner: CliRunner, api: respx.MockRouter) -> None:
    """A test that did not land exits non-zero with the status."""
    api.get(CHANNELS_PATH).respond(json=[CHANNEL])
    api.post(f"{CHANNELS_PATH}/ch-1/test").respond(json={"delivered": False, "status_code": 404, "error": "HTTP 404"})
    result = invoke(runner, "channel", "test", "ch-1", "-t", "ENG")
    assert result.exit_code == 1
    assert "HTTP 404" in result.output


def test_release_list_and_view(runner: CliRunner, api: respx.MockRouter) -> None:
    """Releases list for a team, and a name resolves to the release it means."""
    releases = f"/api/workspaces/{WS}/teams/team-1/releases"
    api.get(releases).respond(json={"releases": [RELEASE]})
    detail = {**RELEASE, "issues": [], "notes": "ENG-1 Fix login", "skipped_issues": []}
    api.get(f"{releases}/{RELEASE['release_id']}").respond(json=detail)
    listed = invoke(runner, "release", "list", "-t", "ENG")
    assert listed.exit_code == 0, listed.output
    assert "Production" in listed.stdout
    assert "1a2b3c4" in listed.stdout
    viewed = invoke(runner, "release", "view", "2026.10.07-1a2b3c4", "-t", "ENG")
    assert viewed.exit_code == 0, viewed.output
    assert "ENG-1 Fix login" in viewed.stdout


def test_release_list_all_asks_for_included_releases(runner: CliRunner, api: respx.MockRouter) -> None:
    """--all asks the server for the releases a promotion carried, which the default listing leaves out."""
    releases = f"/api/workspaces/{WS}/teams/team-1/releases"
    route = api.get(releases).respond(json={"releases": [RELEASE]})
    plain = invoke(runner, "release", "list", "-t", "ENG")
    every = invoke(runner, "release", "list", "-t", "ENG", "--all")
    assert plain.exit_code == 0, plain.output
    assert every.exit_code == 0, every.output
    assert "show_included" not in route.calls[0].request.url.params
    assert route.calls[1].request.url.params["show_included"] == "true"


def test_release_view_names_what_a_promotion_included(runner: CliRunner, api: respx.MockRouter) -> None:
    """A promotion lists the releases it carried by name and pull request."""
    releases = f"/api/workspaces/{WS}/teams/team-1/releases"
    api.get(releases).respond(json={"releases": [RELEASE]})
    child = {
        "release_id": "01J0000000000000000000REL0",
        "name": "Fix login",
        "pr_number": 228,
        "issue_count": 1,
        "created_at": "2026-10-06T00:00:00Z",
    }
    detail = {**RELEASE, "issues": [], "notes": "", "skipped_issues": [], "included_releases": [child]}
    api.get(f"{releases}/{RELEASE['release_id']}").respond(json=detail)
    viewed = invoke(runner, "release", "view", RELEASE["release_id"], "-t", "ENG")
    assert viewed.exit_code == 0, viewed.output
    assert "Included releases" in viewed.stdout
    assert "Fix login" in viewed.stdout
    assert "#228" in viewed.stdout


def test_release_create_sends_the_commit_messages_of_a_range(
    runner: CliRunner, api: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """--git-range reads git log and sends each message for the server to find keys in."""
    calls: list[list[str]] = []

    def fake_run(args: list[str], **_: Any) -> Any:
        """Answer git log with two commits."""
        calls.append(args)
        return type("Done", (), {"stdout": "Fix ENG-1\n\x00Refs ENG-2\n\x00"})()

    monkeypatch.setattr("standupless_cli.main.subprocess.run", fake_run)
    detail = {**RELEASE, "issues": [], "notes": "", "skipped_issues": ["ENG-9"]}
    created = api.post(f"/api/workspaces/{WS}/teams/team-1/releases").respond(201, json=detail)
    result = invoke(
        runner, "release", "create", "-t", "ENG", "--sha", "1a2b3c4d5e", "--git-range", "v1..HEAD", "-i", "eng-9"
    )
    assert result.exit_code == 0, result.output
    assert calls[0][-1] == "v1..HEAD"
    body = _json(created)
    assert body["commit_messages"] == ["Fix ENG-1", "Refs ENG-2"]
    assert body["issues"] == ["ENG-9"]
    assert body["sha"] == "1a2b3c4d5e"
    assert "ENG-9" in result.output


def test_release_pipeline_keeps_stage_ids_when_replacing(runner: CliRunner, api: respx.MockRouter) -> None:
    """Replacing the stages reuses the id of a stage whose name is kept."""
    path = f"/api/workspaces/{WS}/teams/team-1/release-pipeline"
    current = {
        "team_id": "team-1",
        "configured": False,
        "stages": [{"stage_id": "production", "name": "Production", "github_environments": ["production"]}],
    }
    api.get(path).respond(json=current)
    saved = api.put(path).respond(json={**current, "configured": True})
    result = invoke(
        runner, "release", "pipeline", "-t", "ENG", "--stage", "Staging=staging", "--stage", "Production=production"
    )
    assert result.exit_code == 0, result.output
    assert _json(saved)["stages"] == [
        {"name": "Staging", "github_environments": ["staging"]},
        {"name": "Production", "github_environments": ["production"], "stage_id": "production"},
    ]


def test_release_pipeline_sets_a_status_and_publishing_without_replacing_stages(
    runner: CliRunner, api: respx.MockRouter
) -> None:
    """--status and --publish change one stage and write every stage back with its id and settings."""
    path = f"/api/workspaces/{WS}/teams/team-1/release-pipeline"
    current = {
        "team_id": "team-1",
        "configured": True,
        "stages": [
            {"stage_id": "s1", "name": "Staging", "github_environments": ["staging"], "status_id": "st-doing"},
            {"stage_id": "s2", "name": "Production", "github_environments": ["production"]},
        ],
    }
    api.get(path).respond(json=current)
    answer = {
        **current,
        "stages": [
            current["stages"][0],
            {**current["stages"][1], "status_id": "st-done", "publish_github_release": True},
        ],
    }
    saved = api.put(path).respond(json=answer)
    result = invoke(
        runner, "release", "pipeline", "-t", "ENG", "--status", "production=Done", "--publish", "Production"
    )
    assert result.exit_code == 0, result.output
    assert _json(saved)["stages"] == [
        {"stage_id": "s1", "name": "Staging", "github_environments": ["staging"], "status_id": "st-doing"},
        {
            "stage_id": "s2",
            "name": "Production",
            "github_environments": ["production"],
            "status_id": "Done",
            "publish_github_release": True,
        },
    ]
    assert "Done" in result.stdout
    assert "st-done" not in result.stdout


def test_release_pipeline_refuses_a_setting_for_an_unknown_stage(runner: CliRunner, api: respx.MockRouter) -> None:
    """A setting naming no stage fails before anything is written."""
    path = f"/api/workspaces/{WS}/teams/team-1/release-pipeline"
    stage = {"stage_id": "p", "name": "Production", "github_environments": []}
    api.get(path).respond(json={"team_id": "team-1", "configured": False, "stages": [stage]})
    result = invoke(runner, "release", "pipeline", "-t", "ENG", "--publish", "Canary")
    assert result.exit_code != 0
    assert "canary" in result.output.casefold()


def test_release_backfill_follows_the_cursor(runner: CliRunner, api: respx.MockRouter) -> None:
    """Backfill posts batches until the server answers no cursor, sending each cursor back."""
    path = f"/api/workspaces/{WS}/teams/team-1/release-backfill"
    page = {"team_id": "team-1", "environment": "production", "deployments_scanned": 2, "releases_updated": 0}
    route = api.post(path)
    route.side_effect = [
        httpx.Response(200, json={**page, "releases_created": 2, "release_ids": ["r1", "r2"], "next_cursor": "1:9:1"}),
        httpx.Response(200, json={**page, "releases_created": 1, "release_ids": ["r3"], "next_cursor": None}),
    ]
    result = invoke(runner, "release", "backfill", "-t", "ENG", "--batch", "2")
    assert result.exit_code == 0, result.output
    bodies = [json.loads(call.request.content) for call in route.calls]
    assert bodies == [
        {"environment": "production", "limit": 2},
        {"environment": "production", "limit": 2, "cursor": "1:9:1"},
    ]
    assert "Backfilled 3 releases" in result.output


DIGEST = {
    "team_id": "team-1",
    "team_key": "ENG",
    "team_name": "Engineering",
    "date": "2026-10-06",
    "cadence": "daily",
    "timezone": "UTC",
    "send_time": "09:00",
    "window_start": "2026-10-05T09:00:00Z",
    "window_end": "2026-10-06T09:00:00Z",
    "generated_at": "2026-10-06T10:00:00Z",
    "people": [
        {
            "user_id": "u-ada",
            "display_name": "Ada",
            "note": "On the login page today",
            "completed": [
                {
                    "issue_id": "is-12",
                    "key": "ENG-12",
                    "title": "Fix the login page",
                    "status_id": "st-done",
                    "project_name": "Auth",
                }
            ],
        },
        {"user_id": "u-me", "display_name": "Me"},
    ],
}


def test_standup_prints_each_person_grouped_by_project(runner: CliRunner, api: respx.MockRouter) -> None:
    """The digest reads per person with the note, the section and the project, and quiet people are left out."""
    got = api.get(f"/api/workspaces/{WS}/teams/team-1/standup").respond(json=DIGEST)
    result = invoke(runner, "standup", "-t", "ENG", "--date", "2026-10-06", "--weekly")
    assert result.exit_code == 0, result.output
    assert dict(got.calls[0].request.url.params) == {"date": "2026-10-06", "cadence": "weekly"}
    assert "Ada" in result.output and "On the login page today" in result.output
    assert "Completed" in result.output and "Auth" in result.output and "ENG-12" in result.output
    assert "Me\n" not in result.output


def test_standup_needs_a_team(runner: CliRunner, api: respx.MockRouter) -> None:
    """With no subcommand and no team there is nothing to show."""
    result = invoke(runner, "standup")
    assert result.exit_code == 1
    assert "--team" in result.output


def test_standup_note_saves_for_the_next_digest(runner: CliRunner, api: respx.MockRouter) -> None:
    """The note goes up without a date, so the server files it under the next digest."""
    put = api.put(f"/api/workspaces/{WS}/teams/team-1/standup/note").respond(
        json={"team_id": "team-1", "user_id": "u-me", "date": "2026-10-07", "body": "On ENG-12"}
    )
    result = invoke(runner, "standup", "note", "-t", "ENG", "On ENG-12")
    assert result.exit_code == 0, result.output
    assert json.loads(put.calls[0].request.content) == {"body": "On ENG-12"}
    assert "2026-10-07" in result.output


def test_standup_settings_turns_the_weekly_digest_on(runner: CliRunner, api: respx.MockRouter) -> None:
    """Day names become the API's Monday-first index."""
    patched = api.patch(f"/api/workspaces/{WS}/teams/team-1/standup/settings").respond(
        json={
            "team_id": "team-1",
            "cadence": "weekly",
            "send_time": "10:30",
            "timezone": "Europe/Berlin",
            "weekday": 4,
            "next_digest_date": "2026-10-09",
        }
    )
    flags = ["--cadence", "weekly", "--send-time", "10:30", "--timezone", "Europe/Berlin", "--weekday", "friday"]
    result = invoke(runner, "standup", "settings", "-t", "ENG", *flags)
    assert result.exit_code == 0, result.output
    assert json.loads(patched.calls[0].request.content) == {
        "cadence": "weekly",
        "send_time": "10:30",
        "timezone": "Europe/Berlin",
        "weekday": 4,
    }
    assert "every Friday at 10:30 Europe/Berlin" in result.output


def _export(status: str, **extra: Any) -> dict[str, Any]:
    """One workspace export job as the API answers it."""
    return {
        "export_id": "ex-1",
        "workspace_id": WS,
        "status": status,
        "format_version": 1,
        "requested_by": "u-1",
        "emails_masked": False,
        "created_at": "2026-10-07T12:00:00Z",
        "size_bytes": 0,
        "counts": {},
        **extra,
    }


def test_workspace_export_waits_then_downloads(
    runner: CliRunner, api: respx.MockRouter, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    """The command starts an export, polls it until ready, and saves the bundle the link points at."""
    import standupless_cli.main as main

    started = api.post(f"/api/workspaces/{WS}/exports").respond(202, json=_export("queued"))
    api.get(f"/api/workspaces/{WS}/exports/ex-1").mock(
        side_effect=[
            httpx.Response(200, json=_export("running")),
            httpx.Response(200, json=_export("ready", download_url="https://bucket.test/b.zip")),
        ]
    )
    fetched: list[str] = []

    def fake_download(url: str, target: Any) -> int:
        """Record the link and write a stand-in bundle."""
        fetched.append(url)
        target.write(b"PK")
        return 2

    monkeypatch.setattr(main, "download", fake_download)
    monkeypatch.setattr(main.time, "sleep", lambda _seconds: None)
    target = tmp_path / "out.zip"
    result = invoke(runner, "workspace", "export", "--mask-emails", "-o", str(target))
    assert result.exit_code == 0, result.output
    assert _json(started) == {"include_emails": False}
    assert fetched == ["https://bucket.test/b.zip"]
    assert target.read_bytes() == b"PK"


def test_workspace_export_no_wait_prints_the_id(runner: CliRunner, api: respx.MockRouter) -> None:
    """--no-wait starts the export and prints its id for a later --id download."""
    api.post(f"/api/workspaces/{WS}/exports").respond(202, json=_export("queued"))
    result = invoke(runner, "workspace", "export", "--no-wait")
    assert result.exit_code == 0, result.output
    assert result.stdout.strip() == "ex-1"


def test_workspace_export_reports_a_failed_export(
    runner: CliRunner, api: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed export is an error rather than an empty file."""
    import standupless_cli.main as main

    monkeypatch.setattr(main.time, "sleep", lambda _seconds: None)
    api.get(f"/api/workspaces/{WS}/exports/ex-1").respond(json=_export("failed", error="RuntimeError"))
    result = invoke(runner, "workspace", "export", "--id", "ex-1")
    assert result.exit_code == 1
    assert "failed" in result.output


@pytest.mark.parametrize(
    ("value", "resolution", "label"),
    [
        ("2026-11-15", None, "2026-11-15"),
        ("2026-11-15", "day", "2026-11-15"),
        ("2026-11-30", "month", "Nov 2026"),
        ("2027-03-31", "quarter", "Q1 2027"),
        ("2027-12-31", "half", "H2 2027"),
        ("2027-12-31", "year", "2027"),
        (None, "year", ""),
    ],
)
def test_a_planning_date_shows_at_its_resolution(value: str | None, resolution: str | None, label: str) -> None:
    """A coarse target reads as its period, the way the web app shows it."""
    from standupless_cli.main import _date_label

    assert _date_label(value, resolution) == label


def test_workspace_status_sets_your_own_status(runner: CliRunner, api: respx.MockRouter) -> None:
    """The flags become the status body and the answer is echoed back."""
    status = {"emoji": "🌴", "text": "On vacation", "away": True, "until": "2026-11-01T00:00:00Z", "set_at": "x"}
    put = api.put(f"/api/workspaces/{WS}/members/me/status").respond(
        json={"user_id": "u-me", "role": "member", "user_status": status}
    )
    flags = ["--emoji", "🌴", "--away", "--until", "2026-11-01T00:00:00Z"]
    result = invoke(runner, "workspace", "status", "On vacation", *flags)
    assert result.exit_code == 0, result.output
    assert json.loads(put.calls[0].request.content) == {
        "emoji": "🌴",
        "text": "On vacation",
        "away": True,
        "until": "2026-11-01T00:00:00Z",
    }
    assert "On vacation" in result.output


def test_workspace_status_clear_removes_it(runner: CliRunner, api: respx.MockRouter) -> None:
    """--clear calls the delete route."""
    deleted = api.delete(f"/api/workspaces/{WS}/members/me/status").respond(
        json={"user_id": "u-me", "role": "member", "user_status": None}
    )
    result = invoke(runner, "workspace", "status", "--clear")
    assert result.exit_code == 0, result.output
    assert deleted.called
    assert "Cleared" in result.output


def test_workspace_status_needs_text_or_clear(runner: CliRunner, api: respx.MockRouter) -> None:
    """Nothing to set and no --clear is refused before any call."""
    result = invoke(runner, "workspace", "status")
    assert result.exit_code != 0


AGENT = {
    "id": "ag-1",
    "name": "triage-bot",
    "full_name": "Triage Bot",
    "description": "",
    "avatar_url": None,
    "status": "active",
    "joined_at": "2026-12-09T00:00:00Z",
    "created_at": "2026-12-09T00:00:00Z",
}


def test_workspace_agents_create_posts_the_handle(runner: CliRunner, api: respx.MockRouter) -> None:
    """Creating an agent sends its handle, name and description, and names it back."""
    route = api.post(f"/api/workspaces/{WS}/agents").respond(201, json=AGENT)
    result = invoke(runner, "workspace", "agents", "create", "triage-bot", "--full-name", "Triage Bot")
    assert result.exit_code == 0, result.output
    assert _json(route) == {"name": "triage-bot", "full_name": "Triage Bot", "description": ""}
    assert "ag-1" in result.output


def test_workspace_agents_list_shows_each_agent(runner: CliRunner, api: respx.MockRouter) -> None:
    """The list shows each agent's handle and id."""
    api.get(f"/api/workspaces/{WS}/agents").respond(json={"agents": [AGENT]})
    result = invoke(runner, "workspace", "agents", "list")
    assert result.exit_code == 0, result.output
    assert "triage-bot" in result.stdout
    assert "ag-1" in result.stdout


def test_workspace_agents_update_sends_only_what_changed(runner: CliRunner, api: respx.MockRouter) -> None:
    """An update patches only the fields passed, and refuses an empty change before any request."""
    route = api.patch(f"/api/workspaces/{WS}/agents/ag-1").respond(json={**AGENT, "description": "Sorts"})
    result = invoke(runner, "workspace", "agents", "update", "ag-1", "--description", "Sorts")
    assert result.exit_code == 0, result.output
    assert _json(route) == {"description": "Sorts"}

    empty = invoke(runner, "workspace", "agents", "update", "ag-1")
    assert empty.exit_code == 1
    assert route.call_count == 1


def test_workspace_agents_update_sets_and_clears_aliases(runner: CliRunner, api: respx.MockRouter) -> None:
    """Repeated --alias replaces the whole set, --clear-aliases empties it, and both at once is refused."""
    route = api.patch(f"/api/workspaces/{WS}/agents/ag-1").respond(json={**AGENT, "aliases": ["omni"]})
    result = invoke(runner, "workspace", "agents", "update", "ag-1", "--alias", "omni", "--alias", "om")
    assert result.exit_code == 0, result.output
    assert _json(route) == {"aliases": ["omni", "om"]}

    cleared = invoke(runner, "workspace", "agents", "update", "ag-1", "--clear-aliases")
    assert cleared.exit_code == 0, cleared.output
    assert _json(route) == {"aliases": []}

    both = invoke(runner, "workspace", "agents", "update", "ag-1", "--alias", "omni", "--clear-aliases")
    assert both.exit_code == 1
    assert route.call_count == 2


def test_workspace_agents_create_sends_aliases(runner: CliRunner, api: respx.MockRouter) -> None:
    """Creating an agent with --alias sends the aliases beside its handle."""
    route = api.post(f"/api/workspaces/{WS}/agents").respond(201, json=AGENT)
    result = invoke(runner, "workspace", "agents", "create", "omnissiah", "--alias", "omni")
    assert result.exit_code == 0, result.output
    assert _json(route)["aliases"] == ["omni"]


def test_workspace_agents_deactivate_deletes_the_agent(runner: CliRunner, api: respx.MockRouter) -> None:
    """Deactivating calls the agent's DELETE."""
    route = api.delete(f"/api/workspaces/{WS}/agents/ag-1").respond(204)
    result = invoke(runner, "workspace", "agents", "deactivate", "ag-1")
    assert result.exit_code == 0, result.output
    assert route.called


AGENT_KEY = {
    "key_id": "key-1",
    "name": "ci",
    "kind": "agent",
    "prefix": "sl_abc",
    "scopes": ["issues:read", "issues:write"],
    "created_by": "admin-1",
    "created_at": "2026-12-09T00:00:00Z",
}


def test_workspace_agents_key_create_prints_the_secret_once(runner: CliRunner, api: respx.MockRouter) -> None:
    """Minting sends the name, scopes and teams, and prints the secret the response carries."""
    route = api.post(f"/api/workspaces/{WS}/agents/ag-1/api-keys").respond(
        201, json={**AGENT_KEY, "secret": "sl_abc_secret"}
    )
    result = invoke(
        runner,
        "workspace",
        "agents",
        "key-create",
        "ag-1",
        "--name",
        "ci",
        "--scope",
        "issues:read",
        "--scope",
        "issues:write",
        "--team",
        "t-1",
    )
    assert result.exit_code == 0, result.output
    assert _json(route) == {"name": "ci", "scopes": ["issues:read", "issues:write"], "team_ids": ["t-1"]}
    assert "sl_abc_secret" in result.stdout


def test_workspace_agents_key_list_shows_each_key(runner: CliRunner, api: respx.MockRouter) -> None:
    """The listing shows each key's name, id and whether it is revoked."""
    revoked = {**AGENT_KEY, "key_id": "key-2", "revoked_at": "2026-12-09T01:00:00Z"}
    api.get(f"/api/workspaces/{WS}/agents/ag-1/api-keys").respond(json={"api_keys": [AGENT_KEY, revoked]})
    result = invoke(runner, "workspace", "agents", "key-list", "ag-1")
    assert result.exit_code == 0, result.output
    assert "key-1" in result.stdout
    assert "revoked" in result.stdout


def test_workspace_agents_key_revoke_deletes_the_key(runner: CliRunner, api: respx.MockRouter) -> None:
    """Revoking calls the key's DELETE under the agent."""
    route = api.delete(f"/api/workspaces/{WS}/agents/ag-1/api-keys/key-1").respond(204)
    result = invoke(runner, "workspace", "agents", "key-revoke", "ag-1", "key-1")
    assert result.exit_code == 0, result.output
    assert route.called
