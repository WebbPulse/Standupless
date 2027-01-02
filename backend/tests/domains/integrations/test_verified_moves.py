"""Merges whose rule waits for a verified production deploy.

Driven through the github-events consumer with GitHub's reads stood in for. These
hold that the issue moves only once its deploy passes, that a failure leaves it
and a passing run again still moves it, that a merge which deployed nothing is
verified by its check alone, and that duplicates, races, other people's moves and
commits that are not on the branch change nothing they should not.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest

from app.common.change_source import GITHUB
from app.common.db.dynamo.activity import build_activity
from app.common.db.dynamo.base import utc_now
from app.common.db.dynamo.issues import Issue
from app.common.db.dynamo.team_config import Transition, new_config_id, transition_key
from app.domains.integrations import github_deployments, github_issues, verified_moves
from app.domains.integrations.consumers import events
from app.domains.integrations.deployments import RECHECK_ATTEMPTS_MAX
from app.domains.integrations.github_deployments import (
    DEPLOY_FAILED,
    DEPLOY_NONE,
    DEPLOY_RUNNING,
    DEPLOY_SETTLED,
    CheckRunRef,
)
from tests.domains.helpers import MEMBER
from tests.domains.integrations.conftest import INSTALLATION_ID, REPOSITORY_ID, TEAM, WORKSPACE, sqs_record
from tests.domains.integrations.test_events_consumer import pull_request_event

MERGE = "a" * 40

LATER = "b" * 40

CHECK = "e2e (production)"

RUN_URL = "https://github.com/WebbPulse/standupless/runs/1"


@dataclass
class FakeProduction:
    """What GitHub answers about each commit's deploy and check, and the rechecks queued."""

    deploys: dict[str, str] = field(default_factory=dict)
    checks: dict[str, str | None] = field(default_factory=dict)
    on_branch: set[str] = field(default_factory=lambda: {MERGE, LATER})
    standings: dict[tuple[str, str], str] = field(default_factory=lambda: {(MERGE, LATER): "ahead"})
    queued: list[dict[str, Any]] = field(default_factory=list)
    deploy_reads: int = 0


@pytest.fixture
def production(monkeypatch: pytest.MonkeyPatch, github_env: None, installed: str) -> FakeProduction:
    """Stand in for the token, the deploy, check and compare reads, and the events queue.

    The team's own release record never sees a finished deploy, so only a waiting
    move can change an issue here.
    """
    state = FakeProduction()

    def deploy(token: str, repository_id: str, sha: str, environment: str) -> str:
        """How the commit's deploy stands, counting the reads."""
        assert environment == "production"
        state.deploy_reads += 1
        return state.deploys.get(sha, DEPLOY_NONE)

    def check(token: str, repository_id: str, sha: str, name: str) -> CheckRunRef | None:
        """The commit's check run, when it has one."""
        assert name == CHECK
        return CheckRunRef(state.checks[sha], RUN_URL) if sha in state.checks else None

    def enqueue(queue_url: str, envelope: Any, **options: Any) -> str:
        """Capture one queued recheck."""
        if envelope.name == verified_moves.MERGE_RECHECK_EVENT:
            state.queued.append(envelope.payload)
        return "test-message-id"

    monkeypatch.setattr(github_issues, "installation_token", lambda installation_id: "token")
    monkeypatch.setattr(github_deployments, "deploy_state", deploy)
    monkeypatch.setattr(github_deployments, "deploy_verdict", lambda *args, **kwargs: DEPLOY_RUNNING)
    monkeypatch.setattr(github_deployments, "latest_check_run", check)
    monkeypatch.setattr(
        github_deployments,
        "branch_contains",
        lambda token, repo, branch, sha: branch == "main" and sha in state.on_branch,
    )
    monkeypatch.setattr(
        github_deployments,
        "compare_status",
        lambda token, repo, base, head: state.standings.get((base, head), "diverged"),
    )
    monkeypatch.setattr("webbpulse.events.enqueue", enqueue)
    return state


def status_id(repositories: Any, category: str) -> str:
    """The team's first status of a category."""
    return next(
        row.status_id for row in repositories.team_config.list_statuses(WORKSPACE, TEAM) if row.category == category
    )


