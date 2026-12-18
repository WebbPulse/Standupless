"""Record every comment's exact reply count on its own row.

Comment writes keep `reply_count` exact from the release that added it, so a
thread renders its counts from the page it reads. A comment written before then,
or by an import, carries no exact count, and the first read of its thread counts
the whole thread to stamp it. This stamps every such row ahead of time, and
repairs any exact count that disagrees with its thread, so no reader pays for it.

Idempotent: a row is written only when it is inexact or its count differs, and
each write is conditioned on the tally the run read, so a reply written during
the run leaves that row for the next reader rather than recording a stale count.
Run it once per environment after the release is deployed there.

Usage, from backend/:
    python scripts/backfill_comment_reply_counts.py --stage staging --dry-run
    python scripts/backfill_comment_reply_counts.py --stage staging

`--workspace <id>` limits the run. It prints counts only, never ids or text.
"""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Optional, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

THREAD_LIMIT = 100_000


@dataclass
class Tally:
    """What one run read and wrote."""

    threads: int = 0
    comments: int = 0
    stamped: int = 0
    refused: int = 0


def stored_threads() -> Iterable[tuple[str, str]]:
    """Every thread in this environment as `(workspace_id, issue_id)`, read by a scan of the comments table.

    Returns:
        The distinct threads, in no particular order.
    """
    from app.common.db.dynamo import tables
    from app.common.db.dynamo.base import build_repository

    seen: set[tuple[str, str]] = set()
    for item in build_repository(tables.COMMENTS).iter_scan():
        seen.add((str(item.get("workspace_id", "")), str(item.get("issue_id", ""))))
    return seen


def workspace_ids() -> list[str]:
    """Every workspace in this environment, read by a scan of the workspaces table.

    Returns:
        The workspace ids, sorted.
    """
    from app.common.db.dynamo import tables
    from app.common.db.dynamo.base import build_repository

    return sorted(str(item["id"]) for item in build_repository(tables.WORKSPACES).iter_scan() if "alias_of" not in item)


def run(repositories: Any, threads: Iterable[tuple[str, str]], workspaces: Sequence[str], *, dry_run: bool) -> Tally:
    """Stamp the exact reply count on every comment of the named workspaces whose stored count is not.

    Args:
        repositories: The repository bundle to read and write through.
        threads: The threads to consider, as `(workspace_id, issue_id)`.
        workspaces: The workspaces to limit the run to.
        dry_run: Count what would be written and write nothing.

    Returns:
        What the run read and wrote.
    """
    wanted = set(workspaces)
    tally = Tally()
    for workspace_id, issue_id in sorted(threads):
        if workspace_id not in wanted or not issue_id:
            continue
        comments = repositories.comments.iter_for_issue(workspace_id, issue_id, max_items=THREAD_LIMIT)
        tally.threads += 1
        tally.comments += len(comments)
        counts = repositories.comments.count_replies(comments)
        for comment in comments:
            count = counts.get(comment.comment_id, 0)
            if comment.reply_count_exact and comment.reply_count == count:
                continue
            if dry_run:
                tally.stamped += 1
            elif repositories.comments.stamp_reply_count(
                workspace_id, issue_id, comment.comment_id, count, seen=comment.reply_count
            ):
                tally.stamped += 1
            else:
                tally.refused += 1
    return tally


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Parse the flags, bind the stage's tables and run.

    Args:
        argv: The command line, or `None` for the process's own.

    Returns:
        The process exit status.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--stage", required=True, help="The environment whose tables to read, such as staging")
    parser.add_argument("--workspace", action="append", default=[], help="Limit the run to this workspace id")
    parser.add_argument("--dry-run", action="store_true", help="Count what would be written and write nothing")
    arguments = parser.parse_args(argv)
    os.environ["DYNAMODB_TABLE_PREFIX"] = f"standupless-{arguments.stage}"
    from app.common.api.dependencies.repositories import ALL_REPOSITORY_NAMES, build_bundle

    repositories = build_bundle(ALL_REPOSITORY_NAMES, name="backfill-comment-reply-counts")
    workspaces = arguments.workspace or workspace_ids()
    tally = run(repositories, stored_threads(), workspaces, dry_run=arguments.dry_run)
    print(
        ("dry-run " if arguments.dry_run else "")
        + f"workspaces={len(workspaces)} threads={tally.threads} comments={tally.comments}"
        + f" stamped={tally.stamped} refused={tally.refused}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
