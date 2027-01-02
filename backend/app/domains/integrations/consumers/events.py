"""The `github-events` consumer: turns a GitHub delivery into links and transitions.

This is where every decision that needs a database read happens, off the request
path, because the receiver has to answer GitHub inside its timeout and a fan-out
across teams and issues does not fit there.

The ordering guarantee is weak by design. SQS is not ordered, so a merge can be
handled before the open that preceded it, and a redrive from the dead letter queue
replays a delivery long after the pull request moved on. Two guards make a late
delivery a no-op instead of a regression. The link row is written only when the
pull request's own `updated_at` is not older than the one the row holds, with a
merge terminal, and a delivery that loses that check moves no issue and queues no
write-back. A transition that does run is still guarded on the issue's own
`updated_at`, so a person's change after the event is kept.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping, Sequence

from fastapi import APIRouter
from webbpulse.events import register_stream_consumer

from app.common.api.dependencies.repositories import Repositories
from app.common.change_source import GITHUB
from app.common.composition.consumers import CONSUMERS
from app.common.core.config import settings
from app.common.db.dynamo.activity import build_activity
from app.common.db.dynamo.base import utc_now
from app.common.db.dynamo.github import IssueLink, PullRequestState, link_key, source_millis
from app.common.db.dynamo.issues import IssueWriteConflict
from app.common.db.dynamo.team_config import RELEASE_HELD_TRIGGER
from app.common.issue_key_search import find_keys
from app.common.issue_move import find_issue_by_number
from app.common.push import deliver_push
from app.common.team_retirement import is_retired
from app.domains.integrations import linking, pr_labels, pr_resync, pr_status, verified_moves
from app.domains.integrations.consumers.deferral import deferring_waits
from app.domains.integrations.deployments import DEPLOYMENT_RECHECK_EVENT
from app.domains.integrations.issue_moves import move_issue
from app.domains.integrations.pr_summary import refresh_for_pr
from app.domains.integrations.service import effective_transitions

_log = logging.getLogger(__name__)

_GRANT = CONSUMERS["integrations-events-consumer"]
"""The tables this consumer's function is granted, which every record is handled within."""

WRITEBACK_EVENTS = frozenset({"pull_request"})

NAMED_REPOSITORY_EVENTS = frozenset({"pull_request", "push", "issues", "issue_comment", "repository"})
"""Deliveries whose `repository` object refreshes the stored display names and visibility.

A `repository` delivery with the `publicized` action is how a repository turning
public reaches a two way sync, which drops to one way."""

TRUSTED_ASSOCIATIONS = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})
"""The `author_association` values GitHub gives people with a standing in the repository.

Anyone else, which on a public repository includes the author of any fork pull
request, is acted on only when they linked a GitHub account to a workspace member."""


def _body(record: Mapping[str, Any]) -> Mapping[str, Any]:
    """The envelope payload inside one SQS record.

    A record whose body will not parse is dropped rather than raised on, because a
    malformed message would otherwise be retried until the queue gives up on it and
    every delivery behind it waits.
    """
    raw = record.get("body")
    if not isinstance(raw, str):
        return {}
    try:
        envelope = json.loads(raw)
    except ValueError:
        _log.warning("A github-events record would not parse.", extra={"event": "integrations.events.unparseable"})
        return {}
    payload = envelope.get("payload") if isinstance(envelope, Mapping) else None
    return payload if isinstance(payload, Mapping) else {}


def _event_time(record: Mapping[str, Any], payload: Mapping[str, Any]) -> datetime:
    """When the delivery was raised, for the manual-change guard.

    The envelope's own `occurred_at` is preferred over the SQS timestamp because it
    is when the receiver accepted the delivery, which is as close as this gets to
    when the pull request actually changed.
    """
    raw = record.get("body")
    if isinstance(raw, str):
        try:
            envelope = json.loads(raw)
            occurred = envelope.get("occurred_at") if isinstance(envelope, Mapping) else None
            if isinstance(occurred, str):
                return datetime.fromisoformat(occurred.replace("Z", "+00:00"))
        except ValueError:
            pass
    return utc_now()


def _pull_request_time(pull_request: Mapping[str, Any], event_at: datetime) -> datetime:
    """The pull request's own `updated_at`, which orders deliveries about it.

    Falls back to when the receiver accepted the delivery, which a redrive keeps,
    so a payload without the field still orders behind a newer one.
    """
    raw = pull_request.get("updated_at")
    if isinstance(raw, str) and raw:
        try:
            return datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            pass
    return event_at


def _resolve_workspace(repositories: Repositories, installation_id: str) -> str:
    """Which workspace an installation belongs to, or empty when none does.

    The one cross-workspace read in the product, and it is why the `github` table
    carries `installation_id-index`: a delivery names an installation and nothing
    else, so the tenant has to be looked up before any workspace-scoped read.
    """
    if not installation_id:
        return ""
    installation = repositories.github.installation_by_id(installation_id)
    return installation.workspace_id if installation is not None else ""


def _prefixes(repositories: Repositories, workspace_id: str) -> dict[str, list[str]]:
    """The key prefixes of every team of the workspace, current prefix first.

    A repository's pin chooses only which team's releases it feeds, so every
    repository searches every team's prefixes. Retired prefixes follow the current
    one, so a branch or commit written before a key change still links.
    """
    teams = repositories.teams.list_for_workspace(workspace_id)
    if not teams:
        return {}
    aliases = repositories.teams.aliases_by_team(workspace_id)
    return {team.team_id: [team.key_prefix, *aliases.get(team.team_id, [])] for team in teams if team.key_prefix}


def _from_same_repository(pull_request: Mapping[str, Any], repository_id: str) -> bool:
    """Whether a pull request's head branch lives in the repository it targets.

    Pushing a branch to the base repository already takes write access to it, so a
    same-repository head vouches for its author the way a collaborator's standing
    does. A fork's head repository differs, and a deleted fork reports none.

    Args:
        pull_request: The `pull_request` object of a delivery.
        repository_id: The id of the repository the delivery is about.

    Returns:
        True when the head repository's id is the base repository's id.
    """
    head = pull_request.get("head")
    head_repository = head.get("repo") if isinstance(head, Mapping) else None
    head_id = str(head_repository.get("id", "") or "") if isinstance(head_repository, Mapping) else ""
    return bool(head_id) and head_id == repository_id


def _pull_request_author(
    repositories: Repositories, workspace_id: str, pull_request: Mapping[str, Any], repository_id: str
) -> tuple[bool, str | None]:
    """Whether a pull request's author may link issues, and the workspace member they linked as.

    Trusted means a linked workspace member, an author GitHub reports as the
    repository's owner, an organization member or a collaborator, or a pull request
    whose head branch was pushed to the base repository itself, which covers GitHub
    App bots that GitHub reports with no association.

    Args:
        repositories: The repository bundle.
        workspace_id: The workspace the delivery belongs to.
        pull_request: The `pull_request` object of a delivery.
        repository_id: The id of the repository the delivery is about.

    Returns:
        Whether the pull request is trusted, and the linked member's user id or None.
    """
    from app.domains.integrations.issue_sync import _author_for_github

    user = pull_request.get("user")
    github_id = str(user.get("id", "") or "") if isinstance(user, Mapping) else ""
    member = _author_for_github(repositories, workspace_id, github_id)
    association = str(pull_request.get("author_association", "") or "").upper()
    trusted = (
        member is not None or association in TRUSTED_ASSOCIATIONS or _from_same_repository(pull_request, repository_id)
    )
    return trusted, member


def _reachable_teams(
    repositories: Repositories,
    workspace_id: str,
    member: str | None,
) -> set[str]:
    """The teams a pull request may reach for its author, pinned repository or not.

    An open team is reachable by any trusted author. A private team is reachable
    only when the author is a linked member who can see it, which also holds a
    linked guest to the teams they belong to.
    """
    from app.common.team_privacy import person_can_see_team

    private = set(repositories.memberships.list_private_team_ids(workspace_id))
    reachable: set[str] = set()
    for team in repositories.teams.list_for_workspace(workspace_id):
        if member is not None and person_can_see_team(repositories, workspace_id, team.team_id, member):
            reachable.add(team.team_id)
        elif team.team_id not in private:
            reachable.add(team.team_id)
    return reachable


