"""Fit every running SLA timer on open issues to its team's current SLA rules.

Before STUP-1014 a change to a team's SLA rules left the timers already running
on its open issues as they were, so an issue whose priority lost its rule, or a
team that turned SLAs off, kept reading as at risk or breached, and a changed
window kept the old deadline. Saving the rules now fits the team's timers on the
spot; this catches up the timers saved before that, and any column too large
for the save's bounded pass.

Each open issue with a running timer keeps its start and clock and takes its
priority's window, or loses the timer when no rule applies. Finished issues are
never read. Idempotent: a second run writes nothing. Run it once per
environment after the release is deployed there.

Usage, from backend/:
    python scripts/resize_sla_timers.py --stage staging --dry-run
    python scripts/resize_sla_timers.py --stage staging

`--workspace <id>` limits the run. It prints counts only, never ids.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any, Optional, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

PER_STATUS = 100_000
"""The most issues one status column is read for, high enough to cover any real column."""


def resize_workspace(repositories: Any, workspace_id: str, *, dry_run: bool) -> tuple[int, int]:
    """Fit one workspace's running timers, answering teams read and timers changed.

    Args:
        repositories: The repository bundle to read and write through.
        workspace_id: The workspace to fit.
        dry_run: Count the timers that would change and write nothing.

    Returns:
        The number of live teams read and of timers changed, or that would be.
    """
    from app.common.sla import resize_team, team_sla_settings
    from app.common.team_retirement import is_active

    teams = changed = 0
    for team_id in repositories.teams.list_team_ids(workspace_id):
        if not is_active(repositories.teams.get(workspace_id, team_id)):
            continue
        teams += 1
        settings = team_sla_settings(repositories, workspace_id, team_id)
        changed += resize_team(repositories, workspace_id, team_id, settings, per_status=PER_STATUS, dry_run=dry_run)
    return teams, changed


def workspace_ids() -> list[str]:
    """Every workspace in this environment, read by a scan of the workspaces table.

    Returns:
        The workspace ids, sorted, skipping aliases.
    """
    from app.common.db.dynamo import tables
    from app.common.db.dynamo.base import build_repository

    return sorted(str(item["id"]) for item in build_repository(tables.WORKSPACES).iter_scan() if "alias_of" not in item)


def run(repositories: Any, workspaces: Sequence[str], *, dry_run: bool) -> tuple[int, int, int]:
    """Fit each named workspace's timers.

    Args:
        repositories: The repository bundle to read and write through.
        workspaces: The workspace ids to fit.
        dry_run: Count the timers that would change and write nothing.

    Returns:
        Workspaces read, teams read and timers changed.
    """
    teams = changed = 0
    for workspace_id in workspaces:
        read, moved = resize_workspace(repositories, workspace_id, dry_run=dry_run)
        teams += read
        changed += moved
    return len(workspaces), teams, changed


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Parse the flags, bind the stage's tables and run.

    Args:
        argv: The command line arguments, `sys.argv` when left out.

    Returns:
        The process exit code.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--stage", required=True, help="The environment whose tables to read, such as staging")
    parser.add_argument("--workspace", action="append", default=[], help="Limit the run to this workspace id")
    parser.add_argument("--dry-run", action="store_true", help="Count what would be written and write nothing")
    arguments = parser.parse_args(argv)
    os.environ["DYNAMODB_TABLE_PREFIX"] = f"standupless-{arguments.stage}"
    from app.common.api.dependencies.repositories import ALL_REPOSITORY_NAMES, build_bundle

    repositories = build_bundle(ALL_REPOSITORY_NAMES, name="resize-sla-timers")
    workspaces, teams, changed = run(repositories, arguments.workspace or workspace_ids(), dry_run=arguments.dry_run)
    print(("dry-run " if arguments.dry_run else "") + f"workspaces={workspaces} teams={teams} timers_changed={changed}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
