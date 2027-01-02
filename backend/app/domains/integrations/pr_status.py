"""The review and check state of linked pull requests, and how it reaches their link rows.

Three deliveries feed one `PullRequestState` row per pull request: `pull_request`
for the branches and requested reviewers, `pull_request_review` for each review,
and `check_run` for each check. None of them is ordered, so each merge is written
to converge whatever order they land in: the branch fields move only on a newer
`updated_at`, a reviewer keeps the review with the highest id, and a check keeps
the run with the highest id per name and head commit. The row's summary, the
review decision and the combined check state, is then copied onto every link of
the pull request, which is what the issue's pull request panel reads.

Rows are created only for a pull request that links an issue or involves a
workspace member as a reviewer, so a busy repository's checks on unrelated pull
requests write nothing.

GitHub stops naming a pull request on a `check_run` once its head commit no longer
heads a branch, so a check finishing after a merge deleted the branch names none.
Each row keeps a `HeadShaPointer` from its head commit, which is how such a check
still finds its pull request. A close or merge also reads the head commit's checks
back from GitHub once, and a merged or closed link still showing running checks
when it is read queues that same read, which repairs rows written before either.

Each row keeps a `ReviewPointer` for every GitHub account asked to review it or
holding a decision on it while it is open, which is what the Reviews list reads.
"""

from __future__ import annotations

import logging
import random
import time
from datetime import datetime
from typing import Any, Callable, Iterable, Mapping

from app.common.api.dependencies.repositories import Repositories
from app.common.core.config import settings
from app.common.db.dynamo.github import (
    CheckEntry,
    IssueLink,
    PullRequestState,
    ReviewEntry,
    pr_state_key,
    source_millis,
)
from app.domains.integrations import pr_summary

_log = logging.getLogger(__name__)

REVIEW_STATES: tuple[str, ...] = ("none", "pending", "approved", "changes_requested")

CI_STATES: tuple[str, ...] = ("none", "pending", "success", "failure")

PASSING_CONCLUSIONS = frozenset({"success", "neutral", "skipped"})
"""Conclusions GitHub draws as passing or as not counting against the pull request."""

IGNORED_CONCLUSIONS = frozenset({"stale"})
"""A conclusion GitHub gives a run it gave up on, which a newer run replaces."""

DECIDING_REVIEWS = frozenset({"approved", "changes_requested", "dismissed"})
"""Review states that change the decision; a plain comment leaves the earlier one standing."""

MAX_PREVIOUS_BASES = 5
"""How many earlier base branches a pull request remembers, which is what keeps a
stack together after GitHub retargets the next pull request when one merges."""

MAX_TRACKED_COMMITS = 3
"""How many head commits keep their checks, enough for a push racing its own checks."""

SAVE_ATTEMPTS = 10
"""How many times a racing write is tried before the delivery fails back to its queue."""

SAVE_BASE_DELAY = 0.05
"""The ceiling of the first wait between tries, in seconds. Each later ceiling doubles it."""

SAVE_MAX_DELAY = 0.4
"""The most one wait may take, which keeps every try of one write inside three seconds."""

LIVE_PR_STATES = frozenset({"open", "draft"})
"""Pull request states that still want reviewing, the only ones that keep pointers."""

FINISHED_PR_STATES = frozenset({"merged", "closed"})
"""Pull request states whose checks no new commit can change."""

RECONCILE_EVENT = "standupless.reconcile_checks"
"""The events queue kind that reads a finished pull request's checks back from GitHub.

GitHub never sends an event of this name, and the webhook receiver queues only the
events it knows, so only this product's own read path queues one."""

POINTED_REVIEWS = frozenset({"approved", "changes_requested"})
"""Review states that keep a reviewer on the pull request's Reviews list."""

SUMMARY_FIELDS: tuple[str, ...] = (
    "head_ref",
    "base_ref",
    "previous_base_refs",
    "from_fork",
    "review_state",
    "ci_state",
)
"""The link fields copied from the pull request's state row."""


