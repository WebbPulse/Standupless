"""Reconcile every team's search postings with the issues and comments it holds now.

The search consumer writes only the difference each stream record implies, so a
record it never handled leaves its postings wrong for good: a new issue that
cannot be found, a removed word that still matches, or an issue that moved team
and is still filed under the old one. Before STUP-327 the shared rate limiter
dropped such batches. This rebuilds the posting set each issue and comment should
have, the same terms the consumer computes, compares it with what each team's
partition holds, and writes the missing rows. Each document's stored search terms
are recomputed the same way and rewritten when they differ.
Projects and initiatives are matched against their text at read time, so they
hold nothing to rebuild.

Run it after a change to what is indexed, such as STUP-462 posting short words
and word prefixes, so issues and comments written before the change are found
the way new ones are.

Runs are add-only by default: a stray posting is counted as a skipped removal and
left in place, and a document whose rewrite would take a posting away is counted
and left alone. `--remove-stray` counts the stray postings as removals instead.
The index is read after the items, so a posting of an item created or edited in
between looks stray. Each issue or comment about to lose postings is therefore
read again first, strongly consistently, and a posting it still calls for is
kept and counted. A real run with `--remove-stray` stays refused until STUP-1214
lifts that.

Idempotent: a posting is a row whose whole content is its key, so a second run
finds nothing to add. An issue in the trash is wanted under no postings of its
own but its comments keep theirs, the state the consumer leaves.

The terms come from this checkout's code, so a real run refuses unless HEAD is at
or ahead of `origin/main`, and unless the indexing modules match `origin/main` for
production or `origin/staging` otherwise. `--skip-deploy-check` overrides only the
second check. A dry run warns about either and carries on.

Usage, from backend/:
    python scripts/reindex_issue_search.py --stage staging --dry-run
    python scripts/reindex_issue_search.py --stage staging

`--workspace <id>` limits the run. `--explain` adds the added, removed, skipped
and kept postings counted by doc and term kind. It prints counts only, never ids or text.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

GitRunner = Callable[[Sequence[str]], "subprocess.CompletedProcess[str]"]
"""Runs one git command in this checkout, given its arguments, and answers the finished process."""


@dataclass
class Tally:
    """What one run read and changed."""

    teams: int = 0
    issues: int = 0
    comments: int = 0
    docs_changed: int = 0
    added: int = 0
    removed: int = 0
    removals_skipped: int = 0
    kept_on_reread: int = 0
    documents: int = 0
    documents_changed: int = 0
    documents_skipped: int = 0
    reasons: Counter[str] = field(default_factory=Counter)


def workspace_issues(workspace_id: str) -> Iterable[Mapping[str, Any]]:
    """Every stored issue row of one workspace, whatever its team, as the raw item the stream carries."""
    from boto3.dynamodb.conditions import Key

    from app.common.db.dynamo import tables
    from app.common.db.dynamo.base import build_repository

    return build_repository(tables.ISSUES).iter_query(Key("workspace_id").eq(workspace_id))


def wanted_postings(
    repositories: Any, workspace_id: str, items: Iterable[Mapping[str, Any]], tally: Tally
) -> dict[str, dict[str, set[str]]]:
    """The terms every issue and comment of a workspace should be posted under, by team and then by doc."""
    from app.common.db.dynamo.search_index import comment_doc, comment_terms, issue_terms

    wanted: dict[str, dict[str, set[str]]] = {}
    for item in items:
        issue_id = str(item.get("issue_id") or "")
        team_id = str(item.get("team_id") or "")
        if not issue_id or not team_id:
            continue
        tally.issues += 1
        docs = wanted.setdefault(team_id, {})
        docs[issue_id] = set() if item.get("deleted_at") not in (None, "") else issue_terms(item)
        for comment in repositories.comments.iter_for_issue(workspace_id, issue_id):
            tally.comments += 1
            docs[comment_doc(comment.comment_id, issue_id)] = comment_terms({"body": comment.body})
    return wanted


def term_kind(term: str) -> str:
    """The kind of one posting term: comment, prefix, ref or word."""
    from app.common.db.dynamo.search_index import COMMENT_PREFIX, PREFIX_MARK, REF_PREFIX

    if term.startswith(COMMENT_PREFIX):
        return "comment"
    if term.startswith(PREFIX_MARK):
        return "prefix"
    if term.startswith(REF_PREFIX):
        return "ref"
    return "word"


def change_reason(direction: str, term: str, doc: str, want: set[str]) -> str:
    """One added, removed, skipped or kept posting's bucket for `--explain`: doc kind, wanted or not, term kind."""
    doc_kind = "comment" if "#" in doc else "issue"
    wanted = "wanted" if want else "unwanted"
    return f"{direction} {doc_kind}:{wanted}:{term_kind(term)}"


