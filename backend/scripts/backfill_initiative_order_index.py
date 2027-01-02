"""Index every existing initiative and project membership for the initiative list, then switch it onto them.

The initiative list reads one page at a time off the planning table's
`workspace_id-initiative_order-index`, which an initiative joins only when it
carries `initiative_order`, and reads the projects of that page's initiatives
through `initiative_project#<iid>#<pid>` membership rows. Rows saved from the
release that added them carry both; this stamps the initiatives saved before and
writes the membership rows of every project saved before.
`parent_initiative_id-workspace_id-index` keys on an attribute every
sub-initiative already holds, so it needs no stamping.

Once every row is written and both indexes are active, the run writes the marker
that switches the initiative list onto them. Until that marker exists, readers
keep the whole-workspace read, so deploying the release before this runs changes
nothing a caller sees.

Idempotent: an initiative already carrying the right value and a membership row
that already exists are skipped, so a second run writes nothing. Run it once per
environment after the release is deployed there.

Usage, from backend/:
    python scripts/backfill_initiative_order_index.py --stage staging --dry-run
    python scripts/backfill_initiative_order_index.py --stage staging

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

from scripts.backfill_project_order_index import ACTIVE, Tally, index_status, stored_rows  # noqa: E402

if TYPE_CHECKING:
    from app.common.db.dynamo.planning import PlanningRepository


@dataclass
class InitiativeTally(Tally):
    """What one run read and wrote.

    Attributes:
        rows: Initiative rows that were read.
        stamped: Initiatives given `initiative_order`.
        skipped: Initiatives already stamped or gone since read.
        changed: Initiatives an edit reached between the scan and the stamp, each read again.
        unstamped: Initiatives that kept changing and were left without a stamp.
        memberships: Membership rows written for projects saved before the release.
    """

    memberships: int = 0


def run(planning: PlanningRepository, items: Iterable[Mapping[str, Any]], *, dry_run: bool) -> InitiativeTally:
    """Stamp each initiative lacking the right `initiative_order` and write each missing membership row.

    Args:
        planning: The repository whose rows are written.
        items: The stored planning rows to consider.
        dry_run: Count what would be written and write nothing.

    Returns:
        What the run read and wrote.
    """
    from app.common.db.dynamo.planning import (
        INITIATIVE_KEY_PREFIX,
        INITIATIVE_MEMBER_KEY_PREFIX,
        INITIATIVE_ORDER_ATTRIBUTE,
        as_initiative,
        as_project,
        initiative_member_key,
        initiative_order,
        is_current_project,
        is_initiative,
    )

    rows = list(items)
    recorded = {
        (str(item["workspace_id"]), str(item["planning_key"]))
        for item in rows
        if str(item.get("planning_key", "")).startswith(INITIATIVE_MEMBER_KEY_PREFIX)
    }
    tally = InitiativeTally()
    for item in rows:
        if str(item.get("planning_key", "")).startswith(INITIATIVE_KEY_PREFIX) and is_initiative(item):
            tally.rows += 1
            if item.get(INITIATIVE_ORDER_ATTRIBUTE) == initiative_order(as_initiative(item)):
                tally.skipped += 1
            elif dry_run:
                tally.stamped += 1
            else:
                tally.stamp(item, planning.stamp_initiative_order, planning.reread)
        elif is_current_project(item):
            project = as_project(item)
            missing = [
                initiative_id
                for initiative_id in project.initiative_ids
                if (project.workspace_id, initiative_member_key(initiative_id, project.project_id)) not in recorded
            ]
            if missing and not dry_run:
                planning.record_initiative_memberships(project.workspace_id, project.project_id, missing)
            tally.memberships += len(missing)
    return tally


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Parse the flags, bind the stage's tables, write every row and the marker.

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
    from app.common.db.dynamo.planning import INITIATIVE_ORDER_INDEX, INITIATIVE_PARENT_INDEX, PlanningRepository

    planning = PlanningRepository()
    tally = run(planning, stored_rows(), dry_run=arguments.dry_run)
    order_status = index_status(INITIATIVE_ORDER_INDEX)
    parent_status = index_status(INITIATIVE_PARENT_INDEX)
    print(
        ("dry-run " if arguments.dry_run else "")
        + f"rows={tally.rows} stamped={tally.stamped} skipped={tally.skipped}"
        + f" changed={tally.changed} unstamped={tally.unstamped} memberships={tally.memberships}"
        + f" order_index={order_status} parent_index={parent_status}"
    )
    if order_status != ACTIVE or parent_status != ACTIVE:
        print("index not active: marker not written, rerun once it is")
        return 1
    if tally.unstamped:
        print("rows kept changing: marker not written, rerun to finish them")
        return 1
    if not arguments.dry_run:
        planning.mark_initiative_order_ready()
        print("marker written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
