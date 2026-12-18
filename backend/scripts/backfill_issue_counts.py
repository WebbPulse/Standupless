"""Recount every team's maintained issue counts from its issues, seeding the teams that have none.

The issues stream keeps the counts under `count#<team>#` in the counters table,
but only for a team whose count row is seeded: new teams are seeded when they
are created, and this seeds the teams created before. Until a team is seeded the
issue list falls back to a bounded count or the page's own size for it.

Each team is recounted from its issues on `ws_team-key_number-index`, the one
index covering a whole team, and each count row is overwritten only if its
version still matches the one read before the recount, so a move the stream made
meanwhile turns into a retry rather than a lost or double count. The team row is
written last, which is what turns the stream on for the team.

The stream may still deliver a write made before the seed after it, counting an
issue the recount already holds, so the run makes a second pass after
`--settle` seconds, once the stream has caught up, pinned the same way. A second
run is always safe: it rewrites each row to what the issues hold.

Usage, from backend/:
    python scripts/backfill_issue_counts.py --stage staging --dry-run
    python scripts/backfill_issue_counts.py --stage staging

It prints counts only, never ids or values.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if TYPE_CHECKING:
    from app.common.db.dynamo.counters import CounterRepository, IssueCounts
    from app.common.db.dynamo.issues import IssueRepository

TeamRef = tuple[str, str]

ATTEMPTS = 5
"""How many times one team is recounted when a move races its write."""

DEFAULT_SETTLE_SECONDS = 60
"""How long the run waits between passes for the stream to deliver what was written before the seed."""

PAGE = 500


@dataclass
class Recount:
    """One count row's recounted value.

    Attributes:
        total: The live issues, triage excluded.
        triage: The issues awaiting triage.
        private: The live private asks among `total`.
        statuses: The live issues per status id.
    """

    total: int = 0
    triage: int = 0
    private: int = 0
    statuses: dict[str, int] = field(default_factory=lambda: defaultdict(int))


@dataclass
class Tally:
    """What one run read and wrote.

    Attributes:
        teams: Teams recounted.
        seeded: Teams whose count row did not exist before.
        issues: Issue rows read.
        rows: Count rows written, or that would be.
        conflicts: Writes refused because a move raced them, each retried.
        failed: Teams given up on after `ATTEMPTS` conflicts.
    """

    teams: int = 0
    seeded: int = 0
    issues: int = 0
    rows: int = 0
    conflicts: int = 0
    failed: int = 0


def stored_teams() -> Iterable[TeamRef]:
    """Every live team in this environment, read by a scan of the teams table.

    Alias rows and teams being deleted are left out.

    Returns:
        Each team as its workspace id and team id, read lazily.
    """
    from app.common.db.dynamo import tables
    from app.common.db.dynamo.base import build_repository
    from app.common.db.dynamo.teams import ALIAS_PREFIX

    for item in build_repository(tables.TEAMS).iter_scan():
        workspace_id = str(item.get("workspace_id") or "")
        team_id = str(item.get("team_id") or "")
        if workspace_id and team_id and not team_id.startswith(ALIAS_PREFIX) and "deleting_at" not in item:
            yield workspace_id, team_id


def recount(issues: IssueRepository, workspace_id: str, team_id: str) -> tuple[dict[str, Recount], int]:
    """Recount one team's count rows from every issue on its number index.

    Args:
        issues: The issues repository to read.
        workspace_id: The team's workspace.
        team_id: The team recounted.

    Returns:
        Each row's recount by sort key, and how many issue rows were read.
    """
    from app.common.db.dynamo.counters import COUNT_PRIVATE_ATTRIBUTE, COUNT_TRIAGE_ATTRIBUTE, team_count_key
    from app.common.issue_counts import counted_issue

    rows: dict[str, Recount] = {team_count_key(team_id): Recount()}
    read = 0
    start_key: Optional[Mapping[str, Any]] = None
    while True:
        page = issues.list_for_team(workspace_id, team_id, limit=PAGE, start_key=start_key)
        for item in page.items:
            read += 1
            issue = counted_issue(item)
            if issue is None or issue.team_id != team_id:
                continue
            for _, counter_key in issue.rows():
                row = rows.setdefault(counter_key, Recount())
                for attribute in issue.attributes():
                    if attribute == COUNT_TRIAGE_ATTRIBUTE:
                        row.triage += 1
                    elif attribute == COUNT_PRIVATE_ATTRIBUTE:
                        row.private += 1
                    elif attribute.startswith("status#"):
                        row.statuses[attribute.removeprefix("status#")] += 1
                    else:
                        row.total += 1
        if not page.last_evaluated_key:
            return rows, read
        start_key = page.last_evaluated_key


def _write(
    counters: CounterRepository,
    workspace_id: str,
    counter_key: str,
    counted: Recount,
    seen: Optional[IssueCounts],
) -> bool:
    """Overwrite one count row with its recount, pinned to the version it was read at."""
    return counters.replace_issue_counts(
        workspace_id,
        counter_key,
        total=counted.total,
        triage=counted.triage,
        statuses=dict(counted.statuses),
        private=counted.private,
        seen_version=seen.version if seen is not None else None,
    )


def recount_team(
    counters: CounterRepository,
    issues: IssueRepository,
    team: TeamRef,
    tally: Tally,
    *,
    dry_run: bool,
) -> bool:
    """Recount one team and write its rows, the team row last, retrying when a move races a write.

    Args:
        counters: The counters repository written.
        issues: The issues repository read.
        team: The team, as its workspace id and team id.
        tally: The run's tally, updated in place.
        dry_run: Count what would be written and write nothing.

    Returns:
        Whether every row landed.
    """
    from app.common.db.dynamo.counters import team_count_key

    workspace_id, team_id = team
    team_key = team_count_key(team_id)
    for _ in range(ATTEMPTS):
        stored = counters.team_issue_counts(workspace_id, team_id)
        counted, read = recount(issues, workspace_id, team_id)
        tally.issues += read
        for counter_key in stored:
            counted.setdefault(counter_key, Recount())
        order = sorted(key for key in counted if key != team_key) + [team_key]
        if dry_run:
            tally.rows += len(order)
            return True
        landed = True
        for counter_key in order:
            if _write(counters, workspace_id, counter_key, counted[counter_key], stored.get(counter_key)):
                tally.rows += 1
            else:
                tally.conflicts += 1
                landed = False
                break
        if landed:
            return True
    tally.failed += 1
    return False


def run(
    counters: CounterRepository,
    issues: IssueRepository,
    teams: Iterable[TeamRef],
    *,
    dry_run: bool,
    settle: Callable[[], None] = lambda: None,
) -> Tally:
    """Recount every team twice, waiting for the stream to settle between the passes.

    Args:
        counters: The counters repository written.
        issues: The issues repository read.
        teams: Every team to recount.
        dry_run: Count what would be written and write nothing, in one pass.
        settle: What runs between the passes, a wait for the stream.

    Returns:
        What the run read and wrote, across both passes.
    """
    from app.common.db.dynamo.counters import team_count_key

    tally = Tally()
    listed = list(teams)
    for workspace_id, team_id in listed:
        tally.teams += 1
        if team_count_key(team_id) not in counters.issue_counts(workspace_id, [team_count_key(team_id)]):
            tally.seeded += 1
        recount_team(counters, issues, (workspace_id, team_id), tally, dry_run=dry_run)
    if dry_run:
        return tally
    settle()
    for team in listed:
        recount_team(counters, issues, team, tally, dry_run=False)
    return tally


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Parse the flags, bind the stage's tables and recount every team.

    Args:
        argv: The command line arguments, or `None` for the process's own.

    Returns:
        0 when every team landed, 1 when any was given up on and needs a rerun.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--stage", required=True, help="The environment whose tables to read, such as staging")
    parser.add_argument("--dry-run", action="store_true", help="Count what would be written and write nothing")
    parser.add_argument(
        "--settle",
        type=int,
        default=DEFAULT_SETTLE_SECONDS,
        help="Seconds to wait between the two passes for the issues stream to catch up",
    )
    arguments = parser.parse_args(argv)
    os.environ["DYNAMODB_TABLE_PREFIX"] = f"standupless-{arguments.stage}"
    from app.common.db.dynamo.counters import CounterRepository
    from app.common.db.dynamo.issues import IssueRepository

    settle_seconds = max(0, int(arguments.settle))
    tally = run(
        CounterRepository(),
        IssueRepository(),
        stored_teams(),
        dry_run=arguments.dry_run,
        settle=lambda: time.sleep(settle_seconds),
    )
    print(
        ("dry-run " if arguments.dry_run else "")
        + f"teams={tally.teams} seeded={tally.seeded} issues={tally.issues} rows={tally.rows} "
        + f"conflicts={tally.conflicts} failed={tally.failed}"
    )
    return 1 if tally.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
