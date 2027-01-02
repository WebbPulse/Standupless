"""The `webhook-dispatch` consumer: write-back to GitHub, issue and label sync, and outbound webhooks.

The GitHub job kinds and the webhook kind share one queue because they share a
failure mode. Both are calls to somebody else's HTTP endpoint, both are slow, and
both must not be able to fail a transaction that has already been committed, so
both are queued rather than called from a request or from the events consumer.

A GitHub job that fails raises, the event source mapping redelivers it, and the
dead-letter queue is what catches an API that has been broken for a day. A webhook
attempt never raises for a receiver's failure: it records the attempt in the
delivery log and queues the next one itself with a backoff delay, because a
customer's broken receiver is expected rather than an incident.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime, timezone
from typing import Any, Iterable, Mapping, Sequence
from urllib.parse import quote

from fastapi import APIRouter
from webbpulse.events import register_stream_consumer

from app.common.agent_session_events import AGENT_SESSION_EVENT_JOB
from app.common.api.dependencies.repositories import Repositories
from app.common.chat_digests import CHAT_DIGEST_JOB
from app.common.composition.consumers import CONSUMERS
from app.common.core.config import settings
from app.common.cycle_announcements import CHANNEL_CYCLE_JOB
from app.common.db.dynamo.github import IssueLink
from app.common.project_cadence import CHANNEL_UPDATE_DUE_JOB
from app.common.standup import CHANNEL_STANDUP_JOB
from app.domains.integrations import github_issues
from app.domains.integrations.outbound.delivery import ATTEMPT_JOB, run_attempt

_log = logging.getLogger(__name__)

_GRANT = CONSUMERS["integrations-dispatch-consumer"]
"""The tables this consumer's function is granted, which every record is handled within."""

CHECK_NAME = "Standupless"

_MARKDOWN_SPECIAL = re.compile(r"([\\`*_{}\[\]()#+\-.!|<>~@:])")
"""Characters that would let an issue title open a link, a mention or markup."""

LINKED_ISSUES_HEADING = "Linked issues:"
"""The first line of the write-back comment, which is how a retry finds one it already posted."""

LEGACY_DELIVER_JOB = "webhook.deliver"
"""The job kind the first webhook release queued, which named an event rather than a delivery."""


def _job(record: Mapping[str, Any]) -> Mapping[str, Any]:
    """The job payload inside one SQS record."""
    raw = record.get("body")
    if not isinstance(raw, str):
        return {}
    try:
        envelope = json.loads(raw)
    except ValueError:
        _log.warning("A dispatch record would not parse.", extra={"event": "integrations.dispatch.unparseable"})
        return {}
    payload = envelope.get("payload") if isinstance(envelope, Mapping) else None
    return payload if isinstance(payload, Mapping) else {}


def _escape_markdown(text: str) -> str:
    """One title as inert Markdown on a single line.

    Line breaks fold to spaces so a title cannot end its list item, and every
    character GitHub reads as markup, a mention or a reference is backslash escaped.
    """
    return _MARKDOWN_SPECIAL.sub(r"\\\1", " ".join(text.split()))


def _issue_url(slug: str, key: str) -> str:
    """The issue page for one key, on the web app this environment serves."""
    return f"{settings.frontend_base_url}/w/{quote(slug, safe='')}/issues/{quote(key, safe='')}"


def _shows_titles(repositories: Repositories, workspace_id: str, job: Mapping[str, Any]) -> bool:
    """Whether the write-back may name issue titles, which only a private repository may.

    A repository the workspace has no row for, or one either the stored row or
    the delivery says is public, gets keys and statuses alone, so a public pull
    request never carries what a team wrote in its issues.
    """
    if job.get("repository_private") is False:
        return False
    stored = repositories.github.get_repository(workspace_id, str(job.get("repository_id", "")))
    return stored is not None and stored.private


def _status_names(repositories: Repositories, workspace_id: str, issues: Iterable[Any]) -> dict[str, str]:
    """The status name of each issue, by issue id, read once per team."""
    by_team: dict[str, dict[str, str]] = {}
    names: dict[str, str] = {}
    for issue in issues:
        if issue.team_id not in by_team:
            statuses = repositories.team_config.list_statuses(workspace_id, issue.team_id)
            by_team[issue.team_id] = {status.status_id: status.name for status in statuses}
        names[issue.issue_id] = by_team[issue.team_id].get(issue.status_id, "")
    return names


