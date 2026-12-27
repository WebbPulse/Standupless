"""Project, initiative and project update counts follow a bulk move between projects (STUP-1027).

A bulk move writes many issues at once, and the sparse project index the recount
reads lags behind them. The index here is pinned to its state from before the
move, which is the worst lag the stream can deliver, and the whole move arrives as
one batch through the consumer route the way the event source mapping posts it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.db.dynamo.issues import Issue, IssueRepository
from app.domains.planning.consumers.rollup import build_router, handle_batch, handle_record
from scripts.recount_planning_rollups import run
from tests.domains.helpers import MEMBER, sign_in
from tests.domains.planning.conftest import OTHER_TEAM, TEAM, WORKSPACE, seed_issue, seed_project

MOVED = 6
"""How many issues each bulk move carries."""


def _statuses(repositories: Any, team_id: str) -> dict[str, str]:
    """One team's statuses, keyed by category."""
    return {row.category: row.status_id for row in repositories.team_config.list_statuses(WORKSPACE, team_id)}


def _image(repositories: Any, issue_id: str) -> dict[str, Any]:
    """The stream image of one stored issue, carrying what the project recount reads."""
    issue = repositories.issues.get(WORKSPACE, issue_id)
    assert issue is not None
    attributes = {
        "workspace_id": WORKSPACE,
        "issue_id": issue.issue_id,
        "team_id": issue.team_id,
        "status_id": issue.status_id,
        "project_id": issue.project_id or "",
        "project_milestone_id": issue.project_milestone_id or "",
        "archived_at": issue.archived_at.isoformat() if issue.archived_at is not None else "",
        "estimate": issue.estimate or "",
    }
    return {name: {"S": value} for name, value in attributes.items() if value}


def _record(sequence: int, new: dict[str, Any], old: dict[str, Any]) -> dict[str, Any]:
    """One MODIFY stream record shaped the way Lambda delivers it."""
    return {
        "eventName": "MODIFY",
        "eventID": f"event-{sequence}",
        "dynamodb": {"SequenceNumber": str(sequence), "NewImage": new, "OldImage": old},
    }


def _counts(repositories: Any, project_id: str) -> dict[str, int]:
    """The issue buckets currently stored on one project."""
    project = repositories.planning.get_project(WORKSPACE, project_id)
    assert project is not None
    return project.counts.model_dump()


