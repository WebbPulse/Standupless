"""The `webhook-dispatch` consumer: write-back to GitHub, issue and label sync, and outbound webhooks.

The GitHub job kinds and the webhook kind share one queue because they share a
failure mode. Both are calls to somebody else's HTTP endpoint, both are slow, and
both must not be able to fail a transaction that has already been committed, so
both are queued rather than called from a request or from the events consumer.

A GitHub job that is rate limited, unanswered or waiting for another attempt's claim
goes back to the queue with a delay, for up to a day. One that fails for any other
reason raises, the event source mapping redelivers it, and the dead-letter queue
catches it once its receives are spent. A webhook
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
from app.common.db.dynamo.base import utc_now
from app.common.db.dynamo.github import IssueLink, WriteBack, written_back_key
from app.common.project_cadence import CHANNEL_UPDATE_DUE_JOB
from app.common.standup import CHANNEL_STANDUP_JOB
from app.domains.integrations import github_issues
from app.domains.integrations.consumers.deferral import deferring_waits
from app.domains.integrations.outbound.delivery import ATTEMPT_JOB, run_attempt

_log = logging.getLogger(__name__)

_GRANT = CONSUMERS["integrations-dispatch-consumer"]
"""The tables this consumer's function is granted, which every record is handled within."""

CHECK_NAME = "Standupless"

_MARKDOWN_SPECIAL = re.compile(r"([\\`*_{}\[\]()#+\-.!|<>~@:])")
"""Characters that would let an issue title open a link, a mention or markup."""

LINKED_ISSUES_HEADING = "Linked issues:"
"""The first line of the write-back comment, which is how a retry finds one it already posted."""

WRITE_BACK_PASSES = 3
"""How many times one job writes a pull request whose links keep changing under it."""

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
    """The comment and check run summary: one list item per linked issue, or `None.` once all were removed.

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
    if not keys:
        lines.append("None.")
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
        The keys of the links still attached that the job or the newest delivery
        names, and of every merged link, because an edit after the merge unlinks
        nothing. A key with no link is left out, because its link was deleted.
    """
    wanted = set(keys)
    newest = max((link.pr_updated_ms for link in links), default=0)
    return sorted(
        {
            link.issue_key
            for link in links
            if not link.detached
            and (link.issue_key in wanted or link.pr_updated_ms == newest or link.pr_state == "merged")
        }
    )


def _write_back(repositories: Repositories, job: Mapping[str, Any]) -> None:
    """Write one pull request's linked issues comment and check run, one job at a time.

    The pull request is claimed before its links are read and until what was written
    is saved, so two jobs never both post and an older job never overwrites a newer
    one. A job that fails keeps its claim until it goes stale, because GitHub may
    still be applying the call that failed. The repository is addressed by id, so
    a rename between the delivery and the job changes nothing; a job queued before
    jobs carried the id is dropped, and the pull request's next delivery queues it
    again.

    Raises:
        ClaimHeld: Another job holds the pull request, so the queue must keep this one.
    """
    from app.domains.integrations.issue_sync import PENDING_STALE, ClaimHeld

    workspace_id = str(job.get("workspace_id", ""))
    if not workspace_id or "keys" not in job:
        return

    installation = repositories.github.get_installation(workspace_id)
    if installation is None:
        return

    repository_id = str(job.get("repository_id", ""))
    pr_number = int(job.get("pr_number", 0) or 0)
    if not repository_id or not pr_number:
        _log.info(
            "Dropped a write-back with no repository id.",
            extra={"event": "integrations.writeback.unaddressed"},
        )
        return

    claim = repositories.github.claim_write_back(
        workspace_id, repository_id, pr_number, stale_before=utc_now() - PENDING_STALE
    )
    if claim is None:
        raise ClaimHeld("another job is writing back to this pull request")
    _write_back_claimed(repositories, job, workspace_id, repository_id, pr_number, str(installation.installation_id))
    repositories.github.release_write_back(workspace_id, repository_id, pr_number, claim)


def _is_current(row: WriteBack, keys: Sequence[str], head_sha: str) -> bool:
    """Whether a pull request's comment and the check run on one commit already list `keys`.

    A pull request that names no issue needs neither, so without any keys only what
    was written before has to change.
    """
    return _comment_is_current(row, keys) and _check_is_current(row, keys, head_sha)


def _comment_is_current(row: WriteBack, keys: Sequence[str]) -> bool:
    """Whether the comment is known to list `keys`, or known not to exist when there are none."""
    return row.keys == list(keys)


def _check_is_current(row: WriteBack, keys: Sequence[str], head_sha: str) -> bool:
    """Whether the commit's check run lists `keys`, or the commit needs none."""
    if not head_sha:
        return True
    check = row.check_on(head_sha)
    return not keys if check is None else check.keys == list(keys)


