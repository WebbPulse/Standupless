"""Post every existing project, initiative and document to the search index, then switch search onto it.

The search consumer posts projects, initiatives and documents from the planning
stream from the release that added their postings, so a row written before then
is posted only when it is next edited. This posts each stored row exactly as the
consumer would have, documents under their parent's current name too, and then
writes the marker that moves search off its read of every row.

The stream posts only what an edit changed, so a word posted here from text that
was edited in the meantime would never be taken away again. Every workspace is
therefore read again once all of them are posted, and whatever no longer matches
is corrected, until a read finds nothing to correct.

Those reads may lag an edit, and they compare the rows with what this run posted
rather than with what is stored. So the stored postings are then compared with the
rows once more, every read strongly consistent, and the marker is written only when
they match. A row edited moments before that check, whose postings the consumer has
not moved yet, counts as a difference: the run exits 1 and is simply run again.

What is already posted is read first, so a run also takes away the stale postings
an earlier one left. A dry run counts them as `stale`, and the ones not posted yet
as `missing`.

Idempotent: a second run finds every posting in place and writes nothing. Run it once per environment, after
the planning stream is wired to the search consumer there, so every later write
keeps the postings current. A run limited by `--workspace` or `--dry-run` never
writes the marker.

Usage, from backend/:
    python scripts/backfill_planning_search.py --stage staging --dry-run
    python scripts/backfill_planning_search.py --stage staging
    python scripts/backfill_planning_search.py --stage staging --clear-marker

`--clear-marker` is the way back: it deletes the marker alone, and every running
process returns to reading every row within a minute. The postings stay.

It prints counts only, never ids or text.
"""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

DOCUMENT_SCAN_MAX = 1_000_000
"""The most documents one workspace's run reads, far past any workspace so none is cut short."""

INITIATIVE_SCAN_MAX = 1_000_000
"""The most initiatives one workspace's run reads, far past any workspace so none loses its postings."""

TEAM_SCAN_MAX = 10_000
"""The most teams one workspace's run reads for the names its team documents post."""


SETTLE_PASSES = 5
"""How many times one run reads everything again before it leaves search unmarked."""


@dataclass
class Tally:
    """What one run read and wrote.

    Attributes:
        projects: Projects posted.
        initiatives: Initiatives posted.
        documents: Documents posted.
        postings: Postings those rows hold.
        missing: Those postings that were not stored yet.
        stale: Stored postings that no row holds any more.
        corrected: Rows whose text changed while the run was posting, put right afterwards.
        settled: Whether the last read found every posted row current.
        unposted: Postings the final check found missing from the index.
        leftover: Postings the final check found stored that no row holds.
    """

    projects: int = 0
    initiatives: int = 0
    documents: int = 0
    postings: int = 0
    missing: int = 0
    stale: int = 0
    corrected: int = 0
    settled: bool = True
    unposted: int = 0
    leftover: int = 0

    @property
    def verified(self) -> bool:
        """Whether the rows settled and the final check found the stored postings matching them."""
        return self.settled and not self.unposted and not self.leftover

    def add(self, other: "Tally") -> None:
        """Fold another run's counts into this one.

        Args:
            other: The counts to add.
        """
        self.projects += other.projects
        self.initiatives += other.initiatives
        self.documents += other.documents
        self.postings += other.postings
        self.missing += other.missing
        self.stale += other.stale


@dataclass
class WorkspaceTerms:
    """The postings every planning row of one workspace should hold now.

    Attributes:
        tally: How many rows and postings there are.
        terms: Each row's posted name mapped to its terms.
    """

    tally: Tally = field(default_factory=Tally)
    terms: dict[str, set[str]] = field(default_factory=dict)

    def add(self, doc: str, terms: set[str]) -> None:
        """Record one row's terms.

        Args:
            doc: The name the row is posted under.
            terms: The terms its current text holds.
        """
        self.terms[doc] = terms
        self.tally.postings += len(terms)


