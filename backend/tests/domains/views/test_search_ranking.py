"""The order of project, initiative and document hits, from the postings and from a full read alike.

Search has no cursor: a list grows by asking again with a larger `limit`, and the
new answer replaces the old one. So each answer must hold every hit once, and with
nothing edited in between it must begin with the whole of the one before, whichever
way either was served.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator, Literal

import pytest
from fastapi.testclient import TestClient

from app.common import search_ranking
from app.common.db.dynamo.documents import Document, DocumentBody
from app.common.db.dynamo.planning import Initiative, Project, initiative_key, project_key
from app.common.db.dynamo.search_index import PROJECT_TEXT, SearchIndexRepository, parse_query
from app.common.search_ranking import RANKED_MATCHES_MAX, PlanningKind, ids_to_rank
from scripts.backfill_planning_search import index_workspace
from tests.domains.helpers import ADMIN, GUEST, MEMBER, OWNER, add_team_member, sign_in
from tests.domains.views.conftest import OTHER_TEAM, TEAM

KINDS: tuple[PlanningKind, ...] = ("projects", "initiatives", "documents")

ID_FIELDS: dict[PlanningKind, str] = {
    "projects": "project_id",
    "initiatives": "initiative_id",
    "documents": "document_id",
}

PARENT = "01JB00000000000000000PARNT"

EDITED = datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc)
"""The edit time rows share unless a test spreads them, well outside the window of recent edits."""

SMALL_CAP = 6
"""A cap low enough to cross with a handful of rows of every kind."""


def _row_id(index: int) -> str:
    """The id of one seeded row, sorting in the order the rows were made."""
    return f"01JB0000000000000000RK{index:04d}"


def _project(workspace: str, project_id: str, name: str, edited: datetime) -> Project:
    """One project on the member's team, last edited at a given time."""
    return Project(
        workspace_id=workspace,
        planning_key=project_key(project_id),
        project_id=project_id,
        team_ids=[TEAM],
        name=name,
        created_by=OWNER,
        created_at=EDITED,
        updated_at=edited,
    )


def _seed(repositories: Any, workspace: str, kind: PlanningKind, index: int, edited: datetime = EDITED) -> str:
    """Store one row matching "zephyr", answering its id."""
    row_id = _row_id(index)
    if kind == "projects":
        repositories.planning.create_project(_project(workspace, row_id, f"Zephyr {index}", edited))
    elif kind == "initiatives":
        repositories.planning.create_initiative(
            Initiative(
                workspace_id=workspace,
                planning_key=initiative_key(row_id),
                initiative_id=row_id,
                name=f"Zephyr {index}",
                created_by=OWNER,
                created_at=EDITED,
                updated_at=edited,
            )
        )
    else:
        repositories.documents.create(
            Document(
                workspace_id=workspace,
                document_id=row_id,
                parent_kind="project",
                parent_id=PARENT,
                title=f"Zephyr {index}",
                terms=["zephyr", str(index)],
                author_id=OWNER,
                updated_by=OWNER,
                created_at=EDITED,
                updated_at=edited,
            ),
            DocumentBody(workspace_id=workspace, document_id=row_id, parent_kind="project", parent_id=PARENT),
        )
    return row_id


def _touch(repositories: Any, workspace: str, kind: PlanningKind, row_id: str, edited: datetime) -> None:
    """Move one stored row's last edit without changing its text."""
    change = {"updated_at": edited}
    if kind == "projects":
        project = repositories.planning.get_project(workspace, row_id)
        repositories.planning.replace_project(project.model_copy(update=change))
    elif kind == "initiatives":
        initiative = repositories.planning.get_initiative(workspace, row_id)
        repositories.planning.replace_initiative(initiative.model_copy(update=change))
    else:
        document, body = repositories.documents.get(workspace, row_id)
        repositories.documents.replace(document, document.model_copy(update=change), body)


@pytest.fixture
def indexed(monkeypatch: pytest.MonkeyPatch, repositories: Any, workspace: str) -> None:
    """Search from the postings, with one project that does not match holding the documents."""
    monkeypatch.setattr(SearchIndexRepository, "planning_ready", lambda _self: True)
    repositories.planning.create_project(_project(workspace, PARENT, "Quiet parent", EDITED))


def _ids(client: TestClient, workspace: str, kind: PlanningKind, limit: int, caller: str = MEMBER) -> list[str]:
    """The ids one search for "zephyr" answers the caller, in order."""
    sign_in(client, caller)
    response = client.get(f"/api/workspaces/{workspace}/search", params={"q": "zephyr", "type": kind, "limit": limit})
    assert response.status_code == 200, response.text
    return [row[ID_FIELDS[kind]] for row in response.json()[kind]]


