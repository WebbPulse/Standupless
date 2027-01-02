"""The GitHub Deployments release source, with GitHub's commit reads stood in for.

These hold that a successful deployment records the issues its commits name as a
release at the stage its environment maps to, that the next deployment reads only
the range since the last one, that a promotion advances the staging release rather
than making another, and that a redelivery or a failed deployment changes nothing.
They also hold that a promotion pull request names its release, that a first
deployment seeds its range from GitHub, that a stage can publish a GitHub Release,
and that a backfill rebuilds history without moving issues and moves its cursor
even past a deployment too slow for one page, ends a repository at a page with
no successful deployment, and retries only the deployments it is given. Driven
through the
github-events consumer, under that function's own grant, a deployment records its
release, moves its issues, publishes, and is listed. Consecutive staging deploys
release only their own issues, an end-to-end job reporting the default branch
against staging moves nothing, and an issue lists one release per stage. Nothing
is recorded until the workflow runs behind a commit's deployments have finished,
and a deploy whose later job fails never moves its issues.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import pytest
from webbpulse.integrations.github import GitHubError, GitHubForbidden, GitHubNotFound, GitHubRateLimited

from app.common.api.schemas.releases import ReleaseBackfill
from app.common.db.dynamo.github import IssueLink, link_key
from app.common.db.dynamo.releases import PipelineStage, ReleasePipeline, pipeline_key
from app.domains.integrations import github_deployments as real_github_deployments
from app.domains.integrations import github_issues as real_github_issues
from app.domains.integrations.deployments import (
    HOLD_SCOPE,
    RECHECK_ATTEMPTS_MAX,
    RECHECK_DELAY_MAX_SECONDS,
    backfill,
    handle_deployment_recheck,
    handle_deployment_status,
)
from app.domains.integrations.github_deployments import DeploymentPage, DeploymentRef, PullRef, TagRef
from tests.domains.integrations.conftest import (
    OTHER_TEAM,
    REPOSITORY_FULL_NAME,
    REPOSITORY_ID,
    TEAM,
    WORKSPACE,
    seed_issue,
)

FIRST = "1" * 40

SECOND = "2" * 40

THIRD = "3" * 40

REAL_DEPLOY_VERDICT = real_github_deployments.deploy_verdict


@dataclass
class FakeGitHub:
    """What the stood-in commit reads answer, and the calls they took."""

    messages: dict[str, str] = field(default_factory=dict)
    compares: list[tuple[str, str]] = field(default_factory=list)
    heads: list[str] = field(default_factory=list)
    merges: dict[str, PullRef] = field(default_factory=dict)
    pulls: dict[int, PullRef] = field(default_factory=dict)
    previous: str | None = None
    deployments: list[DeploymentRef] = field(default_factory=list)
    published: list[dict[str, Any]] = field(default_factory=list)
    tags: list[TagRef] = field(default_factory=list)
    tag_reads: int = 0
    ranges: dict[tuple[str, str], list[str]] = field(default_factory=dict)
    statuses: dict[tuple[str, str], str] = field(default_factory=dict)
    status_reads: list[tuple[str, str]] = field(default_factory=list)
    verdict: str = "settled"
    verdict_reads: int = 0


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> FakeGitHub:
    """Stand in for the installation token, the commit reads, and the deployment and pull request reads."""
    from app.domains.integrations import github_deployments, github_issues

    state = FakeGitHub()

    def compare(token: str, repository_id: Any, base: str, head: str) -> list[tuple[str, str]]:
        """Every known commit after the base, in order."""
        state.compares.append((base, head))
        if (base, head) in state.ranges:
            return [(sha, state.messages[sha]) for sha in state.ranges[(base, head)]]
        shas = list(state.messages)
        start = shas.index(base) + 1 if base in shas else 0
        return [(sha, state.messages[sha]) for sha in shas[start : shas.index(head) + 1]]

    def one(token: str, repository_id: Any, sha: str) -> tuple[str, str]:
        """One commit's message."""
        state.heads.append(sha)
        return sha, state.messages.get(sha, "")

    monkeypatch.setattr(github_issues, "installation_token", lambda installation_id: "token")
    monkeypatch.setattr(github_issues, "compare_commits", compare)
    monkeypatch.setattr(github_issues, "commit", one)

    def deployments(token: str, repository_id: Any, environment: str, **options: Any) -> DeploymentPage:
        """The stood-in successful deployments older than `before_id`, up to `count`."""
        before = options.get("before_id")
        older = [row for row in state.deployments if before is None or row.deployment_id < before]
        return DeploymentPage(older[: options["count"]], len(older) > options["count"], 1)

    def publish(token: str, repository_id: Any, **fields: Any) -> str:
        """Record the publish and answer the Release's link."""
        state.published.append(fields)
        return f"https://github.com/acme/app/releases/tag/{fields['tag']}"

    monkeypatch.setattr(github_deployments, "merged_pull_for_commit", lambda token, repo, sha: state.merges.get(sha))
    monkeypatch.setattr(github_deployments, "pull_request", lambda token, repo, number: state.pulls.get(number))
    monkeypatch.setattr(github_deployments, "previous_successful_sha", lambda *args, **kwargs: state.previous)

    def standing(token: str, repository_id: Any, base: str, head: str) -> str:
        """How the head stands to the base, counting the reads."""
        state.status_reads.append((base, head))
        return state.statuses.get((base, head), "ahead")

    monkeypatch.setattr(github_deployments, "compare_status", standing)

    def tags(token: str, repository_id: Any) -> list[TagRef]:
        """The stood-in tags, counting the reads."""
        state.tag_reads += 1
        return list(state.tags)

    monkeypatch.setattr(github_deployments, "list_tags", tags)

    def one_deployment(token: str, repository_id: Any, environment: str, deployment_id: int) -> DeploymentRef | None:
        """The stood-in successful deployment with this id, or `None`."""
        return next((row for row in state.deployments if row.deployment_id == deployment_id), None)

    monkeypatch.setattr(github_deployments, "successful_deployments", deployments)
    monkeypatch.setattr(github_deployments, "successful_deployment", one_deployment)
    monkeypatch.setattr(github_deployments, "publish_release", publish)

    def verdict(token: str, repository_id: Any, sha: str, environment: str) -> str:
        """The stood-in deploy verdict, counting the reads."""
        state.verdict_reads += 1
        return state.verdict

    monkeypatch.setattr(github_deployments, "deploy_verdict", verdict)
    return state


def _delivery(
    sha: str, environment: str = "production", state: str = "success", ref: str | None = None
) -> dict[str, Any]:
    """A `deployment_status` delivery as GitHub sends it, trimmed to what the source reads."""
    deployment: dict[str, Any] = {"sha": sha, "environment": environment}
    if ref is not None:
        deployment["ref"] = ref
    return {
        "action": "created",
        "deployment_status": {
            "state": state,
            "environment": environment,
            "environment_url": "https://app.example.test",
        },
        "deployment": deployment,
        "repository": {"id": int(REPOSITORY_ID), "full_name": REPOSITORY_FULL_NAME},
        "installation": {"id": 44551122},
    }


def _releases(repositories: Any, team_id: str = TEAM) -> list[Any]:
    """Every release of a team, newest first."""
    return repositories.releases.list_for_team(WORKSPACE, team_id, limit=50)[0]


def _pin(repositories: Any) -> None:
    """Pin the installed repository to the home team."""
    stored = repositories.github.get_repository(WORKSPACE, REPOSITORY_ID)
    repositories.github.put_repository(stored.model_copy(update={"team_id": TEAM}))


def _staging_then_production(repositories: Any) -> None:
    """Give the home team a Staging stage before Production."""
    repositories.releases.put_pipeline(
        ReleasePipeline(
            workspace_id=WORKSPACE,
            planning_key=pipeline_key(TEAM),
            team_id=TEAM,
            stages=[
                PipelineStage(stage_id="staging", name="Staging", github_environments=["staging"]),
                PipelineStage(stage_id="production", name="Production", github_environments=["production"]),
            ],
        )
    )


def test_a_first_deployment_releases_the_issues_its_head_commit_names(
    repositories: Any, installed: str, github: FakeGitHub
) -> None:
    """With no earlier deployment only the head commit is read, and only teams it names record."""
    issue = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS1", "ABC", 1)
    github.messages = {FIRST: "Fix login (ABC-1)"}

    handle_deployment_status(repositories, WORKSPACE, _delivery(FIRST))

    [release] = _releases(repositories)
    assert release.issue_ids == [issue.issue_id]
    assert release.source == "github_deployment"
    assert release.repository == REPOSITORY_FULL_NAME
    assert release.stages[0].stage_id == "production"
    assert release.stages[0].url == "https://app.example.test"
    assert github.heads == [FIRST]
    assert _releases(repositories, OTHER_TEAM) == []


def test_the_next_deployment_reads_the_range_since_the_last(
    repositories: Any, installed: str, github: FakeGitHub
) -> None:
    """The second deployment compares from the first, and a redelivery changes nothing."""
    seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS1", "ABC", 1)
    second = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS3", "ABC", 2)
    github.messages = {FIRST: "ABC-1", SECOND: "Refs abc-2"}

    handle_deployment_status(repositories, WORKSPACE, _delivery(FIRST))
    handle_deployment_status(repositories, WORKSPACE, _delivery(SECOND))
    handle_deployment_status(repositories, WORKSPACE, _delivery(SECOND))

    newest, oldest = _releases(repositories)
    assert newest.issue_ids == [second.issue_id]
    assert newest.previous_sha == FIRST
    assert github.compares == [(FIRST, SECOND)]


