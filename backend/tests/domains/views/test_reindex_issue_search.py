"""The one-off reindex that reconciles search postings a dropped stream batch left wrong, against moto."""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

import pytest
from webbpulse.dynamodb import Repository

from app.common.db.dynamo import tables
from app.common.db.dynamo.base import build_repository
from app.common.db.dynamo.comments import build_comment
from app.common.db.dynamo.documents import Document, DocumentBody
from app.common.db.dynamo.issues import Issue
from app.common.db.dynamo.search_index import comment_doc, comment_term, comment_terms, issue_terms
from app.domains.views.consumers.search import handle_record
from scripts import reindex_issue_search
from scripts.reindex_issue_search import GitRunner, main, run
from tests.domains.helpers import OWNER
from tests.domains.views.conftest import OTHER_TEAM, TEAM, WORKSPACE

ISSUE = "01JB0000000000000000ISSUE1"


def _git(*, behind: int = 0, drifted: bool = False) -> GitRunner:
    """A git stand-in whose checkout is `behind` commits short of main and may differ in its indexing code."""

    def answer(arguments: Sequence[str]) -> subprocess.CompletedProcess[str]:
        """Answer the fetch, ancestry, count and diff commands the script runs."""
        codes = {"merge-base": int(behind > 0), "diff": int(drifted)}
        output = f"{behind}\n" if arguments[0] == "rev-list" else ""
        return subprocess.CompletedProcess(arguments, codes.get(arguments[0], 0), stdout=output, stderr="")

    return answer


def _stage() -> str:
    """The stage whose table prefix the mocked tables were created under."""
    from app.common.core.config import settings

    return settings.dynamodb_table_prefix.removeprefix("standupless-")


def _issue(repositories: Any) -> None:
    """Put one issue in the table with no postings, the way a dropped insert leaves it."""
    repositories.issues.create(
        Issue(
            workspace_id=WORKSPACE,
            issue_id=ISSUE,
            team_id=TEAM,
            key="ABC-1",
            number=1,
            title="Repair the widget",
            status_id="01JB00000000000000000STAT1",
            created_by=OWNER,
        )
    )


def _postings(repositories: Any, term: str, team_id: str = TEAM) -> list[str]:
    """Which docs one term currently points at in one team."""
    return repositories.search_index.postings(WORKSPACE, team_id, term)


def test_a_removal_run_adds_missing_and_removes_stray_postings(
    dynamo_tables: None, repositories: Any, workspace: str
) -> None:
    """Missing terms are posted, a removed word and an old team's postings go, and a rerun changes nothing."""
    _issue(repositories)
    comment = repositories.comments.create(build_comment(WORKSPACE, ISSUE, TEAM, OWNER, "Traced the fault"))
    repositories.search_index.add(WORKSPACE, TEAM, "gizmo", ISSUE)
    repositories.search_index.add(WORKSPACE, OTHER_TEAM, "widget", ISSUE)

    tally = run(repositories, [WORKSPACE], dry_run=False, remove_stray=True)

    assert (tally.issues, tally.comments, tally.docs_changed) == (1, 1, 3)
    assert _postings(repositories, "widget") == [ISSUE]
    assert _postings(repositories, "repair") == [ISSUE]
    assert _postings(repositories, "gizmo") == []
    assert _postings(repositories, "widget", OTHER_TEAM) == []
    assert _postings(repositories, comment_term("fault")) == [comment_doc(comment.comment_id, ISSUE)]

    again = run(repositories, [WORKSPACE], dry_run=False, remove_stray=True)
    assert (again.docs_changed, again.added, again.removed) == (0, 0, 0)


def _before_the_index_pass(monkeypatch: pytest.MonkeyPatch, repositories: Any, change: Callable[[], None]) -> None:
    """Make `change` happen once, after the run has read its items and before it reads any posting."""
    read = repositories.search_index.iter_team
    pending = [change]

    def iter_team(workspace_id: str, team_id: str) -> Iterator[tuple[str, str]]:
        """Apply the pending change, then read the team's postings."""
        while pending:
            pending.pop()()
        return read(workspace_id, team_id)

    monkeypatch.setattr(repositories.search_index, "iter_team", iter_team)


