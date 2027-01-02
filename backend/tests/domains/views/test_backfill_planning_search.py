"""The planning search backfill: posts every existing project, initiative and document, then marks search ready."""

from __future__ import annotations

from collections.abc import Iterable
from itertools import count
from typing import Any

import pytest
from webbpulse.dynamodb import Repository

from app.common.core.config import settings
from app.common.db.dynamo import search_index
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
from scripts import backfill_planning_search
from scripts.backfill_planning_search import WorkspaceTerms, check_stored, main, run
from tests.domains.helpers import OWNER
from tests.domains.views.conftest import TEAM, WORKSPACE

PROJECT = "01JB000000000000000000PJT1"
INITIATIVE = "01JB000000000000000000INI1"
DOCUMENT = "01JB000000000000000000DOC1"

STAGE = settings.dynamodb_table_prefix.removeprefix("standupless-")
"""The stage whose tables the tests create."""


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


def _use_bundle(repositories: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """Have the command line read through the test's bundle and cover its one workspace."""
    monkeypatch.setattr("app.common.api.dependencies.repositories.build_bundle", lambda *_args, **_kwargs: repositories)
    monkeypatch.setattr(backfill_planning_search, "workspace_ids", lambda: [WORKSPACE])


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


def _rename_after_read(repositories: Any, monkeypatch: pytest.MonkeyPatch, *, read: int) -> None:
    """Rename the project just after one of the run's ordinary reads, before the stream has posted the new name.

    Args:
        repositories: The bundle the backfill reads through.
        monkeypatch: Restores the repository afterwards.
        read: Which of the run's ordinary project reads the edit follows, counted from 1.
    """
    list_projects = repositories.planning.list_projects
    reads = count(1)

    def edited_after(workspace_id: str, *, consistent: bool = False) -> list[Project]:
        """Read the projects, then land the edit."""
        rows = list_projects(workspace_id, consistent=consistent)
        if not consistent and next(reads) == read:
            renamed = repositories.planning.get_project(WORKSPACE, PROJECT).model_copy(update={"name": "Aurora"})
            repositories.planning._repository.put(as_project_item(renamed))
        return rows

    monkeypatch.setattr(repositories.planning, "list_projects", edited_after)


def test_a_row_edited_during_the_last_pass_keeps_the_index_off(
    dynamo_tables: None, repositories: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The last pass reads the old name and finds nothing to correct, so only the final check sees the edit."""
    _seed(repositories)
    _rename_after_read(repositories, monkeypatch, read=2)
    _use_bundle(repositories, monkeypatch)

    assert main(["--stage", STAGE]) == 1

    printed = capsys.readouterr().out
    assert " corrected=0 " in printed
    assert " check_missing=0 " not in printed
    assert "marked_ready" not in printed
    assert "search not marked ready" in printed
    assert not {PROJECT, WORKSPACE, "aurora", "zephyr"} & set(printed.lower().replace("=", " ").split())
    assert not repositories.search_index.planning_ready()


def test_a_clean_run_checks_what_is_stored_and_turns_the_index_on(
    dynamo_tables: None, repositories: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """With nothing edited, the final check finds no difference and the marker is written."""
    _seed(repositories)
    _use_bundle(repositories, monkeypatch)

    assert main(["--stage", STAGE]) == 0

    assert " check_missing=0 check_stale=0 marked_ready" in capsys.readouterr().out
    assert repositories.search_index.planning_ready()


def test_a_posting_lost_after_it_was_written_keeps_the_index_off(
    dynamo_tables: None, repositories: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The final check reads what is stored, so it sees a lost posting the passes over the rows cannot."""
    _seed(repositories)
    settle = backfill_planning_search.settle

    def lose_one(bundle: Any, posted: "dict[str, WorkspaceTerms]") -> tuple[int, bool]:
        """Settle, then drop one posting."""
        outcome = settle(bundle, posted)
        bundle.search_index.remove(WORKSPACE, PLANNING, planning_term(PROJECT_NAME, "zephyr"), PROJECT)
        return outcome

    monkeypatch.setattr(backfill_planning_search, "settle", lose_one)

    tally = run(repositories, [WORKSPACE], dry_run=False, mark_ready=True)

    assert (tally.settled, tally.unposted, tally.leftover) == (True, 1, 0)
    assert not repositories.search_index.planning_ready()


def test_the_final_check_reads_everything_strongly_consistently(
    dynamo_tables: None, repositories: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rows, team names and postings are all read from their tables, never from an index that may lag."""
    _seed(repositories)
    repositories.planning.mark_project_order_ready()
    asked: list[tuple[bool, str | None]] = []
    query = Repository.query

    def recorded(self: Repository, *args: Any, **kwargs: Any) -> Any:
        """Record how one query reads."""
        asked.append((kwargs.get("consistent", False), kwargs.get("index_name")))
        return query(self, *args, **kwargs)

    monkeypatch.setattr(Repository, "query", recorded)

    check_stored(repositories, [WORKSPACE])

    assert asked == [(True, None)] * 5


def test_a_workspace_limited_dry_run_counts_writes_nothing_and_leaves_search_unmarked(
    dynamo_tables: None, repositories: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """The command line prints counts only, and a run limited to some workspaces never marks search ready."""
    _seed(repositories)
    stage = settings.dynamodb_table_prefix.removeprefix("standupless-")

    assert main(["--stage", stage, "--workspace", WORKSPACE, "--dry-run"]) == 0

    printed = capsys.readouterr().out.strip()
    assert printed.startswith("dry-run workspaces=1 projects=1 initiatives=1 documents=1 postings=")
    assert " missing=0 " not in printed
    assert " stale=0 " in printed
    assert "marked_ready" not in printed
    assert _posted(repositories, PROJECT_NAME, "zephyr") == []
    assert not repositories.search_index.planning_ready()


def test_a_run_removes_the_stale_postings_an_earlier_one_left(dynamo_tables: None, repositories: Any) -> None:
    """A name no row holds is counted by a dry run, left alone by it, and removed by a real run."""
    _seed(repositories)
    run(repositories, [WORKSPACE], dry_run=False, mark_ready=False)
    gone = "01JB000000000000000000PJT9"
    for doc in (PROJECT, gone):
        repositories.search_index.add(WORKSPACE, PLANNING, planning_term(PROJECT_NAME, "nebula"), doc)

    counted = run(repositories, [WORKSPACE], dry_run=True, mark_ready=False)

    assert (counted.missing, counted.stale) == (0, 2)
    assert _posted(repositories, PROJECT_NAME, "nebula") == [PROJECT, gone]

    run(repositories, [WORKSPACE], dry_run=False, mark_ready=False)

    assert _posted(repositories, PROJECT_NAME, "nebula") == []
    assert _posted(repositories, PROJECT_NAME, "zephyr") == [PROJECT]


def test_initiatives_past_the_default_read_limit_keep_their_postings(dynamo_tables: None, repositories: Any) -> None:
    """A workspace with more initiatives than one default read returns has every one of them posted."""
    ids = [f"01JB0000000000000000{number:06d}" for number in range(1001)]
    for initiative_id in ids:
        row = Initiative(
            workspace_id=WORKSPACE,
            planning_key=initiative_key(initiative_id),
            initiative_id=initiative_id,
            name="Grow",
            created_by=OWNER,
        )
        repositories.planning._repository.put(row.model_dump(mode="json", exclude_none=True))
    repositories.search_index.add(WORKSPACE, PLANNING, planning_term(INITIATIVE_NAME, "grow"), ids[-1])
    assert len(repositories.planning.list_initiatives(WORKSPACE)) < len(ids)

    tally = run(repositories, [WORKSPACE], dry_run=False, mark_ready=True)

    stored = {doc for _, doc in repositories.search_index.iter_team(WORKSPACE, PLANNING)}
    assert (tally.initiatives, tally.stale) == (len(ids), 0)
    assert stored == set(ids)
    assert repositories.search_index.planning_ready()


def test_clearing_the_marker_deletes_it_alone_and_can_be_repeated(
    dynamo_tables: None, repositories: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """One command takes search off the postings, which stay, and a second says there was nothing to clear."""
    from app.common.core.config import settings

    _seed(repositories)
    run(repositories, [WORKSPACE], dry_run=False, mark_ready=True)
    command = ["--stage", settings.dynamodb_table_prefix.removeprefix("standupless-"), "--clear-marker"]

    assert main(command) == 0
    assert main(command) == 0

    assert capsys.readouterr().out.splitlines() == ["marker cleared", "no marker to clear"]
    assert _posted(repositories, PROJECT_NAME, "zephyr") == [PROJECT]


def test_a_running_process_stops_using_postings_soon_after_the_marker_is_cleared(
    dynamo_tables: None, repositories: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A process that has read the marker trusts it for a bounded time, then sees that it is gone."""
    clock = [1000.0]
    monkeypatch.setattr(search_index.time, "monotonic", lambda: clock[0])
    serving = repositories.search_index
    operator = search_index.SearchIndexRepository()
    operator.mark_planning_ready()
    assert serving.planning_ready()

    assert operator.clear_planning_ready()

    assert not operator.planning_ready()
    clock[0] += search_index.PLANNING_READY_SECONDS - 1
    assert serving.planning_ready()
    clock[0] += 1
    assert not serving.planning_ready()