def review_state(state: PullRequestState) -> str:
    """The review decision: changes requested beats approved, which beats a pending request."""
    latest = [entry.state for entry in state.reviews.values()]
    if "changes_requested" in latest:
        return "changes_requested"
    if "approved" in latest:
        return "approved"
    if state.requested_reviewers > 0:
        return "pending"
    return "none"


def ci_state(state: PullRequestState) -> str:
    """The combined check state of the head commit: any failure fails, any running check is pending."""
    checks = [
        entry for entry in state.checks.get(state.head_sha, {}).values() if entry.conclusion not in IGNORED_CONCLUSIONS
    ]
    if not checks:
        return "none"
    if any(entry.status == "completed" and entry.conclusion not in PASSING_CONCLUSIONS for entry in checks):
        return "failure"
    if any(entry.status != "completed" for entry in checks):
        return "pending"
    return "success"


def requested_user_ids(pull_request: Mapping[str, Any]) -> list[str]:
    """The GitHub account ids a pull request asks for a review, teams left out."""
    reviewers = pull_request.get("requested_reviewers")
    ids: list[str] = []
    for reviewer in reviewers if isinstance(reviewers, list) else []:
        if not isinstance(reviewer, Mapping):
            continue
        github_id = str(reviewer.get("id", "") or "")
        if github_id and github_id not in ids:
            ids.append(github_id)
    return ids


def involved_ids(state: PullRequestState) -> list[str]:
    """The GitHub accounts that should point at this pull request: requested or decided, while it is live."""
    if state.pr_state not in LIVE_PR_STATES:
        return []
    decided = {entry.user_id for entry in state.reviews.values() if entry.user_id and entry.state in POINTED_REVIEWS}
    return sorted(set(state.requested_user_ids) | decided)


def involves_member(repositories: Repositories, workspace_id: str, github_ids: Iterable[str]) -> bool:
    """Whether any of these GitHub accounts is linked to a member of the workspace."""
    from app.domains.integrations.issue_sync import _user_for_github

    return any(_user_for_github(repositories, workspace_id, github_id) for github_id in dict.fromkeys(github_ids))


def _pr_state(pull_request: Mapping[str, Any]) -> str:
    """The pull request's state as the link rows record it, a merge read from either field."""
    if pull_request.get("merged") or pull_request.get("merged_at"):
        return "merged"
    if str(pull_request.get("state", "") or "") == "closed":
        return "closed"
    return "draft" if pull_request.get("draft") else "open"


def pull_request_millis(pull_request: Mapping[str, Any]) -> int:
    """The pull request's own `updated_at` in epoch milliseconds, or 0 when it has none."""
    raw = pull_request.get("updated_at")
    if not isinstance(raw, str) or not raw:
        return 0
    try:
        return source_millis(datetime.fromisoformat(raw.replace("Z", "+00:00")))
    except ValueError:
        return 0


def summary(state: PullRequestState | None) -> dict[str, Any]:
    """The link fields one state row implies, or the defaults when there is no row."""
    if state is None:
        return {
            "head_ref": "",
            "base_ref": "",
            "previous_base_refs": [],
            "from_fork": False,
            "review_state": "none",
            "ci_state": "none",
        }
    return {
        "head_ref": state.head_ref,
        "base_ref": state.base_ref,
        "previous_base_refs": list(state.previous_base_refs),
        "from_fork": state.from_fork,
        "review_state": review_state(state),
        "ci_state": ci_state(state),
    }


def _remember_base(state: PullRequestState, base: str) -> None:
    """Add a base branch to the history unless it is the current one or already there."""
    if not base or base == state.base_ref or base in state.previous_base_refs:
        return
    state.previous_base_refs = [*state.previous_base_refs, base][-MAX_PREVIOUS_BASES:]


