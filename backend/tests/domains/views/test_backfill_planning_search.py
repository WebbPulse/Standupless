"""The planning search backfill: posts every existing project, initiative and document, then marks search ready."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

import pytest

from app.common.db.dynamo.documents import Document, DocumentBody
from app.common.db.dynamo.planning import Initiative, Project, as_project_item, initiative_key, project_key
from app.common.db.dynamo.search_index import (
    DOCUMENT_OWN,
    DOCUMENT_PARENT,
    INITIATIVE_NAME,
    PLANNING,
    PROJECT_NAME,
    document_doc,
    planning_term,
    project_terms,
)
from scripts.backfill_planning_search import main, run
from tests.domains.helpers import OWNER
from tests.domains.views.conftest import TEAM, WORKSPACE

PROJECT = "01JB000000000000000000PJT1"
INITIATIVE = "01JB000000000000000000INI1"
DOCUMENT = "01JB000000000000000000DOC1"


def _seed(repositories: Any) -> None:
    """One project, one initiative and one document under the project."""
    repositories.planning.create_project(
        Project(
            workspace_id=WORKSPACE,
            planning_key=project_key(PROJECT),
            project_id=PROJECT,
            team_ids=[TEAM],
            name="Zephyr rollout",
            created_by=OWNER,
        )
    )
    repositories.planning.create_initiative(
        Initiative(
            workspace_id=WORKSPACE,
            planning_key=initiative_key(INITIATIVE),
            initiative_id=INITIATIVE,
            name="Grow",
            created_by=OWNER,
        )
    )
    repositories.documents.create(
        Document(
            workspace_id=WORKSPACE,
            document_id=DOCUMENT,
            parent_kind="project",
            parent_id=PROJECT,
            title="Runbook",
            author_id=OWNER,
            updated_by=OWNER,
        ),
        DocumentBody(workspace_id=WORKSPACE, document_id=DOCUMENT, parent_kind="project", parent_id=PROJECT),
    )


def _posted(repositories: Any, namespace: str, term: str) -> list[str]:
    """Which planning rows one term points at, in one namespace."""
    return repositories.search_index.postings(WORKSPACE, PLANNING, planning_term(namespace, term))


def test_the_backfill_posts_every_row_and_marks_search_ready(dynamo_tables: None, repositories: Any) -> None:
    """Projects, initiatives and documents are posted, documents under their parent's name too."""
    _seed(repositories)

    tally = run(repositories, [WORKSPACE], dry_run=False, mark_ready=True)

    assert (tally.projects, tally.initiatives, tally.documents) == (1, 1, 1)
    assert _posted(repositories, PROJECT_NAME, "zephyr") == [PROJECT]
    assert _posted(repositories, INITIATIVE_NAME, "grow") == [INITIATIVE]
    assert _posted(repositories, DOCUMENT_OWN, "runbook") == [document_doc(DOCUMENT, "project", PROJECT)]
    assert _posted(repositories, DOCUMENT_PARENT, "zephyr") == [document_doc(DOCUMENT, "project", PROJECT)]
    assert repositories.search_index.planning_ready()


def test_a_second_run_changes_nothing(dynamo_tables: None, repositories: Any) -> None:
    """Postings are keys, so running twice leaves the same rows."""
    _seed(repositories)
    run(repositories, [WORKSPACE], dry_run=False, mark_ready=False)

    run(repositories, [WORKSPACE], dry_run=False, mark_ready=False)

    assert _posted(repositories, PROJECT_NAME, "zephyr") == [PROJECT]
    assert not repositories.search_index.planning_ready()


def _rename_while_posting(repositories: Any, monkeypatch: pytest.MonkeyPatch, *, times: int) -> None:
    """Rename the project, and run the stream's correction for it, just before the backfill posts it.

    Args:
        repositories: The bundle the backfill writes through.
        monkeypatch: Restores the repository afterwards.
        times: How many of the project's posts are preceded by a rename.
    """
    apply = repositories.search_index.apply
    renames = iter(range(times))

    def edited_first(
        workspace_id: str, slot: str, doc: str, *, appeared: Iterable[str], departed: Iterable[str]
    ) -> None:
        """Land an edit and its stream record, then the backfill's own write."""
        turn = next(renames, None) if doc == PROJECT else None
        if turn is not None:
            before = repositories.planning.get_project(WORKSPACE, PROJECT)
            after = before.model_copy(update={"name": f"Aurora{'x' * turn} rollout"})
            repositories.planning._repository.put(as_project_item(after))
            old, new = (project_terms(row.name, row.description) for row in (before, after))
            apply(workspace_id, slot, doc, appeared=new - old, departed=old - new)
        apply(workspace_id, slot, doc, appeared=appeared, departed=departed)

    monkeypatch.setattr(repositories.search_index, "apply", edited_first)


def test_a_rename_after_the_read_leaves_no_posting_for_the_old_name(
    dynamo_tables: None, repositories: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A project renamed between the read and the post is found by its new name only, and so is its document."""
    _seed(repositories)
    _rename_while_posting(repositories, monkeypatch, times=1)

    tally = run(repositories, [WORKSPACE], dry_run=False, mark_ready=True)

    assert _posted(repositories, PROJECT_NAME, "zephyr") == []
    assert _posted(repositories, PROJECT_NAME, "aurora") == [PROJECT]
    assert _posted(repositories, DOCUMENT_PARENT, "zephyr") == []
    assert _posted(repositories, DOCUMENT_PARENT, "aurora") == [document_doc(DOCUMENT, "project", PROJECT)]
    assert tally.corrected > 0
    assert repositories.search_index.planning_ready()


def test_search_stays_unmarked_while_rows_keep_changing(
    dynamo_tables: None, repositories: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A run that never finds its postings current leaves search on its read of every row."""
    _seed(repositories)
    _rename_while_posting(repositories, monkeypatch, times=100)

    tally = run(repositories, [WORKSPACE], dry_run=False, mark_ready=True)

    assert not tally.settled
    assert not repositories.search_index.planning_ready()


def test_a_workspace_limited_dry_run_counts_writes_nothing_and_leaves_search_unmarked(
    dynamo_tables: None, repositories: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """The command line prints counts only, and a run limited to some workspaces never marks search ready."""
    from app.common.core.config import settings

    _seed(repositories)
    stage = settings.dynamodb_table_prefix.removeprefix("standupless-")

    assert main(["--stage", stage, "--workspace", WORKSPACE, "--dry-run"]) == 0

    printed = capsys.readouterr().out.strip()
    assert printed.startswith("dry-run workspaces=1 projects=1 initiatives=1 documents=1 postings_written=")
    assert "marked_ready" not in printed
    assert _posted(repositories, PROJECT_NAME, "zephyr") == []
    assert not repositories.search_index.planning_ready()