def _ids_by_full_read(client: TestClient, workspace: str, kind: PlanningKind, limit: int) -> list[str]:
    """The ids the same search answers with the index off."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(SearchIndexRepository, "planning_ready", lambda _self: False)
        return _ids(client, workspace, kind, limit)


def _paths(caplog: pytest.LogCaptureFixture) -> list[tuple[str, int | None]]:
    """Each path reported so far with the matches it counted, clearing the log."""
    found = [
        (record.__dict__["search_path"], record.__dict__["search_matches"])
        for record in caplog.records
        if record.__dict__.get("event") == "search.path"
    ]
    caplog.clear()
    return found


@pytest.mark.parametrize(
    ("matches", "read", "ranked"),
    [
        (RANKED_MATCHES_MAX - 1, RANKED_MATCHES_MAX - 1, True),
        (RANKED_MATCHES_MAX, RANKED_MATCHES_MAX, True),
        (RANKED_MATCHES_MAX + 1, RANKED_MATCHES_MAX + 1, False),
        (RANKED_MATCHES_MAX * 10, RANKED_MATCHES_MAX + 1, False),
    ],
)
def test_counting_matches_stops_one_past_the_cap(matches: int, read: int, ranked: bool) -> None:
    """A query matching far more than the cap costs no more counting than one just past it."""
    taken: list[str] = []

    def match(_clauses: list[list[str]]) -> Iterator[str]:
        """Posting ids, recording each one read."""
        for index in range(matches):
            taken.append(_row_id(index))
            yield taken[-1]

    found = ids_to_rank("projects", match, parse_query("zephyr"), PROJECT_TEXT)

    assert len(taken) == read
    assert found == (taken if ranked else None)


@pytest.mark.parametrize(
    ("count", "path"),
    [
        (RANKED_MATCHES_MAX - 1, "index"),
        (RANKED_MATCHES_MAX, "index"),
        (RANKED_MATCHES_MAX + 1, "rows_over_cap"),
    ],
)
def test_both_paths_answer_the_same_order_around_the_cap(
    client: TestClient,
    workspace: str,
    repositories: Any,
    indexed: None,
    caplog: pytest.LogCaptureFixture,
    count: int,
    path: str,
) -> None:
    """The oldest project edited last leads, and the index agrees with a full read at 299, 300 and 301 matches."""
    caplog.set_level(logging.INFO, logger=search_ranking.__name__)
    for index in range(count):
        _seed(repositories, workspace, "projects", index, EDITED - timedelta(minutes=index // 3))
    index_workspace(repositories, workspace)

    answered = _ids(client, workspace, "projects", 200)

    assert _paths(caplog) == [(path, count)]
    assert answered[:4] == [_row_id(index) for index in (2, 1, 0, 5)]
    assert answered == _ids_by_full_read(client, workspace, "projects", 200)


def test_a_list_grown_across_the_cap_neither_repeats_nor_skips(
    client: TestClient, workspace: str, repositories: Any, indexed: None, caplog: pytest.LogCaptureFixture
) -> None:
    """A match added between two requests moves the second to a full read, which extends the first answer's order."""
    caplog.set_level(logging.INFO, logger=search_ranking.__name__)
    for index in range(RANKED_MATCHES_MAX):
        _seed(repositories, workspace, "projects", index)
    index_workspace(repositories, workspace)
    newest_first = [_row_id(index) for index in reversed(range(RANKED_MATCHES_MAX))]

    first = _ids(client, workspace, "projects", 50)
    added = _seed(repositories, workspace, "projects", RANKED_MATCHES_MAX, EDITED - timedelta(days=1))
    index_workspace(repositories, workspace)
    second = _ids(client, workspace, "projects", 200)

    assert _paths(caplog) == [("index", RANKED_MATCHES_MAX), ("rows_over_cap", RANKED_MATCHES_MAX + 1)]
    assert first == newest_first[:50]
    assert second == newest_first[:200]
    assert added not in second


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("extra", [0, 1])
def test_ties_hold_their_place_as_a_list_grows(
    client: TestClient,
    workspace: str,
    repositories: Any,
    indexed: None,
    monkeypatch: pytest.MonkeyPatch,
    kind: PlanningKind,
    extra: int,
) -> None:
    """Rows sharing one edit time are cut by id at every limit, on both sides of the cap."""
    monkeypatch.setattr(search_ranking, "RANKED_MATCHES_MAX", SMALL_CAP)
    count = SMALL_CAP + extra
    for index in range(count):
        _seed(repositories, workspace, kind, index)
    index_workspace(repositories, workspace)
    newest_first = [_row_id(index) for index in reversed(range(count))]

    for limit in range(1, count + 1):
        assert _ids(client, workspace, kind, limit) == newest_first[:limit]
        assert _ids_by_full_read(client, workspace, kind, limit) == newest_first[:limit]


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("extra", [0, 1])
def test_a_row_edited_between_requests_leads_the_next_answer_once(
    client: TestClient,
    workspace: str,
    repositories: Any,
    indexed: None,
    monkeypatch: pytest.MonkeyPatch,
    kind: PlanningKind,
    extra: int,
) -> None:
    """The edited row moves to the front, answered once, and every other row keeps its order."""
    monkeypatch.setattr(search_ranking, "RANKED_MATCHES_MAX", SMALL_CAP)
    count = SMALL_CAP + extra
    for index in range(count):
        _seed(repositories, workspace, kind, index)
    index_workspace(repositories, workspace)
    newest_first = [_row_id(index) for index in reversed(range(count))]

    assert _ids(client, workspace, kind, 2) == newest_first[:2]
    _touch(repositories, workspace, kind, _row_id(0), EDITED + timedelta(hours=1))

    expected = [_row_id(0), *newest_first[:-1]]
    assert _ids(client, workspace, kind, count) == expected
    assert _ids_by_full_read(client, workspace, kind, count) == expected