def add_rule(repositories: Any, *, environment: str = "production", check: str = CHECK) -> str:
    """Store the merge into `main` rule, waiting as asked, and answer the status it moves to."""
    done = status_id(repositories, "completed")
    transition_id = new_config_id()
    repositories.team_config.create_transition(
        Transition(
            workspace_id=WORKSPACE,
            config_key=transition_key(TEAM, transition_id),
            team_id=TEAM,
            transition_id=transition_id,
            trigger="pr_merged",
            status_id=done,
            branch_pattern="main",
            wait_environment=environment,
            wait_check=check,
        )
    )
    return done


def merge(repositories: Any, *, sha: str | None = MERGE, number: int = 7) -> None:
    """Deliver the merge of a pull request that fixes the issue."""
    delivery = pull_request_event(
        action="closed",
        title="Fix it",
        body="Fixes ABC-1",
        merged=True,
        state="closed",
        number=number,
        node_id=f"PR_{number}",
    )
    delivery["body"]["pull_request"]["merge_commit_sha"] = sha
    events.handle_record(repositories, sqs_record(delivery))


def deliver(repositories: Any, event: str, **body: Any) -> None:
    """Deliver one webhook from the installed repository."""
    source = {"installation": {"id": int(INSTALLATION_ID)}, "repository": {"id": int(REPOSITORY_ID)}}
    events.handle_record(repositories, sqs_record({"event": event, "delivery": "d2", "body": {**source, **body}}))


def check_completed(repositories: Any, production: FakeProduction, conclusion: str, *, sha: str = MERGE) -> None:
    """Have the check end on a commit and deliver that."""
    production.checks[sha] = conclusion
    run = {"name": CHECK, "status": "completed", "conclusion": conclusion, "head_sha": sha}
    deliver(repositories, "check_run", action="completed", check_run=run)


def deployment_ended(repositories: Any, state: str, *, sha: str = MERGE, environment: str = "production") -> None:
    """Deliver one finished deployment status."""
    deliver(
        repositories,
        "deployment_status",
        deployment_status={"state": state, "environment": environment},
        deployment={"id": 1, "sha": sha, "environment": environment},
    )


def run_rechecks(repositories: Any, production: FakeProduction) -> None:
    """Deliver every recheck queued so far once."""
    queued, production.queued[:] = list(production.queued), []
    for payload in queued:
        events.handle_record(repositories, sqs_record(payload))


def read(repositories: Any, issue: Issue) -> Issue:
    """The issue as it stands."""
    return repositories.issues.get(WORKSPACE, issue.issue_id)


def pending(repositories: Any) -> list[Any]:
    """The moves still waiting."""
    return repositories.github.list_pending_moves(WORKSPACE, REPOSITORY_ID)


def comments(repositories: Any, issue: Issue) -> list[Any]:
    """The issue's comments."""
    return list(repositories.comments.list_for_issue(WORKSPACE, issue.issue_id, limit=50).items)


def move_by(repositories: Any, issue: Issue, target: str, actor: str, actor_kind: str) -> None:
    """Move the issue as an actor would, history included."""
    current = read(repositories, issue)
    repositories.issues.replace(current.model_copy(update={"status_id": target, "updated_at": utc_now()}))
    repositories.activity.record_many(
        [
            build_activity(
                WORKSPACE,
                TEAM,
                issue.issue_id,
                actor,
                "field_changed",
                actor_kind=actor_kind,
                field="status_id",
                from_value=current.status_id,
                to_value=target,
            )
        ]
    )


def test_a_verified_deploy_moves_the_issue(repositories: Any, issue: Issue, production: FakeProduction) -> None:
    """The merge alone moves nothing; the passing check after a finished deploy does, with its history and link."""
    done = add_rule(repositories)
    merge(repositories)
    assert read(repositories, issue).status_id == issue.status_id
    assert len(pending(repositories)) == 1

    production.deploys[MERGE] = DEPLOY_SETTLED
    check_completed(repositories, production, "success")

    assert read(repositories, issue).status_id == done
    assert pending(repositories) == []
    changes = [
        row
        for row in repositories.activity.list_for_issue(WORKSPACE, issue.issue_id, limit=50).items
        if row.get("field") == "status_id"
    ]
    assert [(row["actor_kind"], row["to_value"]) for row in changes] == [(GITHUB, done)]
    [link] = repositories.github.list_links_for_issue(WORKSPACE, issue.issue_id, limit=10).items
    assert link["applied_status_id"] == done


