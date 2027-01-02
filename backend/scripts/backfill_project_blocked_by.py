"""Give every existing project dependency its blocked-by row, then switch readers onto them.

A dependency is stored as `project_relation#<blocker>#<blocked>`, which a blocker
answers by prefix. The project list reads the dependencies of its page's projects
alone, so it also needs the blocked project's side: a `project_blocked_by#<blocked>#<blocker>`
row written beside every dependency. Dependencies saved from the release that
added those rows carry one; this writes the rows for the dependencies saved
before, and removes any blocked-by row whose dependency is gone.

Each write checks the dependency itself in the same transaction, so one removed or
added after the scan is never left with the wrong row. A removal deletes its two
rows separately, so the table is scanned again until a pass finds nothing to
write or remove.

Once such a pass is reached, the run writes the marker that switches the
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
from typing import TYPE_CHECKING, Any, Callable, Iterable, Mapping, Optional, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if TYPE_CHECKING:
    from app.common.db.dynamo.planning import PlanningRepository, ProjectRelation

MAX_PASSES = 5
"""How many times one run scans the table before it leaves the rest for the next run."""


@dataclass
class Tally:
    """What one run read and wrote.

    Attributes:
        relations: Dependencies read.
        written: Blocked-by rows written for dependencies that lacked one.
        skipped: Dependencies whose blocked-by row was already stored.
        removed: Blocked-by rows removed because their dependency is gone.
        changed: Writes refused because the dependency was removed or added since the scan.
    """

    relations: int = 0
    written: int = 0
    skipped: int = 0
    removed: int = 0
    changed: int = 0

    @property
    def clean(self) -> bool:
        """Whether the pass found every dependency with its row and no row without a dependency."""
        return not (self.written or self.removed or self.changed)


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
        if dry_run or planning.put_blocked_by(relation):
            tally.written += 1
        else:
            tally.changed += 1
    for key, relation in blocked_by.items():
        if key in relations:
            continue
        if dry_run or planning.remove_orphaned_blocked_by(relation):
            tally.removed += 1
        else:
            tally.changed += 1
    return tally


def settle(planning: PlanningRepository, scan: Callable[[], Iterable[Mapping[str, Any]]]) -> tuple[Tally, bool]:
    """Repeat the run over fresh scans until one finds nothing left to do.

    Args:
        planning: The repository whose rows are written.
        scan: Reads every stored planning row as it stands now.

    Returns:
        The counts, with writes summed over every pass and the rest from the last one,
        and whether the last pass was clean.
    """
    total = Tally()
    for _ in range(MAX_PASSES):
        found = run(planning, scan(), dry_run=False)
        total = Tally(
            relations=found.relations,
            written=total.written + found.written,
            skipped=found.skipped,
            removed=total.removed + found.removed,
            changed=total.changed + found.changed,
        )
        if found.clean:
            return total, True
    return total, False


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Parse the flags, bind the stage's tables, write every missing row and the marker.

    Args:
        argv: The command line arguments, or `None` for the process's own.

    Returns:
        0 on success, 1 when dependencies kept changing and the marker was not written.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--stage", required=True, help="The environment whose tables to read, such as staging")
    parser.add_argument("--dry-run", action="store_true", help="Count what would be written and write nothing")
    arguments = parser.parse_args(argv)
    os.environ["DYNAMODB_TABLE_PREFIX"] = f"standupless-{arguments.stage}"
    from app.common.db.dynamo.planning import PlanningRepository

    planning = PlanningRepository()
    if arguments.dry_run:
        tally, settled = run(planning, stored_rows(), dry_run=True), True
    else:
        tally, settled = settle(planning, stored_rows)
    print(
        ("dry-run " if arguments.dry_run else "")
        + f"relations={tally.relations} written={tally.written} skipped={tally.skipped} removed={tally.removed}"
        + f" changed={tally.changed}"
    )
    if not settled:
        print("dependencies kept changing: marker not written, rerun to finish them")
        return 1
    if not arguments.dry_run:
        planning.mark_blocked_by_ready()
        print("marker written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
