"""Moves a merge earned that wait until its production deploy is verified.

A `pr_merged` rule may name a GitHub environment, a check, or both. A merge such a
rule fires for moves nothing yet: it leaves a pending row naming the merge commit,
and the issue moves once GitHub shows that commit deployed and checked. The check
is the evidence whenever one is named, since a deploy can finish and the end to
end run after it still fail. The environment's deployments then only have to not
contradict it, so a merge that deployed nothing is verified by its check alone.

Events settle the rows, never a sweep. A completed check is judged as it arrives.
A finished deployment, and the writing of a row, each start a chain of delayed
rechecks on the events queue that runs only while a deploy does, so events that
arrive before the merge, or before the workflow run behind them ends, still count.

A later commit of the same branch that contains the merge speaks for it too,
because a deploy a newer one replaces never reports on its own commit.

A failure comments on the issue once and leaves it where it is. The row stays, so
a passing run again, or the next release, still moves it. Nothing GitHub cannot
show counts as verified. An issue a person moved in the meantime is theirs: its
row is dropped.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Iterable, Mapping

from webbpulse.dynamodb import ConditionFailed, new_ulid

from app.common.api.dependencies.repositories import Repositories
from app.common.change_source import AUTOMATED_ACTOR_KINDS, GITHUB
from app.common.core.config import settings
from app.common.db.dynamo.activity import Activity
from app.common.db.dynamo.comments import build_comment
from app.common.db.dynamo.github import IssueLink, PendingMove, pending_move_key
from app.common.db.dynamo.issues import Issue
from app.common.team_retirement import is_retired
from app.domains.integrations import linking
from app.domains.integrations.deployments import (
    DEPLOYMENT_ENDINGS,
    DEPLOYMENT_FAILURES,
    HOLD_CLAIM_TTL_SECONDS,
    RECHECK_ATTEMPTS_MAX,
    RECHECK_DELAY_MAX_SECONDS,
    RECHECK_DELAY_STEP_SECONDS,
    CompareCache,
    _GitHub,
    _readable,
)
from app.domains.integrations.issue_moves import move_issue

_log = logging.getLogger(__name__)

MERGE_RECHECK_EVENT = "standupless.recheck_merge"
"""The events queue message that judges the moves waiting on one commit again."""

CHAIN_SCOPE = "verified-move"

GITHUB_ACTOR = "github"

ACTIVITY_READ = 100
"""How many of an issue's newest history entries are searched for who moved it while its move waited."""

LINKS_READ = 200

_CHECK_FAILURES = frozenset({"failure", "timed_out", "action_required", "startup_failure", "cancelled"})


class Outcome(Enum):
    """What GitHub shows about one commit's deploy."""

    PASSED = "passed"
    FAILED = "failed"
    DEPLOYING = "deploying"
    WAITING = "waiting"


@dataclass(frozen=True)
class Verdict:
    """An outcome, whether a check that failed gave it, and a link to that check's run."""

    outcome: Outcome
    check_failed: bool = False
    url: str | None = None


@dataclass(frozen=True)
class MergedCommit:
    """The commit a pull request merged as, and the link whose issue its rule moves."""

    installation_id: str
    repository_id: str
    repository_full_name: str
    sha: str
    base_branch: str
    link_id: str