def handle_record(repositories: Repositories, record: Mapping[str, Any]) -> None:
    """Handle one queued GitHub delivery, or a GitLab merge request event, which names its workspace itself."""
    repositories = _GRANT.narrow(repositories)
    payload = _body(record)
    event = str(payload.get("event", ""))
    body = payload.get("body")
    if not event or not isinstance(body, Mapping):
        return

    if event == "gitlab.merge_request":
        from app.domains.integrations.gitlab.events import handle as handle_gitlab

        handle_gitlab(repositories, payload, _event_time(record, payload))
        return

    installation = body.get("installation")
    installation_id = str(installation.get("id", "")) if isinstance(installation, Mapping) else ""

    if event == "installation":
        _handle_installation(repositories, body, installation_id)
        return
    if event == "installation_repositories":
        _handle_installation_repositories(repositories, body, installation_id)
        return

    workspace_id = _resolve_workspace(repositories, installation_id)
    if not workspace_id:
        _log.info(
            "Dropped a delivery for an installation no workspace owns.",
            extra={"event": "integrations.events.unknown_installation"},
        )
        return

    if event == pr_resync.RESYNC_EVENT:
        pr_resync.handle_resync(repositories, workspace_id, body)
        return
    pr_resync.maybe_sweep(repositories, workspace_id)

    repository = body.get("repository")
    if event in NAMED_REPOSITORY_EVENTS and isinstance(repository, Mapping):
        from app.domains.integrations.installs import (
            adopt_delivered_repository,
            refresh_repository_names,
            refresh_repository_visibility,
        )

        if not (event == "repository" and body.get("action") == "deleted"):
            adopt_delivered_repository(repositories, workspace_id, installation_id, repository)
        refresh_repository_names(repositories, workspace_id, repository)
        refresh_repository_visibility(repositories, workspace_id, repository)
    if event == "repository":
        return

    if event == "pull_request":
        fold_pull_request(repositories, workspace_id, body, _event_time(record, payload))
    elif event == "push":
        _handle_push(repositories, workspace_id, body, _event_time(record, payload))
    elif event == "issues":
        from app.domains.integrations.issue_sync import handle_issue_event

        handle_issue_event(repositories, workspace_id, body)
    elif event == "issue_comment":
        from app.domains.integrations.issue_sync import handle_comment_event

        handle_comment_event(repositories, workspace_id, body)
    elif event == "pull_request_review":
        pr_status.handle_review(repositories, workspace_id, body)
    elif event == "check_run":
        pr_status.handle_check_run(repositories, workspace_id, body, settings.GITHUB_APP_SLUG)
        verified_moves.handle_check_run(repositories, workspace_id, body)
    elif event == pr_status.RECONCILE_EVENT:
        pr_status.handle_reconcile(repositories, workspace_id, body, settings.GITHUB_APP_SLUG)
    elif event == "deployment_status":
        from app.domains.integrations.deployments import handle_deployment_status

        handle_deployment_status(repositories, workspace_id, body)
        verified_moves.handle_deployment_status(repositories, workspace_id, body)
    elif event == verified_moves.MERGE_RECHECK_EVENT:
        verified_moves.handle_recheck(repositories, workspace_id, body)
    elif event == DEPLOYMENT_RECHECK_EVENT:
        from app.domains.integrations.deployments import handle_deployment_recheck

        handle_deployment_recheck(repositories, workspace_id, body)
    elif event == "create":
        from app.domains.integrations.tag_releases import handle_create

        handle_create(repositories, workspace_id, body)
    elif event == "release":
        from app.domains.integrations.tag_releases import handle_release

        handle_release(repositories, workspace_id, body)
    elif event == "label":
        from app.domains.integrations.label_sync import on_label_delivery

        on_label_delivery(repositories, workspace_id, body)


def fold_pull_request(
    repositories: Repositories,
    workspace_id: str,
    body: Mapping[str, Any],
    event_at: datetime,
) -> None:
    """Fold one `pull_request` delivery, whether GitHub sent it or a read back rebuilt it."""
    installation = body.get("installation")
    installation_id = str(installation.get("id", "")) if isinstance(installation, Mapping) else ""
    recorded = _handle_pull_request(repositories, workspace_id, body, event_at)
    _track_reviewers(repositories, workspace_id, body, event_at, recorded=recorded)
    _reconcile_on_close(repositories, workspace_id, body, installation_id)


def _reconcile_on_close(
    repositories: Repositories,
    workspace_id: str,
    body: Mapping[str, Any],
    installation_id: str,
) -> None:
    """Read a tracked pull request's checks back from GitHub once when it closes or merges.

    A check still running at the merge reports its result naming no pull request
    once the branch is deleted, so the merge is the last moment to read them.
    """
    if str(body.get("action", "")) != "closed":
        return
    pull_request = body.get("pull_request")
    repository = body.get("repository")
    if not isinstance(pull_request, Mapping) or not isinstance(repository, Mapping):
        return
    number = pull_request.get("number")
    if not isinstance(number, int) or isinstance(number, bool) or number <= 0:
        return
    pr_status.reconcile_checks(
        repositories,
        workspace_id,
        installation_id,
        str(repository.get("id", "")),
        number,
        settings.GITHUB_APP_SLUG,
    )


def _handle_installation(repositories: Repositories, body: Mapping[str, Any], installation_id: str) -> None:
    """Keep the install row current, and drop it when the App is uninstalled.

    `created` is usually a no-op: the delivery tends to beat the browser back to the
    callback, and an installation only has a workspace once the callback binds it.
    """
    from app.domains.integrations.installs import refresh_installation, remove_installation, set_suspended

    action = str(body.get("action", ""))
    workspace_id = _resolve_workspace(repositories, installation_id)
    if not workspace_id:
        return
    if action == "deleted":
        remove_installation(repositories, workspace_id)
        _log.info("Removed an uninstalled GitHub App.", extra={"event": "integrations.uninstalled"})
        return
    if action == "suspend":
        set_suspended(repositories, workspace_id, utc_now())
        _log.info("Marked a GitHub installation suspended.", extra={"event": "integrations.suspended"})
        return
    if action in ("created", "new_permissions_accepted", "unsuspend"):
        refresh_installation(repositories, installation_id)


def _handle_installation_repositories(
    repositories: Repositories,
    body: Mapping[str, Any],
    installation_id: str,
) -> None:
    """Apply an added or removed repository delta, and push the workspace label set to what was added."""
    from app.domains.integrations.installs import apply_repository_changes, set_repository_selection

    workspace_id = _resolve_workspace(repositories, installation_id)
    if not workspace_id:
        return
    set_repository_selection(repositories, workspace_id, str(body.get("repository_selection", "")))
    added = body.get("repositories_added")
    removed = body.get("repositories_removed")
    added_entries = [entry for entry in (added or []) if isinstance(entry, Mapping)]
    apply_repository_changes(
        repositories,
        workspace_id,
        installation_id,
        added=added_entries,
        removed=[entry for entry in (removed or []) if isinstance(entry, Mapping)],
    )
    if added_entries:
        from app.domains.integrations.label_set import queue_added

        queue_added(repositories, workspace_id, [str(entry.get("id", "")) for entry in added_entries])