def apply_pull_request(
    state: PullRequestState, pull_request: Mapping[str, Any], pr_updated_ms: int, **extra: Any
) -> None:
    """Fold one `pull_request` or `pull_request_review` payload's pull request into the row.

    Every base branch seen joins the history, whatever the delivery's age, since an
    older base is still one the pull request had. The current branches, head commit
    and requested reviewer count move only on a delivery at least as new as the row.
    """
    raw_head = pull_request.get("head")
    raw_base = pull_request.get("base")
    head: Mapping[str, Any] = raw_head if isinstance(raw_head, Mapping) else {}
    base: Mapping[str, Any] = raw_base if isinstance(raw_base, Mapping) else {}
    head_ref = str(head.get("ref", "") or "")
    base_ref = str(base.get("ref", "") or "")
    previous = str(extra.get("previous_base", "") or "")
    node_id = str(pull_request.get("node_id", "") or "")
    if node_id:
        state.node_id = node_id

    if pr_updated_ms >= state.pr_updated_ms:
        earlier_base = state.base_ref
        state.head_ref = head_ref or state.head_ref
        state.base_ref = base_ref or state.base_ref
        _remember_base(state, earlier_base)
        state.head_sha = str(head.get("sha", "") or "") or state.head_sha
        state.from_fork = _from_fork(head, base, extra.get("repository"))
        reviewers = pull_request.get("requested_reviewers")
        teams = pull_request.get("requested_teams")
        state.requested_reviewers = len(reviewers if isinstance(reviewers, list) else []) + len(
            teams if isinstance(teams, list) else []
        )
        state.requested_user_ids = requested_user_ids(pull_request)
        _apply_display(state, pull_request, extra.get("repository"))
        state.pr_updated_ms = pr_updated_ms
        _prune_checks(state)
    else:
        _remember_base(state, base_ref)
    _remember_base(state, previous)


def _apply_display(state: PullRequestState, pull_request: Mapping[str, Any], repository: Any) -> None:
    """Fold the fields the Reviews list draws, keeping a merge terminal."""
    state.title = str(pull_request.get("title", "") or "") or state.title
    state.url = str(pull_request.get("html_url", "") or "") or state.url
    if isinstance(repository, Mapping):
        state.repository_full_name = str(repository.get("full_name", "") or "") or state.repository_full_name
    author = pull_request.get("user")
    if isinstance(author, Mapping):
        state.author_login = str(author.get("login", "") or "") or state.author_login
        state.author_id = str(author.get("id", "") or "") or state.author_id
    state.pr_created_at = str(pull_request.get("created_at", "") or "") or state.pr_created_at
    if state.pr_state != "merged":
        state.pr_state = _pr_state(pull_request)


def _from_fork(head: Mapping[str, Any], base: Mapping[str, Any], repository: Any) -> bool:
    """Whether the head branch lives in another repository, whose branch names say nothing here."""
    head_repo = head.get("repo")
    if not isinstance(head_repo, Mapping):
        return False
    base_repo = base.get("repo")
    if isinstance(base_repo, Mapping) and head_repo.get("id") is not None and base_repo.get("id") is not None:
        return str(head_repo.get("id")) != str(base_repo.get("id"))
    full_name = repository.get("full_name") if isinstance(repository, Mapping) else None
    if full_name and head_repo.get("full_name"):
        return str(head_repo.get("full_name")) != str(full_name)
    return False


def _prune_checks(state: PullRequestState) -> None:
    """Keep the head commit's checks and the newest few others, so the row cannot grow without bound."""
    if len(state.checks) <= MAX_TRACKED_COMMITS:
        return
    others = [sha for sha in state.checks if sha != state.head_sha]
    keep = set(others[-(MAX_TRACKED_COMMITS - 1) :]) | {state.head_sha}
    state.checks = {sha: rows for sha, rows in state.checks.items() if sha in keep}