def current_terms(workspace_id: str, team_id: str, doc: str) -> set[str]:
    """The terms one issue or comment should be posted under in one team, read strongly consistently now.

    A comment is filed under its issue's team, or under its own row's team when
    the issue is gone, as the consumer files it.

    Args:
        workspace_id: The workspace the item is in.
        team_id: The team whose partition holds the postings.
        doc: The posting id, an issue id or a comment and issue id pair.

    Returns:
        The terms, empty when the item is gone, trashed or filed under another team.
    """
    from app.common.db.dynamo import tables
    from app.common.db.dynamo.base import build_repository
    from app.common.db.dynamo.comments import ws_issue
    from app.common.db.dynamo.search_index import comment_terms, issue_terms, split_comment_doc

    pair = split_comment_doc(doc)
    issue_id = pair[1] if pair is not None else doc
    issue = build_repository(tables.ISSUES).get({"workspace_id": workspace_id, "issue_id": issue_id}, consistent=True)
    if pair is None:
        if issue is None or issue.get("team_id") != team_id or issue.get("deleted_at") not in (None, ""):
            return set()
        return issue_terms(issue)
    comment = build_repository(tables.COMMENTS).get(
        {"ws_issue": ws_issue(workspace_id, issue_id), "comment_id": pair[0]}, consistent=True
    )
    if comment is None or (issue or comment).get("team_id") != team_id:
        return set()
    return comment_terms(comment)


def reconcile_team(
    repositories: Any,
    workspace_id: str,
    team_id: str,
    wanted: Mapping[str, set[str]],
    tally: Tally,
    *,
    dry_run: bool,
    remove_stray: bool,
) -> None:
    """Add one team's missing postings and, only when asked, remove its stray ones.

    A stray posting is removed only after its issue or comment is read again and
    no longer calls for it.

    Args:
        repositories: The repositories to read from and write to.
        workspace_id: The workspace the team is in.
        team_id: The team whose partition is reconciled.
        wanted: The terms each doc should be posted under.
        tally: The running counts, updated in place.
        dry_run: Whether to count without writing.
        remove_stray: Whether stray postings are removed rather than counted as skipped.
    """
    held: dict[str, set[str]] = {}
    for term, doc in repositories.search_index.iter_team(workspace_id, team_id):
        held.setdefault(doc, set()).add(term)
    for doc in sorted(set(wanted) | set(held)):
        want = wanted.get(doc, set())
        have = held.get(doc, set())
        appeared = want - have
        stray = have - want
        kept = stray & current_terms(workspace_id, team_id, doc) if remove_stray and stray else set[str]()
        departed = stray - kept if remove_stray else set[str]()
        skipped = stray - departed - kept
        tally.added += len(appeared)
        tally.removed += len(departed)
        tally.removals_skipped += len(skipped)
        tally.kept_on_reread += len(kept)
        for direction, terms in (("added", appeared), ("removed", departed), ("skipped", skipped), ("kept", kept)):
            for term in terms:
                tally.reasons[change_reason(direction, term, doc, want)] += 1
        if not appeared and not departed:
            continue
        tally.docs_changed += 1
        if not dry_run:
            repositories.search_index.apply(workspace_id, team_id, doc, appeared=appeared, departed=departed)