def test_a_failed_check_leaves_the_issue_and_a_passing_run_again_moves_it(
    repositories: Any, issue: Issue, production: FakeProduction
) -> None:
    """A failure comments once with its run, however often it is delivered, and a later pass still counts."""
    done = add_rule(repositories)
    production.deploys[MERGE] = DEPLOY_SETTLED
    merge(repositories)

    check_completed(repositories, production, "failure")
    check_completed(repositories, production, "failure")
    run_rechecks(repositories, production)

    assert read(repositories, issue).status_id == issue.status_id
    [comment] = comments(repositories, issue)
    assert CHECK in comment["body"] and RUN_URL in comment["body"]
    assert len(pending(repositories)) == 1

    check_completed(repositories, production, "success")
    assert read(repositories, issue).status_id == done
    assert len(comments(repositories, issue)) == 1


def test_a_merge_that_deployed_nothing_is_verified_by_its_check(
    repositories: Any, issue: Issue, production: FakeProduction
) -> None:
    """A docs-only merge opens no deployment, so the check that passed on it is enough."""
    done = add_rule(repositories)
    merge(repositories)
    check_completed(repositories, production, "success")
    assert read(repositories, issue).status_id == done


def test_a_merge_with_no_deployment_and_no_check_is_never_called_verified(
    repositories: Any, issue: Issue, production: FakeProduction
) -> None:
    """Silence moves nothing and stops asking, whichever of the two the rule names."""
    add_rule(repositories, check="")
    merge(repositories)
    run_rechecks(repositories, production)
    assert read(repositories, issue).status_id == issue.status_id
    assert production.queued == []
    assert len(pending(repositories)) == 1


@pytest.mark.parametrize("conclusion", ["skipped", "neutral", "stale"])
def test_a_check_that_proves_nothing_keeps_waiting(
    repositories: Any, issue: Issue, production: FakeProduction, conclusion: str
) -> None:
    """A skipped check is neither a pass nor a failure."""
    add_rule(repositories)
    merge(repositories)
    check_completed(repositories, production, conclusion)
    assert read(repositories, issue).status_id == issue.status_id
    assert comments(repositories, issue) == []


def test_a_passed_check_waits_for_a_deploy_still_running(
    repositories: Any, issue: Issue, production: FakeProduction
) -> None:
    """The recheck follows the deploy to its end, then moves the issue and stops."""
    done = add_rule(repositories)
    merge(repositories)
    production.deploys[MERGE] = DEPLOY_RUNNING
    check_completed(repositories, production, "success")
    run_rechecks(repositories, production)
    assert read(repositories, issue).status_id == issue.status_id
    assert [payload["body"]["attempt"] for payload in production.queued] == [2]

    production.deploys[MERGE] = DEPLOY_SETTLED
    run_rechecks(repositories, production)
    assert read(repositories, issue).status_id == done
    assert production.queued == []


def test_a_recheck_gives_up_at_the_last_attempt(repositories: Any, issue: Issue, production: FakeProduction) -> None:
    """A deploy that never ends is not followed forever."""
    add_rule(repositories, check="")
    merge(repositories)
    production.queued.clear()
    production.deploys[MERGE] = DEPLOY_RUNNING
    deliver(repositories, verified_moves.MERGE_RECHECK_EVENT, sha=MERGE, attempt=RECHECK_ATTEMPTS_MAX)
    assert production.queued == []
    assert len(pending(repositories)) == 1


def test_an_environment_alone_moves_on_its_deploy(repositories: Any, issue: Issue, production: FakeProduction) -> None:
    """A rule with no check moves once the deployment's run has ended, whatever case its environment is in."""
    done = add_rule(repositories, check="")
    merge(repositories)
    run_rechecks(repositories, production)
    production.deploys[MERGE] = DEPLOY_SETTLED
    deployment_ended(repositories, "success", environment="Production")
    assert read(repositories, issue).status_id == issue.status_id
    run_rechecks(repositories, production)
    assert read(repositories, issue).status_id == done


