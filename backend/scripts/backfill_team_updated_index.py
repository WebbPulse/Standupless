"""Switch the issue list onto `ws_team-updated_at-index` once it is built.

The issue list's default order pages off the issues table's
`ws_team-updated_at-index`, which keys on `ws_team` and `updated_at`, two
attributes every issue row already carries, so DynamoDB fills the index from the
existing rows by itself and no row needs stamping. This run checks that the index
is active and that no listed row lacks `updated_at`, which would leave it out of
the index and so out of the list, then writes the marker that switches the list
onto the index. Until that marker exists the list keeps its team walk, so
deploying the release before this runs changes nothing a caller sees.

Idempotent: writing the marker again changes nothing. Run it once per
environment after the release is deployed there.

Usage, from backend/:
    python scripts/backfill_team_updated_index.py --stage staging --dry-run
    python scripts/backfill_team_updated_index.py --stage staging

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

from scripts.backfill_project_order_index import ACTIVE  # noqa: E402

if TYPE_CHECKING:
    from app.common.db.dynamo.issues import IssueRepository


@dataclass
class Outcome:
    """What one run found and did.

    Attributes:
        rows: Listed issue rows read, those carrying `ws_team`.
        unstamped: Listed rows lacking `updated_at`, which the index leaves out.
        status: The index's status on this environment.
        switched: Whether the marker is written, by this run or an earlier one.
    """

    rows: int = 0
    unstamped: int = 0
    status: str = "MISSING"
    switched: bool = False


def index_status() -> str:
    """The team updated index's status on this environment's issues table.

    Returns:
        `ACTIVE` once the index serves reads, otherwise its build status or `MISSING`.
    """
    from app.common.db.dynamo import tables
    from app.common.db.dynamo.client import get_client, table_name
    from app.common.db.dynamo.issues import TEAM_UPDATED_INDEX

    described = get_client().describe_table(TableName=table_name(tables.ISSUES))
    for index in described["Table"].get("GlobalSecondaryIndexes", []):
        if index.get("IndexName") == TEAM_UPDATED_INDEX:
            return str(index.get("IndexStatus", "MISSING"))
    return "MISSING"


def stored_rows() -> Iterable[Mapping[str, Any]]:
    """Every row of this environment's issues table, as stored.

    Returns:
        The rows, scanned page by page.
    """
    from app.common.db.dynamo.base import build_repository
    from app.common.db.dynamo.tables import ISSUES

    return build_repository(ISSUES).iter_scan()


def run(issues: IssueRepository, items: Iterable[Mapping[str, Any]], status: str, *, dry_run: bool) -> Outcome:
    """Count the listed rows the index would leave out, and write the marker when none are and the index is active.

    Args:
        issues: The repository whose marker is written.
        items: The stored issues table rows to check.
        status: The index's status.
        dry_run: Check and count, and write nothing.

    Returns:
        What the run found and whether the list is switched.
    """
    outcome = Outcome(status=status)
    for item in items:
        if item.get("ws_team"):
            outcome.rows += 1
            if not item.get("updated_at"):
                outcome.unstamped += 1
    if status == ACTIVE and not outcome.unstamped and not dry_run:
        issues.mark_team_updated_ready()
        outcome.switched = True
    return outcome


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Parse the flags, bind the stage's tables, check the index and write the marker.

    Args:
        argv: The command line arguments, or `None` for the process's own.

    Returns:
        0 on success, 1 when the index is not active yet or a listed row lacks `updated_at`.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--stage", required=True, help="The environment whose tables to read, such as staging")
    parser.add_argument("--dry-run", action="store_true", help="Check and count, and write nothing")
    arguments = parser.parse_args(argv)
    os.environ["DYNAMODB_TABLE_PREFIX"] = f"standupless-{arguments.stage}"
    from app.common.db.dynamo.issues import IssueRepository

    outcome = run(IssueRepository(), stored_rows(), index_status(), dry_run=arguments.dry_run)
    print(
        ("dry-run " if arguments.dry_run else "")
        + f"rows={outcome.rows} unstamped={outcome.unstamped} index={outcome.status}"
    )
    if outcome.status != ACTIVE:
        print("index not active: marker not written, rerun once it is")
        return 1
    if outcome.unstamped:
        print("rows lack updated_at: marker not written")
        return 1
    if outcome.switched:
        print("marker written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
