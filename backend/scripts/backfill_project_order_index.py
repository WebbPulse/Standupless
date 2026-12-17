"""Give every existing project row the attribute the project list index reads, then switch readers onto it.

The project list reads one page at a time off the planning table's
`workspace_id-project_order-index`, which a row joins only when it carries
`project_order`. Rows saved from the release that added the index carry it; this
stamps the rows saved before. Stranded `project#<id>#cycle#` rows and project rows
from before projects spanned teams are not current projects and are left out of
the index, which is how the list skips them.

Once every row is stamped and the index is active, the run writes the marker
that switches the project list from the project prefix onto the index. Until
that marker exists, readers keep the prefix read, so deploying the release
before this runs changes nothing a caller sees.

Idempotent: a row already carrying the right value is skipped, so a second run
writes nothing. Run it once per environment after the release is deployed there.

Usage, from backend/:
    python scripts/backfill_project_order_index.py --stage staging --dry-run
    python scripts/backfill_project_order_index.py --stage staging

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
    from app.common.db.dynamo.planning import PlanningRepository

ACTIVE = "ACTIVE"


@dataclass
class Tally:
    """What one run read and wrote.

    Attributes:
        rows: Rows under a project prefix that were read.
        stamped: Rows given `project_order`.
        skipped: Rows already stamped, not current projects, or gone since read.
    """

    rows: int = 0
    stamped: int = 0
    skipped: int = 0


def stored_rows() -> Iterable[Mapping[str, Any]]:
    """Every planning row in this environment, read by a scan of the planning table.

    Returns:
        The rows, read lazily page by page.
    """
    from app.common.db.dynamo import tables
    from app.common.db.dynamo.base import build_repository

    return build_repository(tables.PLANNING).iter_scan()


def index_status(index_name: str) -> str:
    """One index's status on this environment's planning table.

    Args:
        index_name: The global secondary index to look up.

    Returns:
        `ACTIVE` once the index serves reads, otherwise its build status or `MISSING`.
    """
    from app.common.db.dynamo import tables
    from app.common.db.dynamo.client import get_client, table_name

    described = get_client().describe_table(TableName=table_name(tables.PLANNING))
    for index in described["Table"].get("GlobalSecondaryIndexes", []):
        if index.get("IndexName") == index_name:
            return str(index.get("IndexStatus", "MISSING"))
    return "MISSING"


def run(planning: PlanningRepository, items: Iterable[Mapping[str, Any]], *, dry_run: bool) -> Tally:
    """Stamp each current project row that lacks the right `project_order`.

    Args:
        planning: The repository whose rows are stamped.
        items: The stored planning rows to consider.
        dry_run: Count what would be written and write nothing.

    Returns:
        What the run read and wrote.
    """
    from app.common.db.dynamo.planning import (
        PROJECT_KEY_PREFIX,
        PROJECT_ORDER_ATTRIBUTE,
        as_project,
        is_current_project,
        project_order,
    )

    tally = Tally()
    for item in items:
        if not str(item.get("planning_key", "")).startswith(PROJECT_KEY_PREFIX):
            continue
        tally.rows += 1
        if not is_current_project(item) or item.get(PROJECT_ORDER_ATTRIBUTE) == project_order(as_project(item)):
            tally.skipped += 1
            continue
        if dry_run or planning.stamp_project_order(item):
            tally.stamped += 1
        else:
            tally.skipped += 1
    return tally


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Parse the flags, bind the stage's tables, stamp every row and write the marker.

    Args:
        argv: The command line arguments, or `None` for the process's own.

    Returns:
        0 on success, 1 when the index is not active yet and the marker was not written.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--stage", required=True, help="The environment whose tables to read, such as staging")
    parser.add_argument("--dry-run", action="store_true", help="Count what would be written and write nothing")
    arguments = parser.parse_args(argv)
    os.environ["DYNAMODB_TABLE_PREFIX"] = f"standupless-{arguments.stage}"
    from app.common.db.dynamo.planning import PROJECT_ORDER_INDEX, PlanningRepository

    planning = PlanningRepository()
    tally = run(planning, stored_rows(), dry_run=arguments.dry_run)
    status = index_status(PROJECT_ORDER_INDEX)
    print(
        ("dry-run " if arguments.dry_run else "")
        + f"rows={tally.rows} stamped={tally.stamped} skipped={tally.skipped} index={status}"
    )
    if status != ACTIVE:
        print("index not active: marker not written, rerun once it is")
        return 1
    if not arguments.dry_run:
        planning.mark_project_order_ready()
        print("marker written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