def test_a_removal_run_keeps_the_postings_of_items_created_after_the_item_read(
    dynamo_tables: None, repositories: Any, workspace: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An issue and a comment created between the two reads keep every posting, while a true stray goes."""
    comments: list[str] = []

    def create() -> None:
        """Create the issue and comment and post them, as the live consumer would."""
        _issue(repositories)
        comment = repositories.comments.create(build_comment(WORKSPACE, ISSUE, TEAM, OWNER, "Traced the fault"))
        comments.append(comment_doc(comment.comment_id, ISSUE))
        for term in issue_terms({"key": "ABC-1", "title": "Repair the widget"}):
            repositories.search_index.add(WORKSPACE, TEAM, term, ISSUE)
        for term in comment_terms({"body": "Traced the fault"}):
            repositories.search_index.add(WORKSPACE, TEAM, term, comments[0])
        repositories.search_index.add(WORKSPACE, TEAM, "gizmo", ISSUE)
        repositories.search_index.add(WORKSPACE, TEAM, "orphan", "01JB0000000000000000ISSUE9")

    _before_the_index_pass(monkeypatch, repositories, create)

    tally = run(repositories, [WORKSPACE], dry_run=False, remove_stray=True)

    assert (tally.issues, tally.comments, tally.removed) == (0, 0, 2)
    held = set(repositories.search_index.iter_team(WORKSPACE, TEAM))
    issue_postings = {(term, ISSUE) for term in issue_terms({"key": "ABC-1", "title": "Repair the widget"})}
    comment_postings = {(term, comments[0]) for term in comment_terms({"body": "Traced the fault"})}
    assert held == issue_postings | comment_postings
    assert tally.kept_on_reread == len(held)


def test_a_removal_run_removes_the_postings_of_a_deleted_comment_and_a_moved_issue(
    dynamo_tables: None, repositories: Any, workspace: str
) -> None:
    """Items read again and found gone or in another team lose the postings that no longer apply."""
    _issue(repositories)
    gone = comment_doc("01JB000000000000000COMMNT1", ISSUE)
    repositories.search_index.add(WORKSPACE, TEAM, comment_term("fault"), gone)
    repositories.search_index.add(WORKSPACE, OTHER_TEAM, "widget", ISSUE)

    tally = run(repositories, [WORKSPACE], dry_run=False, remove_stray=True)

    assert (tally.removed, tally.kept_on_reread) == (2, 0)
    assert _postings(repositories, comment_term("fault")) == []
    assert _postings(repositories, "widget", OTHER_TEAM) == []
    assert _postings(repositories, "widget") == [ISSUE]


def _before_the_delete(monkeypatch: pytest.MonkeyPatch, change: Callable[[], object]) -> None:
    """Make `change` happen once, after an item was read again and before its postings are deleted."""
    write = Repository.transact_write
    pending = [change]

    def transact_write(self: Repository, actions: Sequence[Mapping[str, Any]], **options: Any) -> None:
        """Apply the pending change, then run the transaction."""
        while pending:
            pending.pop()()
        write(self, actions, **options)

    monkeypatch.setattr(Repository, "transact_write", transact_write)


def _retitle(title: str) -> None:
    """Change the stored title of the seeded issue and nothing else, not even its revision."""
    build_repository(tables.ISSUES).update(
        {"workspace_id": WORKSPACE, "issue_id": ISSUE},
        update_expression="SET title = :title",
        expression_values={":title": title},
    )


def test_a_removal_run_keeps_a_posting_when_the_issue_is_edited_after_the_reread(
    dynamo_tables: None, repositories: Any, workspace: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An edit between the second read and the delete refuses the delete, and its posting survives."""
    _issue(repositories)
    repositories.search_index.add(WORKSPACE, TEAM, "gizmo", ISSUE)
    _before_the_delete(monkeypatch, lambda: _retitle("Repair the gizmo"))

    tally = run(repositories, [WORKSPACE], dry_run=False, remove_stray=True)

    assert (tally.removed, tally.kept_on_reread, tally.kept_on_conflict) == (0, 0, 1)
    assert _postings(repositories, "gizmo") == [ISSUE]


def test_a_removal_run_keeps_a_posting_when_the_comment_is_edited_after_the_reread(
    dynamo_tables: None, repositories: Any, workspace: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A comment edited between the second read and the delete keeps its posting too."""
    _issue(repositories)
    comment = repositories.comments.create(build_comment(WORKSPACE, ISSUE, TEAM, OWNER, "Traced the fault"))
    doc = comment_doc(comment.comment_id, ISSUE)
    repositories.search_index.add(WORKSPACE, TEAM, comment_term("gizmo"), doc)
    _before_the_delete(
        monkeypatch, lambda: repositories.comments.edit(WORKSPACE, ISSUE, comment.comment_id, "Traced the gizmo", [])
    )

    tally = run(repositories, [WORKSPACE], dry_run=False, remove_stray=True)

    assert (tally.removed, tally.kept_on_reread, tally.kept_on_conflict) == (0, 0, 1)
    assert _postings(repositories, comment_term("gizmo")) == [doc]


def test_a_removal_run_keeps_a_posting_when_its_issue_appears_after_the_reread(
    dynamo_tables: None, repositories: Any, workspace: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An issue absent at the second read and stored before the delete keeps its posting."""
    repositories.search_index.add(WORKSPACE, TEAM, "widget", ISSUE)
    _before_the_delete(monkeypatch, lambda: _issue(repositories))

    tally = run(repositories, [WORKSPACE], dry_run=False, remove_stray=True)

    assert (tally.removed, tally.kept_on_conflict) == (0, 1)
    assert _postings(repositories, "widget") == [ISSUE]


def test_a_removal_run_removes_more_postings_than_one_transaction_holds(
    dynamo_tables: None, repositories: Any, workspace: str
) -> None:
    """An item with more stray postings than a transaction takes loses all of them."""
    _issue(repositories)
    for number in range(150):
        repositories.search_index.add(WORKSPACE, TEAM, f"stray{number}", ISSUE)

    tally = run(repositories, [WORKSPACE], dry_run=False, remove_stray=True)

    assert (tally.removed, tally.kept_on_conflict) == (150, 0)
    held = set(repositories.search_index.iter_team(WORKSPACE, TEAM))
    assert held == {(term, ISSUE) for term in issue_terms({"key": "ABC-1", "title": "Repair the widget"})}


def test_items_are_read_again_strongly_consistently(
    dynamo_tables: None, repositories: Any, workspace: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both reads behind a removal are strongly consistent, so an item that just landed is seen."""
    read = Repository.get
    reads: list[tuple[set[str], bool]] = []

    def get(self: Repository, key: dict[str, Any], *, consistent: bool = False, **options: Any) -> Any:
        """Note the key and the consistency of one read, then make it."""
        reads.append((set(key), consistent))
        return read(self, key, consistent=consistent, **options)

    monkeypatch.setattr(Repository, "get", get)
    reindex_issue_search.reread_item(WORKSPACE, TEAM, comment_doc("01JB000000000000000COMMNT1", ISSUE))

    assert reads == [({"workspace_id", "issue_id"}, True), ({"ws_issue", "comment_id"}, True)]


def test_a_dry_run_counts_and_writes_nothing(
    dynamo_tables: None, repositories: Any, workspace: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """The command line prints counts only and posts nothing under `--dry-run`."""
    _issue(repositories)

    assert main(["--stage", _stage(), "--workspace", WORKSPACE, "--dry-run"], git=_git()) == 0

    printed = capsys.readouterr().out.strip()
    assert printed == (
        "dry-run workspaces=1 teams=2 issues=1 comments=0 docs_changed=1 postings_added=9 postings_removed=0"
        " postings_removal_skipped=0 postings_kept_on_reread=0 postings_kept_on_conflict=0"
        " documents=0 documents_changed=0 documents_skipped=0"
    )
    assert _postings(repositories, "widget") == []


def test_the_reindex_adds_short_words_and_prefixes_to_old_postings(
    dynamo_tables: None, repositories: Any, workspace: str
) -> None:
    """An issue indexed before short words and prefixes gains them, and a rerun changes nothing."""
    _issue(repositories)
    for term in ("repair", "widget"):
        repositories.search_index.add(WORKSPACE, TEAM, term, ISSUE)

    tally = run(repositories, [WORKSPACE], dry_run=False)

    assert (tally.docs_changed, tally.added, tally.removed) == (1, 7, 0)
    assert _postings(repositories, "abc") == [ISSUE]
    assert _postings(repositories, "p:wid") == [ISSUE]
    assert _postings(repositories, "p:repai") == [ISSUE]
    again = run(repositories, [WORKSPACE], dry_run=False)
    assert (again.docs_changed, again.added, again.removed) == (0, 0, 0)


def test_the_reindex_rewrites_stale_document_terms(dynamo_tables: None, repositories: Any, workspace: str) -> None:
    """A document stored with four-letter terms only gains its short words, and a rerun changes nothing."""
    document = Document(
        workspace_id=WORKSPACE,
        parent_kind="project",
        parent_id="01JB00000000000000000PROJ1",
        title="UI review",
        author_id=OWNER,
        updated_by=OWNER,
        terms=["review"],
    )
    body = DocumentBody(
        workspace_id=WORKSPACE,
        document_id=document.document_id,
        parent_kind="project",
        parent_id=document.parent_id,
        body="Export to CSV",
    )
    repositories.documents.create(document, body)

    dry = run(repositories, [WORKSPACE], dry_run=True)
    assert (dry.documents, dry.documents_changed) == (1, 1)
    assert repositories.documents.get(WORKSPACE, document.document_id)[0].terms == ["review"]

    tally = run(repositories, [WORKSPACE], dry_run=False)

    assert (tally.documents, tally.documents_changed) == (1, 1)
    stored = repositories.documents.get(WORKSPACE, document.document_id)[0]
    assert {"ui", "csv", "export", "review"} <= set(stored.terms)
    again = run(repositories, [WORKSPACE], dry_run=False)
    assert again.documents_changed == 0


def test_the_reindex_finds_nothing_to_change_after_the_consumer_indexed_an_issue(
    dynamo_tables: None, repositories: Any, workspace: str
) -> None:
    """Postings the live consumer wrote, short words and prefixes included, are exactly what the reindex wants."""
    _issue(repositories)
    image = {
        "workspace_id": {"S": WORKSPACE},
        "team_id": {"S": TEAM},
        "issue_id": {"S": ISSUE},
        "key": {"S": "ABC-1"},
        "title": {"S": "Repair the widget"},
    }
    handle_record(repositories, {"eventName": "INSERT", "eventID": "1", "dynamodb": {"NewImage": image}})

    first = run(repositories, [WORKSPACE], dry_run=True)
    second = run(repositories, [WORKSPACE], dry_run=True)

    assert (first.added, first.removed) == (0, 0)
    assert (second.added, second.removed) == (0, 0)
    assert _postings(repositories, "abc") == [ISSUE]
    assert _postings(repositories, "p:wid") == [ISSUE]


def test_the_reindex_leaves_a_trashed_issue_unposted_and_keeps_its_comments(
    dynamo_tables: None, repositories: Any, workspace: str
) -> None:
    """A trashed issue loses its own postings, its comments keep theirs, and a rerun converges."""
    repositories.issues.create(
        Issue(
            workspace_id=WORKSPACE,
            issue_id=ISSUE,
            team_id=TEAM,
            key="ABC-1",
            number=1,
            title="Repair the widget",
            status_id="01JB00000000000000000STAT1",
            created_by=OWNER,
            deleted_at=datetime.now(UTC),
        )
    )
    comment = repositories.comments.create(build_comment(WORKSPACE, ISSUE, TEAM, OWNER, "Traced the fault"))
    repositories.search_index.add(WORKSPACE, TEAM, "widget", ISSUE)

    tally = run(repositories, [WORKSPACE], dry_run=False, remove_stray=True)

    assert tally.removed == 1
    assert _postings(repositories, "widget") == []
    assert _postings(repositories, comment_term("fault")) == [comment_doc(comment.comment_id, ISSUE)]
    again = run(repositories, [WORKSPACE], dry_run=False, remove_stray=True)
    assert (again.docs_changed, again.added, again.removed) == (0, 0, 0)


def test_a_real_run_is_add_only_by_default(
    dynamo_tables: None, repositories: Any, workspace: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """The default run posts missing terms, keeps every stray posting and counts the ones it kept."""
    _issue(repositories)
    repositories.search_index.add(WORKSPACE, TEAM, "gizmo", ISSUE)
    repositories.search_index.add(WORKSPACE, TEAM, "orphan", "01JB0000000000000000ISSUE9")
    repositories.search_index.add(WORKSPACE, OTHER_TEAM, "widget", ISSUE)

    assert main(["--stage", _stage(), "--workspace", WORKSPACE], git=_git()) == 0

    printed = capsys.readouterr().out
    assert "docs_changed=1 postings_added=9 postings_removed=0 postings_removal_skipped=3" in printed
    assert _postings(repositories, "widget") == [ISSUE]
    assert _postings(repositories, "gizmo") == [ISSUE]
    assert _postings(repositories, "orphan") == ["01JB0000000000000000ISSUE9"]
    assert _postings(repositories, "widget", OTHER_TEAM) == [ISSUE]


def test_an_add_only_run_leaves_a_document_whose_rewrite_would_drop_a_posting(
    dynamo_tables: None, repositories: Any, workspace: str
) -> None:
    """The consumer unposts terms a rewrite drops, so an add-only run skips that document."""
    document = Document(
        workspace_id=WORKSPACE,
        parent_kind="project",
        parent_id="01JB00000000000000000PROJ1",
        title="UI review",
        author_id=OWNER,
        updated_by=OWNER,
        terms=["gizmo", "review"],
    )
    body = DocumentBody(
        workspace_id=WORKSPACE,
        document_id=document.document_id,
        parent_kind="project",
        parent_id=document.parent_id,
        body="Export to CSV",
    )
    repositories.documents.create(document, body)

    tally = run(repositories, [WORKSPACE], dry_run=False)

    assert (tally.documents_changed, tally.documents_skipped) == (0, 1)
    assert repositories.documents.get(WORKSPACE, document.document_id)[0].terms == ["gizmo", "review"]


def test_a_real_removal_run_is_refused(
    dynamo_tables: None, repositories: Any, workspace: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """`--remove-stray` without `--dry-run` stops before any write and names the ticket."""
    _issue(repositories)
    repositories.search_index.add(WORKSPACE, TEAM, "gizmo", ISSUE)

    assert main(["--stage", _stage(), "--workspace", WORKSPACE, "--remove-stray"], git=_git()) == 2

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "STUP-1214" in captured.err
    assert _postings(repositories, "gizmo") == [ISSUE]
    assert _postings(repositories, "widget") == []


def test_a_removal_dry_run_counts_removals_and_keeps_them(
    dynamo_tables: None, repositories: Any, workspace: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """`--remove-stray --dry-run` reports what would go and deletes nothing."""
    _issue(repositories)
    repositories.search_index.add(WORKSPACE, TEAM, "gizmo", ISSUE)

    assert main(["--stage", _stage(), "--workspace", WORKSPACE, "--remove-stray", "--dry-run"], git=_git()) == 0

    assert "postings_removed=1 postings_removal_skipped=0" in capsys.readouterr().out
    assert _postings(repositories, "gizmo") == [ISSUE]


@pytest.mark.parametrize("extra", [[], ["--skip-deploy-check"]])
def test_a_real_run_is_refused_when_the_checkout_is_behind_main(
    dynamo_tables: None, repositories: Any, workspace: str, capsys: pytest.CaptureFixture[str], extra: list[str]
) -> None:
    """A checkout missing commits from main writes nothing, whatever the deploy check flag says."""
    _issue(repositories)

    assert main(["--stage", _stage(), "--workspace", WORKSPACE, *extra], git=_git(behind=85)) == 2

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "refusing to reindex: HEAD is 85 commits behind origin/main" in captured.err
    assert _postings(repositories, "widget") == []


def test_a_real_run_is_refused_when_main_cannot_be_fetched(
    dynamo_tables: None, repositories: Any, workspace: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """A checkout that cannot be compared with main is treated as behind it."""

    def offline(arguments: Sequence[str]) -> subprocess.CompletedProcess[str]:
        """Fail every git command."""
        return subprocess.CompletedProcess(arguments, 128, stdout="", stderr="")

    assert main(["--stage", _stage(), "--workspace", WORKSPACE], git=offline) == 2

    assert "could not fetch origin/main" in capsys.readouterr().err


def test_a_dry_run_from_an_unfit_checkout_warns_and_carries_on(
    dynamo_tables: None, repositories: Any, workspace: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """A dry run may start anywhere, and says what a real run would refuse."""
    _issue(repositories)

    git = _git(behind=85, drifted=True)
    assert main(["--stage", _stage(), "--workspace", WORKSPACE, "--dry-run"], git=git) == 0

    captured = capsys.readouterr()
    assert captured.out.startswith("dry-run ")
    assert "warning: HEAD is 85 commits behind origin/main" in captured.err
    assert "warning: the indexing code differs from origin/staging" in captured.err


def test_a_real_run_is_refused_when_the_indexing_code_differs_from_the_deployed_branch(
    dynamo_tables: None, repositories: Any, workspace: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """A checkout whose tokenizer is not the deployed one would post terms the stage never uses."""
    _issue(repositories)

    assert main(["--stage", "production", "--workspace", WORKSPACE], git=_git(drifted=True)) == 2

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "refusing to reindex: the indexing code differs from origin/main" in captured.err


def test_production_deploys_from_main_and_other_stages_from_staging() -> None:
    """The deploy check compares production with main and every other stage with staging."""
    assert reindex_issue_search.deployed_branch("production") == "main"
    assert reindex_issue_search.deployed_branch("staging") == "staging"


def test_explain_buckets_changes_by_doc_and_term_kind() -> None:
    """The explain buckets name the direction, the doc kind, whether it is wanted and the term kind."""
    assert (
        reindex_issue_search.change_reason("removed", "c:p:wid", "C1#I1", {"c:x"}) == "removed comment:wanted:comment"
    )
    assert reindex_issue_search.change_reason("added", "p:wid", "I1", set()) == "added issue:unwanted:prefix"
