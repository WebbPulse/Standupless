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

A row edited between the scan and its stamp is read again and never overwritten
with a value worked out from its old fields. The marker waits for a run that leaves
no row unstamped.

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
from typing import TYPE_CHECKING, Any, Callable, Iterable, Mapping, Optional, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if TYPE_CHECKING:
    from app.common.db.dynamo.planning import PlanningRepository

ACTIVE = "ACTIVE"

STAMP_ATTEMPTS = 5
"""How many times one row is tried in a run before it is left for the next one."""


@dataclass
class Tally:
    """What one run read and wrote.

    Attributes:
        rows: Rows under a project prefix that were read.
        stamped: Rows given `project_order`.
        skipped: Rows already stamped, not current projects, or gone since read.
        changed: Rows an edit reached between the scan and the stamp, each read again
            and counted once more under how it ended.
        unstamped: Rows that kept changing and were left without a stamp, which holds
            the marker back.
    """

    rows: int = 0
    stamped: int = 0
    skipped: int = 0
    changed: int = 0
    unstamped: int = 0

    def stamp(
        self,
        item: Mapping[str, Any],
        write: Callable[[Mapping[str, Any]], Optional[bool]],
        reread: Callable[[Mapping[str, Any]], Optional[Mapping[str, Any]]],
    ) -> None:
        """Stamp one row and count how it ended, reading it again whenever it changed underneath.

        Args:
            item: The row, as the scan read it.
            write: Stamps a row, answering `None` when it is no longer as it was read.
            reread: The row as it stands now, or `None` once it is gone.
        """
        current: Optional[Mapping[str, Any]] = item
        for attempt in range(STAMP_ATTEMPTS):
            written = write(current) if current is not None else False
            if written is not None:
                self.stamped += int(written)
                self.skipped += int(not written)
                return
            self.changed += int(attempt == 0)
            current = reread(item)
        self.unstamped += 1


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
        if dry_run:
            tally.stamped += 1
        else:
            tally.stamp(item, planning.stamp_project_order, planning.reread)
    return tally


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Parse the flags, bind the stage's tables, stamp every row and write the marker.

    Args:
        argv: The command line arguments, or `None` for the process's own.

    Returns:
        0 on success, 1 when the marker was not written because an index is not active yet
        or rows were left unstamped.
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
        + f"rows={tally.rows} stamped={tally.stamped} skipped={tally.skipped}"
        + f" changed={tally.changed} unstamped={tally.unstamped} index={status}"
    )
    if status != ACTIVE:
        print("index not active: marker not written, rerun once it is")
        return 1
    if tally.unstamped:
        print("rows kept changing: marker not written, rerun to finish them")
        return 1
    if not arguments.dry_run:
        planning.mark_project_order_ready()
        print("marker written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