def _pin_index(repositories: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """Freeze the sparse project index at what it holds now, so later writes never reach it.

    Patched on the class, because the consumer's narrowed bundle builds its own
    read-only issues repository rather than reusing the fixture's instance.
    """
    real: Callable[..., list[Issue]] = repositories.issues.iter_for_project
    frozen: dict[tuple[str, str, str], list[Issue]] = {}
    for team_id in (TEAM, OTHER_TEAM):
        for project in repositories.planning.list_projects(WORKSPACE):
            frozen[(WORKSPACE, team_id, project.project_id)] = real(WORKSPACE, team_id, project.project_id)

    def lagging(_self: IssueRepository, workspace_id: str, team_id: str, project_id: str, **_: Any) -> list[Issue]:
        """The index as it stood before the move."""
        return list(frozen.get((workspace_id, team_id, project_id), []))

    monkeypatch.setattr(IssueRepository, "iter_for_project", lagging)


def _bulk_move(
    issues_client: TestClient, repositories: Any, workspace: str, issue_ids: Sequence[str], project_id: str
) -> list[dict[str, Any]]:
    """Move the issues with one bulk patch, answering the stream records it produced in order."""
    before = {issue_id: _image(repositories, issue_id) for issue_id in issue_ids}
    response = issues_client.patch(
        f"/api/workspaces/{workspace}/issues",
        json={"issue_ids": list(issue_ids), "patch": {"project_id": project_id}},
    )
    assert response.status_code == 200, response.text
    return [
        _record(sequence, _image(repositories, issue_id), before[issue_id])
        for sequence, issue_id in enumerate(issue_ids, start=1)
    ]


def _consume(repositories: Any, records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Post one batch through the consumer route, answering its failure envelope."""
    app = FastAPI()
    app.include_router(build_router(repositories))
    with TestClient(app) as consumer:
        response = consumer.post("/events", json={"Records": list(records)})
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


@pytest.fixture
def split(
    client: TestClient, issues_client: TestClient, repositories: Any, workspace: str
) -> Iterator[tuple[str, str, list[str]]]:
    """An old project holding `MOVED` counted issues and an empty new one, as (old, new, issue ids)."""
    sign_in(client, MEMBER)
    sign_in(issues_client, MEMBER)
    old = seed_project(client, workspace, name="Oversized")["project_id"]
    new = seed_project(client, workspace, name="Split off")["project_id"]
    todo = _statuses(repositories, TEAM)["unstarted"]
    issue_ids = [
        seed_issue(issues_client, workspace, project_id=old, status_id=todo, title=f"Issue {index}")["id"]
        for index in range(MOVED)
    ]
    handle_record(
        repositories,
        {"eventName": "INSERT", "eventID": "seed", "dynamodb": {"NewImage": _image(repositories, issue_ids[0])}},
    )
    assert _counts(repositories, old)["todo"] == MOVED
    yield old, new, issue_ids


def test_a_bulk_move_empties_the_old_project_and_fills_the_new_one(
    issues_client: TestClient,
    repositories: Any,
    workspace: str,
    split: tuple[str, str, list[str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With the index lagging the whole move, both projects still count what the batch left."""
    old, new, issue_ids = split
    _pin_index(repositories, monkeypatch)

    records = _bulk_move(issues_client, repositories, workspace, issue_ids, new)
    envelope = _consume(repositories, records)

    assert envelope["batchItemFailures"] == []
    assert _counts(repositories, old) == {"todo": 0, "in_progress": 0, "done": 0, "cancelled": 0}
    assert _counts(repositories, new) == {"todo": MOVED, "in_progress": 0, "done": 0, "cancelled": 0}


def test_an_index_row_left_from_an_earlier_batch_is_dropped(
    issues_client: TestClient,
    repositories: Any,
    workspace: str,
    split: tuple[str, str, list[str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An issue the index still lists under the old project is re-read from the table and not counted there."""
    old, new, issue_ids = split
    _pin_index(repositories, monkeypatch)

    records = _bulk_move(issues_client, repositories, workspace, issue_ids, new)
    _consume(repositories, records[-1:])

    assert _counts(repositories, old)["todo"] == 0


def test_the_initiative_follows_the_move(
    client: TestClient,
    issues_client: TestClient,
    repositories: Any,
    workspace: str,
    split: tuple[str, str, list[str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An initiative holding the new project rolls up its issues once the batch is consumed."""
    _, new, issue_ids = split
    base = f"/api/workspaces/{workspace}/initiatives"
    created = client.post(base, json={"name": "Split work"})
    assert created.status_code == 201, created.text
    initiative_id = created.json()["initiative_id"]
    assert client.put(f"{base}/{initiative_id}/projects/{new}").status_code == 200
    _pin_index(repositories, monkeypatch)

    _consume(repositories, _bulk_move(issues_client, repositories, workspace, issue_ids, new))

    initiative = client.get(f"{base}/{initiative_id}").json()
    assert initiative["counts"]["todo"] == MOVED


def test_a_project_update_counts_issues_of_another_team(
    client: TestClient,
    issues_client: TestClient,
    repositories: Any,
    workspace: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A project whose issues all belong to another team reports them in its update (STUP-1042)."""
    sign_in(client, MEMBER)
    sign_in(issues_client, MEMBER)
    project_id = seed_project(client, workspace, name="Shared stack", team_ids=[TEAM, OTHER_TEAM])["project_id"]
    statuses = _statuses(repositories, OTHER_TEAM)
    issue_ids = [
        seed_issue(issues_client, workspace, team_id=OTHER_TEAM, status_id=status_id)["id"]
        for status_id in (statuses["completed"], statuses["unstarted"], statuses["unstarted"])
    ]
    _pin_index(repositories, monkeypatch)

    _consume(repositories, _bulk_move(issues_client, repositories, workspace, issue_ids, project_id))
    response = client.post(
        f"/api/workspaces/{workspace}/projects/{project_id}/updates", json={"body": "Weekly", "health": "on_track"}
    )

    assert response.status_code == 201, response.text
    snapshot = response.json()["snapshot"]
    assert (snapshot["completed"], snapshot["total"]) == (1, 3)


def test_a_failed_recount_retries_only_the_records_that_touched_it(
    issues_client: TestClient,
    repositories: Any,
    workspace: str,
    split: tuple[str, str, list[str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every record that touched a project whose recount raised is named for retry, and the rest are not."""
    old, new, issue_ids = split
    records = _bulk_move(issues_client, repositories, workspace, issue_ids, new)
    untouched = {"eventName": "MODIFY", "eventID": "other", "dynamodb": {"SequenceNumber": "99"}}
    real = repositories.planning.set_counts

    def refuse_new(workspace_id: str, planning_key: str, *args: Any, **kwargs: Any) -> Any:
        """Fail every write to the new project's row."""
        if planning_key.endswith(new):
            raise RuntimeError("dynamo is unhappy")
        return real(workspace_id, planning_key, *args, **kwargs)

    monkeypatch.setattr(repositories.planning, "set_counts", refuse_new)

    envelope = handle_batch(repositories, {"Records": [*records, untouched]})

    assert [item["itemIdentifier"] for item in envelope["batchItemFailures"]] == [
        str(sequence) for sequence in range(1, MOVED + 1)
    ]
    assert _counts(repositories, old)["todo"] == 0


def test_the_recount_script_repairs_named_projects_only(
    issues_client: TestClient,
    repositories: Any,
    workspace: str,
    split: tuple[str, str, list[str]],
) -> None:
    """`--project` recounts only the named projects, and a rerun writes nothing."""
    old, new, issue_ids = split
    response = issues_client.patch(
        f"/api/workspaces/{workspace}/issues", json={"issue_ids": issue_ids, "patch": {"project_id": new}}
    )
    assert response.status_code == 200, response.text

    tally = run(repositories, [WORKSPACE], dry_run=False, project_ids=[new])

    assert (tally.cycles, tally.projects) == (0, 1)
    assert _counts(repositories, new)["todo"] == MOVED
    assert _counts(repositories, old)["todo"] == MOVED
    assert run(repositories, [WORKSPACE], dry_run=False, project_ids=[new]).project_rows_written == 0


class _Countdown:
    """A deadline that expires on its `allowed + 1`th check."""

    def __init__(self, allowed: int) -> None:
        """Allow `allowed` checks to pass before every later one reports expired."""
        self._left = allowed

    def expired(self) -> bool:
        """Whether this check is past the allowance."""
        self._left -= 1
        return self._left < 0


def test_a_deadline_mid_batch_returns_only_the_unfinished_records(
    issues_client: TestClient, repositories: Any, workspace: str, split: tuple[str, str, list[str]]
) -> None:
    """Records whose cycle move had not started when time ran out come back for retry, and no others."""
    old, new, issue_ids = split
    records = _bulk_move(issues_client, repositories, workspace, issue_ids, new)

    envelope = handle_batch(repositories, {"Records": records}, _Countdown(3))

    assert [item["itemIdentifier"] for item in envelope["batchItemFailures"]] == ["3", "4", "5", "6"]
    assert _counts(repositories, new)["todo"] == MOVED


def test_an_expired_deadline_starts_nothing_and_returns_every_record(
    issues_client: TestClient, repositories: Any, workspace: str, split: tuple[str, str, list[str]]
) -> None:
    """A batch that arrives with no time left recounts nothing and hands every record back."""
    old, new, issue_ids = split
    records = _bulk_move(issues_client, repositories, workspace, issue_ids, new)

    envelope = handle_batch(repositories, {"Records": records}, _Countdown(0))

    assert [item["itemIdentifier"] for item in envelope["batchItemFailures"]] == [
        str(sequence) for sequence in range(1, MOVED + 1)
    ]
    assert _counts(repositories, old)["todo"] == MOVED