def _handle_pull_request(
    repositories: Repositories,
    workspace_id: str,
    body: Mapping[str, Any],
    event_at: datetime,
) -> bool:
    """Link a pull request to the issues it names, move them if a rule says so, and say whether it folded the row.

    An issue whose link refuses the write as stale is left alone, and a delivery
    any link refused queues no write-back and no label sync, because every link of
    one pull request shares its `updated_at` and the comment, check run and labels
    would describe a state that has since moved on.

    A pull request from an untrusted author, such as a fork pull request from an
    outsider, links nothing and posts nothing. A pull request reaches only the
    teams its author may reach, whatever team the repository is pinned to, so
    naming a private team's key does nothing for someone outside that team.

    A key the body only mentions in passing links its issue and moves nothing. Once
    an edit names it in the title or after a magic word, it moves as a new link does.
    A key a merged pull request's commits only mention in a commit body moves nothing
    either, unless the merged pull request that commit cites closed it.

    A delivery about an already merged pull request that is not the merge itself,
    such as an edit, cannot change what the merge decided: a merged link keeps its
    closing word, move and hold, and a link the merge has not folded yet is left for
    it, since a write here would stamp the row newer and refuse the merge as stale.
    """
    pull_request = body.get("pull_request")
    repository = body.get("repository")
    if not isinstance(pull_request, Mapping) or not isinstance(repository, Mapping):
        return False

    repository_id = str(repository.get("id", ""))
    trusted, member = _pull_request_author(repositories, workspace_id, pull_request, repository_id)
    if not trusted:
        _log.info(
            "Ignored a pull request from an untrusted author.",
            extra={"event": "integrations.pr_untrusted_author"},
        )
        return False

    reachable = _reachable_teams(repositories, workspace_id, member)
    prefixes = {
        team_id: rows for team_id, rows in _prefixes(repositories, workspace_id).items() if team_id in reachable
    }
    if not prefixes:
        return False

    head = pull_request.get("head")
    branch = str(head.get("ref", "")) if isinstance(head, Mapping) else ""
    base = pull_request.get("base")
    base_branch = str(base.get("ref", "")) if isinstance(base, Mapping) else ""
    title = str(pull_request.get("title", ""))
    pr_body = str(pull_request.get("body") or "")

    action = str(body.get("action", ""))
    merged = bool(pull_request.get("merged"))
    draft = bool(pull_request.get("draft"))
    state = linking.pr_state(state=str(pull_request.get("state", "")), merged=merged, draft=draft)
    trigger = linking.trigger_for(action, merged=merged, draft=draft)

    node_id = str(pull_request.get("node_id", "")) or f"{repository_id}#{pull_request.get('number', '')}"
    pr_updated_ms = source_millis(_pull_request_time(pull_request, event_at))
    commit_messages: list[str] = []
    if trigger == "pr_merged" and _has_merge_rules(repositories, workspace_id, prefixes):
        try:
            commit_messages = _merged_commit_messages(body, pull_request, repository_id)
        except Exception:
            _settle_merge(repositories, workspace_id, body, node_id, pr_updated_ms, state)
            raise
    promotion = linking.is_promotion_branch(branch)
    found = linking.extract(
        prefixes, branch=branch, title=title, body=pr_body, commit_messages=commit_messages, promotion=promotion
    )
    carried = _cited_keys(repositories, workspace_id, prefixes, repository_id, commit_messages)
    named = {row.key for row in found}
    found.extend(row for key, (row, _messages) in carried.items() if key not in named)
    if not found:
        _record_pull_request(repositories, workspace_id, body, node_id, pr_updated_ms, create=False)
        pr_labels.after_delivery(repositories, workspace_id, body, node_id, pr_updated_ms, [])
        if repositories.github.list_links_for_pr(workspace_id, node_id, limit=1):
            _enqueue_writeback(workspace_id, repository, pull_request, [], [])
        refresh_for_pr(repositories, workspace_id, node_id)
        return True

    user = pull_request.get("user")
    author = str(user.get("login", "")) if isinstance(user, Mapping) else ""

    issues = _resolve_issues(repositories, workspace_id, found)
    if reachable is not None:
        issues = {key: issue for key, issue in issues.items() if issue.team_id in reachable}
    if not issues:
        _record_pull_request(repositories, workspace_id, body, node_id, pr_updated_ms, create=False)
        pr_labels.after_delivery(repositories, workspace_id, body, node_id, pr_updated_ms, [])
        if repositories.github.list_links_for_pr(workspace_id, node_id, limit=1):
            _enqueue_writeback(workspace_id, repository, pull_request, [], [])
        refresh_for_pr(repositories, workspace_id, node_id)
        return True

    tracked = _record_pull_request(repositories, workspace_id, body, node_id, pr_updated_ms, create=True)
    pr_summary = pr_status.summary(tracked)
    promoted_words: dict[str, str | None] = {}
    promoted_quiet: set[str] = set()
    promoted_bare: set[str] = set()
    commit_words = linking.commit_closing_words(prefixes, commit_messages)
    cited = {number for number in map(linking.cited_pull_number, commit_messages) if number is not None}
    direct = (
        linking.extract(prefixes, branch=branch, title=title, body=pr_body, promotion=promotion)
        if trigger == "pr_merged"
        else []
    )
    direct_bare = {row.key for row in direct if _bare(row)}
    if trigger == "pr_merged" and commit_messages:
        bare = direct_bare
        held = {row.key for row in direct if _held(row)}
        promoted_words, promoted_quiet, promoted_bare = _promoted_holds(
            repositories,
            workspace_id,
            prefixes,
            issues,
            found,
            direct_keys={row.key for row in direct} - bare - held,
            held_keys=held,
            commit_messages=commit_messages,
            carried={key: messages for key, (_row, messages) in carried.items()},
            repository_id=repository_id,
            repository_full_name=str(repository.get("full_name", "")),
            node_id=node_id,
        )
        promoted_quiet -= bare | held
    tracking = _tracking_keys(repositories, workspace_id, issues, found, commit_words, node_id) if promotion else set()
    stale = False
    for key, issue in issues.items():
        match = next(row for row in found if row.key == key)
        link_id = f"{node_id}#{issue.issue_id}"
        previous = repositories.github.get_link(workspace_id, link_id)
        after_merge = merged and trigger != "pr_merged"
        if after_merge and previous is not None and previous.pr_state != "merged":
            _log.info(
                "Skipped a pull request delivery that overtook its merge.",
                extra={"event": "integrations.link_merge_pending"},
            )
            stale = True
            continue
        settled = previous if after_merge else None
        closes_bare = False
        if settled is not None:
            closing_word = settled.magic_word
            holds = settled.holds_on_merge
            moves = settled.moves_status
            closes_bare = bool(settled.names_bare)
        elif key in promoted_words:
            closing_word = promoted_words[key]
            closes_bare = closing_word is None and key in promoted_bare
            holds = closing_word is None and not closes_bare
            moves = (match.moves_status and key not in promoted_quiet) or closing_word is not None or closes_bare
        else:
            closing_word = _closing_word(match, commit_words)
            holds = match.holds_on_merge
            moves = match.moves_status and key not in promoted_quiet
            closes_bare = closing_word is None and not holds and moves and key in direct_bare
        if key in tracking:
            moves = False
            closes_bare = False
            holds = False
        issue_trigger = trigger if moves else None
        newly_moving = previous is None or not previous.moves_status
        if moves and newly_moving and issue_trigger is None:
            issue_trigger = linking.trigger_for_new_link(
                action,
                state=str(pull_request.get("state", "")),
                merged=merged,
                draft=draft,
            )
        written = repositories.github.put_link(
            IssueLink(
                workspace_id=workspace_id,
                github_key=link_key(link_id),
                ws_issue=f"{workspace_id}#{issue.issue_id}",
                link_id=link_id,
                issue_id=issue.issue_id,
                issue_key=key,
                repository_full_name=str(repository.get("full_name", "")),
                pr_number=int(pull_request.get("number", 0) or 0),
                pr_title=title,
                pr_url=str(pull_request.get("html_url", "")),
                pr_state=state,
                author_login=author,
                magic_word=closing_word,
                moves_status=moves,
                holds_on_merge=holds,
                names_bare=closes_bare,
                release_noted=previous.release_noted if previous is not None else False,
                close_deferred=previous.close_deferred if previous is not None else False,
                applied_status_id=previous.applied_status_id if previous is not None else None,
                comment_id=previous.comment_id if previous is not None else None,
                check_run_id=previous.check_run_id if previous is not None else None,
                pr_updated_ms=pr_updated_ms,
                repository_id=repository_id,
                applied_labels=previous.applied_labels if previous is not None else [],
                linked_at=previous.linked_at if previous is not None else utc_now(),
                updated_at=utc_now(),
                **pr_summary,
            )
        )
        if not written:
            _log.info(
                "Skipped a pull request delivery older than the stored link.",
                extra={"event": "integrations.link_stale"},
            )
            stale = True
            continue

        work = (
            _linked_work(
                repositories,
                workspace_id,
                issue,
                node_id=node_id,
                base_branch=base_branch,
                head_branch=branch,
                pr_updated_ms=pr_updated_ms,
                repository_id=repository_id,
                repository_full_name=str(repository.get("full_name", "")),
                cited=cited,
            )
            if issue_trigger == "pr_merged"
            else None
        )
        verdict = work or LinkedWork(shipped=True)
        closes = verdict.shipped and (closing_word is not None or verdict.closes_word)
        closes_by_name = verdict.shipped and (closes_bare or verdict.closes_bare)
        held = bool(holds) and not (closes or closes_by_name)
        if work is not None and not work.shipped and (closing_word is not None or closes_bare):
            repositories.github.update_link(workspace_id, link_id, close_deferred=True)
        if work is not None and (closes or closes_by_name):
            for deferred in work.deferred:
                repositories.github.update_link(workspace_id, deferred, close_deferred=False)
        if issue_trigger is not None:
            applied = _apply_transition(
                repositories,
                workspace_id,
                issue,
                issue_trigger,
                closes=closes,
                closes_bare=closes_by_name,
                holds=held,
                base_branch=base_branch,
                event_at=event_at,
                merge=verified_moves.MergedCommit(
                    installation_id=verified_moves.installation_id_of(body),
                    repository_id=repository_id,
                    repository_full_name=str(repository.get("full_name", "")),
                    sha=str(pull_request.get("merge_commit_sha") or ""),
                    base_branch=base_branch,
                    link_id=link_id,
                ),
            )
            if applied is not None:
                repositories.github.update_link(workspace_id, link_id, applied_status_id=applied)
        noted = False
        if work is not None and work.shipped and held and (match.holds_on_merge or work.held):
            noted = _note_release_hold(
                repositories,
                workspace_id,
                issue,
                link_id=link_id,
                base_branch=base_branch,
                pull_request=f"{repository.get('full_name', '')}#{pull_request.get('number', '')}",
                event_at=event_at,
            )
        if not noted and moves and _brings_unreleased_work(issue, state, newly_moving=newly_moving, event_at=event_at):
            repositories.issues.clear_release_hold(issue)

    if tracked is not None:
        pr_status.propagate(repositories, workspace_id, tracked)
    if stale:
        refresh_for_pr(repositories, workspace_id, node_id)
        return True
    link_ids = [f"{node_id}#{issue.issue_id}" for issue in issues.values()]
    _enqueue_writeback(workspace_id, repository, pull_request, sorted(issues), link_ids)
    pr_labels.after_delivery(repositories, workspace_id, body, node_id, pr_updated_ms, link_ids)
    refresh_for_pr(repositories, workspace_id, node_id)
    return True