@pytest.mark.parametrize("kind", KINDS)
def test_a_search_reports_the_path_that_served_each_kind(
    client: TestClient,
    workspace: str,
    repositories: Any,
    indexed: None,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    kind: PlanningKind,
) -> None:
    """The log tells an index answer from a full read over the cap and from one with the index off."""
    caplog.set_level(logging.INFO, logger=search_ranking.__name__)
    monkeypatch.setattr(search_ranking, "RANKED_MATCHES_MAX", 1)
    _seed(repositories, workspace, kind, 0)
    index_workspace(repositories, workspace)
    _ids(client, workspace, kind, 20)
    _seed(repositories, workspace, kind, 1)
    index_workspace(repositories, workspace)
    _ids(client, workspace, kind, 20)
    _ids_by_full_read(client, workspace, kind, 20)

    assert _paths(caplog) == [("index", 1), ("rows_over_cap", 2), ("rows_index_off", None)]


def test_documents_under_many_parents_read_them_in_one_batch(
    client: TestClient, workspace: str, repositories: Any, indexed: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ranking every match does not cost a separate read for each document's parent."""
    for index in range(4):
        parent_id = f"01JB0000000000000000PN{index:04d}"
        repositories.planning.create_project(_project(workspace, parent_id, "Quiet", EDITED))
        document_id = _row_id(index)
        repositories.documents.create(
            Document(
                workspace_id=workspace,
                document_id=document_id,
                parent_kind="project",
                parent_id=parent_id,
                title="Zephyr notes",
                terms=["zephyr", "notes"],
                author_id=OWNER,
                updated_by=OWNER,
                created_at=EDITED,
                updated_at=EDITED,
            ),
            DocumentBody(workspace_id=workspace, document_id=document_id, parent_kind="project", parent_id=parent_id),
        )
    index_workspace(repositories, workspace)

    def refuse(*_args: Any) -> None:
        """Fail on a read of a single project."""
        pytest.fail("a parent was read on its own")

    monkeypatch.setattr(type(repositories.planning), "get_project", refuse)

    assert _ids(client, workspace, "documents", 20) == [_row_id(index) for index in (3, 2, 1, 0)]


@pytest.mark.parametrize("kind", ["initiatives", "documents"])
def test_a_full_read_reaches_rows_past_the_first_thousand(
    client: TestClient,
    workspace: str,
    repositories: Any,
    indexed: None,
    kind: PlanningKind,
) -> None:
    """The newest row leads a full read of more than a thousand, where a row cap would drop it."""
    newest = [_seed(repositories, workspace, kind, index) for index in range(1001)][-1]

    assert _ids_by_full_read(client, workspace, kind, 1) == [newest]


@pytest.mark.parametrize("ready", [True, False], ids=["index", "full read"])
@pytest.mark.parametrize("parent_kind", ["project", "initiative"])
def test_a_document_is_hidden_with_its_private_parent(
    client: TestClient,
    workspace: str,
    repositories: Any,
    monkeypatch: pytest.MonkeyPatch,
    parent_kind: Literal["project", "initiative"],
    ready: bool,
) -> None:
    """A private team's member finds a document under its project or initiative, and nobody else does."""
    add_team_member(repositories, workspace, OTHER_TEAM, ADMIN, "member")
    repositories.memberships.set_team_private(workspace, OTHER_TEAM, True)
    if parent_kind == "project":
        parent = _project(workspace, PARENT, "Quiet", EDITED).model_copy(update={"team_ids": [OTHER_TEAM]})
        repositories.planning.create_project(parent)
    else:
        repositories.planning.create_initiative(
            Initiative(
                workspace_id=workspace,
                planning_key=initiative_key(PARENT),
                initiative_id=PARENT,
                team_id=OTHER_TEAM,
                name="Quiet",
                created_by=ADMIN,
                created_at=EDITED,
                updated_at=EDITED,
            )
        )
    document_id = _row_id(0)
    repositories.documents.create(
        Document(
            workspace_id=workspace,
            document_id=document_id,
            parent_kind=parent_kind,
            parent_id=PARENT,
            title="Zephyr notes",
            terms=["zephyr", "notes"],
            author_id=ADMIN,
            updated_by=ADMIN,
            created_at=EDITED,
            updated_at=EDITED,
        ),
        DocumentBody(workspace_id=workspace, document_id=document_id, parent_kind=parent_kind, parent_id=PARENT),
    )
    index_workspace(repositories, workspace)
    monkeypatch.setattr(SearchIndexRepository, "planning_ready", lambda _self: ready)

    found = {
        caller: _ids(client, workspace, "documents", 20, caller=caller) for caller in (ADMIN, OWNER, MEMBER, GUEST)
    }

    assert found == {ADMIN: [document_id], OWNER: [], MEMBER: [], GUEST: []}