def read_terms(repositories: Any, workspace_id: str, *, consistent: bool = False) -> WorkspaceTerms:
    """Work out the postings of every project, initiative and document of one workspace.

    Args:
        repositories: A bundle carrying the planning, documents and teams repositories.
        workspace_id: The workspace to read.
        consistent: Read every row strongly consistently.

    Returns:
        Each row's terms and the counts.
    """
    from app.common.db.dynamo.search_index import (
        document_doc,
        document_own_terms,
        initiative_terms,
        parent_name_terms,
        project_terms,
    )

    found = WorkspaceTerms()
    names: dict[tuple[str, str], str] = {}
    for project in repositories.planning.list_projects(workspace_id, consistent=consistent):
        names[("project", project.project_id)] = project.name
        found.add(project.project_id, project_terms(project.name, project.description))
        found.tally.projects += 1
    for initiative in repositories.planning.list_initiatives(
        workspace_id, max_items=INITIATIVE_SCAN_MAX, consistent=consistent
    ):
        names[("initiative", initiative.initiative_id)] = initiative.name
        found.add(initiative.initiative_id, initiative_terms(initiative.name, initiative.description))
        found.tally.initiatives += 1
    for team in repositories.teams.list_for_workspace(workspace_id, limit=TEAM_SCAN_MAX, consistent=consistent):
        names[("team", team.team_id)] = team.name
    for document in repositories.documents.list_for_workspace(
        workspace_id, max_items=DOCUMENT_SCAN_MAX, consistent=consistent
    ):
        name = names.get((document.parent_kind, document.parent_id))
        terms = document_own_terms(document.title, document.terms)
        if name is not None:
            terms |= parent_name_terms(name)
        found.add(document_doc(document.document_id, document.parent_kind, document.parent_id), terms)
        found.tally.documents += 1
    return found


def post_terms(
    repositories: Any, workspace_id: str, wanted: Mapping[str, set[str]], held: Mapping[str, set[str]]
) -> int:
    """Move one workspace's postings from what was posted to what its rows hold now.

    Args:
        repositories: A bundle carrying the search index repository.
        workspace_id: The workspace to post.
        wanted: Each row's current terms.
        held: Each row's terms as this run last posted them.

    Returns:
        How many rows were written.
    """
    from app.common.db.dynamo.search_index import PLANNING

    written = 0
    for doc in sorted(wanted.keys() | held.keys()):
        now, before = wanted.get(doc, set()), held.get(doc, set())
        if now == before:
            continue
        repositories.search_index.apply(workspace_id, PLANNING, doc, appeared=now - before, departed=before - now)
        written += 1
    return written


def stored_terms(repositories: Any, workspace_id: str, *, consistent: bool = False) -> dict[str, set[str]]:
    """Read the terms posted now for every planning row of one workspace.

    Args:
        repositories: A bundle carrying the search index repository.
        workspace_id: The workspace to read.
        consistent: Read the postings strongly consistently.

    Returns:
        Each posted name mapped to its terms.
    """
    from app.common.db.dynamo.search_index import PLANNING

    stored: dict[str, set[str]] = {}
    for term, doc in repositories.search_index.iter_team(workspace_id, PLANNING, consistent=consistent):
        stored.setdefault(doc, set()).add(term)
    return stored


def count_differences(wanted: Mapping[str, set[str]], stored: Mapping[str, set[str]]) -> tuple[int, int]:
    """Count where the stored postings and the rows disagree.

    Args:
        wanted: Each row's current terms.
        stored: Each posted name's stored terms.

    Returns:
        How many postings the rows hold that are not stored, and how many are stored that no row holds.
    """
    missing = stale = 0
    for doc in wanted.keys() | stored.keys():
        now, before = wanted.get(doc, set()), stored.get(doc, set())
        missing += len(now - before)
        stale += len(before - now)
    return missing, stale


def check_stored(repositories: Any, workspaces: Sequence[str]) -> tuple[int, int]:
    """Compare every workspace's stored postings with its rows, each read strongly consistent.

    Args:
        repositories: A bundle carrying the planning, documents, teams and search index repositories.
        workspaces: The workspaces to compare.

    Returns:
        How many postings are not stored that should be, and how many are stored that should not.
    """
    missing = stale = 0
    for workspace_id in workspaces:
        stored = stored_terms(repositories, workspace_id, consistent=True)
        wanted = read_terms(repositories, workspace_id, consistent=True).terms
        unposted, leftover = count_differences(wanted, stored)
        missing += unposted
        stale += leftover
    return missing, stale


def index_workspace(repositories: Any, workspace_id: str, *, dry_run: bool = False) -> WorkspaceTerms:
    """Make the postings of one workspace's projects, initiatives and documents match its rows.

    Args:
        repositories: A bundle carrying the planning, documents, teams and search index repositories.
        workspace_id: The workspace to post.
        dry_run: Count the differences and write nothing.

    Returns:
        The terms its rows hold and the counts.
    """
    stored = stored_terms(repositories, workspace_id)
    found = read_terms(repositories, workspace_id)
    found.tally.missing, found.tally.stale = count_differences(found.terms, stored)
    if not dry_run:
        post_terms(repositories, workspace_id, found.terms, stored)
    return found