def _settle_merge(
    repositories: Repositories,
    workspace_id: str,
    body: Mapping[str, Any],
    node_id: str,
    pr_updated_ms: int,
    state: str,
) -> int:
    """Record a merge on the links a pull request already has, before a failed read sends its delivery back.

    A merge reads its commits from GitHub before it links anything, and a rate limit
    or an outage there raises so the record is retried. Without this the links keep
    their open state through every retry, and for good once the record is given up
    on. Only the state and its stamp move: `put_link` orders the write as any
    delivery's, so a replay is a no-op, and the retry still decides the closing
    word, the transition and the write-back.

    Args:
        repositories: The repositories, for the link and state rows.
        workspace_id: The workspace the delivery resolved to.
        body: The `pull_request` delivery.
        node_id: The pull request's node id, which keys its links.
        pr_updated_ms: The pull request's own `updated_at` in epoch milliseconds.
        state: The link state the delivery reports.

    Returns:
        How many links were moved.
    """
    if state != "merged":
        return 0
    moved = 0
    for link in repositories.github.list_links_for_pr(workspace_id, node_id):
        if link.detached or link.pr_state == "merged":
            continue
        settled = link.model_copy(update={"pr_state": state, "pr_updated_ms": pr_updated_ms, "updated_at": utc_now()})
        if repositories.github.put_link(settled):
            moved += 1
    if moved:
        _record_pull_request(repositories, workspace_id, body, node_id, pr_updated_ms, create=False)
        refresh_for_pr(repositories, workspace_id, node_id)
    _log.warning(
        "Recorded a merge whose commits could not be read; the delivery will be retried.",
        extra={"event": "integrations.merge_settled_before_retry", "links": moved},
    )
    return moved


def _tracking_keys(
    repositories: Repositories,
    workspace_id: str,
    issues: Mapping[str, Any],
    found: Sequence[linking.FoundKey],
    commit_words: Mapping[tuple[str, int], str],
    node_id: str,
) -> set[str]:
    """The keys a release or back-merge moves that no feature pull request did work on.

    A release's title lists what it ships, and each of those issues has a feature
    pull request linked. A key with none, such as a standing release tracking
    ticket a release title opens with, or one a back-merge repeats from an earlier
    release's title, names no shipped work, so the release links it and moves
    nothing. A key named after a closing or `Refs` style word keeps its usual
    meaning, since that is said on purpose.

    Args:
        repositories: The repositories, for the issues' link rows.
        workspace_id: The workspace the delivery resolved to.
        issues: The resolved issues, by key.
        found: The keys the release names, with how each was named.
        commit_words: The closing words the release's commits write, by team and number.
        node_id: The release pull request's node id, whose own links do not count.

    Returns:
        The keys whose issues only release or back-merge pull requests link.
    """
    tracking: set[str] = set()
    for row in found:
        issue = issues.get(row.key)
        if issue is None or not _bare(row) or (row.team_id, row.number) in commit_words:
            continue
        page = repositories.github.list_links_for_issue(workspace_id, issue.issue_id, limit=200)
        links = [IssueLink.model_validate(dict(item)) for item in page.items]
        if not any(
            not link.detached
            and not link.link_id.startswith(f"{node_id}#")
            and not linking.is_promotion_branch(link.head_ref)
            for link in links
        ):
            tracking.add(row.key)
    return tracking


def _bare(row: linking.FoundKey) -> bool:
    """Whether a pull request names this key bare: moving, but after no closing, `Refs` or related word."""
    return row.moves_status and row.magic_word is None and not row.holds_on_merge


def _held(row: linking.FoundKey) -> bool:
    """Whether a pull request holds this key with `Refs` and no closing word, so its merge alone never closes it."""
    return row.holds_on_merge and row.magic_word is None


def _closing_word(match: linking.FoundKey, commit_words: Mapping[tuple[str, int], str]) -> str | None:
    """The word that lets this merge finish the key's issue, or `None` when nothing it says closes it.

    The title or body's own closing word comes first. A closing word in a commit
    counts unless the title or body holds the key with `Refs`, which outranks the
    commits as `extract` describes.
    """
    if match.magic_word is not None:
        return match.magic_word
    if match.holds_on_merge:
        return None
    return commit_words.get((match.team_id, match.number))