@dataclass
class _Evidence:
    """What GitHub shows about one commit, each answer read once however many issues wait on it.

    `deploy_failed` says a deployment of the commit reported a failure. Without one,
    a check that has not reported is simply waited for and no deployment is read.
    """

    github: _GitHub
    sha: str
    deploy_failed: bool = False
    _verdicts: dict[tuple[str, str], Verdict] = field(default_factory=dict)
    _branches: dict[str, bool] = field(default_factory=dict)

    def verdict(self, move: PendingMove) -> Verdict:
        """How the commit stands against what one move waits for."""
        key = (move.wait_environment, move.wait_check)
        if key not in self._verdicts:
            self._verdicts[key] = self._judge(*key)
        return self._verdicts[key]

    def _judge(self, environment: str, check: str) -> Verdict:
        """Judge the check first when one is named, then the environment's deployments."""
        if not check:
            return Verdict(self._deployed(environment, none_passes=False))
        from app.domains.integrations import github_deployments

        run = _readable(
            lambda: github_deployments.latest_check_run(
                self.github.token(), self.github.repository_id, self.sha, check
            ),
            None,
            "check run",
        )
        if run is None:
            if not (environment and self.deploy_failed):
                return Verdict(Outcome.WAITING)
            deployed = self._deployed(environment, none_passes=False)
            return Verdict(Outcome.WAITING if deployed is Outcome.PASSED else deployed)
        if run.conclusion in _CHECK_FAILURES:
            return Verdict(Outcome.FAILED, check_failed=True, url=run.url)
        if run.conclusion != "success":
            return Verdict(Outcome.WAITING)
        return Verdict(self._deployed(environment, none_passes=True) if environment else Outcome.PASSED)

    def _deployed(self, environment: str, *, none_passes: bool) -> Outcome:
        """How the commit's deploys to the environment ended; unreadable ones prove nothing."""
        from app.domains.integrations import github_deployments

        state = _readable(
            lambda: github_deployments.deploy_state(
                self.github.token(), self.github.repository_id, self.sha, environment
            ),
            None,
            "deploy state",
        )
        if state == github_deployments.DEPLOY_NONE:
            return Outcome.PASSED if none_passes else Outcome.WAITING
        return {
            github_deployments.DEPLOY_SETTLED: Outcome.PASSED,
            github_deployments.DEPLOY_FAILED: Outcome.FAILED,
            github_deployments.DEPLOY_RUNNING: Outcome.DEPLOYING,
        }.get(state or "", Outcome.WAITING)

    def covers(self, move: PendingMove) -> bool:
        """Whether the commit is the move's merge, or a later commit of its branch that contains it.

        The branch is checked because a fork's pull request can run a check of any
        name on a commit built on the merge, which says nothing about production.
        """
        if move.sha == self.sha:
            return True
        return self._on_branch(move.base_branch) and self.github.standing(move.sha, self.sha) in ("ahead", "identical")

    def _on_branch(self, branch: str) -> bool:
        """Whether the commit is already part of the branch, read once per branch."""
        from app.domains.integrations import github_deployments

        if branch not in self._branches:
            self._branches[branch] = _readable(
                lambda: github_deployments.branch_contains(
                    self.github.token(), self.github.repository_id, branch, self.sha
                ),
                False,
                "branch",
            )
        return self._branches[branch]


def hold(
    repositories: Repositories,
    issue: Issue,
    status_id: str,
    merge: MergedCommit,
    *,
    environment: str,
    check: str,
) -> None:
    """Leave a move waiting for its merge commit to be verified, once however often the merge is delivered.

    Args:
        repositories: The repositories, for the pending row and the recheck's claim.
        issue: The issue the rule would have moved.
        status_id: The status it moves to once verified.
        merge: The merge commit and the link that named the issue.
        environment: The GitHub environment whose deploy must finish, or empty.
        check: The check that must pass, or empty.
    """
    sha = merge.sha.lower()
    if not sha:
        _log.warning(
            "A merge with no commit cannot be verified, so its issue was left where it is.",
            extra={"event": "integrations.verified_move_no_commit"},
        )
        return
    repositories.github.add_pending_move(
        PendingMove(
            workspace_id=issue.workspace_id,
            github_key=pending_move_key(merge.repository_id, sha, issue.issue_id),
            repository_id=merge.repository_id,
            repository_full_name=merge.repository_full_name,
            sha=sha,
            base_branch=merge.base_branch,
            issue_id=issue.issue_id,
            team_id=issue.team_id,
            status_id=status_id,
            from_status_id=issue.status_id,
            link_id=merge.link_id,
            wait_environment=environment,
            wait_check=check,
        )
    )
    _start_chain(repositories, issue.workspace_id, merge.installation_id, merge.repository_id, sha)


def handle_check_run(repositories: Repositories, workspace_id: str, body: Mapping[str, Any]) -> None:
    """Settle the moves waiting on a check that just completed.

    A run GitHub reports complete but does not yet answer as complete is judged
    again shortly after.
    """
    run = body.get("check_run")
    if not isinstance(run, Mapping) or run.get("status") != "completed":
        return
    name = str(run.get("name") or "")
    sha = str(run.get("head_sha") or "").lower()
    repository_id = _repository_id(body)
    if not name or not sha or not repository_id:
        return
    moves = [
        move for move in repositories.github.list_pending_moves(workspace_id, repository_id) if move.wait_check == name
    ]
    if not moves:
        return
    installation_id = installation_id_of(body)
    outcomes = _settle(repositories, workspace_id, installation_id, repository_id, sha, moves)
    if Outcome.DEPLOYING in outcomes or Outcome.WAITING in outcomes:
        _start_chain(repositories, workspace_id, installation_id, repository_id, sha)