def reterm_documents(repositories: Any, workspace_id: str, tally: Tally, *, dry_run: bool, remove_stray: bool) -> None:
    """Rewrite the stored search terms of every document of one workspace whose terms are out of date.

    The consumer unposts whatever a rewrite drops, so an add-only run leaves a
    document alone when its new terms would take a posting away. A document that
    looks out of date is read again first, so an edit made since the list was
    read is not overwritten with older terms.

    Args:
        repositories: The repositories to read from and write to.
        workspace_id: The workspace whose documents are checked.
        tally: The running counts, updated in place.
        dry_run: Whether to count without writing.
        remove_stray: Whether a rewrite may take postings away.
    """
    from app.common.db.dynamo.search_index import document_own_terms
    from app.common.documents import document_terms

    for listed in repositories.documents.list_for_workspace(workspace_id, max_items=100_000):
        tally.documents += 1
        listed_body = repositories.documents.get_body(workspace_id, listed.document_id)
        if document_terms(listed.title, listed_body.body if listed_body is not None else "") == sorted(listed.terms):
            continue
        current = repositories.documents.get(workspace_id, listed.document_id)
        if current is None:
            continue
        document, body = current
        terms = document_terms(document.title, body.body)
        if terms == sorted(document.terms):
            continue
        lost = document_own_terms(document.title, document.terms) - document_own_terms(document.title, terms)
        if lost and not remove_stray:
            tally.documents_skipped += 1
            continue
        tally.documents_changed += 1
        if not dry_run:
            repositories.documents.set_terms(document, terms)


def reindex_workspace(
    repositories: Any,
    workspace_id: str,
    items: Iterable[Mapping[str, Any]],
    tally: Tally,
    *,
    dry_run: bool,
    remove_stray: bool,
) -> None:
    """Reconcile every live team of one workspace, any team an issue still names, and its documents.

    Args:
        repositories: The repositories to read from and write to.
        workspace_id: The workspace to reconcile.
        items: The workspace's stored issue rows.
        tally: The running counts, updated in place.
        dry_run: Whether to count without writing.
        remove_stray: Whether stray postings are removed rather than counted as skipped.
    """
    wanted = wanted_postings(repositories, workspace_id, items, tally)
    teams = {team.team_id for team in repositories.teams.list_for_workspace(workspace_id, limit=1000)}
    for team_id in sorted(teams | set(wanted)):
        tally.teams += 1
        reconcile_team(
            repositories,
            workspace_id,
            team_id,
            wanted.get(team_id, {}),
            tally,
            dry_run=dry_run,
            remove_stray=remove_stray,
        )
    reterm_documents(repositories, workspace_id, tally, dry_run=dry_run, remove_stray=remove_stray)


INDEXING_MODULES = (
    "app/common/db/dynamo/search_index.py",
    "app/domains/views/consumers/search.py",
    "app/common/documents.py",
)
"""The files, relative to backend/, whose code decides what a posting or a document term is."""


def deployed_branch(stage: str) -> str:
    """The branch a stage deploys from: `main` for production, `staging` for every other stage."""
    return "main" if stage == "production" else "staging"


def run_git(arguments: Sequence[str]) -> subprocess.CompletedProcess[str]:
    """Run one git command in this checkout's backend directory.

    Args:
        arguments: The git arguments, without `git` itself.

    Returns:
        The finished process, whatever its exit code.
    """
    backend = Path(__file__).resolve().parents[1]
    return subprocess.run(["git", *arguments], cwd=backend, capture_output=True, text=True, check=False)


def deploy_drift(stage: str, git: GitRunner = run_git) -> str | None:
    """Why this checkout's indexing code may not match what the stage runs.

    Args:
        stage: The environment about to be reindexed.
        git: Runs the git commands.

    Returns:
        The reason, or `None` when the indexing code matches.
    """
    branch = deployed_branch(stage)
    if git(["fetch", "--quiet", "origin", branch]).returncode != 0:
        return f"could not fetch origin/{branch} to compare the indexing code"
    code = git(["diff", "--quiet", f"origin/{branch}", "--", *INDEXING_MODULES]).returncode
    if code == 0:
        return None
    if code == 1:
        return f"the indexing code differs from origin/{branch}, which {stage} runs"
    return f"could not compare the indexing code with origin/{branch}"


def behind_main(git: GitRunner = run_git) -> str | None:
    """Why this checkout may be missing commits that are on `origin/main`.

    Args:
        git: Runs the git commands.

    Returns:
        The reason, with how many commits HEAD is behind, or `None` when HEAD is
        at or ahead of `origin/main`.
    """
    if git(["fetch", "--quiet", "origin", "main"]).returncode != 0:
        return "could not fetch origin/main to check this checkout is current"
    code = git(["merge-base", "--is-ancestor", "origin/main", "HEAD"]).returncode
    if code == 0:
        return None
    count = git(["rev-list", "--count", "HEAD..origin/main"])
    if code != 1 or count.returncode != 0:
        return "could not compare HEAD with origin/main"
    return f"HEAD is {count.stdout.strip()} commits behind origin/main"