def _promoted_holds(
    repositories: Repositories,
    workspace_id: str,
    prefixes: Mapping[str, Any],
    issues: Mapping[str, Any],
    found: Sequence[linking.FoundKey],
    *,
    direct_keys: set[str],
    held_keys: set[str],
    commit_messages: Sequence[str],
    carried: Mapping[str, Sequence[str]],
    repository_id: str,
    repository_full_name: str,
    node_id: str,
) -> tuple[dict[str, str | None], set[str], set[str]]:
    """The closing word for each key a merge's commits name, judged by the pull requests that shipped it.

    A promotion names the work it ships through the commits it carries, and a
    squash commit's title repeats the key of a pull request that may only have
    said `Refs` or named it bare. So a commit that cites a merged pull request of
    this repository linking the issue closes it only as that link did: with a
    closing word, or by naming the key bare in its branch or title. A commit
    citing no such link, or a link written before the hold was stored, closes
    only when its own text says a closing word for the key. A key the promotion
    itself names after a closing, `Refs` or related word in its branch, title or
    body is left to the text, as before; one it names bare is judged by its
    commits, so a release titled after the work finishes it only when a pull
    request it ships would have. A key it holds with `Refs` is judged only by the
    shipped links its commits cite, so a release whose footer lists every key it
    carries still finishes the issues a shipped pull request closed, while an
    uncited commit's own closing word never outvotes that `Refs`. A commit also
    names every key its cited pull request linked, as `carried` says, so a key
    that pull request named only in its branch is judged as one in its title.

    Returns:
        The closing word of each key it judged, `None` for a key no word closed;
        the keys to keep still, whose every commit cites a shipped link that never
        moved its issue, as one that only said `Relates to`; and the judged keys
        no closing word finished that a shipped link named bare, which close as a
        bare key does.
    """
    words: dict[str, str | None] = {}
    quiet: set[str] = set()
    bare: set[str] = set()
    by_ident = {(row.team_id, row.number): row for row in found}
    naming: dict[str, list[str]] = {}
    for message in commit_messages:
        for row in find_keys(message, prefixes):
            match = by_ident.get((row.team_id, row.number))
            if match is not None and match.key not in direct_keys and match.key in issues:
                naming.setdefault(match.key, []).append(message)
    for key, messages in carried.items():
        if key not in direct_keys and key in issues:
            listed = naming.setdefault(key, [])
            listed.extend(message for message in messages if message not in listed)
    for key, messages in naming.items():
        match = next(row for row in found if row.key == key)
        ident = (match.team_id, match.number)
        merged = _merged_links_by_number(
            repositories, workspace_id, issues[key].issue_id, repository_id, repository_full_name, node_id
        )
        judged = False
        word: str | None = None
        named_bare = False
        still = True
        for message in messages:
            number = linking.cited_pull_number(message)
            link = merged.get(number) if number is not None else None
            verdict = linking.link_closes(link) if link is not None else None
            if verdict is None:
                if key not in held_keys:
                    word = word or linking.find_closing(message, prefixes).get(ident)
            else:
                judged = True
                if verdict and link is not None:
                    word = word or link.magic_word
                    named_bare = named_bare or not link.magic_word
            if link is None or getattr(link, "magic_word", None) or getattr(link, "moves_status", True):
                still = False
        if not judged:
            continue
        words[key] = word
        if word is None and named_bare:
            bare.add(key)
        if still:
            quiet.add(key)
    return words, quiet, bare


def _cited_keys(
    repositories: Repositories,
    workspace_id: str,
    prefixes: Mapping[str, Any],
    repository_id: str,
    commit_messages: Sequence[str],
) -> dict[str, tuple[linking.FoundKey, list[str]]]:
    """The keys the merged pull requests a merge's commits cite had linked, with the commits citing each.

    A squash commit's title repeats a pull request's title but not its branch, so
    a key that pull request named only in its branch reaches a release through the
    pull request's own links rather than through the commit's text. Only teams in
    `prefixes` are searched, which keeps a team the author cannot reach out, and
    only links that moved their issue are carried: a key the pull request merely
    mentioned in its body or named after a related word links nothing to the
    release. A cited release or back-merge pull request carries nothing, so a
    back-merge of a release never moves the tracking ticket that release named.

    Args:
        repositories: The repositories, for pull request state and link rows.
        workspace_id: The workspace the delivery resolved to.
        prefixes: Each reachable team's key prefixes.
        repository_id: The repository the merge belongs to.
        commit_messages: The merge's commit messages.

    Returns:
        Each key with the moving key row it is linked as and the commits citing it.
    """
    citing: dict[int, list[str]] = {}
    for message in commit_messages:
        number = linking.cited_pull_number(message)
        if number is not None:
            citing.setdefault(number, []).append(message)
    if not citing or not repository_id:
        return {}
    carried: dict[str, tuple[linking.FoundKey, list[str]]] = {}
    for state in repositories.github.get_pr_states(workspace_id, [(repository_id, number) for number in citing]):
        if not state.node_id or linking.is_promotion_branch(state.head_ref):
            continue
        for link in repositories.github.list_links_for_pr(workspace_id, state.node_id):
            if link.detached or link.pr_state != "merged" or not link.moves_status:
                continue
            for row in find_keys(link.issue_key, prefixes):
                carried.setdefault(row.key, (row, []))[1].extend(citing.get(state.pr_number, []))
    return carried


def _merged_links_by_number(
    repositories: Repositories,
    workspace_id: str,
    issue_id: str,
    repository_id: str,
    repository_full_name: str,
    node_id: str,
) -> dict[int, IssueLink]:
    """The issue's links to merged pull requests of this repository, other than this one, by number."""
    page = repositories.github.list_links_for_issue(workspace_id, issue_id, limit=200)
    merged: dict[int, IssueLink] = {}
    for item in page.items:
        link = IssueLink.model_validate(dict(item))
        if link.detached or link.provider != "github" or link.pr_state != "merged":
            continue
        if link.link_id.startswith(f"{node_id}#"):
            continue
        if link.repository_id:
            same = link.repository_id == repository_id
        else:
            same = link.repository_full_name == repository_full_name
        if same:
            merged[link.pr_number] = link
    return merged


def _record_pull_request(
    repositories: Repositories,
    workspace_id: str,
    body: Mapping[str, Any],
    node_id: str,
    pr_updated_ms: int,
    *,
    create: bool,
) -> PullRequestState | None:
    """Fold a `pull_request` delivery's branches and requested reviewers into its state row.

    Only a delivery that links an issue starts a row; one that links nothing still
    moves an existing row, so a pull request that stops naming its issue keeps its
    branches current on the links it already has.
    """
    pull_request = body.get("pull_request")
    repository = body.get("repository")
    if not isinstance(pull_request, Mapping) or not isinstance(repository, Mapping):
        return None
    changes = body.get("changes")
    base_change = changes.get("base") if isinstance(changes, Mapping) else None
    ref_change = base_change.get("ref") if isinstance(base_change, Mapping) else None
    previous_base = str(ref_change.get("from", "") or "") if isinstance(ref_change, Mapping) else ""

    def change(state: PullRequestState) -> None:
        """Fold the snapshot into the row and pin it to the link rows' node id."""
        pr_status.apply_pull_request(
            state, pull_request, pr_updated_ms, repository=repository, previous_base=previous_base
        )
        state.node_id = node_id

    state = pr_status.update_state(
        repositories,
        workspace_id,
        str(repository.get("id", "")),
        int(pull_request.get("number", 0) or 0),
        change,
        create=create,
    )
    if state is not None and not create:
        pr_status.propagate(repositories, workspace_id, state)
    return state


def _track_reviewers(
    repositories: Repositories,
    workspace_id: str,
    body: Mapping[str, Any],
    event_at: datetime,
    *,
    recorded: bool,
) -> None:
    """Keep a pull request's review pointers current and tell a member their review was asked for.

    Runs whatever the author's standing or the teams' prefixes, because only a
    person with write access can request a review. A pull request with no state row
    gains one when it asks a linked member for a review. An existing row the link
    path already folded, `recorded`, is not folded or propagated a second time.
    """
    pull_request = body.get("pull_request")
    repository = body.get("repository")
    if not isinstance(pull_request, Mapping) or not isinstance(repository, Mapping):
        return
    repository_id = str(repository.get("id", ""))
    node_id = str(pull_request.get("node_id", "")) or f"{repository_id}#{pull_request.get('number', '')}"
    pr_updated_ms = source_millis(_pull_request_time(pull_request, event_at))
    requested = pr_status.requested_user_ids(pull_request)
    create = bool(requested) and pr_status.involves_member(repositories, workspace_id, requested)
    if create or not recorded:
        _record_pull_request(repositories, workspace_id, body, node_id, pr_updated_ms, create=create)
    if str(body.get("action", "")) == "review_requested":
        _notify_review_requested(repositories, workspace_id, body, pr_updated_ms)