def test_a_retried_deployment_reads_its_range_from_github_once(
    repositories: Any, installed: str, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A delivery that fails after its compares, then comes back, reads the same range from the cache."""
    from app.domains.integrations import github_deployments

    seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS1", "ABC", 1)
    second = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS3", "ABC", 2)
    github.messages = {FIRST: "ABC-1", SECOND: "Refs ABC-2"}
    handle_deployment_status(repositories, WORKSPACE, _delivery(FIRST))
    limited = [True, True]

    def merged(token: str, repository_id: Any, sha: str) -> PullRef | None:
        """Refuse with a rate limit until the budget comes back."""
        if limited:
            limited.pop()
            raise GitHubRateLimited("GET pulls answered 403", retry_after=60)
        return github.merges.get(sha)

    monkeypatch.setattr(github_deployments, "merged_pull_for_commit", merged)
    for _ in range(2):
        with pytest.raises(GitHubRateLimited):
            handle_deployment_status(repositories, WORKSPACE, _delivery(SECOND))
    handle_deployment_status(repositories, WORKSPACE, _delivery(SECOND))

    newest, _ = _releases(repositories)
    assert newest.issue_ids == [second.issue_id]
    assert github.compares == [(FIRST, SECOND)]
    assert github.status_reads == [(FIRST, SECOND)]


def test_a_promotion_advances_the_staging_release(repositories: Any, installed: str, github: FakeGitHub) -> None:
    """Deploying the staged commit to production moves its release on instead of making another."""
    _staging_then_production(repositories)
    seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS1", "ABC", 1)
    github.messages = {FIRST: "ABC-1"}

    handle_deployment_status(repositories, WORKSPACE, _delivery(FIRST, "staging"))
    handle_deployment_status(repositories, WORKSPACE, _delivery(FIRST, "production"))

    [release] = _releases(repositories)
    assert [stage.stage_id for stage in release.stages] == ["staging", "production"]


def test_a_pinned_repository_records_a_deploy_with_no_keys(
    repositories: Any, installed: str, github: FakeGitHub
) -> None:
    """A repository a team owns keeps a record of every deploy, keys or not."""
    _pin(repositories)
    github.messages = {FIRST: "Bump dependencies"}

    handle_deployment_status(repositories, WORKSPACE, _delivery(FIRST))

    [release] = _releases(repositories)
    assert release.issue_ids == []
    assert release.sha == FIRST


@pytest.mark.parametrize(
    ("environment", "state"),
    [("production", "failure"), ("production", "in_progress"), ("preview", "success")],
)
def test_failed_and_unmapped_deployments_record_nothing(
    repositories: Any, installed: str, github: FakeGitHub, environment: str, state: str
) -> None:
    """Only a success to an environment the pipeline maps is a release."""
    _pin(repositories)
    github.messages = {FIRST: "ABC-1"}

    handle_deployment_status(repositories, WORKSPACE, _delivery(FIRST, environment, state))

    assert _releases(repositories) == []


PROMOTION = PullRef(
    number=230,
    title="Promote staging to main",
    head_ref="promote/2026-10-07-b",
    url="https://github.com/acme/app/pull/230",
)


def test_a_promotion_merge_names_its_release_and_carries_the_range(
    repositories: Any, installed: str, github: FakeGitHub
) -> None:
    """A deployed promotion merge is one release named from its branch, with every issue it shipped."""
    _pin(repositories)
    first = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS1", "ABC", 1)
    second = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS3", "ABC", 2)
    github.messages = {
        FIRST: "ABC-1: Fix login (#228)",
        SECOND: "ABC-2: Add export (#229)",
        THIRD: "Merge pull request #230",
    }
    github.previous = FIRST
    github.merges = {THIRD: PROMOTION}

    handle_deployment_status(repositories, WORKSPACE, _delivery(THIRD))

    [release] = _releases(repositories)
    assert release.name == "2026-10-07-b"
    assert release.pr_number == 230
    assert release.pr_url == PROMOTION.url
    assert release.previous_sha == FIRST
    assert github.compares == [(FIRST, THIRD)]
    assert set(release.issue_ids) == {second.issue_id}
    assert first.issue_id not in release.issue_ids


def test_a_reused_promotion_branch_gets_the_next_letter(repositories: Any, installed: str, github: FakeGitHub) -> None:
    """A second promotion from a reused branch name is the next letter; a redelivery keeps its name."""
    _pin(repositories)
    github.messages = {SECOND: "Merge pull request #230", THIRD: "Merge pull request #231"}
    github.merges = {
        SECOND: PROMOTION,
        THIRD: PullRef(number=231, title="Promote", head_ref=PROMOTION.head_ref, url=None),
    }

    handle_deployment_status(repositories, WORKSPACE, _delivery(SECOND))
    handle_deployment_status(repositories, WORKSPACE, _delivery(THIRD))
    handle_deployment_status(repositories, WORKSPACE, _delivery(THIRD))

    newest, oldest = _releases(repositories)
    assert oldest.name == "2026-10-07-b"
    assert newest.name == "2026-10-07-c"
    assert newest.pr_number == 231


DIRECT = PullRef(
    number=81,
    title="TF-81: Sign provider releases with a KMS key (#81)",
    head_ref="abc-1-sign-releases",
    url="https://github.com/acme/app/pull/81",
)


def test_a_direct_merge_with_a_version_ref_is_named_by_its_version(
    repositories: Any, installed: str, github: FakeGitHub
) -> None:
    """A tag-triggered deploy of a pull request merge takes its version as its name and keeps the pull request link."""
    _pin(repositories)
    github.messages = {FIRST: "ABC-1: Sign releases (#81)"}
    github.merges = {FIRST: DIRECT}

    handle_deployment_status(repositories, WORKSPACE, _delivery(FIRST, ref="refs/tags/v1.4.0"))

    [release] = _releases(repositories)
    assert release.name == "v1.4.0"
    assert release.version == "1.4.0"
    assert release.pr_number == 81
    assert release.pr_url == DIRECT.url
    assert github.tag_reads == 0


def test_a_direct_merge_is_named_by_the_highest_version_tag_on_its_commit(
    repositories: Any, installed: str, github: FakeGitHub
) -> None:
    """With a branch ref, the semantic version tags on the deployed commit name the release, the highest first."""
    _pin(repositories)
    github.messages = {FIRST: "ABC-1: Sign releases (#81)"}
    github.merges = {FIRST: DIRECT}
    github.tags = [
        TagRef("latest", FIRST),
        TagRef("v1.9.0", FIRST),
        TagRef("v1.10.0", FIRST),
        TagRef("v2.0.0", SECOND),
    ]

    handle_deployment_status(repositories, WORKSPACE, _delivery(FIRST, ref="main"))

    [release] = _releases(repositories)
    assert release.name == "v1.10.0"
    assert release.version == "1.10.0"
    assert release.pr_number == 81


def test_a_direct_merge_without_a_version_is_named_by_the_date(
    repositories: Any, installed: str, github: FakeGitHub
) -> None:
    """With no version anywhere, a pull request merge gets the dated name of a continuous deploy, not its title."""
    _pin(repositories)
    github.messages = {FIRST: "ABC-1: Sign releases (#81)"}
    github.merges = {FIRST: DIRECT}

    handle_deployment_status(repositories, WORKSPACE, _delivery(FIRST, ref="main"))

    [release] = _releases(repositories)
    assert release.name.endswith(f"-{FIRST[:7]}")
    assert "Sign" not in release.name
    assert release.version is None
    assert release.pr_number == 81
    assert release.pr_url == DIRECT.url


def test_a_backfilled_direct_merge_is_named_by_version_or_by_the_day_it_shipped(
    repositories: Any, installed: str, github: FakeGitHub
) -> None:
    """A backfill names a versioned deployment by its ref and an unversioned one by its own date, reading tags once."""
    _pin(repositories)
    github.messages = {FIRST: "ABC-1: Sign releases (#81)", SECOND: "ABC-2: Cap entries (#89)"}
    github.merges = {
        FIRST: DIRECT,
        SECOND: PullRef(number=89, title="TF-89: cap entries", head_ref="abc-2-cap", url=None),
    }
    github.deployments = [
        DeploymentRef(deployment_id=20, sha=SECOND, created_at=_at(5), ref="v0.3.0"),
        DeploymentRef(deployment_id=10, sha=FIRST, created_at=_at(3), ref="main"),
    ]

    page = backfill(repositories, WORKSPACE, TEAM, ReleaseBackfill(limit=5))

    assert page.releases_created == 2
    newest, oldest = _releases(repositories)
    assert newest.name == "v0.3.0"
    assert newest.pr_number == 89
    assert oldest.name == f"2026.10.03-{FIRST[:7]}"
    assert oldest.pr_number == 81
    assert github.tag_reads == 1


def test_keys_come_from_pull_request_titles_and_branches(repositories: Any, installed: str, github: FakeGitHub) -> None:
    """A squash commit whose message names no key is read through its pull request's title and branch."""
    issue = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS1", "ABC", 1)
    github.messages = {FIRST: "Fix login (#12)"}
    github.pulls = {12: PullRef(number=12, title="Fix login", head_ref="abc-1-fix-login", url=None)}

    handle_deployment_status(repositories, WORKSPACE, _delivery(FIRST))

    [release] = _releases(repositories)
    assert release.issue_ids == [issue.issue_id]


def test_a_key_the_pull_request_title_only_mentions_is_not_released(
    repositories: Any, installed: str, github: FakeGitHub
) -> None:
    """A squash commit read through its pull request releases the branch's key, not one its title mentions later."""
    issue = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS1", "ABC", 1)
    seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS2", "ABC", 2)
    github.messages = {FIRST: "Allowlist a rule (#12)"}
    github.pulls = {12: PullRef(number=12, title="Allowlist a rule until ABC-2", head_ref="abc-1-allowlist", url=None)}

    handle_deployment_status(repositories, WORKSPACE, _delivery(FIRST))

    [release] = _releases(repositories)
    assert release.issue_ids == [issue.issue_id]


def test_a_zero_padded_key_in_the_subject_does_not_stand_in_for_the_pull_request(
    repositories: Any, installed: str, github: FakeGitHub
) -> None:
    """`ABC-01` in a squash subject names no issue, so the pull request's own branch is read for its key."""
    seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS1", "ABC", 1)
    issue = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS2", "ABC", 2)
    github.messages = {FIRST: "ABC-01 fix login (#12)"}
    github.pulls = {12: PullRef(number=12, title="Fix login", head_ref="abc-2-fix-login", url=None)}

    handle_deployment_status(repositories, WORKSPACE, _delivery(FIRST))

    [release] = _releases(repositories)
    assert release.issue_ids == [issue.issue_id]


@pytest.mark.parametrize("digits", ["1" * 10, "1" * 39, "1" * 4301])
def test_an_oversized_number_in_a_subject_names_no_key_and_no_pull_request(
    repositories: Any, installed: str, github: FakeGitHub, digits: str
) -> None:
    """One commit's oversized key and citation are ignored, and the other commits still release their issues."""
    first = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS1", "ABC", 1)
    second = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS2", "ABC", 2)
    github.previous = "0" * 40
    github.messages = {
        SECOND: f"Fix login (#{digits})",
        THIRD: f"ABC-{digits} fix login (#12)",
        FIRST: "ABC-2 fix logout",
    }
    github.pulls = {12: PullRef(number=12, title="Fix login", head_ref="abc-1-fix-login", url=None)}

    handle_deployment_status(repositories, WORKSPACE, _delivery(FIRST))

    [release] = _releases(repositories)
    assert sorted(release.issue_ids) == [first.issue_id, second.issue_id]


def test_a_first_deployment_seeds_its_range_from_the_last_success(
    repositories: Any, installed: str, github: FakeGitHub
) -> None:
    """With no head yet, the range starts at the environment's previous successful deployment."""
    seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS1", "ABC", 1)
    second = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS3", "ABC", 2)
    github.messages = {FIRST: "ABC-1", SECOND: "ABC-2"}
    github.previous = FIRST

    handle_deployment_status(repositories, WORKSPACE, _delivery(SECOND))

    [release] = _releases(repositories)
    assert github.compares == [(FIRST, SECOND)]
    assert release.issue_ids == [second.issue_id]
    assert release.previous_sha == FIRST


def test_a_publishing_stage_makes_a_github_release(repositories: Any, installed: str, github: FakeGitHub) -> None:
    """A pinned repository's deployment to a publishing stage publishes the notes and keeps the link."""
    _pin(repositories)
    repositories.releases.put_pipeline(
        ReleasePipeline(
            workspace_id=WORKSPACE,
            planning_key=pipeline_key(TEAM),
            team_id=TEAM,
            stages=[
                PipelineStage(
                    stage_id="staging", name="Staging", github_environments=["staging"], publish_github_release=True
                ),
                PipelineStage(
                    stage_id="production",
                    name="Production",
                    github_environments=["production"],
                    publish_github_release=True,
                ),
            ],
        )
    )
    seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS1", "ABC", 1)
    github.messages = {THIRD: "Merge pull request #230 from acme/promote/2026-10-07-b\n\nABC-1"}
    github.merges = {THIRD: PROMOTION}

    handle_deployment_status(repositories, WORKSPACE, _delivery(THIRD, "staging"))
    handle_deployment_status(repositories, WORKSPACE, _delivery(THIRD, "production"))

    assert [call["tag"] for call in github.published] == ["2026-10-07-b", "2026-10-07-b"]
    assert [call["prerelease"] for call in github.published] == [True, False]
    assert github.published[0]["sha"] == THIRD
    assert "ABC-1 An issue" in github.published[0]["body"]
    [release] = _releases(repositories)
    assert release.github_release_url == "https://github.com/acme/app/releases/tag/2026-10-07-b"


def test_a_stage_that_does_not_publish_makes_no_github_release(
    repositories: Any, installed: str, github: FakeGitHub
) -> None:
    """Publishing is opt in per stage."""
    _pin(repositories)
    github.messages = {FIRST: "Bump dependencies"}

    handle_deployment_status(repositories, WORKSPACE, _delivery(FIRST))

    assert github.published == []


def _at(day: int) -> datetime:
    """A deployment time in October 2026."""
    return datetime(2026, 10, day, 12, tzinfo=timezone.utc)


def test_a_backfill_rebuilds_history_without_moving_issues(
    repositories: Any, installed: str, github: FakeGitHub
) -> None:
    """Past deployments become dated releases, newest first, through a cursor, and no issue changes status."""
    _pin(repositories)
    first = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS1", "ABC", 1)
    second = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS3", "ABC", 2)
    done = next(row for row in repositories.team_config.list_statuses(WORKSPACE, TEAM) if row.category == "completed")
    pipeline = ReleasePipeline(
        workspace_id=WORKSPACE,
        planning_key=pipeline_key(TEAM),
        team_id=TEAM,
        stages=[
            PipelineStage(
                stage_id="production",
                name="Production",
                github_environments=["production"],
                status_id=done.status_id,
                publish_github_release=True,
            )
        ],
    )
    repositories.releases.put_pipeline(pipeline)
    github.messages = {FIRST: "ABC-1", SECOND: "ABC-2", THIRD: "Merge pull request #230"}
    github.merges = {THIRD: PROMOTION}
    github.deployments = [
        DeploymentRef(deployment_id=30, sha=THIRD, created_at=_at(7)),
        DeploymentRef(deployment_id=20, sha=SECOND, created_at=_at(5)),
        DeploymentRef(deployment_id=10, sha=FIRST, created_at=_at(3)),
    ]

    page = backfill(repositories, WORKSPACE, TEAM, ReleaseBackfill(limit=2))
    assert page.deployments_scanned == 2
    assert page.releases_created == 2
    assert page.next_cursor == f"{REPOSITORY_ID}:20:1"
    rest = backfill(repositories, WORKSPACE, TEAM, ReleaseBackfill(limit=2, cursor=page.next_cursor))
    assert rest.releases_created == 1
    assert rest.next_cursor is None

    newest, middle, oldest = _releases(repositories)
    assert newest.name == "2026-10-07-b"
    assert newest.created_at == _at(7)
    assert newest.stages[0].reached_at == _at(7)
    assert middle.issue_ids == [second.issue_id]
    assert oldest.issue_ids == [first.issue_id]
    assert oldest.created_at == _at(3)
    assert repositories.releases.get_head(WORKSPACE, TEAM, REPOSITORY_ID, "production") == THIRD
    assert github.published == []
    for issue in (first, second):
        assert repositories.issues.get(WORKSPACE, issue.issue_id).status_id == issue.status_id


def test_a_backfill_refuses_an_unmapped_environment_and_a_bad_cursor(
    repositories: Any, installed: str, github: FakeGitHub
) -> None:
    """Only an environment the pipeline maps backfills, and only through a cursor the route minted."""
    from fastapi import HTTPException

    _pin(repositories)
    with pytest.raises(HTTPException) as unmapped:
        backfill(repositories, WORKSPACE, TEAM, ReleaseBackfill(environment="preview"))
    assert unmapped.value.status_code == 422
    with pytest.raises(HTTPException) as bad:
        backfill(repositories, WORKSPACE, TEAM, ReleaseBackfill(cursor="nope"))
    assert bad.value.status_code == 422


@pytest.mark.parametrize("digits", ["1" * 20, "1" * 900, "\u00b2"])
@pytest.mark.parametrize("cursor", ["{repository}:{digits}:1", "{repository}:20:{digits}"])
def test_a_backfill_refuses_a_cursor_with_an_unreadable_number(
    repositories: Any, installed: str, github: FakeGitHub, cursor: str, digits: str
) -> None:
    """A deployment id or page too long to be one, or not a decimal number, is a 422 like any other bad cursor."""
    from fastapi import HTTPException

    _pin(repositories)
    with pytest.raises(HTTPException) as refused:
        backfill(
            repositories,
            WORKSPACE,
            TEAM,
            ReleaseBackfill(cursor=cursor.format(repository=REPOSITORY_ID, digits=digits)),
        )
    assert refused.value.status_code == 422


def _three_deployments(repositories: Any, github: FakeGitHub) -> None:
    """A pinned repository with a Production stage and three past deployments, two naming ABC-1 and ABC-2."""
    _pin(repositories)
    seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS1", "ABC", 1)
    seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS3", "ABC", 2)
    repositories.releases.put_pipeline(
        ReleasePipeline(
            workspace_id=WORKSPACE,
            planning_key=pipeline_key(TEAM),
            team_id=TEAM,
            stages=[PipelineStage(stage_id="production", name="Production", github_environments=["production"])],
        )
    )
    github.messages = {FIRST: "ABC-1", SECOND: "ABC-2", THIRD: "Bump dependencies"}
    github.deployments = [
        DeploymentRef(deployment_id=30, sha=THIRD, created_at=_at(7)),
        DeploymentRef(deployment_id=20, sha=SECOND, created_at=_at(5)),
        DeploymentRef(deployment_id=10, sha=FIRST, created_at=_at(3)),
    ]


def test_a_backfill_skips_recorded_deployments_without_reading_github(
    repositories: Any, installed: str, github: FakeGitHub
) -> None:
    """A second pass over deployments whose releases reached the stage reads no commits or pull requests."""
    _three_deployments(repositories, github)
    first = backfill(repositories, WORKSPACE, TEAM, ReleaseBackfill(limit=5))
    assert first.releases_created == 3
    reads = (len(github.compares), len(github.heads))

    again = backfill(repositories, WORKSPACE, TEAM, ReleaseBackfill(limit=5))

    assert again.deployments_scanned == 3
    assert again.deployments_skipped == 3
    assert again.releases_created == 0
    assert (len(github.compares), len(github.heads)) == reads
    assert again.stopped_early is False


def _low_after_first_compare(monkeypatch: pytest.MonkeyPatch, github: FakeGitHub) -> None:
    """Make the stood-in compare go through the budget and report the installation low after its first answer."""
    from app.domains.integrations import github_budget, github_issues

    def compare(token: str, repository_id: Any, base: str, head: str) -> list[tuple[str, str]]:
        """Check the budget, answer the range, and report 2000 of 5000 calls left."""
        github_budget.before_call()
        github.compares.append((base, head))
        github_budget.after_call(
            {"x-ratelimit-limit": "5000", "x-ratelimit-remaining": "2000", "x-ratelimit-reset": "1791000000"}
        )
        shas = list(github.messages)
        start = shas.index(base) + 1 if base in shas else 0
        return [(sha, github.messages[sha]) for sha in shas[start : shas.index(head) + 1]]

    monkeypatch.setattr(github_issues, "compare_commits", compare)


def test_a_backfill_stops_early_to_keep_half_the_budget_for_live_sync(
    repositories: Any, installed: str, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Below half the installation budget a page stops, keeps what it recorded, and says when to resume."""
    _three_deployments(repositories, github)
    _low_after_first_compare(monkeypatch, github)

    page = backfill(repositories, WORKSPACE, TEAM, ReleaseBackfill(limit=3))

    assert page.stopped_early is True
    assert page.deployments_scanned == 1
    assert page.releases_created == 1
    assert page.next_cursor == f"{REPOSITORY_ID}:30:1"
    assert page.rate_limit_remaining == 2000
    assert page.rate_limit == 5000
    assert page.resume_after == datetime.fromtimestamp(1_791_000_000, tz=timezone.utc)
    assert page.message is not None and "2000 of 5000" in page.message
    assert len(github.compares) == 1


def test_a_stopped_backfill_resumes_from_its_cursor(
    repositories: Any, installed: str, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Passing the cursor back after the reset records the deployments the stopped page did not reach."""
    _three_deployments(repositories, github)
    _low_after_first_compare(monkeypatch, github)
    page = backfill(repositories, WORKSPACE, TEAM, ReleaseBackfill(limit=3))
    from app.domains.integrations import github_issues

    def plain(token: str, repository_id: Any, base: str, head: str) -> list[tuple[str, str]]:
        """The range with a full budget behind it."""
        github.compares.append((base, head))
        shas = list(github.messages)
        return [(sha, github.messages[sha]) for sha in shas[shas.index(base) + 1 : shas.index(head) + 1]]

    monkeypatch.setattr(github_issues, "compare_commits", plain)

    rest = backfill(repositories, WORKSPACE, TEAM, ReleaseBackfill(limit=3, cursor=page.next_cursor))

    assert rest.stopped_early is False
    assert rest.releases_created == 2
    assert rest.next_cursor is None
    assert len(_releases(repositories)) == 3


def test_a_rate_limited_backfill_answers_a_cursor_rather_than_failing(
    repositories: Any, installed: str, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A rate limit GitHub enforces stops the page with the cursor it started from and a message."""

    from app.domains.integrations import github_issues

    _three_deployments(repositories, github)

    def limited(token: str, repository_id: Any, base: str, head: str) -> list[tuple[str, str]]:
        """Refuse as GitHub does once the installation is out of calls."""
        raise GitHubRateLimited("GET compare answered 403")

    monkeypatch.setattr(github_issues, "compare_commits", limited)

    page = backfill(repositories, WORKSPACE, TEAM, ReleaseBackfill(limit=3))

    assert page.stopped_early is True
    assert page.deployments_scanned == 0
    assert page.next_cursor == f"{REPOSITORY_ID}::1"
    assert page.stalled is True
    assert page.message is not None and "rate limited" in page.message
    assert page.message.startswith("Made no progress before deployment 30.")


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """A stood-in monotonic clock for the call budget, which the stood-in GitHub reads move forward."""
    from types import SimpleNamespace

    from app.domains.integrations import github_budget

    now = [1000.0]
    monkeypatch.setattr(github_budget, "time", SimpleNamespace(monotonic=lambda: now[0]))
    return now


def _slow_reads(
    monkeypatch: pytest.MonkeyPatch, github: FakeGitHub, clock: list[float], *, compare_seconds: float
) -> list[int]:
    """Make the stood-in compare and pull request reads check the budget and take time; answer the pulls read."""
    from app.domains.integrations import github_budget, github_deployments, github_issues

    reads: list[int] = []

    def compare(token: str, repository_id: Any, base: str, head: str) -> list[tuple[str, str]]:
        """Check the budget before each of two pages, as a long range does, then answer the range."""
        for _ in range(2):
            github_budget.before_call()
            clock[0] += compare_seconds / 2
        github.compares.append((base, head))
        shas = list(github.messages)
        start = shas.index(base) + 1 if base in shas else 0
        return [(sha, github.messages[sha]) for sha in shas[start : shas.index(head) + 1]]

    def pull(token: str, repository_id: Any, number: int) -> PullRef | None:
        """Check the budget and take a second, as one pull request read does."""
        github_budget.before_call()
        reads.append(number)
        clock[0] += 1
        return github.pulls.get(number)

    monkeypatch.setattr(github_issues, "compare_commits", compare)
    monkeypatch.setattr(github_deployments, "pull_request", pull)
    return reads


def _bumps(github: FakeGitHub, count: int) -> None:
    """Put `count` squash merges whose messages name no key between the second and third deployments."""
    messages = {FIRST: github.messages[FIRST], SECOND: github.messages[SECOND]}
    for index in range(count):
        messages[f"a{index:039d}"] = f"Bump lib {index} (#{100 + index})"
        github.pulls[100 + index] = PullRef(100 + index, f"Bump lib {index}", f"dependabot/lib-{index}", None)
    messages[THIRD] = github.messages[THIRD]
    github.messages = messages


def test_a_deployment_too_slow_for_one_page_is_still_recorded(
    repositories: Any, installed: str, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch, clock: list[float]
) -> None:
    """A first deployment whose pull request reads outrun the page records with what it read and moves the cursor."""
    _three_deployments(repositories, github)
    _bumps(github, 20)
    reads = _slow_reads(monkeypatch, github, clock, compare_seconds=0)

    page = backfill(repositories, WORKSPACE, TEAM, ReleaseBackfill(limit=3))

    assert page.stalled is False
    assert page.stopped_early is True
    assert page.deployments_scanned == 1
    assert page.releases_created == 1
    assert page.next_cursor == f"{REPOSITORY_ID}:30:1"
    assert len(reads) == 16
    assert page.pull_reads_skipped == 4
    assert page.message == "Stopped early to answer inside the request timeout. Pass next_cursor back to continue."
    assert github.compares == [(SECOND, THIRD)]


def test_pull_requests_the_deliveries_stored_are_not_read_again(
    repositories: Any, installed: str, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch, clock: list[float]
) -> None:
    """A stored pull request's title and branch stand in for a GitHub read, and its keys still count."""
    from app.common.db.dynamo.github import PullRequestState, pr_state_key

    _three_deployments(repositories, github)
    _bumps(github, 20)
    reads = _slow_reads(monkeypatch, github, clock, compare_seconds=0)
    for number in range(100, 120):
        state = PullRequestState(
            workspace_id=WORKSPACE,
            github_key=pr_state_key(REPOSITORY_ID, number),
            repository_id=REPOSITORY_ID,
            pr_number=number,
            title="Fix ABC-1 again" if number == 100 else f"Bump lib {number}",
            head_ref=f"dependabot/lib-{number}",
        )
        assert repositories.github.save_pr_state(state, expected_version=0)

    page = backfill(repositories, WORKSPACE, TEAM, ReleaseBackfill(limit=1))

    assert reads == []
    assert page.releases_created == 1
    assert page.pull_reads_skipped == 0
    (release,) = _releases(repositories)
    assert "01JB0000000000000000000IS1" in release.issue_ids


def test_a_deployment_whose_range_cannot_be_read_in_time_is_passed_over(
    repositories: Any, installed: str, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch, clock: list[float]
) -> None:
    """A first deployment whose range outruns even the first deployment's allowance is named and passed over."""
    _three_deployments(repositories, github)
    _slow_reads(monkeypatch, github, clock, compare_seconds=40)

    page = backfill(repositories, WORKSPACE, TEAM, ReleaseBackfill(limit=3))

    assert page.stalled is False
    assert page.unreadable_deployment_ids == [30]
    assert page.deployments_scanned == 1
    assert page.releases_created == 0
    assert page.next_cursor == f"{REPOSITORY_ID}:30:1"
    assert page.message is not None and page.message.startswith("Passed over deployment 30:")
    assert _releases(repositories) == []

    again = backfill(repositories, WORKSPACE, TEAM, ReleaseBackfill(limit=3, cursor=page.next_cursor))

    assert again.next_cursor != page.next_cursor


def test_a_page_that_cannot_list_deployments_in_time_says_it_made_no_progress(
    repositories: Any, installed: str, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch, clock: list[float]
) -> None:
    """A page that records and skips nothing sets stalled and says so rather than telling the caller to continue."""
    from app.domains.integrations import github_budget, github_deployments

    _three_deployments(repositories, github)

    def slow(token: str, repository_id: Any, environment: str, **options: Any) -> DeploymentPage:
        """Take longer than the page may run, then ask for one more call."""
        clock[0] += 20
        github_budget.before_call()
        return DeploymentPage(github.deployments, False, 1)

    monkeypatch.setattr(github_deployments, "successful_deployments", slow)

    page = backfill(repositories, WORKSPACE, TEAM, ReleaseBackfill(limit=1, cursor=f"{REPOSITORY_ID}:40:5"))

    assert page.stalled is True
    assert page.stopped_early is True
    assert page.deployments_scanned == 0
    assert page.next_cursor == f"{REPOSITORY_ID}:40:5"
    assert page.message is not None and page.message.startswith("Made no progress: reading the deployment list")
    assert "Pass next_cursor back to continue" not in page.message


def test_a_page_with_no_successful_deployment_ends_the_backfill(
    repositories: Any, installed: str, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An empty page at the end of history answers a null cursor rather than another empty page."""
    from app.domains.integrations import github_deployments

    _three_deployments(repositories, github)

    def empty(token: str, repository_id: Any, environment: str, **options: Any) -> DeploymentPage:
        """Scan old deployments whose statuses show no success, with more listed beyond them."""
        return DeploymentPage([], True, 19)

    monkeypatch.setattr(github_deployments, "successful_deployments", empty)

    page = backfill(repositories, WORKSPACE, TEAM, ReleaseBackfill(limit=5, cursor=f"{REPOSITORY_ID}:10:18"))

    assert page.deployments_scanned == 0
    assert page.next_cursor is None
    assert page.stalled is False


def test_a_retry_records_only_the_named_deployments(repositories: Any, installed: str, github: FakeGitHub) -> None:
    """Deployment ids record just those deployments, with no cursor, and name the ids that are not deployments."""
    _three_deployments(repositories, github)

    page = backfill(repositories, WORKSPACE, TEAM, ReleaseBackfill(deployment_ids=[20, 99]))

    assert page.deployments_scanned == 2
    assert page.releases_created == 1
    assert page.deployments_not_found == [99]
    assert page.unreadable_deployment_ids == []
    assert page.next_cursor is None
    assert page.message is not None and "99" in page.message
    (release,) = _releases(repositories)
    assert release.issue_ids == ["01JB0000000000000000000IS3"]
    assert repositories.releases.get_head(WORKSPACE, TEAM, REPOSITORY_ID, "production") is None

    again = backfill(repositories, WORKSPACE, TEAM, ReleaseBackfill(deployment_ids=[20]))

    assert again.deployments_skipped == 1
    assert again.releases_created == 0


def test_a_retry_takes_no_cursor() -> None:
    """Deployment ids and a cursor together are refused, since a retry does not page."""
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        ReleaseBackfill(deployment_ids=[20], cursor=f"{REPOSITORY_ID}:30:1")


def _consume(repositories: Any, delivery: dict[str, Any]) -> None:
    """Run one deployment delivery through the github-events consumer, under that function's own grant."""
    from app.domains.integrations.consumers import events
    from tests.domains.integrations.conftest import sqs_record

    events.handle_record(repositories, sqs_record({"event": "deployment_status", "body": delivery}))


def _publishing_production(repositories: Any) -> Any:
    """Give the home team one Production stage that moves issues to a finished status and publishes; answer it."""
    done = next(row for row in repositories.team_config.list_statuses(WORKSPACE, TEAM) if row.category == "completed")
    repositories.releases.put_pipeline(
        ReleasePipeline(
            workspace_id=WORKSPACE,
            planning_key=pipeline_key(TEAM),
            team_id=TEAM,
            stages=[
                PipelineStage(
                    stage_id="production",
                    name="Production",
                    github_environments=["production"],
                    status_id=done.status_id,
                    publish_github_release=True,
                )
            ],
        )
    )
    return done


def test_the_events_consumer_records_moves_and_publishes_a_deployment(
    repositories: Any, installed: str, github: FakeGitHub
) -> None:
    """Through the consumer's own grant, a deployment records its release, moves its issues and publishes."""
    _pin(repositories)
    done = _publishing_production(repositories)
    issue = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS1", "ABC", 1)
    github.messages = {THIRD: "Merge pull request #230 from acme/promote/2026-10-07-b\n\nABC-1"}
    github.merges = {THIRD: PROMOTION}

    _consume(repositories, _delivery(THIRD))

    [release] = _releases(repositories)
    assert release.name == "2026-10-07-b"
    assert release.issue_ids == [issue.issue_id]
    assert repositories.issues.get(WORKSPACE, issue.issue_id).status_id == done.status_id
    assert [call["tag"] for call in github.published] == ["2026-10-07-b"]
    assert release.github_release_url == "https://github.com/acme/app/releases/tag/2026-10-07-b"


def test_list_releases_answers_a_release_a_deployment_recorded(
    client: Any, repositories: Any, installed: str, github: FakeGitHub
) -> None:
    """A release the deployment source recorded is in the team's list, as get_release finds it."""
    from tests.domains.helpers import MEMBER
    from tests.domains.integrations.test_mcp import tool
    from tests.domains.integrations.test_mcp_tools import answer, mint_for

    _pin(repositories)
    _publishing_production(repositories)
    seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS1", "ABC", 1)
    github.messages = {FIRST: "Fix login (ABC-1)"}
    _consume(repositories, _delivery(FIRST))

    secret = mint_for(repositories, MEMBER, ("releases:read",))
    listed = answer(tool(client, secret, "list_releases", {"team_id": "ABC"}))
    [release] = _releases(repositories)
    found = answer(tool(client, secret, "get_release", {"team_id": "ABC", "release_id": release.release_id}))

    assert [row["release_id"] for row in listed["releases"]] == [release.release_id]
    assert listed["releases"][0]["source"] == "github_deployment"
    assert found["release_id"] == release.release_id


def _link(issue: Any, number: int, magic_word: str | None, state: str = "merged") -> IssueLink:
    """One pull request link of `issue` in the installed repository, closing it when `magic_word` is set."""
    link_id = f"PR_{number}#{issue.issue_id}"
    return IssueLink(
        workspace_id=WORKSPACE,
        github_key=link_key(link_id),
        ws_issue=f"{WORKSPACE}#{issue.issue_id}",
        link_id=link_id,
        issue_id=issue.issue_id,
        issue_key=f"ABC-{issue.number}",
        repository_full_name=REPOSITORY_FULL_NAME,
        repository_id=REPOSITORY_ID,
        pr_number=number,
        pr_state=state,
        magic_word=magic_word,
        pr_updated_ms=1,
    )


def test_a_release_moves_only_the_issues_a_pull_request_closes(
    repositories: Any, installed: str, github: FakeGitHub
) -> None:
    """An issue its merged pull request only references stays put; the one it fixes is finished."""
    _pin(repositories)
    done = _publishing_production(repositories)
    fixed = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS1", "ABC", 1)
    referenced = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS3", "ABC", 2)
    repositories.github.put_link(_link(fixed, 7, "fixes"))
    repositories.github.put_link(_link(referenced, 8, None))
    github.messages = {THIRD: "Merge pull request #230 from acme/promote/2026-10-07-b\n\nABC-1 ABC-2"}
    github.merges = {THIRD: PROMOTION}

    _consume(repositories, _delivery(THIRD))

    [release] = _releases(repositories)
    assert release.issue_ids == [fixed.issue_id, referenced.issue_id]
    assert release.referenced_issue_ids == [referenced.issue_id]
    assert repositories.issues.get(WORKSPACE, fixed.issue_id).status_id == done.status_id
    assert repositories.issues.get(WORKSPACE, referenced.issue_id).status_id == referenced.status_id


def test_a_promotion_rereads_which_issues_its_release_closes(
    repositories: Any, installed: str, github: FakeGitHub
) -> None:
    """A release staged before its links were read still leaves a referenced issue alone on promotion."""
    done = next(row for row in repositories.team_config.list_statuses(WORKSPACE, TEAM) if row.category == "completed")
    repositories.releases.put_pipeline(
        ReleasePipeline(
            workspace_id=WORKSPACE,
            planning_key=pipeline_key(TEAM),
            team_id=TEAM,
            stages=[
                PipelineStage(stage_id="staging", name="Staging", github_environments=["staging"]),
                PipelineStage(
                    stage_id="production",
                    name="Production",
                    github_environments=["production"],
                    status_id=done.status_id,
                ),
            ],
        )
    )
    referenced = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS1", "ABC", 1)
    github.messages = {FIRST: "Refs ABC-1"}

    handle_deployment_status(repositories, WORKSPACE, _delivery(FIRST, "staging"))
    repositories.github.put_link(_link(referenced, 9, None))
    handle_deployment_status(repositories, WORKSPACE, _delivery(FIRST, "production"))

    [release] = _releases(repositories)
    assert [stage.stage_id for stage in release.stages] == ["staging", "production"]
    assert release.referenced_issue_ids == [referenced.issue_id]
    assert repositories.issues.get(WORKSPACE, referenced.issue_id).status_id == referenced.status_id


BEFORE = "0" * 40


def test_a_promotion_includes_the_staging_releases_it_carried(
    client: Any, repositories: Any, installed: str, github: FakeGitHub
) -> None:
    """Several staging releases one promotion deploys are included in it, still move, and list only on it."""
    from tests.domains.helpers import MEMBER
    from tests.domains.integrations.test_mcp import tool
    from tests.domains.integrations.test_mcp_tools import answer, mint_for

    _pin(repositories)
    done = next(row for row in repositories.team_config.list_statuses(WORKSPACE, TEAM) if row.category == "completed")
    repositories.releases.put_pipeline(
        ReleasePipeline(
            workspace_id=WORKSPACE,
            planning_key=pipeline_key(TEAM),
            team_id=TEAM,
            stages=[
                PipelineStage(stage_id="staging", name="Staging", github_environments=["staging"]),
                PipelineStage(
                    stage_id="production",
                    name="Production",
                    github_environments=["production"],
                    status_id=done.status_id,
                ),
            ],
        )
    )
    first = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS1", "ABC", 1)
    second = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS3", "ABC", 2)
    github.messages = {
        FIRST: "ABC-1: Fix login (#228)",
        SECOND: "ABC-2: Add export (#229)",
        THIRD: "Merge pull request #230 from acme/promote/2026-10-07-b",
    }
    github.merges = {
        FIRST: PullRef(number=228, title="ABC-1: Fix login", head_ref="abc-1-fix-login", url=None),
        SECOND: PullRef(number=229, title="ABC-2: Add export", head_ref="abc-2-add-export", url=None),
        THIRD: PROMOTION,
    }

    handle_deployment_status(repositories, WORKSPACE, _delivery(FIRST, "staging"))
    handle_deployment_status(repositories, WORKSPACE, _delivery(SECOND, "staging"))
    github.previous = BEFORE
    handle_deployment_status(repositories, WORKSPACE, _delivery(THIRD, "production"))

    rows = _releases(repositories)
    [promotion] = [row for row in rows if row.name == "2026-10-07-b"]
    carried = [row for row in rows if row.release_id != promotion.release_id]
    assert set(promotion.issue_ids) == {first.issue_id, second.issue_id}
    assert len(carried) == 2
    assert sorted(promotion.included_release_ids) == sorted(row.release_id for row in carried)
    for row in carried:
        assert row.included_in == promotion.release_id
        assert [stage.stage_id for stage in row.stages] == ["staging", "production"]
    for issue in (first, second):
        assert repositories.issues.get(WORKSPACE, issue.issue_id).status_id == done.status_id

    secret = mint_for(repositories, MEMBER, ("releases:read",))
    listed = answer(tool(client, secret, "list_releases", {"team_id": "ABC"}))
    everything = answer(tool(client, secret, "list_releases", {"team_id": "ABC", "show_included": True}))
    found = answer(tool(client, secret, "get_release", {"team_id": "ABC", "release_id": promotion.release_id}))
    child = answer(tool(client, secret, "get_release", {"team_id": "ABC", "release_id": carried[0].release_id}))

    assert [row["release_id"] for row in listed["releases"]] == [promotion.release_id]
    assert listed["releases"][0]["included_count"] == 2
    assert len(everything["releases"]) == 3
    assert {row["included_in"] for row in everything["releases"] if row["release_id"] != promotion.release_id} == {
        promotion.release_id
    }
    assert {row["release_id"] for row in found["included_releases"]} == {row.release_id for row in carried}
    assert {row["pr_number"] for row in found["included_releases"]} == {228, 229}
    assert child["included_in_release"]["release_id"] == promotion.release_id


def test_a_staging_deploy_of_a_promoted_commit_includes_nothing(
    repositories: Any, installed: str, github: FakeGitHub
) -> None:
    """A release that first landed on a later stage is never included in one that landed earlier."""
    _pin(repositories)
    _staging_then_production(repositories)
    github.messages = {FIRST: "Merge pull request #230", SECOND: "ABC-2: Add export (#229)"}
    github.merges = {
        FIRST: PROMOTION,
        SECOND: PullRef(number=229, title="Add export", head_ref="abc-2-add-export", url=None),
    }

    handle_deployment_status(repositories, WORKSPACE, _delivery(FIRST, "production"))
    github.previous = BEFORE
    handle_deployment_status(repositories, WORKSPACE, _delivery(SECOND, "staging"))

    for row in _releases(repositories):
        assert row.included_in is None
        assert row.included_release_ids == []


FOURTH = "4" * 40

SECOND_PROMOTION = PullRef(number=231, title="Promote staging to main", head_ref="promote/2026-10-07-c", url=None)


def _at_stage(repositories: Any, issue: Any, stage_id: str) -> list[Any]:
    """The releases of the home team that carry an issue and reached a stage."""
    pairs = repositories.releases.list_for_issue(WORKSPACE, issue.issue_id)
    rows = repositories.releases.get_many(WORKSPACE, pairs)
    return [row for row in rows if any(entry.stage_id == stage_id for entry in row.stages)]


def test_consecutive_staging_deploys_release_only_their_own_issues_around_an_end_to_end_job(
    repositories: Any, installed: str, github: FakeGitHub
) -> None:
    """Two staging deploys each release only their own issues, and each promotion carries what it ships.

    Between them an end-to-end job reports a staging deployment of the promoted
    commit, which moves nothing, so the second staging deploy reads only its own range.
    """
    _pin(repositories)
    _staging_then_production(repositories)
    first = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS1", "ABC", 1)
    second = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS3", "ABC", 2)
    github.messages = {
        FIRST: "ABC-1: Fix login (#228)",
        THIRD: "Merge pull request #230 from acme/promote/2026-10-07-b",
        SECOND: "ABC-2: Add export (#229)",
        FOURTH: "Merge pull request #231 from acme/promote/2026-10-07-c",
    }
    github.merges = {
        FIRST: PullRef(number=228, title="ABC-1: Fix login", head_ref="abc-1-fix-login", url=None),
        SECOND: PullRef(number=229, title="ABC-2: Add export", head_ref="abc-2-add-export", url=None),
        THIRD: PROMOTION,
        FOURTH: SECOND_PROMOTION,
    }
    github.ranges = {
        (BEFORE, THIRD): [FIRST, THIRD],
        (FIRST, SECOND): [SECOND],
        (THIRD, FOURTH): [SECOND, FOURTH],
    }
    github.statuses = {(FIRST, SECOND): "ahead", (FIRST, THIRD): "ahead"}

    handle_deployment_status(repositories, WORKSPACE, _delivery(FIRST, "staging", ref="staging"))
    github.previous = BEFORE
    handle_deployment_status(repositories, WORKSPACE, _delivery(THIRD, "production", ref="main"))
    handle_deployment_status(repositories, WORKSPACE, _delivery(THIRD, "staging", ref="main"))
    handle_deployment_status(repositories, WORKSPACE, _delivery(SECOND, "staging", ref="staging"))
    handle_deployment_status(repositories, WORKSPACE, _delivery(FOURTH, "production", ref="main"))

    assert repositories.releases.get_head(WORKSPACE, TEAM, REPOSITORY_ID, "staging") == SECOND
    assert (THIRD, SECOND) not in github.compares
    rows = {row.sha: row for row in _releases(repositories)}
    assert rows[FIRST].issue_ids == [first.issue_id]
    assert rows[SECOND].issue_ids == [second.issue_id]
    assert [entry.stage_id for entry in rows[THIRD].stages] == ["production"]
    assert rows[THIRD].issue_ids == [first.issue_id]
    assert rows[FOURTH].name == "2026-10-07-c"
    assert rows[FOURTH].issue_ids == [second.issue_id]
    assert rows[FOURTH].included_release_ids == [rows[SECOND].release_id]
    for issue in (first, second):
        assert len(_at_stage(repositories, issue, "staging")) == 1


def test_a_diverged_deployment_from_another_ref_keeps_the_stage_head(
    repositories: Any, installed: str, github: FakeGitHub
) -> None:
    """A commit from another branch that the stage's head does not lead to records nothing, as does a step back."""
    _pin(repositories)
    _staging_then_production(repositories)
    seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS1", "ABC", 1)
    github.messages = {FIRST: "ABC-1: Fix login (#228)", SECOND: "Bump", THIRD: "Older"}
    github.statuses = {(FIRST, SECOND): "diverged", (FIRST, THIRD): "behind"}

    handle_deployment_status(repositories, WORKSPACE, _delivery(FIRST, "staging", ref="staging"))
    handle_deployment_status(repositories, WORKSPACE, _delivery(SECOND, "staging", ref="main"))
    handle_deployment_status(repositories, WORKSPACE, _delivery(THIRD, "staging", ref="staging"))

    assert repositories.releases.get_head(WORKSPACE, TEAM, REPOSITORY_ID, "staging") == FIRST
    assert repositories.releases.get_head_ref(WORKSPACE, TEAM, REPOSITORY_ID, "staging") == "staging"
    assert [row.sha for row in _releases(repositories)] == [FIRST]
    assert github.compares == []


def _numbered(sha: str, deployment_id: int) -> dict[str, Any]:
    """A staging delivery that carries the id GitHub gave its deployment."""
    delivery = _delivery(sha, "staging", ref="staging")
    delivery["deployment"]["id"] = deployment_id
    return delivery


@pytest.fixture(params=[GitHubForbidden, GitHubNotFound])
def unreadable_compares(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch, github: FakeGitHub
) -> FakeGitHub:
    """GitHub refusing to say how any two commits stand, as a 403 and as a 404."""
    refusal: type[GitHubError] = request.param

    def refused(token: str, repository_id: Any, base: str, head: str) -> str:
        """Refuse the compare."""
        raise refusal("unreadable")

    monkeypatch.setattr(real_github_deployments, "compare_status", refused)
    github.messages = {FIRST: "Older", SECOND: "Newer", THIRD: "Newest"}
    return github


def test_an_older_deployment_replayed_while_compares_are_unreadable_keeps_the_stage_head(
    repositories: Any, installed: str, unreadable_compares: FakeGitHub
) -> None:
    """A late replay of a deployment never recorded neither releases it nor moves the stage back."""
    _pin(repositories)
    _staging_then_production(repositories)

    handle_deployment_status(repositories, WORKSPACE, _numbered(SECOND, 20))
    handle_deployment_status(repositories, WORKSPACE, _numbered(FIRST, 10))

    assert repositories.releases.get_head(WORKSPACE, TEAM, REPOSITORY_ID, "staging") == SECOND
    assert [row.sha for row in _releases(repositories)] == [SECOND]


def test_a_newer_deployment_moves_the_stage_while_compares_are_unreadable(
    repositories: Any, installed: str, unreadable_compares: FakeGitHub
) -> None:
    """A stage whose head GitHub no longer shows still takes the next deployment."""
    _pin(repositories)
    _staging_then_production(repositories)

    handle_deployment_status(repositories, WORKSPACE, _numbered(SECOND, 20))
    handle_deployment_status(repositories, WORKSPACE, _numbered(THIRD, 30))

    assert repositories.releases.get_head(WORKSPACE, TEAM, REPOSITORY_ID, "staging") == THIRD
    assert repositories.releases.get_head_deployment_id(WORKSPACE, TEAM, REPOSITORY_ID, "staging") == 30


def test_a_head_stored_without_its_deployment_moves_while_compares_are_unreadable(
    repositories: Any, installed: str, unreadable_compares: FakeGitHub
) -> None:
    """A head recorded before deployment ids were kept takes the next deployment and learns its id."""
    _pin(repositories)
    _staging_then_production(repositories)
    repositories.releases.set_head(WORKSPACE, TEAM, REPOSITORY_ID, "staging", SECOND, ref="staging")

    handle_deployment_status(repositories, WORKSPACE, _numbered(THIRD, 30))

    assert repositories.releases.get_head(WORKSPACE, TEAM, REPOSITORY_ID, "staging") == THIRD
    assert repositories.releases.get_head_deployment_id(WORKSPACE, TEAM, REPOSITORY_ID, "staging") == 30


def test_a_backfill_keeps_the_deployment_its_head_came_from(
    repositories: Any, installed: str, unreadable_compares: FakeGitHub
) -> None:
    """A head a backfill sets is not moved back by an older deployment's late replay."""
    _pin(repositories)
    _staging_then_production(repositories)
    unreadable_compares.deployments = [DeploymentRef(20, SECOND, _at(2), "staging")]
    backfill(repositories, WORKSPACE, TEAM, ReleaseBackfill(environment="staging"))

    handle_deployment_status(repositories, WORKSPACE, _numbered(FIRST, 10))

    assert repositories.releases.get_head(WORKSPACE, TEAM, REPOSITORY_ID, "staging") == SECOND


def test_a_head_stored_without_its_ref_recovers_on_a_diverged_deploy(
    repositories: Any, installed: str, github: FakeGitHub
) -> None:
    """A head an earlier deployment misplaced, stored with no ref, takes the next diverged deploy.

    An issue that deploy names again, which another staging release already
    carried, is not released at staging a second time.
    """
    _pin(repositories)
    _staging_then_production(repositories)
    first = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS1", "ABC", 1)
    second = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS3", "ABC", 2)
    github.messages = {FIRST: "ABC-1: Fix login (#228)", THIRD: "Promote", SECOND: "ABC-1 ABC-2: Add export (#229)"}
    github.merges = {SECOND: PullRef(number=229, title="Add export", head_ref="abc-2-add-export", url=None)}
    github.statuses = {(THIRD, SECOND): "diverged"}
    github.ranges = {(THIRD, SECOND): [SECOND]}

    handle_deployment_status(repositories, WORKSPACE, _delivery(FIRST, "staging", ref="staging"))
    repositories.releases.set_head(WORKSPACE, TEAM, REPOSITORY_ID, "staging", THIRD)
    handle_deployment_status(repositories, WORKSPACE, _delivery(SECOND, "staging", ref="staging"))

    rows = {row.sha: row for row in _releases(repositories)}
    assert rows[SECOND].issue_ids == [second.issue_id]
    assert [row.release_id for row in _at_stage(repositories, first, "staging")] == [rows[FIRST].release_id]
    assert repositories.releases.get_head(WORKSPACE, TEAM, REPOSITORY_ID, "staging") == SECOND
    assert repositories.releases.get_head_ref(WORKSPACE, TEAM, REPOSITORY_ID, "staging") == "staging"


def test_a_backfill_starts_each_range_at_the_same_ref(repositories: Any, installed: str, github: FakeGitHub) -> None:
    """A backfilled deployment's range starts at the next older one from its own ref, past another ref's."""
    _pin(repositories)
    _staging_then_production(repositories)
    github.messages = {FIRST: "ABC-1", THIRD: "Promote", SECOND: "ABC-2"}
    github.deployments = [
        DeploymentRef(deployment_id=30, sha=SECOND, created_at=_at(7), ref="staging"),
        DeploymentRef(deployment_id=20, sha=THIRD, created_at=_at(5), ref="main"),
        DeploymentRef(deployment_id=10, sha=FIRST, created_at=_at(3), ref="staging"),
    ]

    backfill(repositories, WORKSPACE, TEAM, ReleaseBackfill(environment="staging", limit=2))

    assert github.compares[0] == (FIRST, SECOND)


def test_a_deployment_leaves_an_issue_a_commit_body_only_mentions(
    repositories: Any, installed: str, github: FakeGitHub
) -> None:
    """A key named in a commit's subject ships and moves, and one its body mentions in prose stays out."""
    _pin(repositories)
    done = _publishing_production(repositories)
    shipped = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS1", "ABC", 1)
    mentioned = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS3", "ABC", 2)
    github.messages = {FIRST: "ABC-1: Cap entries at 120 (#12)\n\nThe API lowered the cap in ABC-2 so it fits."}

    _consume(repositories, _delivery(FIRST))

    [release] = _releases(repositories)
    assert release.issue_ids == [shipped.issue_id]
    assert repositories.issues.get(WORKSPACE, shipped.issue_id).status_id == done.status_id
    assert repositories.issues.get(WORKSPACE, mentioned.issue_id).status_id == mentioned.status_id


def test_a_deployment_still_ships_a_key_a_commit_body_fixes(
    repositories: Any, installed: str, github: FakeGitHub
) -> None:
    """A closing word in a commit body is not a bare mention, so its issue ships and moves."""
    _pin(repositories)
    done = _publishing_production(repositories)
    issue = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS1", "ABC", 1)
    github.messages = {FIRST: "Tidy the cap\n\nFixes ABC-1"}

    _consume(repositories, _delivery(FIRST))

    [release] = _releases(repositories)
    assert release.issue_ids == [issue.issue_id]
    assert repositories.issues.get(WORKSPACE, issue.issue_id).status_id == done.status_id


def test_a_body_mention_still_reads_the_pull_request_title(
    repositories: Any, installed: str, github: FakeGitHub
) -> None:
    """A squash commit whose body only mentions a key is still read through its pull request's title and branch."""
    issue = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS1", "ABC", 1)
    seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS3", "ABC", 2)
    github.messages = {FIRST: "Fix login (#12)\n\nThe session cap came from ABC-2."}
    github.pulls = {12: PullRef(number=12, title="Fix login", head_ref="abc-1-fix-login", url=None)}

    handle_deployment_status(repositories, WORKSPACE, _delivery(FIRST))

    [release] = _releases(repositories)
    assert release.issue_ids == [issue.issue_id]


@dataclass
class FakeRun:
    """What GitHub answers about a commit's deployments, the jobs behind them and their check suites."""

    deployments: list[tuple[int, str | None, int | str | None]] = field(default_factory=list)
    jobs: dict[int, tuple[str, int]] = field(default_factory=dict)
    suites: dict[int, tuple[str, str | None]] = field(default_factory=dict)
    forbidden: bool = False


@pytest.fixture
def run(monkeypatch: pytest.MonkeyPatch, github: FakeGitHub) -> FakeRun:
    """Judge deploys with the real verdict, over stood-in GitHub answers."""
    state = FakeRun()

    def answer(method: str, path: str, *, token: str, client: Any = None) -> Any:
        """Answer one deployment, check run or check suite read."""
        if state.forbidden and "check-" in path:
            raise real_github_issues.GitHubForbidden("GET answered 403")
        if match := re.search(r"/deployments/(\d+)/statuses", path):
            row = next(row for row in state.deployments if row[0] == int(match.group(1)))
            if row[1] is None:
                return []
            job = f"https://github.com/acme/app/actions/runs/9/job/{row[2]}" if row[2] else "https://cd.example.test/1"
            return [{"state": row[1], "log_url": job, "target_url": job}]
        if "/deployments?" in path:
            return [{"id": row[0]} for row in state.deployments]
        if match := re.search(r"/check-runs/(\d+)", path):
            if int(match.group(1)) not in state.jobs:
                raise real_github_issues.GitHubNotFound("GET answered 404")
            name, suite_id = state.jobs[int(match.group(1))]
            return {"name": name, "check_suite": {"id": suite_id}}
        if match := re.search(r"/check-suites/(\d+)", path):
            status, conclusion = state.suites[int(match.group(1))]
            return {"status": status, "conclusion": conclusion}
        raise AssertionError(f"unexpected read {path}")

    monkeypatch.setattr(real_github_deployments, "deploy_verdict", REAL_DEPLOY_VERDICT)
    monkeypatch.setattr(real_github_deployments, "_request", answer)
    return state


@pytest.fixture
def rechecks(monkeypatch: pytest.MonkeyPatch, github_env: None) -> list[dict[str, Any]]:
    """Every recheck queued, with its delay."""
    sent: list[dict[str, Any]] = []

    def record(queue_url: str, envelope: Any, **options: Any) -> str:
        """Capture one recheck."""
        sent.append({"payload": envelope.payload, "delay": options.get("delay_seconds")})
        return "test-message-id"

    monkeypatch.setattr("webbpulse.events.enqueue", record)
    return sent


def _early_job_succeeded(run: FakeRun) -> None:
    """A deploy run whose first job has succeeded, with its later jobs yet to open deployments."""
    run.deployments = [(100, "success", 1000)]
    run.jobs = {1000: ("deploy / Resolve", 7)}
    run.suites = {7: ("in_progress", None)}


def _later_job_ended(run: FakeRun, conclusion: str) -> None:
    """The same deploy run, finished, its later job having opened a deployment and ended."""
    state = "success" if conclusion == "success" else "failure"
    run.deployments = [(101, state, 1001), (100, "success", 1000)]
    run.jobs = {1000: ("deploy / Resolve", 7), 1001: ("deploy / Push", 7)}
    run.suites = {7: ("completed", conclusion)}


def _held_issue(repositories: Any, github: FakeGitHub) -> tuple[Any, Any]:
    """Give the team a Production stage that moves and publishes and an issue a promotion ships; answer both."""
    _pin(repositories)
    done = _publishing_production(repositories)
    issue = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS1", "ABC", 1)
    github.messages = {THIRD: "Merge pull request #230 from acme/promote/2026-10-07-b\n\nABC-1"}
    github.merges = {THIRD: PROMOTION}
    return issue, done


@pytest.mark.parametrize("digits", ["1" * 20, "1" * 4301])
def test_a_lone_oversized_job_id_holds_the_release_until_the_last_recheck(
    repositories: Any,
    installed: str,
    github: FakeGitHub,
    run: FakeRun,
    rechecks: list[dict[str, Any]],
    digits: str,
) -> None:
    """A job id too long to be one is not a deploy from elsewhere: it is held, and never released."""
    _held_issue(repositories, github)
    run.deployments = [(100, "success", digits)]

    handle_deployment_status(repositories, WORKSPACE, _delivery(THIRD))

    assert _releases(repositories) == []
    assert len(rechecks) == 1

    last = {**rechecks[0]["payload"]["body"], "attempt": RECHECK_ATTEMPTS_MAX}
    handle_deployment_recheck(repositories, WORKSPACE, last)

    assert _releases(repositories) == []
    assert len(rechecks) == 1


@pytest.mark.parametrize("digits", ["1" * 20, "1" * 4301])
def test_an_oversized_job_id_beside_a_finished_job_holds_the_release(
    repositories: Any,
    installed: str,
    github: FakeGitHub,
    run: FakeRun,
    rechecks: list[dict[str, Any]],
    digits: str,
) -> None:
    """Another job's passing run does not vouch for the one that cannot be read."""
    _held_issue(repositories, github)
    run.deployments = [(101, "success", digits), (100, "success", 1000)]
    run.jobs = {1000: ("deploy / Resolve", 7)}
    run.suites = {7: ("completed", "success")}

    handle_deployment_status(repositories, WORKSPACE, _delivery(THIRD))

    assert _releases(repositories) == []
    assert len(rechecks) == 1


def test_a_job_id_of_nineteen_digits_is_still_read(
    repositories: Any, installed: str, github: FakeGitHub, run: FakeRun, rechecks: list[dict[str, Any]]
) -> None:
    """The largest 64-bit job id names its job, whose unfinished run holds the release."""
    _held_issue(repositories, github)
    job_id = 2**63 - 1
    run.deployments = [(100, "success", job_id)]
    run.jobs = {job_id: ("deploy / Resolve", 7)}
    run.suites = {7: ("in_progress", None)}

    handle_deployment_status(repositories, WORKSPACE, _delivery(THIRD))

    assert _releases(repositories) == []
    assert len(rechecks) == 1


def test_an_early_job_succeeding_holds_the_stage_until_the_run_finishes(
    repositories: Any, installed: str, github: FakeGitHub, run: FakeRun, rechecks: list[dict[str, Any]]
) -> None:
    """The first job's success records nothing, moves nothing, leaves the head alone, and queues one recheck."""
    issue, done = _held_issue(repositories, github)
    _early_job_succeeded(run)

    handle_deployment_status(repositories, WORKSPACE, _delivery(THIRD))

    assert _releases(repositories) == []
    assert repositories.issues.get(WORKSPACE, issue.issue_id).status_id != done.status_id
    assert github.published == []
    assert repositories.releases.get_head(WORKSPACE, TEAM, REPOSITORY_ID, "production") is None
    [recheck] = rechecks
    assert recheck["delay"] == 30
    assert recheck["payload"]["event"] == "standupless.recheck_deployment"
    assert recheck["payload"]["body"]["attempt"] == 1


def test_an_early_job_succeeding_and_a_later_deploy_job_failing_leaves_issues_unmoved(
    repositories: Any, installed: str, github: FakeGitHub, run: FakeRun, rechecks: list[dict[str, Any]]
) -> None:
    """A deploy whose later job fails never records a release, moves its issues or publishes, and its hold ends."""
    issue, done = _held_issue(repositories, github)
    _early_job_succeeded(run)
    handle_deployment_status(repositories, WORKSPACE, _delivery(THIRD))
    _later_job_ended(run, "failure")

    handle_deployment_recheck(repositories, WORKSPACE, rechecks[0]["payload"]["body"])

    assert _releases(repositories) == []
    assert repositories.issues.get(WORKSPACE, issue.issue_id).status_id != done.status_id
    assert github.published == []
    assert repositories.releases.get_head(WORKSPACE, TEAM, REPOSITORY_ID, "production") is None
    assert len(rechecks) == 1
    assert not repositories.idempotency.held(WORKSPACE, HOLD_SCOPE, f"{REPOSITORY_ID}:{THIRD}:production")


def test_a_held_deployment_records_through_the_consumer_once_the_run_passes(
    repositories: Any, installed: str, github: FakeGitHub, run: FakeRun, rechecks: list[dict[str, Any]]
) -> None:
    """Under the consumer's own grant, the recheck after a passing run records, moves, publishes and ends the hold."""
    issue, done = _held_issue(repositories, github)
    _early_job_succeeded(run)
    _consume(repositories, _delivery(THIRD))
    _later_job_ended(run, "success")

    from app.domains.integrations.consumers import events
    from tests.domains.integrations.conftest import sqs_record

    events.handle_record(repositories, sqs_record(rechecks[0]["payload"]))

    [release] = _releases(repositories)
    assert release.issue_ids == [issue.issue_id]
    assert repositories.issues.get(WORKSPACE, issue.issue_id).status_id == done.status_id
    assert [call["tag"] for call in github.published] == ["2026-10-07-b"]
    assert repositories.releases.get_head(WORKSPACE, TEAM, REPOSITORY_ID, "production") == THIRD
    assert not repositories.idempotency.held(WORKSPACE, HOLD_SCOPE, f"{REPOSITORY_ID}:{THIRD}:production")


def test_every_job_of_a_running_deploy_shares_one_chain_of_rechecks(
    repositories: Any, installed: str, github: FakeGitHub, run: FakeRun, rechecks: list[dict[str, Any]]
) -> None:
    """More jobs succeeding queue nothing more, and a recheck of a running deploy waits longer and queues the next."""
    _held_issue(repositories, github)
    _early_job_succeeded(run)

    handle_deployment_status(repositories, WORKSPACE, _delivery(THIRD))
    handle_deployment_status(repositories, WORKSPACE, _delivery(THIRD))
    assert len(rechecks) == 1

    handle_deployment_recheck(repositories, WORKSPACE, rechecks[0]["payload"]["body"])
    assert [row["delay"] for row in rechecks] == [30, 60]
    assert rechecks[1]["payload"]["body"]["attempt"] == 2
    assert _releases(repositories) == []


def test_a_hold_gives_up_after_its_last_recheck_and_a_later_success_holds_afresh(
    repositories: Any, installed: str, github: FakeGitHub, run: FakeRun, rechecks: list[dict[str, Any]]
) -> None:
    """A run still going after the last recheck records nothing and ends the hold, so the next success starts one."""
    _held_issue(repositories, github)
    _early_job_succeeded(run)
    handle_deployment_status(repositories, WORKSPACE, _delivery(THIRD))
    body = {**rechecks[0]["payload"]["body"], "attempt": RECHECK_ATTEMPTS_MAX}

    handle_deployment_recheck(repositories, WORKSPACE, body)

    assert len(rechecks) == 1
    assert _releases(repositories) == []
    handle_deployment_status(repositories, WORKSPACE, _delivery(THIRD))
    assert len(rechecks) == 2


def test_a_long_hold_waits_no_longer_than_sqs_allows(
    repositories: Any, installed: str, github: FakeGitHub, run: FakeRun, rechecks: list[dict[str, Any]]
) -> None:
    """The delay stops growing at the longest one a message can carry."""
    _held_issue(repositories, github)
    _early_job_succeeded(run)
    handle_deployment_status(repositories, WORKSPACE, _delivery(THIRD))

    handle_deployment_recheck(
        repositories, WORKSPACE, {**rechecks[0]["payload"]["body"], "attempt": RECHECK_ATTEMPTS_MAX - 1}
    )

    assert rechecks[-1]["delay"] == RECHECK_DELAY_MAX_SECONDS


def test_a_failed_enqueue_frees_the_hold_so_the_retry_can_take_it(
    repositories: Any,
    installed: str,
    github: FakeGitHub,
    run: FakeRun,
    monkeypatch: pytest.MonkeyPatch,
    github_env: None,
) -> None:
    """A recheck that cannot be queued raises for the queue's retry, leaving no claim behind to swallow it."""
    _held_issue(repositories, github)
    _early_job_succeeded(run)

    def refuse(queue_url: str, envelope: Any, **options: Any) -> str:
        """Fail like an unreachable queue."""
        raise RuntimeError("queue unavailable")

    monkeypatch.setattr("webbpulse.events.enqueue", refuse)

    with pytest.raises(RuntimeError):
        handle_deployment_status(repositories, WORKSPACE, _delivery(THIRD))

    assert not repositories.idempotency.held(WORKSPACE, HOLD_SCOPE, f"{REPOSITORY_ID}:{THIRD}:production")


def test_a_re_run_that_passes_records_the_release_a_failed_attempt_did_not(
    repositories: Any, installed: str, github: FakeGitHub, run: FakeRun, rechecks: list[dict[str, Any]]
) -> None:
    """A re-run keeps its check suite, whose conclusion follows the latest attempt, so its success records."""
    issue, done = _held_issue(repositories, github)
    _later_job_ended(run, "failure")
    handle_deployment_status(repositories, WORKSPACE, _delivery(THIRD))
    assert _releases(repositories) == []

    run.deployments = [(102, "success", 1002), *run.deployments]
    run.jobs[1002] = ("deploy / Push", 7)
    run.suites[7] = ("completed", "success")
    handle_deployment_status(repositories, WORKSPACE, _delivery(THIRD))

    assert [row.issue_ids for row in _releases(repositories)] == [[issue.issue_id]]
    assert repositories.issues.get(WORKSPACE, issue.issue_id).status_id == done.status_id


def test_a_newer_run_of_the_same_jobs_forgives_a_failed_run(
    repositories: Any, installed: str, github: FakeGitHub, run: FakeRun, rechecks: list[dict[str, Any]]
) -> None:
    """The same deploy dispatched again, passing in its own check suite, records."""
    _held_issue(repositories, github)
    run.deployments = [(201, "success", 2001), (200, "success", 2000), (101, "failure", 1001), (100, "success", 1000)]
    run.jobs = {
        1000: ("deploy / Resolve", 7),
        1001: ("deploy / Push", 7),
        2000: ("deploy / Resolve", 8),
        2001: ("deploy / Push", 8),
    }
    run.suites = {7: ("completed", "failure"), 8: ("completed", "success")}

    handle_deployment_status(repositories, WORKSPACE, _delivery(THIRD))

    assert len(_releases(repositories)) == 1


def test_a_newer_run_of_other_jobs_does_not_forgive_a_failed_run(
    repositories: Any, installed: str, github: FakeGitHub, run: FakeRun, rechecks: list[dict[str, Any]]
) -> None:
    """A later end-to-end run passing is not the failed deploy done again, so nothing records."""
    _held_issue(repositories, github)
    run.deployments = [(200, "success", 2000), (101, "failure", 1001), (100, "success", 1000)]
    run.jobs = {1000: ("deploy / Resolve", 7), 1001: ("deploy / Push", 7), 2000: ("e2e / Smoke", 8)}
    run.suites = {7: ("completed", "failure"), 8: ("completed", "success")}

    handle_deployment_status(repositories, WORKSPACE, _delivery(THIRD))

    assert _releases(repositories) == []


def test_a_job_with_no_check_run_yet_holds(
    repositories: Any, installed: str, github: FakeGitHub, run: FakeRun, rechecks: list[dict[str, Any]]
) -> None:
    """A deployment whose job GitHub does not show yet counts as still starting, never as unjudgeable."""
    _held_issue(repositories, github)
    run.deployments = [(100, "success", 1000)]

    handle_deployment_status(repositories, WORKSPACE, _delivery(THIRD))

    assert _releases(repositories) == []
    assert len(rechecks) == 1


@pytest.mark.parametrize(
    ("deployments", "recorded", "queued"),
    [
        ([(100, "success", None)], 1, 0),
        ([(101, "success", None), (100, "failure", None)], 1, 0),
        ([(101, "failure", None), (100, "success", None)], 0, 0),
        ([(101, "in_progress", None), (100, "success", None)], 0, 1),
        ([(101, None, None), (100, "success", None)], 0, 1),
        ([], 0, 1),
    ],
)
def test_a_deployment_with_no_actions_job_is_judged_by_its_statuses(
    repositories: Any,
    installed: str,
    github: FakeGitHub,
    run: FakeRun,
    rechecks: list[dict[str, Any]],
    deployments: list[tuple[int, str | None, int | None]],
    recorded: int,
    queued: int,
) -> None:
    """Outside Actions there is no run to read: anything unfinished holds, and then the newest deployment decides."""
    _held_issue(repositories, github)
    run.deployments = deployments

    handle_deployment_status(repositories, WORKSPACE, _delivery(THIRD))

    assert len(_releases(repositories)) == recorded
    assert len(rechecks) == queued


def test_an_app_that_cannot_read_checks_records_as_before(
    repositories: Any, installed: str, github: FakeGitHub, run: FakeRun, rechecks: list[dict[str, Any]]
) -> None:
    """A deploy GitHub will not let the App judge records on the success, so releases do not stop."""
    _held_issue(repositories, github)
    _early_job_succeeded(run)
    run.forbidden = True

    handle_deployment_status(repositories, WORKSPACE, _delivery(THIRD))

    assert len(_releases(repositories)) == 1
    assert rechecks == []


def test_a_deployment_already_at_its_stage_reads_no_verdict(
    repositories: Any, installed: str, github: FakeGitHub
) -> None:
    """Later jobs of a recorded deploy, such as an end-to-end run's, stop at the head without judging anything."""
    _held_issue(repositories, github)

    handle_deployment_status(repositories, WORKSPACE, _delivery(THIRD))
    handle_deployment_status(repositories, WORKSPACE, _delivery(THIRD))

    assert github.verdict_reads == 1