def _linked_issues_body(
    repositories: Repositories,
    workspace_id: str,
    keys: Sequence[str],
    links: Sequence[IssueLink],
    *,
    show_titles: bool,
) -> str:
    """The comment and check run summary: one list item per linked issue.

    Each key links to its issue page with the issue's title beside it, or with its
    status alone when `show_titles` is false, as it is for a public repository. A
    key whose issue is gone still links, bare, and a workspace that is gone leaves
    the keys as plain code spans rather than links to nowhere. A read that raises
    is left to raise, so the queue retries the job before anything is posted.
    """
    workspace = repositories.workspaces.get(workspace_id)
    slug = workspace.slug if workspace is not None else ""
    issue_ids = {link.issue_key: link.issue_id for link in links if link.issue_key and link.issue_id}
    issues = repositories.issues.get_many(workspace_id, list(issue_ids.values()))
    statuses = {} if show_titles else _status_names(repositories, workspace_id, issues.values())

    lines = [LINKED_ISSUES_HEADING, ""]
    for key in sorted(keys):
        label = f"[{key}]({_issue_url(slug, key)})" if slug else f"`{key}`"
        issue = issues.get(issue_ids.get(key, ""))
        if issue is None:
            detail = ""
        elif show_titles:
            detail = _escape_markdown(issue.title)
        else:
            detail = _escape_markdown(statuses.get(issue.issue_id, ""))
        lines.append(f"- {label} {detail}" if detail else f"- {label}")
    return "\n".join(lines)


def handle_record(repositories: Repositories, record: Mapping[str, Any]) -> None:
    """Run one dispatch job."""
    repositories = _GRANT.narrow(repositories)
    job = _job(record)
    kind = str(job.get("kind", ""))
    if kind == "github.writeback":
        _write_back(repositories, job)
    elif kind == ATTEMPT_JOB:
        run_attempt(repositories, job)
    elif kind == AGENT_SESSION_EVENT_JOB:
        from app.domains.integrations.outbound.agent_sessions import deliver_event

        deliver_event(repositories, job)
    elif kind == "channel.attempt":
        from app.domains.integrations.channels.delivery import run_attempt as run_channel_attempt

        run_channel_attempt(repositories, job)
    elif kind == CHANNEL_UPDATE_DUE_JOB:
        _announce_update_due(repositories, job)
    elif kind == CHAT_DIGEST_JOB:
        from app.domains.integrations.chat.direct import send_digest

        send_digest(repositories, job)
    elif kind == CHANNEL_STANDUP_JOB:
        _announce_standup(repositories, job)
    elif kind == CHANNEL_CYCLE_JOB:
        _announce_cycle(repositories, job)
    elif kind == LEGACY_DELIVER_JOB:
        _log.info(
            "Dropped a webhook job queued in the retired shape.",
            extra={"event": "integrations.dispatch.legacy_webhook_dropped"},
        )
    elif kind == "github.pr_labels":
        from app.domains.integrations.pr_labels import push_pr_labels

        push_pr_labels(repositories, job)
    elif kind == "github.pr_labels_sweep":
        from app.domains.integrations.pr_labels import sweep

        sweep(repositories, job)
    elif kind in ("github.issue_sync", "github.comment_sync", "github.issue_backlink"):
        from app.domains.integrations import issue_sync

        if kind == issue_sync.ISSUE_SYNC_JOB:
            issue_sync.push_issue(repositories, job)
        elif kind == issue_sync.BACKLINK_JOB:
            issue_sync.push_backlink(repositories, job)
        else:
            issue_sync.push_comment(repositories, job)
    elif kind in ("github.label_sync", "github.label_rename"):
        from app.domains.integrations import label_sync

        if kind == label_sync.LABEL_SYNC_JOB:
            label_sync.reconcile(repositories, job)
        else:
            label_sync.apply_rename(repositories, job)
    elif kind == "slack.thread_comment":
        from app.domains.integrations.slack.threads import push_reply

        push_reply(repositories, job)
    elif kind == "slack.event":
        from app.domains.integrations.slack.events import run_job as run_slack_event

        run_slack_event(repositories, job)
    elif kind == "slack.status_post":
        from app.domains.integrations.slack.status_posts import push_status

        push_status(repositories, job)
    elif kind == "github.label_set_push":
        from app.domains.integrations import label_set

        label_set.push_page(repositories, job)