def _notify_review_requested(
    repositories: Repositories,
    workspace_id: str,
    body: Mapping[str, Any],
    pr_updated_ms: int,
) -> None:
    """Put a review request in the requested member's inbox, unless they asked themselves or turned it off.

    The id is a function of the pull request, the reviewer and the request's
    moment, so a redelivered event is dropped by the inbox's conditional put.
    """
    from app.common.db.dynamo.inbox import REVIEW_REQUESTED, Notification, inbox_partition, instant, notification_id
    from app.domains.integrations.issue_sync import _user_for_github

    reviewer = body.get("requested_reviewer")
    pull_request = body.get("pull_request")
    repository = body.get("repository")
    if not all(isinstance(part, Mapping) for part in (reviewer, pull_request, repository)):
        return
    reviewer_id = str(reviewer.get("id", "") or "")
    sender = body.get("sender")
    sender_id = str(sender.get("id", "") or "") if isinstance(sender, Mapping) else ""
    if not reviewer_id or reviewer_id == sender_id:
        return
    recipient = _user_for_github(repositories, workspace_id, reviewer_id)
    if recipient is None:
        return
    user = repositories.users.get(recipient)
    if user is None or not user.wants_notification(REVIEW_REQUESTED, "in_app"):
        return
    actor = _user_for_github(repositories, workspace_id, sender_id) if sender_id else None
    actor_user = repositories.users.get(actor) if actor else None
    sender_login = str(sender.get("login", "") or "") if isinstance(sender, Mapping) else ""
    full_name = str(repository.get("full_name", "") or "")
    number = int(pull_request.get("number", 0) or 0)
    moment = datetime.fromtimestamp(pr_updated_ms / 1000, tz=timezone.utc) if pr_updated_ms else utc_now()
    row = Notification(
        ws_user=inbox_partition(workspace_id, recipient),
        notification_id=notification_id(
            moment, REVIEW_REQUESTED, recipient, f"{repository.get('id', '')}#{number}#{pr_updated_ms}"
        ),
        workspace_id=workspace_id,
        kind=REVIEW_REQUESTED,
        issue_key=f"{full_name}#{number}",
        issue_title=str(pull_request.get("title", "") or ""),
        team_id="",
        url=str(pull_request.get("html_url", "") or "") or None,
        actor_id=actor or "",
        actor_name=(actor_user.display_name if actor_user is not None else "") or sender_login,
        source=GITHUB,
        recipient_id=recipient,
        created_at=moment,
        unread_at=instant(moment),
    )
    if repositories.inbox.create(row):
        deliver_push(repositories, row, recipient=user)


def _has_merge_rules(repositories: Repositories, workspace_id: str, prefixes: Mapping[str, Any]) -> bool:
    """Whether any team a merge could touch has stored `pr_merged` rules.

    Only a stored rule moves an issue on a merge without a magic word, and a key
    found in a commit message never carries one, so a team on the defaults has no
    use for the commit list and GitHub is not asked for it.
    """
    return any(
        row.trigger == "pr_merged"
        for team_id in prefixes
        for row in repositories.team_config.list_transitions(workspace_id, team_id)
    )


def _merged_commit_messages(
    body: Mapping[str, Any],
    pull_request: Mapping[str, Any],
    repository_id: str,
) -> list[str]:
    """The commit messages of a merged pull request, read from GitHub since the payload lacks them.

    A promotion pull request names no key in its branch, title or body; the keys
    of the work it ships are in its commits. A missing App or a repository GitHub
    no longer shows is logged and read as no commits, so the rest of the delivery
    still applies. A rate limit or an outage raises, so the record is retried.
    """
    from webbpulse.integrations.github import GitHubForbidden, GitHubNotConfigured, GitHubNotFound

    installation = body.get("installation")
    installation_id = str(installation.get("id", "")) if isinstance(installation, Mapping) else ""
    number = pull_request.get("number")
    if not installation_id or not repository_id or not number:
        return []
    base = pull_request.get("base")
    head = pull_request.get("head")
    try:
        return fetch_commit_messages(
            installation_id,
            repository_id,
            str(number),
            base_sha=str(base.get("sha", "")) if isinstance(base, Mapping) else "",
            head_sha=str(head.get("sha", "")) if isinstance(head, Mapping) else "",
        )
    except (GitHubNotConfigured, GitHubNotFound, GitHubForbidden, ValueError):
        _log.warning(
            "Could not read a merged pull request's commits.",
            extra={"event": "integrations.pr_commits_unavailable"},
        )
        return []


def fetch_commit_messages(
    installation_id: str,
    repository_id: str,
    number: str,
    *,
    base_sha: str,
    head_sha: str,
) -> list[str]:
    """Every commit message on one pull request, read with a fresh installation token."""
    from app.domains.integrations import github_issues

    token = github_issues.installation_token(installation_id)
    return github_issues.pull_request_commit_messages(
        token, repository_id, number, base_sha=base_sha, head_sha=head_sha
    )


def _handle_push(
    repositories: Repositories,
    workspace_id: str,
    body: Mapping[str, Any],
    event_at: datetime,
) -> None:
    """Record activity for issues a push's commit messages name.

    A push moves nothing. Commit messages are the least reliable of the four
    sources, since a rebase rewrites them wholesale, so they contribute a mention
    and never a transition. Each commit that names a key is its own row, so the
    feed can name and link the sha.
    """
    repository = body.get("repository")
    if not isinstance(repository, Mapping):
        return
    prefixes = _prefixes(repositories, workspace_id)
    if not prefixes:
        return

    full_name = str(repository.get("full_name", ""))
    commits = [entry for entry in (body.get("commits") or []) if isinstance(entry, Mapping)]
    for commit in commits:
        found = linking.extract(prefixes, commit_messages=[str(commit.get("message", ""))])
        if not found:
            continue
        issues = _resolve_issues(repositories, workspace_id, found)
        for issue in issues.values():
            repositories.activity.record(
                build_activity(
                    workspace_id,
                    issue.team_id,
                    issue.issue_id,
                    "github",
                    "field_changed",
                    actor_kind="github",
                    field="github_commit",
                    to_value=_commit_reference(full_name, commit),
                )
            )


def _commit_reference(full_name: str, commit: Mapping[str, Any]) -> dict[str, str]:
    """What an activity row keeps about one commit: where it landed and how to open it.

    One row per commit rather than one per push, so the feed can name the short sha
    and link it, and the first line of the message is kept so a reader sees what
    the commit said without leaving the issue.
    """
    message = str(commit.get("message", "")).strip().splitlines()
    return {
        "repository": full_name,
        "sha": str(commit.get("id", "")),
        "url": str(commit.get("url", "")),
        "message": (message[0] if message else "")[:200],
    }


def _resolve_issues(repositories: Repositories, workspace_id: str, found: Sequence[linking.FoundKey]) -> dict[str, Any]:
    """The issues the found keys name, keyed by the key, skipping ones that are gone.

    A key names a team and a number, and the number is unique within the team,
    so this is one index read each rather than a scan. A key written before its
    issue moved to another team resolves to the issue where it now lives. A key
    whose issue was deleted resolves to nothing and is simply not linked.
    """
    resolved: dict[str, Any] = {}
    for row in found:
        issue = find_issue_by_number(repositories, workspace_id, row.team_id, row.number)
        if issue is not None:
            resolved[row.key] = issue
    return resolved