def apply_review(state: PullRequestState, review: Mapping[str, Any], action: str) -> None:
    """Fold one review into the reviewer's entry, keeping the highest review id.

    A submitted review of any kind answers the reviewer's request, as it does on
    GitHub. A comment-only review is then skipped, because it neither approves nor
    blocks and must not hide the reviewer's earlier decision. A dismissal turns the
    dismissed review into one that no longer counts.
    """
    user = review.get("user")
    login = str(user.get("login", "") or "") if isinstance(user, Mapping) else ""
    user_id = str(user.get("id", "") or "") if isinstance(user, Mapping) else ""
    review_id = review.get("id")
    if not login or not isinstance(review_id, int) or isinstance(review_id, bool):
        return
    if action == "submitted" and user_id in state.requested_user_ids:
        state.requested_user_ids = [github_id for github_id in state.requested_user_ids if github_id != user_id]
    review_state_value = "dismissed" if action == "dismissed" else str(review.get("state", "") or "").lower()
    if review_state_value not in DECIDING_REVIEWS:
        return
    current = state.reviews.get(login)
    if current is not None and current.review_id > review_id:
        return
    if current is not None and current.review_id == review_id and current.state == "dismissed":
        return
    state.reviews[login] = ReviewEntry(review_id=review_id, state=review_state_value, user_id=user_id)


def apply_check_run(state: PullRequestState, check_run: Mapping[str, Any]) -> None:
    """Fold one check run into its commit's checks, keeping the newest run of each name.

    Run ids only grow, so a rerun replaces the run it reran. Within one run a
    completed delivery wins over an earlier status, so a late `created` cannot
    reopen a finished check.
    """
    sha = str(check_run.get("head_sha", "") or "")
    name = str(check_run.get("name", "") or "")
    run_id = check_run.get("id")
    if not sha or not name or not isinstance(run_id, int) or isinstance(run_id, bool):
        return
    status = str(check_run.get("status", "") or "")
    conclusion = str(check_run.get("conclusion", "") or "") if status == "completed" else ""
    commit = dict(state.checks.get(sha, {}))
    current = commit.get(name)
    if current is not None:
        if current.check_run_id > run_id:
            return
        if current.check_run_id == run_id and current.status == "completed" and status != "completed":
            return
    commit[name] = CheckEntry(check_run_id=run_id, status=status, conclusion=conclusion)
    state.checks = {**state.checks, sha: commit}
    _prune_checks(state)


def update_state(
    repositories: Repositories,
    workspace_id: str,
    repository_id: str,
    number: int,
    change: Callable[[PullRequestState], None],
    *,
    create: bool,
) -> PullRequestState | None:
    """Apply `change` to one pull request's row, retrying a lost race against the winner.

    `create` says whether a missing row may be started, which only a delivery that
    linked an issue or involves a member as a reviewer does. Answers the saved row,
    or `None` when there was nothing to change. A change that moves one check of a
    commit the row already tracks writes that check alone, so a burst of checks
    does not race itself; any other change replaces the row, waiting a random
    moment after each lost race. Once the row is saved its review
    pointers follow it: new accounts gain one and accounts that left lose theirs.
    """
    for attempt in range(SAVE_ATTEMPTS):
        if attempt:
            _wait_after_race(attempt)
        stored = repositories.github.get_pr_state(workspace_id, repository_id, number)
        if stored is None and not create:
            return None
        state = (
            stored.model_copy(deep=True)
            if stored is not None
            else PullRequestState(
                workspace_id=workspace_id,
                github_key=pr_state_key(repository_id, number),
                repository_id=repository_id,
                pr_number=number,
            )
        )
        change(state)
        state.reviewer_ids = involved_ids(state)
        _point_head_sha(repositories, state)
        if stored is not None and state.model_dump() == stored.model_dump():
            return stored
        check = _only_changed_check(stored, state) if stored is not None else None
        if check is not None:
            merged = repositories.github.merge_pr_check(state, *check)
            if merged is not None:
                return merged
            continue
        expected = stored.version if stored is not None else 0
        if repositories.github.save_pr_state(state, expected_version=expected):
            _sync_pointers(repositories, state, stored.reviewer_ids if stored is not None else [])
            return state.model_copy(update={"version": expected + 1})
    raise _contended()