def workspace_ids() -> list[str]:
    """Every workspace in this environment, read by a scan of the workspaces table."""
    from app.common.db.dynamo import tables
    from app.common.db.dynamo.base import build_repository

    return sorted(str(item["id"]) for item in build_repository(tables.WORKSPACES).iter_scan() if "alias_of" not in item)


def run(repositories: Any, workspaces: Sequence[str], *, dry_run: bool, remove_stray: bool = False) -> Tally:
    """Reindex each named workspace, adding postings only unless `remove_stray` is set.

    Args:
        repositories: The repositories to read from and write to.
        workspaces: The workspace ids to reindex.
        dry_run: Whether to count without writing.
        remove_stray: Whether stray postings are removed rather than counted as skipped.

    Returns:
        What the run read and changed.
    """
    tally = Tally()
    for workspace_id in workspaces:
        reindex_workspace(
            repositories,
            workspace_id,
            workspace_issues(workspace_id),
            tally,
            dry_run=dry_run,
            remove_stray=remove_stray,
        )
    return tally


def checkout_problems(stage: str, *, skip_deploy_check: bool, git: GitRunner) -> list[str]:
    """Every reason this checkout should not write to a stage's index.

    Args:
        stage: The environment about to be reindexed.
        skip_deploy_check: Whether to leave out the indexing code comparison.
        git: Runs the git commands.

    Returns:
        The reasons, empty when the checkout is fit for a real run.
    """
    behind = behind_main(git)
    drift = None if skip_deploy_check else deploy_drift(stage, git)
    return [problem for problem in (behind, drift) if problem is not None]


def main(argv: Optional[Sequence[str]] = None, *, git: GitRunner = run_git) -> int:
    """Parse the flags, check the checkout, bind the stage's tables and run.

    Args:
        argv: The command line arguments, or `None` for the process's own.
        git: Runs the git commands the checkout checks need.

    Returns:
        The exit code: 0 after a run, 2 when a real run is refused.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--stage", required=True, help="The environment whose tables to read, such as staging")
    parser.add_argument("--workspace", action="append", default=[], help="Limit the run to this workspace id")
    parser.add_argument("--dry-run", action="store_true", help="Count what would change and write nothing")
    parser.add_argument(
        "--remove-stray",
        action="store_true",
        help="Remove stray postings instead of only adding missing ones; dry runs only until STUP-1214 allows it",
    )
    parser.add_argument("--explain", action="store_true", help="Also print the changed postings counted by kind")
    parser.add_argument(
        "--skip-deploy-check",
        action="store_true",
        help="Run even when the indexing code differs from the branch the stage deploys from",
    )
    arguments = parser.parse_args(argv)
    if arguments.remove_stray and not arguments.dry_run:
        print(
            "refusing to reindex: --remove-stray can delete live postings and is disabled for real runs until"
            " STUP-1214 lifts it; drop the flag to add only, or pass --dry-run",
            file=sys.stderr,
        )
        return 2
    problems = checkout_problems(arguments.stage, skip_deploy_check=arguments.skip_deploy_check, git=git)
    for problem in problems:
        print(f"{'warning' if arguments.dry_run else 'refusing to reindex'}: {problem}", file=sys.stderr)
    if problems and not arguments.dry_run:
        return 2
    os.environ["DYNAMODB_TABLE_PREFIX"] = f"standupless-{arguments.stage}"
    from app.common.api.dependencies.repositories import ALL_REPOSITORY_NAMES, build_bundle

    repositories = build_bundle(ALL_REPOSITORY_NAMES, name="reindex-issue-search")
    workspaces = arguments.workspace or workspace_ids()
    tally = run(repositories, workspaces, dry_run=arguments.dry_run, remove_stray=arguments.remove_stray)
    print(
        ("dry-run " if arguments.dry_run else "")
        + f"workspaces={len(workspaces)} teams={tally.teams} issues={tally.issues} comments={tally.comments}"
        + f" docs_changed={tally.docs_changed} postings_added={tally.added} postings_removed={tally.removed}"
        + f" postings_removal_skipped={tally.removals_skipped} postings_kept_on_reread={tally.kept_on_reread}"
        + f" documents={tally.documents} documents_changed={tally.documents_changed}"
        + f" documents_skipped={tally.documents_skipped}"
    )
    if arguments.explain:
        for reason, count in sorted(tally.reasons.items()):
            print(f"{reason}={count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
