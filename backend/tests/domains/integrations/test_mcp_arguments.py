"""The argument check every MCP tool call passes: strict names, synonyms and issue keys.

A well-known synonym for exactly one declared argument is accepted as that
argument. Any other unknown argument is refused with the declared one it most
likely meant, a missing one is named, every problem in a call comes back in one
answer, and any tool that takes an issue id takes the issue's key as well.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.common.db.dynamo.issues import Issue
from app.domains.integrations.mcp.arguments import check_arguments, suggestion
from app.domains.integrations.mcp.tools import TOOLS, TOOLS_BY_NAME
from app.domains.integrations.mcp.transport import ToolError
from tests.domains.helpers import MEMBER
from tests.domains.integrations.conftest import TEAM, WORKSPACE, seed_issue
from tests.domains.integrations.test_mcp import call, tool
from tests.domains.integrations.test_mcp_tools import answer, mint_for, refusal

WRITE = ("issues:write", "issues:read", "comments:write")


@pytest.mark.parametrize(
    ("tool_name", "wrong", "meant"),
    [
        ("create_issue", "description", "body"),
        ("create_issue", "status", "status_id"),
        ("create_issue_relation", "relation_type", "type"),
        ("create_issue_relation", "related_issue_key", "target_issue_key"),
        ("update_issue", "assignee", "assignee_id"),
        ("update_issue", "titel", "title"),
    ],
)
def test_an_unknown_argument_suggests_the_declared_one(tool_name: str, wrong: str, meant: str) -> None:
    """The suggestion is the argument an agent most likely meant, and only a declared one."""
    assert suggestion(wrong, TOOLS_BY_NAME[tool_name].schema["properties"]) == meant


def test_an_unrelated_argument_suggests_nothing() -> None:
    """A name nothing resembles is refused without a misleading guess."""
    assert suggestion("frobnicate", TOOLS_BY_NAME["create_issue"].schema["properties"]) is None


def test_create_issue_refuses_a_misspelt_argument_and_writes_nothing(
    client: TestClient, repositories: Any, workspace: str
) -> None:
    """A spelling guess is only a hint: the call is refused and nothing is created."""
    secret = mint_for(repositories, MEMBER, WRITE)

    text = refusal(tool(client, secret, "create_issue", {"team_id": TEAM, "title": "Hi", "boddy": "Lost"}))

    assert "unknown argument boddy (did you mean body?)" in text
    assert repositories.issues.list_for_team(WORKSPACE, TEAM, limit=50).items == []


def test_every_problem_is_reported_in_one_answer(client: TestClient, repositories: Any, issue: Issue) -> None:
    """The calls SUP-49 needed become one refusal naming every fix."""
    secret = mint_for(repositories, MEMBER, WRITE)

    text = refusal(
        tool(
            client,
            secret,
            "create_issue_relation",
            {"isue_key": "ABC-1", "target_isue_key": "ABC-2", "link_type": "blocks"},
        )
    )

    assert "unknown argument isue_key (did you mean issue_key?)" in text
    assert "unknown argument target_isue_key (did you mean target_issue_key?)" in text
    assert "unknown argument link_type (did you mean type?)" in text
    assert "name either issue_id or issue_key" in text
    assert "name either target_issue_id or target_issue_key" in text
    assert "missing required argument type" in text


def test_create_issue_takes_description_as_the_body(client: TestClient, repositories: Any, workspace: str) -> None:
    """`description` is accepted as `body`, rather than refused with a hint naming it."""
    secret = mint_for(repositories, MEMBER, WRITE)

    created = answer(tool(client, secret, "create_issue", {"team_key": "ABC", "title": "Hi", "description": "Kept"}))

    stored = repositories.issues.get(WORKSPACE, created["issue_id"])
    assert stored.team_id == TEAM
    assert stored.body == "Kept"


def test_create_issue_relation_takes_related_and_relation_type(
    client: TestClient, repositories: Any, issue: Issue
) -> None:
    """The names agents carry over from other trackers create the relation the canonical call would."""
    target = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS7", "ABC", 2)
    third = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS8", "ABC", 3)
    secret = mint_for(repositories, MEMBER, WRITE)

    by_id = answer(
        tool(
            client,
            secret,
            "create_issue_relation",
            {"issue_id": "ABC-1", "related_issue_id": target.issue_id, "type": "blocks"},
        )
    )
    by_key = answer(
        tool(
            client,
            secret,
            "create_issue_relation",
            {"issue_key": "ABC-1", "related_issue_key": "ABC-3", "relation_type": "relates_to"},
        )
    )

    assert by_id["issue_id"] == issue.issue_id
    assert by_id["target_issue_key"] == "ABC-2"
    assert by_key["target_issue_id"] == third.issue_id
    assert by_key["type"] == "relates_to"


@pytest.mark.parametrize("name", ["id", "identifier"])
def test_get_issue_takes_id_and_identifier(client: TestClient, repositories: Any, issue: Issue, name: str) -> None:
    """`id` and `identifier` read the issue as `issue_id` does, by id or by key."""
    secret = mint_for(repositories, MEMBER, WRITE)

    by_id = answer(tool(client, secret, "get_issue", {name: issue.issue_id}))
    by_key = answer(tool(client, secret, "get_issue", {name: "ABC-1"}))

    assert by_id["issue_id"] == issue.issue_id
    assert by_key["issue_id"] == issue.issue_id


@pytest.mark.parametrize("digits", ["1" * 10, "1" * 39, "1" * 4301, "01"])
def test_a_key_with_an_impossible_number_is_refused(
    client: TestClient, repositories: Any, issue: Issue, digits: str
) -> None:
    """A number no issue could have is answered as a malformed key rather than an internal error."""
    secret = mint_for(repositories, MEMBER, WRITE)

    text = refusal(tool(client, secret, "get_issue", {"issue_key": f"ABC-{digits}"}))

    assert "An issue key looks like ABC-123" in text


@pytest.mark.parametrize("name", ["team", "team_key"])
def test_list_tools_take_team_and_team_key(client: TestClient, repositories: Any, issue: Issue, name: str) -> None:
    """`team` and `team_key` name the team on list_issues and list_triage_issues."""
    secret = mint_for(repositories, MEMBER, WRITE)

    listed = answer(tool(client, secret, "list_issues", {name: "ABC"}))
    triage = answer(tool(client, secret, "list_triage_issues", {name: "ABC"}))

    assert [row["issue_id"] for row in listed["issues"]] == [issue.issue_id]
    assert "issues" in triage


def test_list_issues_takes_status_as_the_status_filter(client: TestClient, repositories: Any, issue: Issue) -> None:
    """`status` filters by a status name exactly as `status_id` does."""
    first = repositories.team_config.list_statuses(WORKSPACE, TEAM)[0]
    other = next(
        row for row in repositories.team_config.list_statuses(WORKSPACE, TEAM) if row.status_id != first.status_id
    )
    secret = mint_for(repositories, MEMBER, WRITE)

    held = answer(tool(client, secret, "list_issues", {"team_id": TEAM, "status": first.name}))
    empty = answer(tool(client, secret, "list_issues", {"team_id": TEAM, "status": other.name}))

    assert [row["issue_id"] for row in held["issues"]] == [issue.issue_id]
    assert empty["issues"] == []


def test_a_synonym_beside_its_canonical_argument_is_refused(
    client: TestClient, repositories: Any, workspace: str
) -> None:
    """Two values for one argument could disagree, so the call is refused once, naming both."""
    secret = mint_for(repositories, MEMBER, WRITE)

    text = refusal(
        tool(client, secret, "create_issue", {"team_id": TEAM, "title": "Hi", "body": "A", "description": "B"})
    )

    assert "name either description or body, not both" in text
    assert "unknown argument" not in text
    assert repositories.issues.list_for_team(WORKSPACE, TEAM, limit=50).items == []


def test_two_synonyms_for_one_argument_are_refused() -> None:
    """`team` and `team_key` together could name two teams, so neither is taken."""
    schema = TOOLS_BY_NAME["list_issues"].schema

    with pytest.raises(ToolError, match="name only one of team, team_key, which all mean team_id"):
        check_arguments("list_issues", schema, {"team": "ABC", "team_key": "XYZ"})


def test_the_check_folds_a_synonym_into_its_argument() -> None:
    """A handler reads only the canonical name, and a key reached by synonym still folds into the id."""
    schema = TOOLS_BY_NAME["create_issue_relation"].schema

    folded = check_arguments(
        "create_issue_relation",
        schema,
        {"identifier": "ABC-1", "related_issue_key": "ABC-2", "relation_type": "blocks"},
    )

    assert folded == {"issue_id": "ABC-1", "target_issue_id": "ABC-2", "type": "blocks"}


def test_a_synonym_of_a_key_beside_the_id_is_refused() -> None:
    """`related_issue_key` with `target_issue_id` names the other issue twice."""
    schema = TOOLS_BY_NAME["create_issue_relation"].schema

    with pytest.raises(ToolError, match="name either target_issue_id or target_issue_key, not both"):
        check_arguments(
            "create_issue_relation",
            schema,
            {"issue_id": "ABC-1", "target_issue_id": "ABC-3", "related_issue_key": "ABC-2", "type": "blocks"},
        )


@pytest.mark.parametrize(
    ("tool_name", "name"),
    [
        ("create_issue", "titel"),
        ("create_issue", "labels_list"),
        ("create_issue_relation", "link_type"),
    ],
)
def test_a_guess_that_is_not_a_known_synonym_is_still_refused(tool_name: str, name: str) -> None:
    """A spelling match, a tail match or a stem that fits two arguments is a hint, never accepted."""
    schema = TOOLS_BY_NAME[tool_name].schema

    with pytest.raises(ToolError, match=f"unknown argument {name}"):
        check_arguments(tool_name, schema, {"team_id": TEAM, name: "x"})


def test_create_issue_relation_takes_issue_keys(client: TestClient, repositories: Any, issue: Issue) -> None:
    """Both ends of a relation can be named by key alone."""
    seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS7", "ABC", 2)
    secret = mint_for(repositories, MEMBER, WRITE)

    created = answer(
        tool(
            client,
            secret,
            "create_issue_relation",
            {"issue_key": "ABC-1", "type": "blocks", "target_issue_key": "ABC-2"},
        )
    )

    assert created["issue_id"] == issue.issue_id
    assert created["target_issue_key"] == "ABC-2"


def test_update_issue_and_add_comment_take_issue_key(client: TestClient, repositories: Any, issue: Issue) -> None:
    """The tools that act on one issue accept its key as get_issue does."""
    secret = mint_for(repositories, MEMBER, WRITE)

    updated = answer(tool(client, secret, "update_issue", {"issue_key": "ABC-1", "title": "Renamed"}))
    comment = answer(tool(client, secret, "add_comment", {"issue_key": "ABC-1", "body": "Noted"}))

    assert updated["title"] == "Renamed"
    assert comment["issue_id"] == issue.issue_id


def test_naming_neither_names_both(client: TestClient, repositories: Any, issue: Issue) -> None:
    """With no issue named, the refusal says either argument would do."""
    secret = mint_for(repositories, MEMBER, WRITE)

    text = refusal(tool(client, secret, "add_comment", {"body": "Noted"}))

    assert "name either issue_id or issue_key" in text


def test_naming_both_is_refused(client: TestClient, repositories: Any, issue: Issue) -> None:
    """An id and a key together could disagree, so the call names one."""
    secret = mint_for(repositories, MEMBER, WRITE)

    text = refusal(tool(client, secret, "get_issue", {"issue_id": issue.issue_id, "issue_key": "ABC-1"}))

    assert "name either issue_id or issue_key, not both" in text


def test_every_tool_on_one_issue_takes_its_key() -> None:
    """Any tool whose schema takes an issue id takes the key beside it, in the advertised schema too."""
    for row in TOOLS:
        properties = row.schema["properties"]
        advertised = row.descriptor()["inputSchema"]
        for name, alternative in (("issue_id", "issue_key"), ("target_issue_id", "target_issue_key")):
            if name in properties:
                assert alternative in advertised["properties"], row.name
                assert name not in advertised.get("required", ()), row.name
        assert advertised["additionalProperties"] is False, row.name


def test_the_check_folds_a_key_into_the_id() -> None:
    """A handler reads only the canonical name, whichever spelling the caller used."""
    schema = TOOLS_BY_NAME["archive_issue"].schema

    assert check_arguments("archive_issue", schema, {"issue_key": "ABC-1"}) == {"issue_id": "ABC-1"}
    with pytest.raises(ToolError, match="It takes: issue_id, issue_key"):
        check_arguments("archive_issue", schema, {})


def test_tools_list_advertises_the_key_alternative(client: TestClient, repositories: Any, workspace: str) -> None:
    """The wire schema of update_issue offers issue_key and does not demand issue_id."""
    secret = mint_for(repositories, MEMBER, WRITE)

    body = call(client, secret, "tools/list").json()
    schema = next(row for row in body["result"]["tools"] if row["name"] == "update_issue")["inputSchema"]

    assert "issue_key" in schema["properties"]
    assert "issue_id" not in schema.get("required", ())