def _contended() -> RuntimeError:
    """Log that every try of one write lost its race, answering the error that sends the delivery back."""
    _log.warning(
        "Gave up writing a pull request's state after repeated races.",
        extra={"event": "integrations.pr_state_contended"},
    )
    return RuntimeError("pull request state write kept losing its race")


def _wait_after_race(attempt: int) -> None:
    """Pause a random moment before try `attempt`, so the writers that collided spread out."""
    ceiling = min(SAVE_MAX_DELAY, SAVE_BASE_DELAY * 2 ** (attempt - 1))
    time.sleep(random.uniform(0, ceiling))  # nosec B311


def _only_changed_check(stored: PullRequestState, state: PullRequestState) -> tuple[str, str, CheckEntry] | None:
    """The commit, name and run of the one check that differs, or `None` when anything else does too."""
    if state.checks.keys() != stored.checks.keys():
        return None
    if state.model_dump(exclude={"checks"}) != stored.model_dump(exclude={"checks"}):
        return None
    changed = [
        (sha, name, entry)
        for sha, commit in state.checks.items()
        for name, entry in commit.items()
        if stored.checks[sha].get(name) != entry
    ]
    return changed[0] if len(changed) == 1 else None


def _point_head_sha(repositories: Repositories, state: PullRequestState) -> None:
    """Point the row's head commit at it once, before the row records that it has."""
    if not state.head_sha or state.pointed_sha == state.head_sha:
        return
    repositories.github.put_head_sha_pointer(state.workspace_id, state.repository_id, state.head_sha, state.pr_number)
    state.pointed_sha = state.head_sha


def _sync_pointers(repositories: Repositories, state: PullRequestState, before: Iterable[str]) -> None:
    """Add the pointers a saved row gained and drop the ones it lost."""
    previous = set(before)
    current = set(state.reviewer_ids)
    for github_id in sorted(current - previous):
        repositories.github.put_review_pointer(state.workspace_id, github_id, state.repository_id, state.pr_number)
    for github_id in sorted(previous - current):
        repositories.github.delete_review_pointer(state.workspace_id, github_id, state.repository_id, state.pr_number)


def propagate(repositories: Repositories, workspace_id: str, state: PullRequestState) -> int:
    """Copy one state row's summary onto every link of its pull request, answering how many writes it took.

    A newer delivery may save the row and copy its own summary between this one's
    save and copy, so after writing any link the row is read again and a newer
    version is copied over whatever this call wrote.
    """
    if not state.node_id:
        return 0
    moved = 0
    for _attempt in range(SAVE_ATTEMPTS):
        written = _copy_summary(repositories, workspace_id, state)
        moved += written
        if not written:
            return moved
        latest = repositories.github.get_pr_state(workspace_id, state.repository_id, state.pr_number)
        if latest is None or latest.version <= state.version:
            return moved
        state = latest
    raise _contended()


def _copy_summary(repositories: Repositories, workspace_id: str, state: PullRequestState) -> int:
    """Write one row's summary onto the links that differ from it, answering how many did."""
    wanted = summary(state)
    written = 0
    for link in repositories.github.list_links_for_pr(workspace_id, state.node_id):
        if all(getattr(link, name) == wanted[name] for name in SUMMARY_FIELDS):
            continue
        repositories.github.update_link(workspace_id, link.link_id, **wanted)
        written += 1
    return written