def handle_deployment_status(repositories: Repositories, workspace_id: str, body: Mapping[str, Any]) -> None:
    """Have the moves waiting on an environment judged once a deployment to it ends.

    A move that also waits on a check is judged by that check's own event, so a
    success only matters to it after a failure, when a deploy run again may be all
    that was missing.
    """
    status = body.get("deployment_status")
    deployment = body.get("deployment")
    if not isinstance(status, Mapping) or not isinstance(deployment, Mapping):
        return
    state = str(status.get("state") or "").lower()
    sha = str(deployment.get("sha") or "").lower()
    environment = str(status.get("environment") or deployment.get("environment") or "").strip().casefold()
    repository_id = _repository_id(body)
    if state not in DEPLOYMENT_ENDINGS or not sha or not environment or not repository_id:
        return
    failed = state in DEPLOYMENT_FAILURES
    if any(
        move.wait_environment.casefold() == environment and (failed or not move.wait_check or move.failure_noted)
        for move in repositories.github.list_pending_moves(workspace_id, repository_id)
    ):
        _start_chain(repositories, workspace_id, installation_id_of(body), repository_id, sha, deploy_failed=failed)


def handle_recheck(repositories: Repositories, workspace_id: str, body: Mapping[str, Any]) -> None:
    """Judge the moves one commit speaks for again, and once more later while its deploy still runs.

    The chain's claim is given up before judging, so a deployment that ends during
    the judgement starts a chain of its own rather than being missed.
    """
    attempt = body.get("attempt")
    sha = str(body.get("sha") or "")
    repository_id = _repository_id(body)
    if not isinstance(attempt, int) or not sha or not repository_id:
        return
    failed = body.get("deploy_failed") is True
    repositories.idempotency.release(workspace_id, CHAIN_SCOPE, _chain_key(repository_id, sha, failed))
    moves = repositories.github.list_pending_moves(workspace_id, repository_id)
    installation_id = installation_id_of(body)
    outcomes = _settle(repositories, workspace_id, installation_id, repository_id, sha, moves, deploy_failed=failed)
    if Outcome.DEPLOYING in outcomes and attempt < RECHECK_ATTEMPTS_MAX:
        _start_chain(
            repositories,
            workspace_id,
            installation_id,
            repository_id,
            sha,
            deploy_failed=failed,
            attempt=attempt + 1,
        )


def _repository_id(body: Mapping[str, Any]) -> str:
    """The id of the repository a delivery is about, or empty."""
    repository = body.get("repository")
    return str(repository.get("id") or "") if isinstance(repository, Mapping) else ""


def installation_id_of(body: Mapping[str, Any]) -> str:
    """The id of the installation a delivery came through, or empty."""
    installation = body.get("installation")
    return str(installation.get("id") or "") if isinstance(installation, Mapping) else ""


def _chain_key(repository_id: str, sha: str, deploy_failed: bool) -> str:
    """The claim that keeps one chain of rechecks per commit, and one more once a deployment of it failed."""
    return f"{repository_id}:{sha}:{'failed' if deploy_failed else 'any'}"


def _start_chain(
    repositories: Repositories,
    workspace_id: str,
    installation_id: str,
    repository_id: str,
    sha: str,
    *,
    deploy_failed: bool = False,
    attempt: int = 1,
) -> None:
    """Queue a delayed judgement of one commit, unless one is already on its way."""
    from webbpulse.events import EventEnvelope, enqueue

    key = _chain_key(repository_id, sha, deploy_failed)
    if not repositories.idempotency.claim(workspace_id, CHAIN_SCOPE, key, ttl_seconds=HOLD_CLAIM_TTL_SECONDS):
        return
    body = {
        "installation": {"id": installation_id},
        "repository": {"id": repository_id},
        "sha": sha,
        "deploy_failed": deploy_failed,
        "attempt": attempt,
    }
    try:
        enqueue(
            settings.GITHUB_EVENTS_QUEUE_URL,
            EventEnvelope(
                name=MERGE_RECHECK_EVENT,
                payload={"event": MERGE_RECHECK_EVENT, "body": body},
                scope=installation_id,
            ),
            delay_seconds=min(RECHECK_DELAY_STEP_SECONDS * attempt, RECHECK_DELAY_MAX_SECONDS),
        )
    except Exception:
        repositories.idempotency.release(workspace_id, CHAIN_SCOPE, key)
        raise


def _settle(
    repositories: Repositories,
    workspace_id: str,
    installation_id: str,
    repository_id: str,
    sha: str,
    moves: Iterable[PendingMove],
    *,
    deploy_failed: bool = False,
) -> set[Outcome]:
    """Judge one commit for every move it speaks for, answering the outcomes met.

    An issue with another merge the commit does not contain waits for the release
    that carries both.
    """
    github = _GitHub(installation_id, repository_id, CompareCache(repositories.github, workspace_id))
    evidence = _Evidence(github, sha, deploy_failed)
    outcomes: set[Outcome] = set()
    waiting = list(moves)
    covered = [move for move in waiting if evidence.covers(move)]
    unproven = {move.issue_id for move in waiting if move not in covered}
    for move in covered:
        verdict = evidence.verdict(move)
        outcomes.add(verdict.outcome)
        if verdict.outcome is Outcome.PASSED and move.issue_id not in unproven:
            _apply(repositories, move)
        elif verdict.outcome is Outcome.FAILED:
            _note_failure(repositories, move, sha, verdict)
    return outcomes