def test_a_failed_deploy_is_noted_when_its_check_never_ran(
    repositories: Any, issue: Issue, production: FakeProduction
) -> None:
    """A deploy that fails before the check starts is a failure, named after the environment."""
    add_rule(repositories)
    merge(repositories)
    run_rechecks(repositories, production)
    production.deploys[MERGE] = DEPLOY_FAILED
    deployment_ended(repositories, "failure")
    run_rechecks(repositories, production)
    assert read(repositories, issue).status_id == issue.status_id
    [comment] = comments(repositories, issue)
    assert "The `production` deploy did not pass" in comment["body"]


def test_deployments_of_a_checked_rule_cost_no_reads(
    repositories: Any, issue: Issue, production: FakeProduction
) -> None:
    """A successful deployment queues nothing when a check will speak for it, nor does another environment."""
    add_rule(repositories)
    merge(repositories)
    run_rechecks(repositories, production)
    deployment_ended(repositories, "success")
    deployment_ended(repositories, "failure", environment="staging")
    assert production.queued == []
    assert production.deploy_reads == 0


def test_duplicate_deliveries_move_the_issue_once(repositories: Any, issue: Issue, production: FakeProduction) -> None:
    """The merge and the check delivered twice leave one row, one recheck and one move."""
    done = add_rule(repositories)
    merge(repositories)
    merge(repositories)
    assert len(pending(repositories)) == 1
    assert len(production.queued) == 1

    check_completed(repositories, production, "success")
    moved = read(repositories, issue)
    check_completed(repositories, production, "success")
    merge(repositories)
    assert moved.status_id == done
    assert read(repositories, issue).updated_at == moved.updated_at
    assert pending(repositories) == []


def test_a_check_that_arrives_before_the_merge_still_counts(
    repositories: Any, issue: Issue, production: FakeProduction
) -> None:
    """The recheck a new row queues finds the check that had already passed."""
    done = add_rule(repositories)
    check_completed(repositories, production, "success")
    merge(repositories)
    run_rechecks(repositories, production)
    assert read(repositories, issue).status_id == done


def test_a_person_who_moved_the_issue_keeps_their_status(
    repositories: Any, issue: Issue, production: FakeProduction
) -> None:
    """A status set while the move waited is never overwritten, and the move is dropped."""
    add_rule(repositories)
    merge(repositories)
    chosen = status_id(repositories, "started")
    move_by(repositories, issue, chosen, MEMBER, "user")
    check_completed(repositories, production, "success")
    assert read(repositories, issue).status_id == chosen
    assert pending(repositories) == []


def test_a_person_who_moved_the_issue_gets_no_failure_comment(
    repositories: Any, issue: Issue, production: FakeProduction
) -> None:
    """A failure says nothing on an issue somebody has already taken elsewhere."""
    add_rule(repositories)
    merge(repositories)
    move_by(repositories, issue, status_id(repositories, "started"), MEMBER, "user")
    check_completed(repositories, production, "failure")
    assert comments(repositories, issue) == []
    assert pending(repositories) == []


def test_an_automated_move_in_the_meantime_does_not_cancel_the_wait(
    repositories: Any, issue: Issue, production: FakeProduction
) -> None:
    """A release that moved the issue forward leaves it to be finished by the verified deploy."""
    done = add_rule(repositories)
    merge(repositories)
    move_by(repositories, issue, status_id(repositories, "started"), GITHUB, GITHUB)
    check_completed(repositories, production, "success")
    assert read(repositories, issue).status_id == done


def test_a_later_release_speaks_for_a_superseded_merge(
    repositories: Any, issue: Issue, production: FakeProduction
) -> None:
    """A passing check on a later commit of the branch that contains the merge moves its issue."""
    done = add_rule(repositories)
    merge(repositories)
    check_completed(repositories, production, "success", sha=LATER)
    assert read(repositories, issue).status_id == done


@pytest.mark.parametrize("conclusion", ["success", "failure"])
def test_a_commit_off_the_branch_says_nothing(
    repositories: Any, issue: Issue, production: FakeProduction, conclusion: str
) -> None:
    """A fork's check of the same name, on a commit built on the merge, neither moves nor comments."""
    add_rule(repositories)
    merge(repositories)
    production.on_branch.discard(LATER)
    check_completed(repositories, production, conclusion, sha=LATER)
    assert read(repositories, issue).status_id == issue.status_id
    assert comments(repositories, issue) == []
    assert len(pending(repositories)) == 1