def handle_review(repositories: Repositories, workspace_id: str, body: Mapping[str, Any]) -> None:
    """Record one `pull_request_review` delivery on a linked pull request or one a member reviews."""
    pull_request = body.get("pull_request")
    review = body.get("review")
    repository = body.get("repository")
    if not isinstance(pull_request, Mapping) or not isinstance(review, Mapping) or not isinstance(repository, Mapping):
        return
    number = int(pull_request.get("number", 0) or 0)
    action = str(body.get("action", ""))
    millis = pull_request_millis(pull_request)

    def change(state: PullRequestState) -> None:
        """Fold the pull request snapshot and the review into the row."""
        apply_pull_request(state, pull_request, millis, repository=repository)
        apply_review(state, review, action)

    candidates = requested_user_ids(pull_request)
    reviewer = review.get("user")
    reviewer_id = str(reviewer.get("id", "") or "") if isinstance(reviewer, Mapping) else ""
    if reviewer_id and str(review.get("state", "") or "").lower() in POINTED_REVIEWS:
        candidates.append(reviewer_id)
    create = bool(candidates) and involves_member(repositories, workspace_id, candidates)
    state = update_state(repositories, workspace_id, str(repository.get("id", "")), number, change, create=create)
    if state is not None and propagate(repositories, workspace_id, state):
        pr_summary.refresh_for_pr(repositories, workspace_id, state.node_id)


def handle_check_run(repositories: Repositories, workspace_id: str, body: Mapping[str, Any], own_app: str) -> None:
    """Record one `check_run` delivery on each linked pull request it names.

    A run naming no pull request, which is how a check that finishes after its
    pull request merged arrives, is matched to the pull requests its head commit
    headed. The App's own check, the one listing linked issues, is skipped: it
    always passes and says nothing about the code.
    """
    check_run = body.get("check_run")
    repository = body.get("repository")
    if not isinstance(check_run, Mapping) or not isinstance(repository, Mapping):
        return
    if is_own_check(check_run, own_app):
        return
    repository_id = str(repository.get("id", ""))
    numbers = check_run_pull_requests(check_run, repository_id)
    if not check_run.get("pull_requests"):
        sha = str(check_run.get("head_sha", "") or "")
        numbers = repositories.github.pr_numbers_for_head_sha(workspace_id, repository_id, sha)
    for number in numbers:
        state = update_state(
            repositories,
            workspace_id,
            repository_id,
            number,
            lambda row: apply_check_run(row, check_run),
            create=False,
        )
        if state is not None and propagate(repositories, workspace_id, state):
            pr_summary.refresh_for_pr(repositories, workspace_id, state.node_id)


def is_own_check(check_run: Mapping[str, Any], own_app: str) -> bool:
    """Whether a check run is the one this App posts on every linked pull request."""
    app = check_run.get("app")
    slug = str(app.get("slug", "") or "") if isinstance(app, Mapping) else ""
    return bool(own_app) and slug == own_app


def check_run_pull_requests(check_run: Mapping[str, Any], repository_id: str) -> list[int]:
    """The numbers of the pull requests in this repository a check run reports on."""
    numbers: list[int] = []
    for entry in check_run.get("pull_requests") or []:
        if not isinstance(entry, Mapping):
            continue
        base = entry.get("base")
        base_repo = base.get("repo") if isinstance(base, Mapping) else None
        if isinstance(base_repo, Mapping) and base_repo.get("id") is not None:
            if str(base_repo.get("id")) != repository_id:
                continue
        number = entry.get("number")
        if isinstance(number, int) and not isinstance(number, bool) and number > 0 and number not in numbers:
            numbers.append(number)
    return numbers


def fetch_check_runs(installation_id: str, repository_id: str, head_sha: str) -> list[Mapping[str, Any]]:
    """The latest run of every check on one commit, read with a fresh installation token."""
    from app.domains.integrations import github_issues

    token = github_issues.installation_token(installation_id)
    return github_issues.list_check_runs(token, repository_id, head_sha)


