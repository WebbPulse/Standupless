"""Flag issues that a release left held open by `Refs` before the flag existed.

The webhook sets `release_held_at` and `release_held_by` when a release ships all
of an issue's linked work but `Refs` keeps it open. Issues released before that
have no flag, so lists cannot find them. This derives the same answer from the
stored pull request links, with the webhook's own rules, and changes no status.

An issue is flagged with the newest merge that qualifies. One whose status
changed after that merge is left alone, because a status change clears the flag.
The stored links do not say which pull requests a release branch carried. A
release the webhook already noted on its link is taken at its word, and any other
issue that hangs on it is listed as unsure and never written.

It is a dry run unless `--write` is given, and a dry run reads through
repositories that refuse every write. Idempotent: an issue that already has a
flag is passed over, so a second run writes nothing.

It prints counts. `--list-keys <id>` also prints each issue's key and release
for that workspace, so a run over everyone's issues names only the ones asked for.
A stored row that does not parse is counted, never printed, and the run carries
on and exits 1. An unreadable link leaves its whole workspace unjudged, because
a release can only be judged against all of an issue's links.

Usage, from backend/:
    python scripts/backfill_release_holds.py --stage staging --list-keys <id>
    python scripts/backfill_release_holds.py --stage staging --write

`--workspace <id>` limits the run.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections import Counter
from collections.abc import Collection, Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Literal

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if TYPE_CHECKING:
    from app.common.api.dependencies.repositories import Repositories
    from app.common.db.dynamo.github import IssueLink
    from app.common.db.dynamo.issues import Issue

Outcome = Literal["flag", "moved", "unsure"]
"""What one released issue needs: the flag, nothing because its status changed since, or a person's look."""

Unreadable = Literal["unreadable_workspace", "unreadable_issue"]
"""What a stored row that does not parse left unjudged: a workspace, or one issue."""


@dataclass(frozen=True)
class Finding:
    """One unfinished issue a release may have left held open.

    Attributes:
        issue: The issue as read.
        release: The release, as `owner/repo#number`.
        released_at: When the release merged, as its link records it.
        outcome: What the issue needs.
    """

    issue: Issue
    release: str
    released_at: datetime
    outcome: Outcome


def merged_at(link: IssueLink) -> datetime:
    """The time a merged link's pull request last reported, which is its merge unless it was edited later."""
    return datetime.fromtimestamp(link.pr_updated_ms / 1000, tz=timezone.utc)


def may_hold(link: IssueLink) -> bool:
    """Whether a link is a GitHub merge that moved its issue and held it with `Refs`, closing nothing."""
    return (
        link.provider == "github"
        and link.pr_state == "merged"
        and bool(link.base_ref)
        and not link.detached
        and link.moves_status
        and link.holds_on_merge is True
        and link.magic_word is None
        and not link.names_bare
    )


def completes_on_merge(repositories: Repositories, workspace_id: str, issue: Issue, base_branch: str) -> bool:
    """Whether a merge into `base_branch` would finish the issue, which must be unfinished in a live team."""
    from app.common.team_retirement import is_retired
    from app.domains.integrations import linking
    from app.domains.integrations.service import effective_transitions

    if is_retired(repositories.teams.get(workspace_id, issue.team_id)):
        return False
    statuses = repositories.team_config.list_statuses(workspace_id, issue.team_id)
    by_id = {status.status_id: status for status in statuses}
    current = by_id.get(issue.status_id)
    if current is not None and current.category in linking.FINISHED_CATEGORIES:
        return False
    stored = repositories.team_config.list_transitions(workspace_id, issue.team_id)
    rule = linking.select_rule(effective_transitions(issue.team_id, stored, statuses), "pr_merged", base_branch)
    return rule is not None and linking.completes(by_id.get(rule.status_id))


def held_by(repositories: Repositories, workspace_id: str, issue: Issue, release: IssueLink, cited: set[int]) -> bool:
    """Whether one merge shipped all the issue's work and left it open because of `Refs`.

    Args:
        repositories: The repositories, for the issue's links.
        workspace_id: The issue's workspace.
        issue: The issue the merge names.
        release: The merge's link to the issue, one `may_hold` accepts.
        cited: The pull request numbers the merge is known to have carried.

    Returns:
        What the webhook would have decided for this merge over today's links.
    """
    from app.common.issue_key_search import is_promotion_branch
    from app.domains.integrations.consumers.events import _linked_work

    work = _linked_work(
        repositories,
        workspace_id,
        issue,
        node_id=release.link_id.removesuffix(f"#{issue.issue_id}"),
        base_branch=release.base_ref,
        head_branch=release.head_ref,
        pr_updated_ms=release.pr_updated_ms,
        repository_id=release.repository_id,
        repository_full_name=release.repository_full_name,
        cited=cited,
    )
    if not work.shipped or work.closes_word or work.closes_bare:
        return False
    return release.release_noted or work.held or not is_promotion_branch(release.head_ref)