def test_an_issue_with_a_newer_unverified_merge_waits_for_it(
    repositories: Any, issue: Issue, production: FakeProduction
) -> None:
    """The first merge passing does not finish an issue whose second merge has yet to deploy."""
    done = add_rule(repositories)
    merge(repositories)
    merge(repositories, sha=LATER, number=8)
    check_completed(repositories, production, "success")
    assert read(repositories, issue).status_id == issue.status_id

    check_completed(repositories, production, "success", sha=LATER)
    assert read(repositories, issue).status_id == done
    assert pending(repositories) == []


def test_an_open_fix_keeps_the_issue_waiting(repositories: Any, issue: Issue, production: FakeProduction) -> None:
    """An open pull request that also fixes the issue means it is not finished."""
    add_rule(repositories)
    merge(repositories)
    events.handle_record(
        repositories,
        sqs_record(pull_request_event(title="More", body="Fixes ABC-1", number=8, node_id="PR_8")),
    )
    check_completed(repositories, production, "success")
    assert read(repositories, issue).status_id != status_id(repositories, "completed")
    assert len(pending(repositories)) == 1


def test_a_rule_that_waits_for_nothing_moves_on_the_merge(
    repositories: Any, issue: Issue, production: FakeProduction
) -> None:
    """A rule as teams have today behaves as it did and stores nothing."""
    done = add_rule(repositories, environment="", check="")
    merge(repositories)
    assert read(repositories, issue).status_id == done
    assert pending(repositories) == []
    assert production.queued == []


def test_a_merge_with_no_commit_moves_nothing(repositories: Any, issue: Issue, production: FakeProduction) -> None:
    """Nothing could ever verify it, so the issue stays rather than closing unproven."""
    add_rule(repositories)
    merge(repositories, sha=None)
    assert read(repositories, issue).status_id == issue.status_id
    assert pending(repositories) == []


def test_a_failed_enqueue_is_healed_by_the_retry(
    repositories: Any, issue: Issue, production: FakeProduction, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A row whose recheck could not be queued gets one when the delivery is retried."""
    add_rule(repositories)

    def refuse(*args: Any, **kwargs: Any) -> str:
        """Refuse every message."""
        raise RuntimeError("queue down")

    with monkeypatch.context() as broken:
        broken.setattr("webbpulse.events.enqueue", refuse)
        with pytest.raises(RuntimeError):
            merge(repositories)
    merge(repositories)
    assert len(pending(repositories)) == 1
    assert len(production.queued) == 1


def _client(answers: dict[str, Any], seen: list[str]) -> httpx.Client:
    """A client answering every request with `answers`, recording the raw path asked."""

    def answer(request: httpx.Request) -> httpx.Response:
        """Record the request and answer it."""
        seen.append(request.url.raw_path.decode())
        return httpx.Response(200, json=answers)

    return httpx.Client(transport=httpx.MockTransport(answer))


def test_the_newest_run_of_a_check_is_the_one_read() -> None:
    """A run again outranks the run it replaces, and a running one has no conclusion yet."""
    seen: list[str] = []
    old = {"id": 1, "name": CHECK, "status": "completed", "conclusion": "failure", "html_url": RUN_URL}
    new = {"id": 2, "name": CHECK, "status": "in_progress", "conclusion": None, "html_url": RUN_URL}
    other = {"id": 3, "name": "lint", "status": "completed", "conclusion": "success"}
    with _client({"check_runs": [new, other, old]}, seen) as client:
        found = github_deployments.latest_check_run("token", REPOSITORY_ID, MERGE, CHECK, client=client)
    assert found == CheckRunRef(None, RUN_URL)
    assert "check_name=e2e%20%28production%29" in seen[0]
    with _client({"check_runs": []}, seen) as client:
        assert github_deployments.latest_check_run("token", REPOSITORY_ID, MERGE, CHECK, client=client) is None


@pytest.mark.parametrize(("status", "contained"), [("behind", True), ("identical", True), ("ahead", False)])
def test_a_branch_contains_a_commit_it_is_not_behind(status: str, contained: bool) -> None:
    """Only a commit already in the branch's history is on it, and a slash in its name is escaped."""
    seen: list[str] = []
    with _client({"status": status}, seen) as client:
        assert (
            github_deployments.branch_contains("token", REPOSITORY_ID, "release/1", MERGE, client=client) is contained
        )
    assert f"/compare/release%2F1...{MERGE}" in seen[0]