def reconcile_checks(
    repositories: Repositories,
    workspace_id: str,
    installation_id: str,
    repository_id: str,
    number: int,
    own_app: str,
) -> bool:
    """Read a tracked pull request's head commit checks back from GitHub and fold them into its row.

    Run on a close or merge, and when a finished pull request is read still showing
    running checks, because a check delivery that raced the merge may have named no
    pull request. A failed read is logged and answered `False` rather than raised:
    the delivery that asked has already applied, and the next read asks again.
    """
    state = repositories.github.get_pr_state(workspace_id, repository_id, number)
    if state is None or not state.head_sha or not installation_id:
        return False
    sha = state.head_sha
    try:
        runs = fetch_check_runs(installation_id, repository_id, sha)
    except Exception:
        _log.warning(
            "Could not read a pull request's checks back from GitHub.",
            extra={"event": "integrations.pr_checks_unavailable"},
        )
        return False

    def change(row: PullRequestState) -> None:
        """Fold every run but the App's own into the row and mark the commit read."""
        for run in runs:
            if str(run.get("head_sha", "") or sha) != sha or is_own_check(run, own_app):
                continue
            apply_check_run(row, {**run, "head_sha": sha})
        if row.head_sha == sha:
            row.reconciled_sha = sha

    saved = update_state(repositories, workspace_id, repository_id, number, change, create=False)
    if saved is not None and propagate(repositories, workspace_id, saved):
        pr_summary.refresh_for_pr(repositories, workspace_id, saved.node_id)
    return True


def handle_reconcile(repositories: Repositories, workspace_id: str, body: Mapping[str, Any], own_app: str) -> None:
    """Run one queued `RECONCILE_EVENT` for the pull request it names."""
    installation = body.get("installation")
    repository = body.get("repository")
    installation_id = str(installation.get("id", "") or "") if isinstance(installation, Mapping) else ""
    repository_id = str(repository.get("id", "") or "") if isinstance(repository, Mapping) else ""
    number = body.get("number")
    if not repository_id or not isinstance(number, int) or isinstance(number, bool) or number <= 0:
        return
    reconcile_checks(repositories, workspace_id, installation_id, repository_id, number, own_app)


def stale_links(links: Iterable[IssueLink]) -> list[IssueLink]:
    """The merged or closed links still showing running checks."""
    return [
        link
        for link in links
        if link.pr_state in FINISHED_PR_STATES and link.ci_state == "pending" and link.repository_id and link.pr_number
    ]


def request_reconcile(repositories: Repositories, workspace_id: str, links: Iterable[IssueLink]) -> int:
    """Queue a check read for each finished pull request among `links` still showing running checks.

    A pull request whose head commit was already read back is left alone, so a
    check GitHub itself still shows running is not asked about on every read.
    Answers how many were queued; a failed enqueue is logged, never raised, since
    the read that asked must still answer.
    """
    stale = stale_links(links)
    if not stale or not settings.GITHUB_EVENTS_QUEUE_URL:
        return 0
    installation = repositories.github.get_installation(workspace_id)
    if installation is None or installation.suspended_at is not None:
        return 0
    states = repositories.github.get_pr_states(workspace_id, [(link.repository_id, link.pr_number) for link in stale])
    queued = 0
    for state in states:
        if not state.head_sha or state.reconciled_sha == state.head_sha:
            continue
        try:
            _enqueue_reconcile(str(installation.installation_id), state)
        except Exception:
            _log.warning(
                "Could not queue a pull request's check read.",
                extra={"event": "integrations.pr_checks_enqueue_failed"},
            )
            continue
        queued += 1
    return queued


def _enqueue_reconcile(installation_id: str, state: PullRequestState) -> None:
    """Queue one pull request's check read on the events queue, which may write its issues."""
    from webbpulse.events import EventEnvelope, enqueue

    enqueue(
        settings.GITHUB_EVENTS_QUEUE_URL,
        EventEnvelope(
            name=RECONCILE_EVENT,
            payload={
                "event": RECONCILE_EVENT,
                "body": {
                    "installation": {"id": installation_id},
                    "repository": {"id": state.repository_id},
                    "number": state.pr_number,
                },
            },
            scope=installation_id,
        ),
    )