def _announce_update_due(repositories: Repositories, job: Mapping[str, Any]) -> None:
    """Post one due project update, queued by the views reminder sweep, to the team channels.

    The seed is the project and due date, so a job delivered twice lands on the
    same delivery rows and posts once. A job missing either is dropped.
    """
    from app.domains.integrations.channels.events import announce_project_update_due

    workspace_id = str(job.get("workspace_id", ""))
    project_id = str(job.get("project_id", ""))
    try:
        due_at = datetime.fromisoformat(str(job.get("due_at", "")))
    except ValueError:
        due_at = None
    if not workspace_id or not project_id or due_at is None:
        _log.warning(
            "Dropped a project update due job missing its fields.",
            extra={"event": "integrations.dispatch.update_due_malformed"},
        )
        return
    if due_at.tzinfo is None:
        due_at = due_at.replace(tzinfo=timezone.utc)
    announce_project_update_due(
        repositories,
        workspace_id,
        project_id,
        seed=f"project_update_due#{project_id}#{due_at.isoformat()}",
        due_at=due_at,
    )


def _announce_standup(repositories: Repositories, job: Mapping[str, Any]) -> None:
    """Post one sent standup digest, queued by the views digest sweep, to the team channels.

    The seed is the team and digest date, so a job delivered twice lands on the
    same delivery rows and posts once. A job missing either is dropped.
    """
    from app.domains.integrations.channels.events import announce_standup_digest

    workspace_id = str(job.get("workspace_id", ""))
    team_id = str(job.get("team_id", ""))
    day: date | None
    try:
        day = date.fromisoformat(str(job.get("date", "")))
    except ValueError:
        day = None
    if not workspace_id or not team_id or day is None:
        _log.warning(
            "Dropped a standup digest job missing its fields.",
            extra={"event": "integrations.dispatch.standup_malformed"},
        )
        return
    announce_standup_digest(repositories, workspace_id, team_id, day)


def _announce_cycle(repositories: Repositories, job: Mapping[str, Any]) -> None:
    """Post one cycle start or completion, queued by the cycle close or an early start, to the team channels.

    The seed is the cycle, the event and its date, so a job delivered twice, or
    queued by every hourly sweep of a day, posts once. A job missing a field is dropped.
    """
    from app.domains.integrations.channels.events import announce_cycle

    workspace_id = str(job.get("workspace_id", ""))
    team_id = str(job.get("team_id", ""))
    cycle_id = str(job.get("cycle_id", ""))
    event = str(job.get("event", ""))
    day = str(job.get("date", ""))
    if not workspace_id or not team_id or not cycle_id or not event or not day:
        _log.warning(
            "Dropped a cycle announcement job missing its fields.",
            extra={"event": "integrations.dispatch.cycle_malformed"},
        )
        return
    counts: dict[str, int] = {}
    for name in ("scope", "completed", "rolled_over"):
        value = job.get(name)
        if isinstance(value, int) and not isinstance(value, bool):
            counts[name] = value
    announce_cycle(repositories, workspace_id, team_id, cycle_id, event, day, counts)


def _posted_write_back(comments: Iterable[Mapping[str, Any]]) -> str | None:
    """The id of the linked issues comment the App already posted on a pull request, or `None`."""
    from app.domains.integrations.issue_sync import posted_by_app

    for comment in comments:
        lines = str(comment.get("body") or "").splitlines()
        if comment.get("id") and posted_by_app(comment) and lines and lines[0].strip() == LINKED_ISSUES_HEADING:
            return str(comment["id"])
    return None


def _current_keys(keys: Iterable[str], links: Sequence[IssueLink]) -> list[str]:
    """The issue keys a pull request names now, whatever it named when a write-back was queued.

    Args:
        keys: The keys the job was queued with.
        links: Every link of the pull request, detached ones included.

    Returns:
        The job's keys without those a later delivery detached, and with those
        the newest delivery names.
    """
    newest = max((link.pr_updated_ms for link in links), default=0)
    detached = {link.issue_key for link in links if link.detached}
    named = {link.issue_key for link in links if not link.detached and link.pr_updated_ms == newest}
    return sorted((set(keys) - detached) | named)