def settle(repositories: Any, posted: dict[str, WorkspaceTerms]) -> tuple[int, bool]:
    """Read every posted workspace again and correct what changed, until nothing has.

    Args:
        repositories: A bundle carrying the planning, documents, teams and search index repositories.
        posted: Each workspace's terms as this run last posted them, kept up to date here.

    Returns:
        How many rows were corrected, and whether the last read found nothing to correct.
    """
    corrected = 0
    for _ in range(SETTLE_PASSES):
        changed = 0
        for workspace_id, held in posted.items():
            found = read_terms(repositories, workspace_id)
            changed += post_terms(repositories, workspace_id, found.terms, held.terms)
            posted[workspace_id] = found
        corrected += changed
        if not changed:
            return corrected, True
    return corrected, False


def workspace_ids() -> list[str]:
    """Every workspace in this environment, read by a scan of the workspaces table."""
    from app.common.db.dynamo import tables
    from app.common.db.dynamo.base import build_repository

    return sorted(str(item["id"]) for item in build_repository(tables.WORKSPACES).iter_scan() if "alias_of" not in item)


def run(repositories: Any, workspaces: Sequence[str], *, dry_run: bool, mark_ready: bool) -> Tally:
    """Post every named workspace, check what is stored, then write the marker when asked to and everything matches.

    Args:
        repositories: The bundle to read and write through.
        workspaces: The workspaces to post.
        dry_run: Count what would be written and write nothing.
        mark_ready: Whether the run covered every workspace, so search may switch onto the postings.

    Returns:
        The counts over every workspace.
    """
    tally = Tally()
    posted: dict[str, WorkspaceTerms] = {}
    for workspace_id in workspaces:
        found = index_workspace(repositories, workspace_id, dry_run=dry_run)
        tally.add(found.tally)
        posted[workspace_id] = found
    if not dry_run:
        tally.corrected, tally.settled = settle(repositories, posted)
        if tally.settled:
            tally.unposted, tally.leftover = check_stored(repositories, workspaces)
    if mark_ready and not dry_run and tally.verified:
        repositories.search_index.mark_planning_ready()
    return tally


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Parse the flags, bind the stage's tables and run.

    Args:
        argv: The command line, the process's own when `None`.

    Returns:
        0 on success, 1 when rows kept changing or the final check found a difference, and search was not marked ready.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--stage", required=True, help="The environment whose tables to read, such as staging")
    parser.add_argument("--workspace", action="append", default=[], help="Limit the run to this workspace id")
    parser.add_argument("--dry-run", action="store_true", help="Count what would be written and write nothing")
    parser.add_argument("--clear-marker", action="store_true", help="Delete the marker alone and post nothing")
    arguments = parser.parse_args(argv)
    if arguments.clear_marker and (arguments.workspace or arguments.dry_run):
        parser.error("--clear-marker takes no --workspace or --dry-run")
    os.environ["DYNAMODB_TABLE_PREFIX"] = f"standupless-{arguments.stage}"
    from app.common.api.dependencies.repositories import ALL_REPOSITORY_NAMES, build_bundle

    repositories = build_bundle(ALL_REPOSITORY_NAMES, name="backfill-planning-search")
    if arguments.clear_marker:
        print("marker cleared" if repositories.search_index.clear_planning_ready() else "no marker to clear")
        return 0
    workspaces = arguments.workspace or workspace_ids()
    tally = run(repositories, workspaces, dry_run=arguments.dry_run, mark_ready=not arguments.workspace)
    print(
        ("dry-run " if arguments.dry_run else "")
        + f"workspaces={len(workspaces)} projects={tally.projects} initiatives={tally.initiatives}"
        + f" documents={tally.documents} postings={tally.postings}"
        + f" missing={tally.missing} stale={tally.stale} corrected={tally.corrected}"
        + ("" if arguments.dry_run else f" check_missing={tally.unposted} check_stale={tally.leftover}")
        + (" marked_ready" if tally.verified and not arguments.workspace and not arguments.dry_run else "")
    )
    if not tally.settled:
        print("rows kept changing: search not marked ready, rerun to finish them")
        return 1
    if not tally.verified:
        print("stored postings do not match the rows: search not marked ready, rerun to finish them")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