def _apply_transition(
    repositories: Repositories,
    workspace_id: str,
    issue: Any,
    trigger: str,
    *,
    closes: bool,
    event_at: datetime,
    base_branch: str = "",
    holds: bool = False,
    closes_bare: bool = False,
    actor_kind: str = GITHUB,
    source: str = GITHUB,
    merge: verified_moves.MergedCommit | None = None,
) -> str | None:
    """Move one issue if a rule says to and nobody has moved it since.

    A merge without a magic word still moves the issue when a rule maps `pr_merged`
    to a status, but only a link that `closes` may take any rule into a completed
    status: a bare key or a `Refs` key moves the issue forward to a started status at
    most, so the first slice of a multi-part change never finishes it. The magic
    word is also what makes a merge close an issue in a team whose rules say
    nothing, which is the design section 4 default. The rule is the
    one for the branch the pull request targets, so a `Fixes` merge into `staging`
    lands in that branch's status rather than closing the issue. Opening, readying
    and merging only ever move an issue forward, so a promotion naming issues already
    on staging leaves them there. A merge that holds its issue, because the pull
    request only said `Refs`, still takes a branch rule into a status that is not
    finished, so partial work merged into `staging` reaches On Staging, but it never
    takes a rule for any branch or one that would finish the issue. Once a pull
    request that closes the issue has merged, every trigger moves it forward only,
    an abandoned pull request's `pr_closed` rule included, so a pull request that
    only references the issue never drags it back along the release path. An issue
    in a retired team is never moved.

    An issue waiting in triage that a rule moves leaves triage through the same
    accept checks a person's accept runs, recorded as an accept, or as a decline
    into a cancelled status. One its team would refuse to accept, for want of a
    required priority or field, takes the status but stays in triage, unless the
    status is a completed one: finished work always leaves triage.

    The `release_held` trigger is the one a team sets to send released but
    unfinished work back, so it may move an issue backward, never into a finished
    status.

    `closes_bare` is a link that finishes the issue only because the pull request
    named its key bare in its branch or title: it may take a stored rule into a
    completed status as a closing word does, but never the default rule, which
    only a closing word fires on merge.

    `actor_kind` and `source` attribute the move, GitHub's by default; a GitLab
    merge request moves an issue as the system, since GitLab is not a change
    source of its own.

    `merge` is the commit a GitHub pull request merged as. A rule that waits for a
    verified deploy passes every check here and then leaves the move pending on
    that commit instead of making it. A GitLab merge names none, since what a rule
    waits for is GitHub's to report, and moves its issue at once.
    """
    if is_retired(repositories.teams.get(workspace_id, issue.team_id)):
        _log.info(
            "Skipped a transition because the issue's team is retired.",
            extra={"event": "integrations.transition_team_retired"},
        )
        return None
    if not linking.may_apply(getattr(issue, "updated_at", None), event_at):
        _log.info(
            "Skipped a transition because the issue moved after the event.",
            extra={"event": "integrations.transition_skipped"},
        )
        return None

    stored = repositories.team_config.list_transitions(workspace_id, issue.team_id)
    statuses = repositories.team_config.list_statuses(workspace_id, issue.team_id)
    rules = effective_transitions(issue.team_id, stored, statuses)

    rule = linking.select_rule(rules, trigger, base_branch)
    if rule is None or (rule.is_default and trigger == "pr_merged" and not closes):
        return None
    target = rule.status_id

    if not target or (target == issue.status_id and not issue.in_triage):
        return None
    target_status = next((row for row in statuses if row.status_id == target), None)
    if not (closes or closes_bare) and linking.completes(target_status):
        _log.info(
            "Skipped a transition into a completed status for a link that does not close the issue.",
            extra={"event": "integrations.transition_not_closing_skipped"},
        )
        return None
    if trigger == RELEASE_HELD_TRIGGER and target_status is not None:
        if target_status.category in linking.FINISHED_CATEGORIES:
            return None
    if holds and trigger == "pr_merged" and not _held_merge_may_take(rule, statuses):
        return None
    if (
        target != issue.status_id
        and trigger != RELEASE_HELD_TRIGGER
        and (
            trigger in linking.FORWARD_ONLY_TRIGGERS
            or _closing_pull_request_merged(repositories, workspace_id, issue.issue_id)
        )
    ):
        by_id = {status.status_id: status for status in statuses}
        if not linking.moves_forward(by_id.get(issue.status_id), by_id.get(target)):
            _log.info(
                "Skipped a transition that would move the issue back.",
                extra={"event": "integrations.transition_backward_skipped"},
            )
            return None

    if merge is not None and trigger == "pr_merged" and (rule.wait_environment or rule.wait_check):
        verified_moves.hold(
            repositories,
            issue,
            target,
            merge,
            environment=rule.wait_environment or "",
            check=rule.wait_check or "",
        )
        return None
    return move_issue(repositories, issue, target, target_status, actor_kind=actor_kind, source=source)


def _closing_pull_request_merged(repositories: Repositories, workspace_id: str, issue_id: str) -> bool:
    """Whether any merged pull request or merge request linked to the issue closed it."""
    page = repositories.github.list_links_for_issue(workspace_id, issue_id, limit=200)
    for item in page.items:
        link = IssueLink.model_validate(dict(item))
        if not link.detached and link.pr_state == "merged" and linking.link_closes(link) is True:
            return True
    return False


RELEASE_HELD_FIELD = "release_held"
"""The activity field a merge records when it ships every linked pull request but `Refs` holds the issue."""


@dataclass(frozen=True)
class LinkedWork:
    """What the issue's other linked pull requests say once a merge has shipped.

    Attributes:
        shipped: Whether no other pull request carrying the issue's work is still
            open or merged but unshipped.
        closes_word: Whether a merge whose close waited on unshipped work said a closing word.
        closes_bare: Whether a merge whose close waited on unshipped work named the key
            bare in its branch or title.
        held: Whether another merged link held the issue with `Refs`.
        deferred: The links whose close waited on unshipped work, which this merge
            finishes once it ships everything.
    """

    shipped: bool
    closes_word: bool = False
    closes_bare: bool = False
    held: bool = False
    deferred: tuple[str, ...] = ()


def _linked_work(
    repositories: Repositories,
    workspace_id: str,
    issue: Any,
    *,
    node_id: str,
    base_branch: str,
    head_branch: str,
    pr_updated_ms: int,
    repository_id: str,
    repository_full_name: str,
    cited: set[int],
) -> LinkedWork:
    """Whether every other pull request carrying the issue's work has shipped with this merge, and what they said.

    A link that only mentions or relates to the issue, a detached one and an
    abandoned pull request carry no work and are passed over. An open or draft
    one has not shipped. A merged one has shipped when it merged into this same
    branch, when this merge's commits cite it from this repository, or when this
    merge or an earlier one linked to the issue, from its base branch into this
    one in its repository, came after it, as a release carrying a branch's whole
    history does. A row that predates the stored base branch counts as shipped.

    The index lists the links, and each is then read again strongly consistent,
    so of several pull requests a native stack merges at once, the delivery that
    runs last sees the others merged. The links whose own close waited because
    other work had not shipped are returned too, so the merge that ships the last
    outstanding pull request finishes the issue they would have closed. Only a
    close that actually waited counts: a closing word whose merge already had
    its chance never finishes an issue somebody moved since, so a later `Refs`
    merge leaves a reopened issue open.

    Args:
        repositories: The repositories, for the issue's links and statuses.
        workspace_id: The workspace the delivery resolved to.
        issue: The issue whose links are read.
        node_id: This pull request's node id, whose own links are left out.
        base_branch: The branch this pull request merged into.
        head_branch: The branch this pull request merged from.
        pr_updated_ms: This pull request's `updated_at` at the merge, in epoch milliseconds.
        repository_id: This pull request's repository id.
        repository_full_name: This pull request's repository, for rows with no id.
        cited: The pull request numbers this merge's commits cite.

    Returns:
        Whether the work shipped, and how the other merged links would close it.
    """
    page = repositories.github.list_links_for_issue(workspace_id, issue.issue_id, limit=200)
    listed = [IssueLink.model_validate(dict(item)) for item in page.items]
    links = [
        link
        for link in repositories.github.get_links(workspace_id, [link.link_id for link in listed])
        if link.issue_id == issue.issue_id and not link.detached
    ]
    others = [link for link in links if not link.link_id.startswith(f"{node_id}#")]

    def same_repository(link: IssueLink, other_id: str, other_name: str) -> bool:
        """Whether a link belongs to the repository named by id, or by name for a row with no id."""
        if link.repository_id and other_id:
            return link.repository_id == other_id
        return link.repository_full_name == other_name

    def released_later(link: IssueLink) -> bool:
        """Whether an earlier merge from the link's base branch into `base_branch` came after the link merged."""
        return any(
            release.pr_state == "merged"
            and release.base_ref == base_branch
            and (not release.head_ref or release.head_ref == link.base_ref)
            and same_repository(release, link.repository_id, link.repository_full_name)
            and release.pr_updated_ms >= link.pr_updated_ms
            for release in others
            if release is not link
        )

    def has_shipped(link: IssueLink) -> bool:
        """Whether one merged link's work reached `base_branch` by this merge."""
        if not link.base_ref or link.base_ref == base_branch:
            return True
        here = same_repository(link, repository_id, repository_full_name)
        if here and link.pr_number in cited:
            return True
        if here and head_branch == link.base_ref and pr_updated_ms >= link.pr_updated_ms:
            return True
        return released_later(link)

    working = [link for link in others if link.moves_status and link.pr_state != "closed"]
    shipped = all(link.pr_state == "merged" and has_shipped(link) for link in working)
    merged = [link for link in working if link.pr_state == "merged"]
    deferred = [link for link in merged if link.close_deferred]
    return LinkedWork(
        shipped=shipped,
        closes_word=shipped and any(link.magic_word for link in deferred),
        closes_bare=shipped and any(not link.magic_word and linking.link_closes(link) is True for link in deferred),
        held=any(link.holds_on_merge and not link.magic_word for link in merged),
        deferred=tuple(link.link_id for link in deferred),
    )


