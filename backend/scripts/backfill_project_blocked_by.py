"""Give every existing project dependency its blocked-by row, then switch readers onto them.

A dependency is stored as `project_relation#<blocker>#<blocked>`, which a blocker
answers by prefix. The project list reads the dependencies of its page's projects
alone, so it also needs the blocked project's side: a `project_blocked_by#<blocked>#<blocker>`
row written beside every dependency. Dependencies saved from the release that
added those rows carry one; this writes the rows for the dependencies saved
before, and removes any blocked-by row whose dependency is gone.

Once every dependency has its row, the run writes the marker that switches the
project list from reading every dependency of the workspace onto the per-project
reads. Until that marker exists, readers keep the whole-workspace read, so
deploying the release before this runs changes nothing a caller sees.

Idempotent: a dependency whose blocked-by row is already stored is skipped, so a
second run writes nothing. Run it once per environment after the release is
deployed there.

Usage, from backend/:
    python scripts/backfill_project_blocked_by.py --stage staging --dry-run
    python scripts/backfill_project_blocked_by.py --stage staging

It prints counts only, never ids or values.
"""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable, Mapping, Optional, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if TYPE_CHECKING:
    from app.common.db.dynamo.planning import PlanningRepository, ProjectRelation


@dataclass
class Tally:
    """What one run read and wrote.

    Attributes:
        relations: Dependencies read.
        written: Blocked-by rows written for dependencies that lacked one.
        skipped: Dependencies whose blocked-by row was already stored.
        removed: Blocked-by rows removed because their dependency is gone.
    """

    relations: int = 0
    written: int = 0
    skipped: int = 0
    removed: int = 0


def stored_rows() -> Iterable[Mapping[str, Any]]:
    """Every planning row in this environment, read by a scan of the planning table.

    Returns:
        The rows, read lazily page by page.
    """
    from app.common.db.dynamo import tables
    from app.common.db.dynamo.base import build_repository

    return build_repository(tables.PLANNING).iter_scan()


def run(planning: PlanningRepository, items: Iterable[Mapping[str, Any]], *, dry_run: bool) -> Tally:
    """Write the missing blocked-by row of each dependency and remove the orphaned ones.

    Args:
        planning: The repository whose rows are written.
        items: The stored planning rows to consider.
        dry_run: Count what would be written and write nothing.

    Returns:
        What the run read and wrote.
    """
    from app.common.db.dynamo.planning import (
        as_project_relation,
        blocked_by_key,
        is_blocked_by,
        is_project_relation,
        relation_of_blocked_by,
    )

    relations: dict[tuple[str, str], ProjectRelation] = {}
    blocked_by: dict[tuple[str, str], ProjectRelation] = {}
    for item in items:
        if is_project_relation(item):
            relation = as_project_relation(item)
            relations[(relation.workspace_id, relation.planning_key)] = relation
        elif is_blocked_by(item):
            relation = relation_of_blocked_by(item)
            blocked_by[(relation.workspace_id, relation.planning_key)] = relation

    tally = Tally(relations=len(relations))
    for key, relation in relations.items():
        if key in blocked_by:
            tally.skipped += 1
            continue
        if not dry_run:
            planning.put_blocked_by(relation)
        tally.written += 1
    for key, relation in blocked_by.items():
        if key in relations:
            continue
        if not dry_run:
            planning.delete(relation.workspace_id, blocked_by_key(relation.project_id, relation.target_project_id))
        tally.removed += 1
    return tally


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Parse the flags, bind the stage's tables, write every missing row and the marker.

    Args:
        argv: The command line arguments, or `None` for the process's own.

    Returns:
        0 on success.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--stage", required=True, help="The environment whose tables to read, such as staging")
    parser.add_argument("--dry-run", action="store_true", help="Count what would be written and write nothing")
    arguments = parser.parse_args(argv)
    os.environ["DYNAMODB_TABLE_PREFIX"] = f"standupless-{arguments.stage}"
    from app.common.db.dynamo.planning import PlanningRepository

    planning = PlanningRepository()
    tally = run(planning, stored_rows(), dry_run=arguments.dry_run)
    print(
        ("dry-run " if arguments.dry_run else "")
        + f"relations={tally.relations} written={tally.written} skipped={tally.skipped} removed={tally.removed}"
    )
    if not arguments.dry_run:
        planning.mark_blocked_by_ready()
        print("marker written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
