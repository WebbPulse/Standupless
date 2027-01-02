"""Carry the labels of linked issues onto the pull requests that name them.

A pull request linked to issues carries the union of their label names, and keeps
carrying it as labels move on either side. The events consumer queues a job when
a linked pull request is opened, edited, synchronised, reopened or marked ready,
and the stream consumer queues one for every open pull request linked to an issue
whose labels changed. The job runs on the dispatch queue like every other GitHub
write, so an outage retries the job alone.

The App only ever removes what it added. The names it applied are recorded on the
pull request's links as `applied_labels`, and a removal is limited to a recorded
name that no linked issue still carries, so a label a person put on the pull
request stays whatever the issues say. A missing repository label is created with
the Standupless label's color first, because GitHub refuses to apply a name the
repository does not have. A label in a group is named `Group/Child` on GitHub, as
`github_label_names` spells it, so renaming or regrouping it swaps the old name for
the new one on the next sync.

An issue a later delivery no longer names is marked `detached` on its link, which
is how editing a key out of the description removes the labels that issue alone
contributed. Closed and merged pull requests are left alone, judged both from the
newest link and from GitHub's own answer before any write.

Loops are cut in two places. The job's own writes raise `labeled` and `unlabeled`
deliveries, and those actions queue nothing; a delivery the App's bot sent queues
nothing either, the same sender check issue sync uses. And the job writes only
the `github` table, which the stream consumer does not read, so applying labels
never raises the issue write that would queue another job.

A label renamed or regrouped in Standupless changes its GitHub name without any
issue write, so the stream consumer queues one `github.pr_labels_sweep` job, which
queues a label sync for every open pull request the App labelled, spread out on
the dispatch queue. A repository a team syncs label definitions with is left out,
because that reconcile renames the repository label and GitHub carries the new
name onto every pull request; the reconcile, and a rename made on GitHub, move
the name in `applied_labels` instead, so the App keeps owning the label.
"""

from __future__ import annotations

import logging
from typing import Any, Mapping, Sequence

from app.common.api.dependencies.repositories import Repositories
from app.common.core.config import settings
from app.common.db.dynamo.github import IssueLink
from app.common.labels import github_label_names
from app.domains.integrations import github_issues

_log = logging.getLogger(__name__)

PR_LABELS_JOB = "github.pr_labels"

PR_LABELS_SWEEP_JOB = "github.pr_labels_sweep"
"""The dispatch job that queues a label sync for every open pull request the App labelled."""

SWEEP_PER_SECOND = 5
"""How many pull request jobs one sweep queues for each second of delay, to pace GitHub calls."""

SWEEP_MAX_DELAY = 900
"""The longest delay SQS allows on one message."""

DELIVERY_ACTIONS = frozenset({"opened", "edited", "synchronize", "reopened", "ready_for_review"})
"""The pull request actions that queue a label sync. `labeled` and `unlabeled` are absent on purpose."""

FINISHED_STATES = frozenset({"closed", "merged"})


def pr_node_id(link_id: str) -> str:
    """The pull request part of a link id, which is `<pr_node_id>#<issue_id>`."""
    return link_id.rsplit("#", 1)[0]


def enqueue_pr_labels(workspace_id: str, node_id: str, *, delay_seconds: int = 0) -> None:
    """Queue a label sync for one pull request, when this environment has a dispatch queue."""
    from webbpulse.events import EventEnvelope, enqueue

    if not settings.WEBHOOK_DISPATCH_QUEUE_URL or not workspace_id or not node_id:
        return
    enqueue(
        settings.WEBHOOK_DISPATCH_QUEUE_URL,
        EventEnvelope(
            name=PR_LABELS_JOB,
            payload={"kind": PR_LABELS_JOB, "workspace_id": workspace_id, "pr_node_id": node_id},
            scope=workspace_id,
        ),
        delay_seconds=delay_seconds or None,
    )


def github_name_moved(old_image: Mapping[str, Any] | None, new_image: Mapping[str, Any] | None) -> bool:
    """Whether a label or label override row changed the name the label carries on GitHub."""
    if not old_image or not new_image:
        return False
    return any(old_image.get(field) != new_image.get(field) for field in ("name", "parent_id"))


def queue_sweep(repositories: Repositories, workspace_id: str) -> bool:
    """Queue a sweep of the workspace's labelled pull requests, answering whether one was queued.

    Nothing is queued without a dispatch queue, a live installation, or a team
    that mirrors labels onto pull requests.
    """
    from webbpulse.events import EventEnvelope, enqueue

    if not settings.WEBHOOK_DISPATCH_QUEUE_URL or not workspace_id:
        return False
    installation = repositories.github.get_installation(workspace_id)
    if installation is None or installation.suspended_at is not None:
        return False
    if not any(team.sync_pr_labels for team in repositories.teams.list_for_workspace(workspace_id)):
        return False
    enqueue(
        settings.WEBHOOK_DISPATCH_QUEUE_URL,
        EventEnvelope(
            name=PR_LABELS_SWEEP_JOB,
            payload={"kind": PR_LABELS_SWEEP_JOB, "workspace_id": workspace_id},
            scope=workspace_id,
        ),
    )
    return True