def _note_release_hold(
    repositories: Repositories,
    workspace_id: str,
    issue: Any,
    *,
    link_id: str,
    base_branch: str,
    pull_request: str,
    event_at: datetime,
) -> bool:
    """Record on the issue that a merge shipped all its linked work but `Refs` held it open.

    Written only when the team's merge rule for `base_branch` would have taken the
    issue into a completed status and the issue is not finished already, so an
    issue held on staging stays quiet and one held at release says why it did not
    close. The issue is flagged with the release, which lists filter on, and an
    activity entry is added. The flag names its pull request and the merge's link
    is marked before the entry, so a redelivered webhook records nothing a second
    time. The delivery that sets the mark also moves the issue when the team has a
    `release_held` rule. That move answers the hold and so clears the flag, and the
    entry stays as the record of which release it was.

    Args:
        repositories: The repositories, for the team, its rules and the activity.
        workspace_id: The workspace the delivery resolved to.
        issue: The issue the merge names.
        link_id: The merge's link to the issue, which carries the mark.
        base_branch: The branch the pull request merged into.
        pull_request: The pull request as `owner/repo#number`, shown on the entry.
        event_at: When the merge was raised, which a later hand edit outranks.

    Returns:
        Whether the merge holds the issue, on a redelivery too.
    """
    if is_retired(repositories.teams.get(workspace_id, issue.team_id)):
        return False
    if not linking.may_apply(getattr(issue, "updated_at", None), event_at):
        return False
    statuses = repositories.team_config.list_statuses(workspace_id, issue.team_id)
    stored = repositories.team_config.list_transitions(workspace_id, issue.team_id)
    rule = linking.select_rule(effective_transitions(issue.team_id, stored, statuses), "pr_merged", base_branch)
    by_id = {status.status_id: status for status in statuses}
    if rule is None or not linking.completes(by_id.get(rule.status_id)):
        return False
    current = by_id.get(issue.status_id)
    if current is not None and current.category in linking.FINISHED_CATEGORIES:
        return False
    repositories.issues.hold_release(issue, pull_request, event_at)
    if not repositories.github.claim_release_note(workspace_id, link_id):
        return True
    repositories.activity.record(
        build_activity(
            workspace_id,
            issue.team_id,
            issue.issue_id,
            GITHUB,
            "field_changed",
            actor_kind=GITHUB,
            source=GITHUB,
            field=RELEASE_HELD_FIELD,
            from_value=None,
            to_value=pull_request,
        )
    )
    _move_held_issue(repositories, workspace_id, issue, link_id=link_id, base_branch=base_branch, event_at=event_at)
    return True


HELD_MOVE_ATTEMPTS = 3
"""How often a held issue's move is tried when another write lands on the issue in between."""


def _move_held_issue(
    repositories: Repositories,
    workspace_id: str,
    issue: Any,
    *,
    link_id: str,
    base_branch: str,
    event_at: datetime,
) -> None:
    """Move an issue a release just held open to the status its team chose for that, if it chose one.

    Called only by the delivery that set the link's release mark, so a redelivery
    never moves the issue again. The issue is read afresh, since recording the hold
    wrote to it, and is left alone when its status or team changed meanwhile. The
    mark is already set by then, so a write conflict is tried again here rather
    than by the queue; an issue that stays contended keeps its hold and its status.

    Args:
        repositories: The repositories, for the issue, its rules and the activity.
        workspace_id: The workspace the delivery resolved to.
        issue: The issue as read before the hold was recorded.
        link_id: The release's link to the issue, which records the status applied.
        base_branch: The branch the release merged into.
        event_at: When the release merged, which a later hand edit outranks.
    """
    for _attempt in range(HELD_MOVE_ATTEMPTS):
        current = repositories.issues.get_many(workspace_id, [issue.issue_id], consistent=True).get(issue.issue_id)
        if current is None or (current.status_id, current.team_id) != (issue.status_id, issue.team_id):
            return
        try:
            applied = _apply_transition(
                repositories,
                workspace_id,
                current,
                RELEASE_HELD_TRIGGER,
                closes=False,
                base_branch=base_branch,
                event_at=event_at,
            )
        except IssueWriteConflict:
            continue
        if applied is not None:
            repositories.github.update_link(workspace_id, link_id, applied_status_id=applied)
        return
    _log.warning(
        "Left a held issue in its status because other writes kept landing on it.",
        extra={"event": "integrations.release_held_move_contended"},
    )


def _brings_unreleased_work(issue: Any, state: str, *, newly_moving: bool, event_at: datetime) -> bool:
    """Whether a pull request that did not release a held issue links work the hold does not cover.

    An open or draft pull request always does. A merged one does only when it was
    not linked before and merged after the release, so a late copy of a merge the
    release already shipped leaves the hold in place.

    Args:
        issue: The issue as read before this delivery.
        state: The link state the delivery reports.
        newly_moving: Whether the pull request carried no work for the issue before.
        event_at: When the delivery was raised.

    Returns:
        Whether the issue's release hold no longer describes its linked work.
    """
    held_at = getattr(issue, "release_held_at", None)
    if held_at is None:
        return False
    if state in ("open", "draft"):
        return True
    return state == "merged" and newly_moving and event_at > held_at


def _held_merge_may_take(rule: Any, statuses: Sequence[Any]) -> bool:
    """Whether a merge that holds its issue may still take `rule`: a branch rule into an unfinished status."""
    if not rule.branch_pattern:
        return False
    target = next((status for status in statuses if status.status_id == rule.status_id), None)
    return target is None or target.category not in linking.FINISHED_CATEGORIES


def _enqueue_writeback(
    workspace_id: str,
    repository: Mapping[str, Any],
    pull_request: Mapping[str, Any],
    keys: Iterable[str],
    link_ids: Iterable[str],
) -> None:
    """Queue the comment and check run for the dispatch consumer.

    Enqueued rather than called here so that a GitHub outage retries the write-back
    alone, without replaying the linking and the transitions that already
    succeeded. A pull request that no longer names an issue is queued with no keys,
    after its links are detached, so its comment stops listing them.
    """
    from webbpulse.events import EventEnvelope, enqueue

    enqueue(
        settings.WEBHOOK_DISPATCH_QUEUE_URL,
        EventEnvelope(
            name="github.writeback",
            payload={
                "kind": "github.writeback",
                "workspace_id": workspace_id,
                "repository_id": str(repository.get("id", "")),
                "repository_full_name": str(repository.get("full_name", "")),
                "repository_private": repository.get("private") is not False,
                "pr_number": int(pull_request.get("number", 0) or 0),
                "pr_node_id": str(pull_request.get("node_id", "")),
                "head_sha": str((pull_request.get("head") or {}).get("sha", "")),
                "keys": list(keys),
                "link_ids": list(link_ids),
            },
            scope=workspace_id,
        ),
    )


def build_router(repositories: Repositories | None = None) -> APIRouter:
    """The github-events consumer's router, mounted at the root with no API prefix."""
    bundle = repositories if repositories is not None else _GRANT.bundle()
    router = APIRouter()

    def consume(record: Mapping[str, Any]) -> None:
        """Handle one record against this domain's bundle, deferring one that has to wait for GitHub."""
        with deferring_waits():
            handle_record(bundle, record)

    register_stream_consumer(router, consume, log_event="integrations.events.batch")
    return router