def _movable_issue(repositories: Repositories, move: PendingMove) -> Issue | None:
    """The issue a move may still act on, or `None` once it is gone, in another team, or a person moved it."""
    issue = repositories.issues.get_many(move.workspace_id, [move.issue_id], consistent=True).get(move.issue_id)
    if issue is None or issue.team_id != move.team_id:
        return None
    if is_retired(repositories.teams.get(move.workspace_id, move.team_id)):
        return None
    if issue.status_id == move.status_id and not issue.in_triage:
        return None
    return None if _moved_by_a_person(repositories, issue, move) else issue


def _moved_by_a_person(repositories: Repositories, issue: Issue, move: PendingMove) -> bool:
    """Whether the issue's status changed since its merge by anything but an automated move.

    A change whose history entry cannot be found counts as a person's, so an
    unexplained status is never overwritten.
    """
    if issue.status_id == move.from_status_id and issue.entered_status_at() <= move.created_at:
        return False
    page = repositories.activity.list_for_issue(move.workspace_id, move.issue_id, limit=ACTIVITY_READ)
    entries = [Activity.model_validate(dict(item)) for item in page.items]
    changes = [entry for entry in entries if entry.field == "status_id" and entry.created_at >= move.created_at]
    return not changes or any(entry.actor_kind not in AUTOMATED_ACTOR_KINDS for entry in changes)


def _has_open_work(repositories: Repositories, move: PendingMove) -> bool:
    """Whether another pull request carrying the issue's work is still open, such as the fix for a failed deploy."""
    page = repositories.github.list_links_for_issue(move.workspace_id, move.issue_id, limit=LINKS_READ)
    links = [IssueLink.model_validate(dict(item)) for item in page.items]
    return any(
        link.link_id != move.link_id and not link.detached and link.moves_status and link.pr_state in ("open", "draft")
        for link in links
    )


def _apply(repositories: Repositories, move: PendingMove) -> None:
    """Move a verified merge's issue and drop its row, or only drop the row when the move no longer holds.

    The row goes last, so a retry after a crash finds the issue already moved and
    only clears up. An issue with other work still open keeps its row, and a later
    verified release finishes it.
    """
    issue = _movable_issue(repositories, move)
    if issue is not None:
        statuses = {
            row.status_id: row for row in repositories.team_config.list_statuses(move.workspace_id, move.team_id)
        }
        target = statuses.get(move.status_id)
        if target is not None and (
            issue.status_id == move.status_id or linking.moves_forward(statuses.get(issue.status_id), target)
        ):
            if _has_open_work(repositories, move):
                return
            applied = move_issue(repositories, issue, move.status_id, target)
            if applied is not None:
                repositories.github.update_link(move.workspace_id, move.link_id, applied_status_id=applied)
            _log.info(
                "Moved an issue whose deploy was verified.", extra={"event": "integrations.verified_move_applied"}
            )
    repositories.github.delete_pending_move(move)


def _note_failure(repositories: Repositories, move: PendingMove, sha: str, verdict: Verdict) -> None:
    """Comment once on an issue whose deploy failed, and keep its move waiting for a run that passes.

    The comment's id is stored on the row before the comment is written, so
    deliveries that race or retry write the same comment rather than another.
    """
    if move.failure_noted:
        return
    issue = _movable_issue(repositories, move)
    if issue is None:
        repositories.github.delete_pending_move(move)
        return
    comment_id = repositories.github.claim_failure_comment(move, new_ulid())
    if comment_id is None:
        return
    comment = build_comment(
        move.workspace_id,
        move.issue_id,
        move.team_id,
        GITHUB_ACTOR,
        _failure_body(move, sha, verdict),
        source=GITHUB,
    )
    try:
        repositories.comments.create(comment.model_copy(update={"comment_id": comment_id}))
    except ConditionFailed:
        _log.info("The failed deploy was already noted.", extra={"event": "integrations.verified_move_noted"})
    repositories.github.mark_failure_noted(move)


def _failure_body(move: PendingMove, sha: str, verdict: Verdict) -> str:
    """What the failure comment says: what did not pass, on which commit, and what happens next."""
    what = f"`{move.wait_check}`" if verdict.check_failed else f"The `{move.wait_environment}` deploy"
    commit = f"[`{sha[:7]}`](https://github.com/{move.repository_full_name}/commit/{sha})"
    run = f" [See the run]({verdict.url})." if verdict.url else ""
    return (
        f"{what} did not pass on {commit}, so this issue has not moved.{run} "
        "It moves when a run on that commit, or on a later release, passes."
    )
