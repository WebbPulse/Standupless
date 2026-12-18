"""Stamp every existing issue with the status sort keys, then switch status group reads onto their indexes.

A status group of the issue list pages in created, priority or due order off the
issues table's `ws_team-status_created-index`, `ws_team-status_priority-index` and
`ws_team-status_due-index`. Each is ranged on a composite a row carries only once
it is written by the release that added them, so this stamps the rows written
before. The updated order reads `ws_team-status_updated-index`, which needs no
stamping.

Once every row carries the right keys and all three indexes are active, the run
writes the marker that switches status group reads onto them. Until that marker
exists the list keeps its team walk, so deploying the release before this runs
changes nothing a caller sees. A row written between the scan and its stamp is
left for the next run, and the marker waits for a run that stamps everything.

Idempotent: a row already carrying the right keys is skipped, so a second run
writes nothing. Run it on staging, then on production, after the release is
deployed there.

Usage, from backend/:
    python scripts/backfill_status_sort_indexes.py --stage staging --dry-run
    python scripts/backfill_status_sort_indexes.py --stage staging

It prints counts only, never ids or values.
"""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable, Mapping, Optional, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.backfill_project_order_index import ACTIVE  # noqa: E402

if TYPE_CHECKING:
    from app.common.db.dynamo.issues import IssueRepository


@dataclass
class Outcome:
    """What one run read, wrote and found.

    Attributes:
        rows: Issue rows read.
        stamped: Rows given the status sort keys, or that would be on a dry run.
        current: Rows already carrying the right keys.
        conflicts: Rows that changed or went between the scan and the stamp.
        statuses: Each status sort index's status, by index name.
        switched: Whether the marker is written, by this run or an earlier one.
    """

    rows: int = 0
    stamped: int = 0
    current: int = 0
    conflicts: int = 0
    statuses: dict[str, str] = field(default_factory=dict)
    switched: bool = False

    @property
    def active(self) -> bool:
        """Whether every status sort index serves reads."""
        return bool(self.statuses) and all(status == ACTIVE for status in self.statuses.values())


def index_statuses() -> dict[str, str]:
    """Each status sort index's status on this environment's issues table.

    Returns:
        `ACTIVE` once an index serves reads, otherwise its build status or `MISSING`, by index name.
    """
    from app.common.db.dynamo import tables
    from app.common.db.dynamo.client import get_client, table_name
    from app.common.db.dynamo.issues import STATUS_CREATED_INDEX, STATUS_DUE_INDEX, STATUS_PRIORITY_INDEX

    described = get_client().describe_table(TableName=table_name(tables.ISSUES))
    found = {
        str(index.get("IndexName")): str(index.get("IndexStatus", "MISSING"))
        for index in described["Table"].get("GlobalSecondaryIndexes", [])
    }
    return {
        name: found.get(name, "MISSING") for name in (STATUS_CREATED_INDEX, STATUS_PRIORITY_INDEX, STATUS_DUE_INDEX)
    }


def stored_rows() -> Iterable[Mapping[str, Any]]:
    """Every row of this environment's issues table, as stored.

    Returns:
        The rows, scanned page by page.
    """
    from app.common.db.dynamo.base import build_repository
    from app.common.db.dynamo.tables import ISSUES

    return build_repository(ISSUES).iter_scan()


def run(
    issues: IssueRepository, items: Iterable[Mapping[str, Any]], statuses: Mapping[str, str], *, dry_run: bool
) -> Outcome:
    """Stamp each row lacking the right status sort keys, and write the marker once nothing is left.

    Args:
        issues: The repository whose rows and marker are written.
        items: The stored issues table rows to consider.
        statuses: Each status sort index's status, by index name.
        dry_run: Count what would be written and write nothing.

    Returns:
        What the run read, wrote and found.
    """
    from app.common.db.dynamo.issues import as_issue, sort_order_attributes

    outcome = Outcome(statuses=dict(statuses))
    for item in items:
        if not item.get("issue_id"):
            continue
        outcome.rows += 1
        wanted = sort_order_attributes(as_issue(item))
        if all(item.get(name) == value for name, value in wanted.items()):
            outcome.current += 1
            continue
        if dry_run:
            outcome.stamped += 1
            continue
        written = issues.stamp_sort_orders(item)
        if written is None:
            outcome.conflicts += 1
        elif written:
            outcome.stamped += 1
        else:
            outcome.current += 1
    if outcome.active and not outcome.conflicts and not dry_run:
        issues.mark_status_sort_ready()
        outcome.switched = True
    return outcome


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Parse the flags, bind the stage's tables, stamp every row and write the marker.

    Args:
        argv: The command line arguments, or `None` for the process's own.

    Returns:
        0 on success, 1 when an index is not active yet or a row needs another run.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--stage", required=True, help="The environment whose tables to read, such as staging")
    parser.add_argument("--dry-run", action="store_true", help="Count what would be written and write nothing")
    arguments = parser.parse_args(argv)
    os.environ["DYNAMODB_TABLE_PREFIX"] = f"standupless-{arguments.stage}"
    from app.common.db.dynamo.issues import IssueRepository

    outcome = run(IssueRepository(), stored_rows(), index_statuses(), dry_run=arguments.dry_run)
    indexes = " ".join(f"{name}={status}" for name, status in outcome.statuses.items())
    print(
        ("dry-run " if arguments.dry_run else "")
        + f"rows={outcome.rows} stamped={outcome.stamped} current={outcome.current}"
        + f" conflicts={outcome.conflicts} {indexes}"
    )
    if not outcome.active:
        print("index not active: marker not written, rerun once it is")
        return 1
    if outcome.conflicts:
        print("rows changed during the run: marker not written, rerun")
        return 1
    if outcome.switched:
        print("marker written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