def sweep(repositories: Repositories, job: Mapping[str, Any]) -> int:
    """Queue a label sync for every open pull request the App labelled, answering how many.

    A pull request in a repository a team syncs label definitions with is left to
    that reconcile. Each job is held back a little more than the one before, so a
    large workspace reaches GitHub at a steady pace.
    """
    from app.domains.integrations.label_sync import syncs_labels

    workspace_id = str(job.get("workspace_id", ""))
    installation = repositories.github.get_installation(workspace_id) if workspace_id else None
    if installation is None or installation.suspended_at is not None:
        return 0
    synced = [config for config in repositories.github.list_team_syncs(workspace_id) if syncs_labels(config)]
    synced_ids = {config.repository_id for config in synced}
    synced_names = {config.full_name.lower() for config in synced}
    nodes: set[str] = set()
    for link in repositories.github.iter_links(workspace_id):
        if not link.applied_labels or link.pr_state in FINISHED_STATES:
            continue
        if link.repository_id in synced_ids or link.repository_full_name.lower() in synced_names:
            continue
        nodes.add(pr_node_id(link.link_id))
    for index, node_id in enumerate(sorted(nodes)):
        enqueue_pr_labels(workspace_id, node_id, delay_seconds=min(SWEEP_MAX_DELAY, index // SWEEP_PER_SECOND))
    if nodes:
        _log.info(
            "Queued a label sync for labelled pull requests.",
            extra={"event": "integrations.pr_labels.swept", "queued": len(nodes)},
        )
    return len(nodes)


def rename_applied(repositories: Repositories, workspace_id: str, repository_id: str, old: str, new: str) -> int:
    """Move one applied label name on every link of one repository, answering how many links moved.

    Called when the repository label itself was renamed, which GitHub carries onto
    every pull request, so the App still owns the label under its new name.
    """
    lowered = old.lower()
    if not workspace_id or not repository_id or not old or not new or old == new:
        return 0
    moved = 0
    for link in repositories.github.iter_links(workspace_id):
        if link.repository_id != repository_id:
            continue
        if not any(name.lower() == lowered for name in link.applied_labels):
            continue
        renamed = sorted({new if name.lower() == lowered else name for name in link.applied_labels})
        repositories.github.update_link(workspace_id, link.link_id, applied_labels=renamed)
        moved += 1
    return moved


def after_delivery(
    repositories: Repositories,
    workspace_id: str,
    body: Mapping[str, Any],
    node_id: str,
    pr_updated_ms: int,
    named_link_ids: Sequence[str],
) -> None:
    """Detach the links a pull request delivery no longer names, then queue the label sync.

    Called only for a delivery no link refused as stale, so the detach carries a
    stamp no older than any link it touches.
    """
    from app.domains.integrations.issue_sync import own_delivery

    if str(body.get("action", "")) not in DELIVERY_ACTIONS:
        return
    links = repositories.github.list_links_for_pr(workspace_id, node_id)
    if not links:
        return
    named = set(named_link_ids)
    for link in links:
        if link.link_id not in named and not link.detached:
            repositories.github.detach_link(workspace_id, link.link_id, pr_updated_ms)
    if own_delivery(body):
        return
    enqueue_pr_labels(workspace_id, node_id)


def after_issue_labels(repositories: Repositories, workspace_id: str, issue_id: str, team_id: str) -> int:
    """Queue a label sync for every open pull request linked to one issue, answering how many."""
    if not settings.WEBHOOK_DISPATCH_QUEUE_URL or not workspace_id or not issue_id:
        return 0
    team = repositories.teams.get(workspace_id, team_id) if team_id else None
    if team is None or not team.sync_pr_labels:
        return 0
    page = repositories.github.list_links_for_issue(workspace_id, issue_id, limit=100)
    queued: set[str] = set()
    for item in page.items:
        link = IssueLink.model_validate(dict(item))
        if link.detached or link.pr_state in FINISHED_STATES:
            continue
        node_id = pr_node_id(link.link_id)
        if node_id not in queued:
            queued.add(node_id)
            enqueue_pr_labels(workspace_id, node_id)
    return len(queued)


def _repository_id(repositories: Repositories, workspace_id: str, links: Sequence[IssueLink]) -> str:
    """The numeric repository id of a pull request, read by name for links written before they carried it."""
    stored = next((link.repository_id for link in links if link.repository_id), "")
    if stored:
        return stored
    full_name = next((link.repository_full_name for link in links if link.repository_full_name), "").lower()
    for row in repositories.github.list_repositories(workspace_id):
        if row.full_name.lower() == full_name:
            return row.repository_id
    return ""


def _wanted(
    repositories: Repositories, workspace_id: str, links: Sequence[IssueLink]
) -> tuple[dict[str, tuple[str, str, str]], bool]:
    """The labels the pull request should carry, keyed by lowered name, and whether any team syncs them.

    Each label is its GitHub name, color and description, so a repository label
    the job creates matches the one label definition sync would write.

    Every link counts towards whether a team has the sync on, so a pull request
    whose last issue was detached still sheds the labels that issue brought.
    Only the links still named contribute labels.
    """
    issues = repositories.issues.get_many(workspace_id, sorted({link.issue_id for link in links}))
    enabled: dict[str, bool] = {}
    for issue in issues.values():
        if issue.team_id not in enabled:
            team = repositories.teams.get(workspace_id, issue.team_id)
            enabled[issue.team_id] = team is not None and team.sync_pr_labels
    named = {link.issue_id for link in links if not link.detached}
    wanted: dict[str, tuple[str, str, str]] = {}
    palettes: dict[str, dict[str, tuple[str, str, str]]] = {}
    for issue_id in sorted(named):
        issue = issues.get(issue_id)
        if issue is None or not enabled.get(issue.team_id) or not issue.label_ids:
            continue
        if issue.team_id not in palettes:
            labels = repositories.team_config.list_labels(workspace_id, issue.team_id)
            by_id = {label.label_id: label for label in labels}
            palettes[issue.team_id] = {
                label_id: (name, by_id[label_id].color, by_id[label_id].description or "")
                for label_id, name in github_label_names(labels).items()
            }
        for label_id in issue.label_ids:
            entry = palettes[issue.team_id].get(label_id)
            if entry is not None and entry[0].lower() not in wanted:
                wanted[entry[0].lower()] = entry
    return wanted, any(enabled.values())


def _save_applied(
    repositories: Repositories, workspace_id: str, links: Sequence[IssueLink], names: Sequence[str]
) -> None:
    """Record on every link which of the pull request's labels the App applied."""
    for link in links:
        if sorted(link.applied_labels) != list(names):
            repositories.github.update_link(workspace_id, link.link_id, applied_labels=list(names))
            link.applied_labels = list(names)


def push_pr_labels(repositories: Repositories, job: Mapping[str, Any]) -> None:
    """Bring one pull request's labels in line with its linked issues.

    Adds every wanted name the pull request lacks, creating the repository label
    first, and removes every name the App applied that no linked issue still
    carries. The applied set written back is what the App added and still owns. It
    is also written before the labels are added, so a retry after a lost answer
    still knows the App applied them and can remove them later.
    """
    workspace_id = str(job.get("workspace_id", ""))
    node_id = str(job.get("pr_node_id", ""))
    links = repositories.github.list_links_for_pr(workspace_id, node_id)
    if not links:
        return
    newest = max(links, key=lambda link: link.pr_updated_ms)
    if newest.pr_state in FINISHED_STATES or not newest.pr_number:
        return
    installation = repositories.github.get_installation(workspace_id)
    if installation is None or installation.suspended_at is not None:
        return
    repository_id = _repository_id(repositories, workspace_id, links)
    if not repository_id:
        _log.info("Dropped a label sync with no repository id.", extra={"event": "integrations.pr_labels.unaddressed"})
        return

    wanted, syncing = _wanted(repositories, workspace_id, links)
    if not syncing:
        return
    applied = {name.lower(): name for link in links for name in link.applied_labels}

    token = github_issues.installation_token(str(installation.installation_id))
    record = github_issues.get_issue(token, repository_id, newest.pr_number)
    if record.get("state") != "open":
        return
    carried = {
        str(entry.get("name", "")).lower(): str(entry.get("name", ""))
        for entry in record.get("labels") or []
        if isinstance(entry, Mapping) and entry.get("name")
    }

    added = [wanted[key] for key in sorted(wanted) if key not in carried]
    removed = [carried[key] for key in sorted(applied) if key not in wanted and key in carried]
    owned = sorted(wanted[key][0] for key in wanted if key not in carried or (key in applied and key in carried))
    if added:
        _save_applied(repositories, workspace_id, links, sorted({*owned, *removed}))
    for name, color, description in added:
        github_issues.create_label(token, repository_id, name, color, description=description)
    github_issues.add_labels(token, repository_id, newest.pr_number, [name for name, _, _ in added])
    for name in removed:
        github_issues.remove_label(token, repository_id, newest.pr_number, name)

    if added or removed:
        _log.info(
            "Synced issue labels to a pull request.",
            extra={"event": "integrations.pr_labels.synced", "added": len(added), "removed": len(removed)},
        )
    _save_applied(repositories, workspace_id, links, owned)
