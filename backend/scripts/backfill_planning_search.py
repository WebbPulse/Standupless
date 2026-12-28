"""Post every existing project, initiative and document to the search index, then switch search onto it.

The search consumer posts projects, initiatives and documents from the planning
stream from the release that added their postings, so a row written before then
is posted only when it is next edited. This posts each stored row exactly as the
consumer would have, documents under their parent's current name too, and then
writes the marker that moves search off its read of every row.

Idempotent: a posting is a row whose whole content is its key, so a second run
puts the same rows again and changes nothing. Run it once per environment, after
the planning stream is wired to the search consumer there, so every later write
keeps the postings current. A run limited by `--workspace` or `--dry-run` never
writes the marker.

Usage, from backend/:
    python scripts/backfill_planning_search.py --stage staging --dry-run
    python scripts/backfill_planning_search.py --stage staging

It prints counts only, never ids or text.
"""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

DOCUMENT_SCAN_MAX = 1_000_000
"""The most documents one workspace's run reads, far past any workspace so none is cut short."""

TEAM_SCAN_MAX = 10_000
"""The most teams one workspace's run reads for the names its team documents post."""


@dataclass
class Tally:
    """What one run read and wrote."""

    projects: int = 0
    initiatives: int = 0
    documents: int = 0
    postings: int = 0

    def add(self, other: "Tally") -> None:
        """Fold another run's counts into this one.

        Args:
            other: The counts to add.
        """
        self.projects += other.projects
        self.initiatives += other.initiatives
        self.documents += other.documents
        self.postings += other.postings


def index_workspace(repositories: Any, workspace_id: str, *, dry_run: bool = False) -> Tally:
    """Post every project, initiative and document of one workspace under its planning slot.

    Args:
        repositories: A bundle carrying the planning, documents, teams and search index repositories.
        workspace_id: The workspace to post.
        dry_run: Count what would be written and write nothing.

    Returns:
        How many rows were posted and how many postings they hold.
    """
    from app.common.db.dynamo.search_index import (
        PLANNING,
        document_doc,
        document_own_terms,
        initiative_terms,
        parent_name_terms,
        project_terms,
    )

    tally = Tally()
    names: dict[tuple[str, str], str] = {}

    def post(doc: str, terms: set[str]) -> None:
        """Write one row's postings, unless this is a dry run."""
        tally.postings += len(terms)
        if not dry_run and terms:
            repositories.search_index.apply(workspace_id, PLANNING, doc, appeared=terms, departed=set())

    for project in repositories.planning.list_projects(workspace_id):
        names[("project", project.project_id)] = project.name
        post(project.project_id, project_terms(project.name, project.description))
        tally.projects += 1
    for initiative in repositories.planning.list_initiatives(workspace_id):
        names[("initiative", initiative.initiative_id)] = initiative.name
        post(initiative.initiative_id, initiative_terms(initiative.name, initiative.description))
        tally.initiatives += 1
    for team in repositories.teams.list_for_workspace(workspace_id, limit=TEAM_SCAN_MAX):
        names[("team", team.team_id)] = team.name
    for document in repositories.documents.list_for_workspace(workspace_id, max_items=DOCUMENT_SCAN_MAX):
        name = names.get((document.parent_kind, document.parent_id))
        terms = document_own_terms(document.title, document.terms)
        if name is not None:
            terms |= parent_name_terms(name)
        post(document_doc(document.document_id, document.parent_kind, document.parent_id), terms)
        tally.documents += 1
    return tally


def workspace_ids() -> list[str]:
    """Every workspace in this environment, read by a scan of the workspaces table."""
    from app.common.db.dynamo import tables
    from app.common.db.dynamo.base import build_repository

    return sorted(str(item["id"]) for item in build_repository(tables.WORKSPACES).iter_scan() if "alias_of" not in item)


def run(repositories: Any, workspaces: Sequence[str], *, dry_run: bool, mark_ready: bool) -> Tally:
    """Post every named workspace, then write the marker when asked to and this is not a dry run.

    Args:
        repositories: The bundle to read and write through.
        workspaces: The workspaces to post.
        dry_run: Count what would be written and write nothing.
        mark_ready: Whether the run covered every workspace, so search may switch onto the postings.

    Returns:
        The counts over every workspace.
    """
    tally = Tally()
    for workspace_id in workspaces:
        tally.add(index_workspace(repositories, workspace_id, dry_run=dry_run))
    if mark_ready and not dry_run:
        repositories.search_index.mark_planning_ready()
    return tally


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Parse the flags, bind the stage's tables and run.

    Args:
        argv: The command line, the process's own when `None`.

    Returns:
        The exit status.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--stage", required=True, help="The environment whose tables to read, such as staging")
    parser.add_argument("--workspace", action="append", default=[], help="Limit the run to this workspace id")
    parser.add_argument("--dry-run", action="store_true", help="Count what would be written and write nothing")
    arguments = parser.parse_args(argv)
    os.environ["DYNAMODB_TABLE_PREFIX"] = f"standupless-{arguments.stage}"
    from app.common.api.dependencies.repositories import ALL_REPOSITORY_NAMES, build_bundle

    repositories = build_bundle(ALL_REPOSITORY_NAMES, name="backfill-planning-search")
    workspaces = arguments.workspace or workspace_ids()
    tally = run(repositories, workspaces, dry_run=arguments.dry_run, mark_ready=not arguments.workspace)
    print(
        ("dry-run " if arguments.dry_run else "")
        + f"workspaces={len(workspaces)} projects={tally.projects} initiatives={tally.initiatives}"
        + f" documents={tally.documents} postings_written={tally.postings}"
        + (" marked_ready" if not arguments.workspace and not arguments.dry_run else "")
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
