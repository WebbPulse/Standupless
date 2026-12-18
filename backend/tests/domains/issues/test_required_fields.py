"""A team's required fields, through the issue routes.

These pin that an issue created outside triage, moved out of triage by a patch
or an accept, or patched to clear a field, is refused with a
`REQUIRED_FIELDS_MISSING` 422 naming every missing field; that issues in triage
and closes out of it are exempt; and that a bulk patch mixing complete and
incomplete issues writes none of them and names every incomplete one.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.common.db.dynamo.team_config import Label, default_triage_settings, label_key, new_config_id
from tests.domains.helpers import OWNER, add_team_member, sign_in
from tests.domains.issues.conftest import TEAM, WORKSPACE, create_issue

BASE = f"/api/workspaces/{WORKSPACE}/issues"

RULE = ["project", "labels", "estimate", "priority"]


def _label(repositories: Any) -> str:
    """Seed one label on `TEAM` and answer its id.

    Args:
        repositories: The mocked repositories.

    Returns:
        The new label's id.
    """
    label_id = new_config_id()
    repositories.team_config.create_label(
        Label(
            workspace_id=WORKSPACE,
            config_key=label_key(TEAM, label_id),
            team_id=TEAM,
            label_id=label_id,
            name="Bug",
            color="#00ff00",
        )
    )
    return label_id


def _project(repositories: Any) -> str:
    """Seed one project on `TEAM` and answer its id.

    Args:
        repositories: The mocked repositories.

    Returns:
        The new project's id.
    """
    from app.common.db.dynamo.planning import Project, project_key

    project = Project(workspace_id=WORKSPACE, planning_key="", team_ids=[TEAM], name="Launch", created_by=OWNER)
    project.planning_key = project_key(project.project_id)
    repositories.planning.create_project(project)
    return project.project_id


@pytest.fixture
def complete(repositories: Any, workspace: str) -> "dict[str, Any]":
    """`TEAM` requiring a project, labels, an estimate and a priority, with triage on.

    Args:
        repositories: The mocked repositories.
        workspace: The seeded workspace.

    Returns:
        A full set of field values that meets the rule.
    """
    add_team_member(repositories, workspace, TEAM, OWNER, "admin")
    repositories.teams.update(WORKSPACE, TEAM, required_fields=RULE, estimate_scale="tshirt")
    repositories.team_config.put_triage_settings(
        default_triage_settings(WORKSPACE, TEAM).model_copy(update={"enabled": True})
    )
    return {
        "project_id": _project(repositories),
        "label_ids": [_label(repositories)],
        "estimate": "M",
        "priority": "high",
    }


def _detail(response: Any) -> "dict[str, Any]":
    """The error envelope a refusal answered, its details lifted beside its message.

    Args:
        response: The route's response.

    Returns:
        The envelope's code and message with `missing_fields` and `issues`.
    """
    body = response.json()
    return {"error_code": body["error_code"], "message": body["message"], **body["details"]}


def test_create_outside_triage_names_every_missing_field(
    client: TestClient, complete: "dict[str, Any]", statuses: "dict[str, Any]"
) -> None:
    """A create naming a real status without the fields is refused, and nothing is filed."""
    sign_in(client, OWNER)
    backlog = statuses["backlog"].status_id

    refused = client.post(
        BASE, json={"team_id": TEAM, "title": "Bare", "status_id": backlog, "label_ids": complete["label_ids"]}
    )
    filed = client.post(BASE, json={"team_id": TEAM, "title": "Full", "status_id": backlog, **complete})

    assert refused.status_code == 422
    detail = _detail(refused)
    assert detail["error_code"] == "REQUIRED_FIELDS_MISSING"
    assert detail["missing_fields"] == ["project", "estimate", "priority"]
    assert "project_id, estimate, priority" in detail["message"]
    assert "The new issue" in detail["message"]
    assert filed.status_code == 201, filed.text
    assert filed.json()["key"] == "ABC-1"


def test_an_issue_filed_into_triage_is_exempt(client: TestClient, complete: "dict[str, Any]") -> None:
    """Intake keeps working: a bare issue waits in triage."""
    sign_in(client, OWNER)

    filed = create_issue(client, WORKSPACE, title="Bare")

    assert filed["in_triage"] is True


def test_accept_is_refused_until_the_fields_are_set_and_takes_them_in_one_request(
    client: TestClient, complete: "dict[str, Any]"
) -> None:
    """A bare accept names what is missing; an accept carrying every field goes through."""
    sign_in(client, OWNER)
    waiting = create_issue(client, WORKSPACE, title="Bare")

    refused = client.post(f"{BASE}/{waiting['id']}/triage/accept", json={})
    accepted = client.post(f"{BASE}/{waiting['id']}/triage/accept", json=complete)

    assert refused.status_code == 422
    assert _detail(refused)["issues"] == [
        {"issue_id": waiting["id"], "key": waiting["key"], "missing_fields": RULE},
    ]
    assert f"{waiting['key']} needs project_id, label_ids, estimate, priority" in _detail(refused)["message"]
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["in_triage"] is False
    assert accepted.json()["project_id"] == complete["project_id"]
    assert accepted.json()["label_ids"] == complete["label_ids"]
    assert accepted.json()["estimate"] == "M"


def test_decline_needs_nothing(client: TestClient, complete: "dict[str, Any]") -> None:
    """Closing an issue out of triage is not accepting it."""
    sign_in(client, OWNER)
    waiting = create_issue(client, WORKSPACE, title="Bare")

    assert client.post(f"{BASE}/{waiting['id']}/triage/decline", json={}).status_code == 200


def test_a_status_patch_out_of_triage_is_held_to_the_rule(
    client: TestClient, complete: "dict[str, Any]", statuses: "dict[str, Any]"
) -> None:
    """A patch that would accept needs every field, in the same patch or before."""
    sign_in(client, OWNER)
    waiting = create_issue(client, WORKSPACE, title="Bare")
    started = statuses["started"].status_id

    refused = client.patch(f"{BASE}/{waiting['id']}", json={"status_id": started, "priority": "low"})
    filled_in_triage = client.patch(f"{BASE}/{waiting['id']}", json={k: v for k, v in complete.items()})
    moved = client.patch(f"{BASE}/{waiting['id']}", json={"status_id": started})

    assert refused.status_code == 422
    assert _detail(refused)["missing_fields"] == ["project", "labels", "estimate"]
    assert filled_in_triage.status_code == 200, filled_in_triage.text
    assert filled_in_triage.json()["in_triage"] is True
    assert moved.status_code == 200, moved.text
    assert moved.json()["in_triage"] is False


def test_clearing_a_required_field_outside_triage_is_refused(
    client: TestClient, complete: "dict[str, Any]", statuses: "dict[str, Any]"
) -> None:
    """Emptying the project or labels is refused; other edits go through."""
    sign_in(client, OWNER)
    placed = create_issue(client, WORKSPACE, title="Full", status_id=statuses["backlog"].status_id, **complete)

    cleared = client.patch(f"{BASE}/{placed['id']}", json={"project_id": None, "label_ids": []})
    renamed = client.patch(f"{BASE}/{placed['id']}", json={"title": "Renamed", "priority": "low"})

    assert cleared.status_code == 422
    assert _detail(cleared)["missing_fields"] == ["project", "labels"]
    assert "cannot clear project_id, label_ids" in _detail(cleared)["message"]
    assert renamed.status_code == 200, renamed.text


def test_an_issue_from_before_the_rule_still_takes_unrelated_edits(
    client: TestClient, repositories: Any, workspace: str, statuses: "dict[str, Any]"
) -> None:
    """Turning the rule on later never locks an incomplete issue; only clearing a field it has is refused."""
    add_team_member(repositories, workspace, TEAM, OWNER, "admin")
    sign_in(client, OWNER)
    legacy = create_issue(client, WORKSPACE, title="Legacy", priority="low")
    repositories.teams.update(WORKSPACE, TEAM, required_fields=["project", "priority"])

    renamed = client.patch(f"{BASE}/{legacy['id']}", json={"title": "Still editable", "assignee_id": OWNER})
    unprioritised = client.patch(f"{BASE}/{legacy['id']}", json={"priority": "none"})

    assert renamed.status_code == 200, renamed.text
    assert unprioritised.status_code == 422
    assert _detail(unprioritised)["missing_fields"] == ["priority"]


def test_an_estimate_is_not_required_while_the_scale_is_off(
    client: TestClient, repositories: Any, workspace: str, statuses: "dict[str, Any]"
) -> None:
    """A team without an estimate scale could never meet the estimate rule, so it is skipped."""
    add_team_member(repositories, workspace, TEAM, OWNER, "admin")
    repositories.teams.update(WORKSPACE, TEAM, required_fields=["estimate", "priority"], estimate_scale="off")
    sign_in(client, OWNER)

    filed = client.post(
        BASE, json={"team_id": TEAM, "title": "No scale", "status_id": statuses["backlog"].status_id, "priority": "low"}
    )

    assert filed.status_code == 201, filed.text


def test_a_bulk_patch_mixing_complete_and_incomplete_issues_writes_none(
    client: TestClient, repositories: Any, complete: "dict[str, Any]", statuses: "dict[str, Any]"
) -> None:
    """Every incomplete issue is named in one refusal, and the complete one is left untouched too."""
    sign_in(client, OWNER)
    ready = create_issue(client, WORKSPACE, title="Ready", **complete)
    bare = create_issue(client, WORKSPACE, title="Bare")
    partial = create_issue(client, WORKSPACE, title="Partial", priority="high", estimate="S")
    started = statuses["started"].status_id

    refused = client.patch(
        BASE, json={"issue_ids": [ready["id"], bare["id"], partial["id"]], "patch": {"status_id": started}}
    )
    untouched = repositories.issues.get(WORKSPACE, ready["id"])
    allowed = client.patch(BASE, json={"issue_ids": [ready["id"]], "patch": {"status_id": started}})

    assert refused.status_code == 422
    detail = _detail(refused)
    assert detail["error_code"] == "REQUIRED_FIELDS_MISSING"
    assert detail["issues"] == [
        {"issue_id": bare["id"], "key": bare["key"], "missing_fields": RULE},
        {"issue_id": partial["id"], "key": partial["key"], "missing_fields": ["project", "labels"]},
    ]
    assert detail["missing_fields"] == RULE
    assert ready["key"] not in detail["message"]
    assert f"{partial['key']} needs project_id, label_ids" in detail["message"]
    assert untouched is not None and untouched.in_triage is True
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["issues"][0]["in_triage"] is False


def test_a_bulk_patch_clearing_a_required_field_is_refused(
    client: TestClient, complete: "dict[str, Any]", statuses: "dict[str, Any]"
) -> None:
    """Removing the only label from issues outside triage names each one."""
    sign_in(client, OWNER)
    backlog = statuses["backlog"].status_id
    first = create_issue(client, WORKSPACE, title="First", status_id=backlog, **complete)
    second = create_issue(client, WORKSPACE, title="Second", status_id=backlog, **complete)

    refused = client.patch(
        BASE,
        json={"issue_ids": [first["id"], second["id"]], "patch": {"remove_label_ids": complete["label_ids"]}},
    )

    assert refused.status_code == 422
    assert [entry["key"] for entry in _detail(refused)["issues"]] == [first["key"], second["key"]]
    assert "cannot clear label_ids" in _detail(refused)["message"]


def test_a_team_without_required_fields_is_unaffected(
    client: TestClient, repositories: Any, workspace: str, statuses: "dict[str, Any]"
) -> None:
    """The default is no rule at all."""
    sign_in(client, OWNER)

    filed = create_issue(client, WORKSPACE, title="Bare", status_id=statuses["backlog"].status_id)

    assert filed["in_triage"] is False