def find(repositories: Repositories, workspace_id: str, issue: Issue, links: Sequence[IssueLink]) -> Finding | None:
    """What one issue's stored links say about its releases, or `None` when none of them holds it.

    Args:
        repositories: The repositories, for the issue's links, team and rules.
        workspace_id: The issue's workspace.
        issue: The issue as read.
        links: Every stored link of the issue.

    Returns:
        The newest release that holds the issue, else the newest one that would
        if it carried every earlier merge, as unsure.
    """
    if issue.release_held_at is not None:
        return None
    releases = sorted(
        (
            link
            for link in links
            if may_hold(link) and completes_on_merge(repositories, workspace_id, issue, link.base_ref)
        ),
        key=lambda link: link.pr_updated_ms,
        reverse=True,
    )

    def earlier(release: IssueLink) -> set[int]:
        """The same repository's pull requests that had merged by the release."""
        return {
            link.pr_number
            for link in links
            if link.repository_id == release.repository_id
            and link.repository_full_name == release.repository_full_name
            and link.pr_state == "merged"
            and link.pr_updated_ms <= release.pr_updated_ms
        }

    def finding(release: IssueLink, outcome: Outcome) -> Finding:
        """The finding for one release, as moved when the issue entered its status after it."""
        at = merged_at(release)
        return Finding(
            issue=issue,
            release=f"{release.repository_full_name}#{release.pr_number}",
            released_at=at,
            outcome="moved" if issue.entered_status_at() > at else outcome,
        )

    for release in releases:
        cited = earlier(release) if release.release_noted else set[int]()
        if held_by(repositories, workspace_id, issue, release, cited):
            return finding(release, "flag")
    for release in releases:
        if held_by(repositories, workspace_id, issue, release, earlier(release)):
            return finding(release, "unsure")
    return None


def workspace_findings(repositories: Repositories, workspace_id: str) -> Iterator[Finding | Unreadable]:
    """Every finding of one workspace, each issue read again just before it is judged.

    Args:
        repositories: The repositories for the stage.
        workspace_id: The workspace to read.

    Yields:
        Each finding, or what could not be judged because a stored row does not
        parse. The parse error is dropped, since it quotes the stored value.
    """
    from pydantic import ValidationError

    try:
        stored = repositories.github.iter_links(workspace_id)
    except ValidationError:
        yield "unreadable_workspace"
        return
    by_issue: dict[str, list[IssueLink]] = {}
    for link in stored:
        by_issue.setdefault(link.issue_id, []).append(link)
    for issue_id, links in by_issue.items():
        if not any(may_hold(link) for link in links):
            continue
        try:
            issue = repositories.issues.get_many(workspace_id, [issue_id], consistent=True).get(issue_id)
            found = find(repositories, workspace_id, issue, links) if issue is not None else None
        except ValidationError:
            yield "unreadable_issue"
            continue
        if found is not None:
            yield found


def open_repositories(*, write: bool) -> Repositories:
    """The four repositories the run reads, of which only `issues` accepts a write, and only with `write`."""
    from app.common.api.dependencies.repositories import build_bundle

    read_only = ("github", "teams", "team_config")
    return build_bundle(
        (*read_only, "issues"),
        name="backfill-release-holds",
        read_only=read_only if write else (*read_only, "issues"),
    )


def run(
    repositories: Repositories, workspaces: Sequence[str], *, write: bool, listed: Collection[str] = ()
) -> Counter[str]:
    """Judge each named workspace's issues and flag the certain ones when told to write.

    Args:
        repositories: The repositories for the stage.
        workspaces: The workspace ids to read.
        write: Whether to write the flags rather than only count them.
        listed: The workspace ids whose issue keys and releases are printed.

    Returns:
        How many issues had each outcome, how many were `written`, and how many
        workspaces and issues were unreadable.
    """
    counts: Counter[str] = Counter()
    for workspace_id in workspaces:
        for found in workspace_findings(repositories, workspace_id):
            if isinstance(found, str):
                counts[found] += 1
                continue
            counts[found.outcome] += 1
            if workspace_id in listed:
                print(
                    f"{found.outcome} issue={found.issue.key} release={found.release} "
                    f"released_at={found.released_at.isoformat()}"
                )
            if write and found.outcome == "flag":
                counts["written"] += repositories.issues.hold_release(found.issue, found.release, found.released_at)
    return counts


def workspace_ids() -> list[str]:
    """Every workspace in this environment, read by a scan of the workspaces table."""
    from app.common.db.dynamo import tables
    from app.common.db.dynamo.base import build_repository

    return sorted(str(item["id"]) for item in build_repository(tables.WORKSPACES).iter_scan() if "alias_of" not in item)


def main(argv: Sequence[str] | None = None) -> int:
    """Parse the flags, bind the stage's tables and run."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--stage", required=True, help="The environment whose tables to read, such as staging")
    parser.add_argument("--workspace", action="append", default=[], help="Limit the run to this workspace id")
    parser.add_argument(
        "--list-keys", action="append", default=[], help="Print issue keys and releases for this workspace id"
    )
    parser.add_argument("--write", action="store_true", help="Write the flags; without it nothing is written")
    arguments = parser.parse_args(argv)
    os.environ["DYNAMODB_TABLE_PREFIX"] = f"standupless-{arguments.stage}"
    repositories = open_repositories(write=arguments.write)
    workspaces = arguments.workspace or workspace_ids()
    counts = run(repositories, workspaces, write=arguments.write, listed=arguments.list_keys)
    print(
        ("" if arguments.write else "dry-run ") + f"workspaces={len(workspaces)} to_flag={counts['flag']} "
        f"moved_since={counts['moved']} unsure={counts['unsure']} written={counts['written']} "
        f"unreadable_workspaces={counts['unreadable_workspace']} unreadable_issues={counts['unreadable_issue']}"
    )
    return 1 if counts["unreadable_workspace"] or counts["unreadable_issue"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