def _write_back(repositories: Repositories, job: Mapping[str, Any]) -> None:
    """Comment the linked issues on the pull request and set the check run.

    Skipped entirely when the link already carries this state, which is what keeps
    a redelivery from posting a second identical comment. The comment's id is saved
    before the check run is set, and a pull request with no saved id is searched
    for the App's comment first, so a retry after a failure or a lost answer edits
    that comment instead of posting another. The issues listed are the ones the
    pull request names now, so a late job cannot put back one that was removed or
    drop one that was added. The check run is set by
    `head_sha`, so GitHub itself replaces rather than duplicates it. The repository
    is addressed by id, so a rename between the delivery and the job changes
    nothing; a job queued before jobs carried the id is dropped, and the pull
    request's next delivery queues it again. Issue titles are written only to a
    private repository; a public one gets each key and its status.
    """
    workspace_id = str(job.get("workspace_id", ""))
    keys = [str(key) for key in (job.get("keys") or [])]
    link_ids = [str(link_id) for link_id in (job.get("link_ids") or [])]
    if not workspace_id or not keys:
        return

    installation = repositories.github.get_installation(workspace_id)
    if installation is None:
        return

    links = [repositories.github.get_link(workspace_id, link_id) for link_id in link_ids]
    present = [link for link in links if link is not None]
    if (
        present
        and len(present) == len(link_ids)
        and all(link.detached or (link.comment_id and link.check_run_id) for link in present)
    ):
        _log.info(
            "Skipped a write-back that is already current.",
            extra={"event": "integrations.writeback.skipped"},
        )
        return

    repository_id = str(job.get("repository_id", ""))
    pr_number = int(job.get("pr_number", 0) or 0)
    if not repository_id or not pr_number:
        _log.info(
            "Dropped a write-back with no repository id.",
            extra={"event": "integrations.writeback.unaddressed"},
        )
        return

    linked = repositories.github.list_links_for_pr(workspace_id, str(job.get("pr_node_id", ""))) or present
    keys = _current_keys(keys, linked)
    if not keys:
        return
    existing = next((link for link in linked if link.comment_id), None)
    body = _linked_issues_body(
        repositories, workspace_id, keys, linked, show_titles=_shows_titles(repositories, workspace_id, job)
    )
    head_sha = str(job.get("head_sha", ""))

    comment_id = existing.comment_id if existing is not None else None
    check_run_id = next((link.check_run_id for link in present if link.check_run_id), None)
    token = github_issues.installation_token(str(installation.installation_id))
    if not comment_id:
        comment_id = _posted_write_back(github_issues.list_comments(token, repository_id, pr_number))
    if comment_id:
        github_issues.update_comment(token, repository_id, comment_id, body)
    else:
        comment_id = str(github_issues.create_comment(token, repository_id, pr_number, body)["id"])
    written = [link for link in present if not link.detached]
    for link in written:
        if link.comment_id != comment_id:
            repositories.github.update_link(workspace_id, link.link_id, comment_id=comment_id)

    if head_sha:
        check_run = github_issues.create_check_run(
            token,
            repository_id,
            name=CHECK_NAME,
            head_sha=head_sha,
            conclusion="success",
            title=f"{len(keys)} linked issue{'s' if len(keys) != 1 else ''}",
            summary=body,
        )
        check_run_id = str(check_run["id"])

    for link in written:
        repositories.github.update_link(
            workspace_id,
            link.link_id,
            comment_id=comment_id,
            check_run_id=check_run_id,
        )


def build_router(repositories: Repositories | None = None) -> APIRouter:
    """The dispatch consumer's router, mounted at the root with no API prefix."""
    bundle = repositories if repositories is not None else _GRANT.bundle()
    router = APIRouter()

    def consume(record: Mapping[str, Any]) -> None:
        """Handle one record against this domain's bundle."""
        handle_record(bundle, record)

    register_stream_consumer(router, consume, log_event="integrations.dispatch.batch")
    return router