def _write_back_claimed(
    repositories: Repositories,
    job: Mapping[str, Any],
    workspace_id: str,
    repository_id: str,
    pr_number: int,
    installation_id: str,
) -> None:
    """Make a claimed pull request's comment and check run list the issues it names now.

    What was written is remembered per pull request, so a redelivery writes nothing,
    while a push to a new commit or a change to the issues does. Each part is marked
    unknown before it is written and saved as soon as it is, so a job after a lost
    answer writes it again even when the issues have changed back. A pull request
    with no remembered comment is searched for the App's comment first, so that job
    edits it instead of posting another. A late job cannot put back
    an issue that was removed or drop one that was added. GitHub cannot make an edit
    conditional, so the links are read before each pass and once more at the end,
    and the write is repeated when they changed. Issue titles are written only to a
    private repository; a public one gets each key and its status.

    Args:
        repositories: The consumer's bundle.
        job: The write-back job.
        workspace_id: The workspace writing back.
        repository_id: GitHub's id of the repository.
        pr_number: The pull request's number.
        installation_id: The installation to mint a token for.

    Raises:
        RuntimeError: The links changed during every pass, so the queue must run the job again.
    """
    head_sha = str(job.get("head_sha", ""))
    queued_keys = [str(key) for key in job["keys"]]

    def read() -> tuple[list[IssueLink], list[str]]:
        """The pull request's links, and the keys it names now."""
        links = repositories.github.list_links_for_pr(workspace_id, str(job.get("pr_node_id", "")))
        return links, _current_keys(queued_keys, links)

    linked, keys = read()
    row = repositories.github.get_write_back(workspace_id, repository_id, pr_number) or WriteBack(
        workspace_id=workspace_id,
        github_key=written_back_key(repository_id, pr_number),
        comment_id=next((link.comment_id for link in linked if link.comment_id), None),
    )
    if _is_current(row, keys, head_sha):
        _log.info(
            "Skipped a write-back that is already current.",
            extra={"event": "integrations.writeback.skipped"},
        )
        return

    show_titles = _shows_titles(repositories, workspace_id, job)
    token = github_issues.installation_token(installation_id)
    if row.comment_id is None:
        posted = _posted_write_back(github_issues.list_comments(token, repository_id, pr_number))
        row = row.model_copy(update={"comment_id": posted})

    for _pass in range(WRITE_BACK_PASSES):
        linked, keys = read()
        if _is_current(row, keys, head_sha):
            return
        body = _linked_issues_body(repositories, workspace_id, keys, linked, show_titles=show_titles)
        if not _comment_is_current(row, keys):
            comment_id = row.comment_id
            if comment_id is not None or keys:
                row = repositories.github.save_write_back(row.model_copy(update={"keys": None}))
                comment_id = _put_comment(token, repository_id, pr_number, comment_id, body)
            row = repositories.github.save_write_back(
                row.model_copy(update={"comment_id": comment_id, "keys": list(keys)})
            )
        if not _check_is_current(row, keys, head_sha):
            row = repositories.github.save_write_back(row.with_check(head_sha, None))
            github_issues.create_check_run(
                token,
                repository_id,
                name=CHECK_NAME,
                head_sha=head_sha,
                conclusion="success",
                title=f"{len(keys)} linked issue{'s' if len(keys) != 1 else ''}",
                summary=body,
            )
            row = repositories.github.save_write_back(row.with_check(head_sha, keys))

    if not _is_current(row, read()[1], head_sha):
        raise RuntimeError("the pull request's links kept changing while they were written back")


def _put_comment(token: str, repository_id: str, pr_number: int, comment_id: str | None, body: str) -> str:
    """Post the linked issues comment or edit the one already there, answering its id.

    A comment somebody deleted on GitHub is left deleted, so it neither comes back
    nor keeps the check run from being set.
    """
    if comment_id is None:
        return str(github_issues.create_comment(token, repository_id, pr_number, body)["id"])
    try:
        github_issues.update_comment(token, repository_id, comment_id, body)
    except github_issues.GitHubNotFound:
        _log.info(
            "Left a deleted linked issues comment deleted.",
            extra={"event": "integrations.writeback.comment_deleted"},
        )
    return comment_id


def build_router(repositories: Repositories | None = None) -> APIRouter:
    """The dispatch consumer's router, mounted at the root with no API prefix."""
    bundle = repositories if repositories is not None else _GRANT.bundle()
    router = APIRouter()

    def consume(record: Mapping[str, Any]) -> None:
        """Handle one record against this domain's bundle, deferring one that has to wait for GitHub."""
        with deferring_waits():
            handle_record(bundle, record)

    register_stream_consumer(router, consume, log_event="integrations.dispatch.batch")
    return router
