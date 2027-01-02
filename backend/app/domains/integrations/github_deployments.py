"""The GitHub reads and writes the release source makes: deployments, pull requests and Releases.

Kept apart from `github_issues`, which the issue sync shares, and built on its
request helper, so these calls address repositories by id, refuse redirects and
raise the same `GitHubError` subclasses. Every read is capped, because a
deployment is recorded inside one queue message.

Reading deployments and their statuses needs the App's Deployments read
permission, reading a commit's pull requests needs Pull requests read, reading
a deploy's check runs and check suites needs Checks read, reading tags and
Releases needs Contents read, and publishing a Release needs Contents write.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping
from urllib.parse import quote

import httpx
from webbpulse.integrations.github import GitHubError, GitHubNotFound

from app.common.bounded_digits import ID_DIGITS, bounded_int
from app.domains.integrations.github_issues import _identifier, _is_sha, _object, _request, repository_path

DEPLOYMENT_PAGE_SIZE = 30

DEPLOYMENTS_SCANNED = 60
"""How many deployments one read looks through for successful ones, newest first."""

STATUS_PAGE_SIZE = 20

SUCCESS = "success"

RELEASE_BRANCH_PREFIXES = ("promote/", "promotion/", "release/", "releases/")

NAME_MAX = 120

TAG_MAX = 100

_TAG_UNSAFE = re.compile(r"[^A-Za-z0-9._/-]+")

_SEMVER = re.compile(r"^v?\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$")

_TAG_REF = "refs/tags/"


@dataclass(frozen=True)
class PullRef:
    """One pull request as the release source reads it: its number, title, branch and link."""

    number: int
    title: str
    head_ref: str
    url: str | None


@dataclass(frozen=True)
class DeploymentRef:
    """One deployment of an environment: its id, the commit it deployed, when, and the ref it deployed."""

    deployment_id: int
    sha: str
    created_at: datetime | None
    ref: str | None = None


def _ref(value: Any) -> str | None:
    """A deployment's ref as GitHub sent it, or `None` when it sent none."""
    return (value.strip() or None) if isinstance(value, str) else None


def _pull(body: Mapping[str, Any]) -> PullRef | None:
    """A pull request object read into its reference, or `None` when it has no number."""
    number = body.get("number")
    if not isinstance(number, int) or number <= 0:
        return None
    head = body.get("head")
    head_ref = str(head.get("ref") or "") if isinstance(head, Mapping) else ""
    url = body.get("html_url")
    return PullRef(
        number=number,
        title=str(body.get("title") or ""),
        head_ref=head_ref,
        url=url if isinstance(url, str) and url.startswith("https://") else None,
    )


def merged_pull_for_commit(
    token: str, repository_id: int | str, sha: str, *, client: httpx.Client | None = None
) -> PullRef | None:
    """The merged pull request whose merge commit is this sha, or `None` when it is no PR's merge."""
    if not _is_sha(sha):
        return None
    path = f"{repository_path(repository_id)}/commits/{sha}/pulls?per_page=10"
    body = _request("GET", path, token=token, client=client)
    if not isinstance(body, list):
        return None
    for entry in body:
        if not isinstance(entry, Mapping) or not entry.get("merged_at"):
            continue
        if str(entry.get("merge_commit_sha") or "").lower() != sha.lower():
            continue
        return _pull(entry)
    return None


COMPARE_STATUSES = ("ahead", "behind", "diverged", "identical")


def compare_status(
    token: str, repository_id: int | str, base_sha: str, head_sha: str, *, client: httpx.Client | None = None
) -> str | None:
    """How `head_sha` stands to `base_sha`: ahead, behind, diverged or identical, or `None` when GitHub says neither.

    One page of one commit is asked for, since only the status is read.
    """
    if not (_is_sha(base_sha) and _is_sha(head_sha)):
        raise ValueError("a compare needs two commit shas")
    path = f"{repository_path(repository_id)}/compare/{base_sha}...{head_sha}?per_page=1"
    body = _object(_request("GET", path, token=token, client=client), "compare")
    status = body.get("status")
    return status if status in COMPARE_STATUSES else None


def branch_contains(
    token: str, repository_id: int | str, branch: str, sha: str, *, client: httpx.Client | None = None
) -> bool:
    """Whether a commit is the branch's head or already part of its history."""
    if not _is_sha(sha) or not branch:
        raise ValueError("a branch compare needs a branch and a commit sha")
    path = f"{repository_path(repository_id)}/compare/{quote(branch, safe='')}...{sha}?per_page=1"
    body = _object(_request("GET", path, token=token, client=client), "compare")
    return body.get("status") in ("behind", "identical")


@dataclass(frozen=True)
class CheckRunRef:
    """The newest run of one check on a commit: its conclusion, `None` until it completes, and its link."""

    conclusion: str | None
    url: str | None


def latest_check_run(
    token: str, repository_id: int | str, sha: str, name: str, *, client: httpx.Client | None = None
) -> CheckRunRef | None:
    """The newest run of the check named `name` on a commit, or `None` when it has none."""
    if not _is_sha(sha) or not name:
        raise ValueError("a check read needs a commit sha and a check name")
    path = f"{repository_path(repository_id)}/commits/{sha}/check-runs?check_name={quote(name, safe='')}&per_page=100"
    runs = _object(_request("GET", path, token=token, client=client), "check runs").get("check_runs")
    newest: Mapping[str, Any] | None = None
    newest_id = 0
    for run in runs if isinstance(runs, list) else []:
        run_id = run.get("id") if isinstance(run, Mapping) and run.get("name") == name else None
        if isinstance(run_id, int) and run_id > newest_id:
            newest, newest_id = run, run_id
    if newest is None:
        return None
    conclusion = newest.get("conclusion") if newest.get("status") == "completed" else None
    url = newest.get("html_url")
    return CheckRunRef(
        conclusion=conclusion if isinstance(conclusion, str) else None,
        url=url if isinstance(url, str) and url.startswith("https://") else None,
    )


def pull_request(
    token: str, repository_id: int | str, number: int, *, client: httpx.Client | None = None
) -> PullRef | None:
    """One pull request's title and branch by number, or `None` when GitHub has none."""
    path = f"{repository_path(repository_id)}/pulls/{_identifier(number, 'number')}"
    try:
        body = _object(_request("GET", path, token=token, client=client), "pull request")
    except GitHubNotFound:
        return None
    return _pull(body)


def _timestamp(value: Any) -> datetime | None:
    """A GitHub ISO timestamp, or `None` when it is absent or unreadable."""
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _succeeded(token: str, repository_id: int | str, deployment_id: int, *, client: httpx.Client | None) -> bool:
    """Whether any status of one deployment is a success, since an older one turns inactive later."""
    path = f"{repository_path(repository_id)}/deployments/{deployment_id}/statuses?per_page={STATUS_PAGE_SIZE}"
    body = _request("GET", path, token=token, client=client)
    if not isinstance(body, list):
        return False
    return any(isinstance(entry, Mapping) and entry.get("state") == SUCCESS for entry in body)


@dataclass(frozen=True)
class DeploymentPage:
    """Successful deployments found, whether more remain, and the list page the scan stopped on."""

    deployments: list[DeploymentRef]
    more: bool
    page: int


LIST_PAGES_MAX = 40
"""How many deployment list pages one scan reads at most, skipped ones included."""


def successful_deployments(
    token: str,
    repository_id: int | str,
    environment: str,
    *,
    before_id: int | None = None,
    exclude_sha: str | None = None,
    count: int,
    scan: int = DEPLOYMENTS_SCANNED,
    start_page: int = 1,
    client: httpx.Client | None = None,
) -> DeploymentPage:
    """Up to `count` successful deployments of one environment older than `before_id`, newest first.

    GitHub lists deployments newest first with no way to start before one, so a
    caller paging back through history passes the page it stopped on as a hint:
    a new deployment only pushes older ones to later pages, so starting there
    misses nothing. Deployments of `exclude_sha` are passed over, and at most
    `scan` deployments have their statuses read.
    """
    found: list[DeploymentRef] = []
    scanned = 0
    excluded = exclude_sha.lower() if exclude_sha else None
    base = f"{repository_path(repository_id)}/deployments?environment={quote(environment, safe='')}"
    first = max(1, start_page)
    for page in range(first, first + LIST_PAGES_MAX):
        body = _request("GET", f"{base}&per_page={DEPLOYMENT_PAGE_SIZE}&page={page}", token=token, client=client)
        if not isinstance(body, list):
            raise GitHubError("the deployments call answered no list")
        for entry in body:
            if not isinstance(entry, Mapping):
                continue
            deployment_id = entry.get("id")
            sha = str(entry.get("sha") or "").lower()
            if not isinstance(deployment_id, int) or not _is_sha(sha) or sha == excluded:
                continue
            if before_id is not None and deployment_id >= before_id:
                continue
            if len(found) >= count or scanned >= scan:
                return DeploymentPage(found, True, page)
            scanned += 1
            if _succeeded(token, repository_id, deployment_id, client=client):
                found.append(
                    DeploymentRef(deployment_id, sha, _timestamp(entry.get("created_at")), _ref(entry.get("ref")))
                )
        if len(body) < DEPLOYMENT_PAGE_SIZE:
            return DeploymentPage(found, False, page)
    return DeploymentPage(found, True, first + LIST_PAGES_MAX - 1)


def successful_deployment(
    token: str,
    repository_id: int | str,
    environment: str,
    deployment_id: int,
    *,
    client: httpx.Client | None = None,
) -> DeploymentRef | None:
    """One deployment by id when it deployed this environment and succeeded, else `None`.

    A targeted backfill retry reads the deployments an earlier page passed over
    this way, so it need not list the environment's history again.
    """
    path = f"{repository_path(repository_id)}/deployments/{_identifier(deployment_id, 'deployment id')}"
    try:
        body = _object(_request("GET", path, token=token, client=client), "deployment")
    except GitHubNotFound:
        return None
    sha = str(body.get("sha") or "").lower()
    if body.get("id") != deployment_id or not _is_sha(sha) or body.get("environment") != environment:
        return None
    if not _succeeded(token, repository_id, deployment_id, client=client):
        return None
    return DeploymentRef(deployment_id, sha, _timestamp(body.get("created_at")), _ref(body.get("ref")))


DEPLOY_NONE = "none"
"""The commit opened no deployment of the environment."""

DEPLOY_SETTLED = "settled"
"""Everything that deployed the commit to the environment has finished, and passed."""

DEPLOY_RUNNING = "running"
"""Something that deploys the commit to the environment has yet to finish."""

DEPLOY_FAILED = "failed"
"""What deployed the commit to the environment finished, and did not pass."""

_JOB_LINK = re.compile(r"/actions/runs/\d+/job/(\d+)")

_FINISHED_STATES = frozenset({SUCCESS, "inactive", "failure", "error"})

_FAILED_STATES = frozenset({"failure", "error"})

_PASSED_CONCLUSIONS = frozenset({"success", "neutral", "skipped"})


@dataclass(frozen=True)
class DeploymentRun:
    """One deployment of a commit: its id, its newest status, and the Actions job behind it, if any.

    `unreadable_job` marks a status that links an Actions job whose id is too long
    to be one, which is not the same as having no job behind it.
    """

    deployment_id: int
    state: str | None
    job_id: int | None
    unreadable_job: bool = False


def _linked_job(status: Mapping[str, Any]) -> tuple[int | None, bool]:
    """The Actions job a deployment status links to, and whether it links one whose id cannot be read.

    `(None, False)` means something other than Actions deployed it.
    """
    for name in ("log_url", "target_url"):
        value = status.get(name)
        match = _JOB_LINK.search(value) if isinstance(value, str) else None
        if match is not None:
            job_id = bounded_int(match.group(1), ID_DIGITS)
            return job_id, job_id is None
    return None, False


def _deployment_runs(
    token: str, repository_id: int | str, sha: str, environment: str, *, client: httpx.Client | None
) -> list[DeploymentRun]:
    """The commit's newest deployments of one environment with their newest statuses, newest first."""
    base = repository_path(repository_id)
    path = f"{base}/deployments?sha={sha}&environment={quote(environment, safe='')}&per_page={DEPLOYMENT_PAGE_SIZE}"
    body = _request("GET", path, token=token, client=client)
    if not isinstance(body, list):
        raise GitHubError("the deployments call answered no list")
    runs: list[DeploymentRun] = []
    for entry in body:
        deployment_id = entry.get("id") if isinstance(entry, Mapping) else None
        if not isinstance(deployment_id, int):
            continue
        statuses_path = f"{base}/deployments/{deployment_id}/statuses?per_page=1"
        statuses = _request("GET", statuses_path, token=token, client=client)
        newest = statuses[0] if isinstance(statuses, list) and statuses and isinstance(statuses[0], Mapping) else {}
        state = newest.get("state")
        job_id, unreadable_job = _linked_job(newest)
        runs.append(DeploymentRun(deployment_id, state if isinstance(state, str) else None, job_id, unreadable_job))
    return sorted(runs, key=lambda run: run.deployment_id, reverse=True)


def _external_verdict(runs: list[DeploymentRun]) -> str:
    """How deployments with no Actions job stand: any unfinished one holds, then the newest decides."""
    if any(run.state not in _FINISHED_STATES for run in runs):
        return DEPLOY_RUNNING
    return DEPLOY_FAILED if runs and runs[0].state in _FAILED_STATES else DEPLOY_SETTLED


def _actions_verdict(
    token: str, repository_id: int | str, runs: list[DeploymentRun], *, client: httpx.Client | None
) -> str:
    """How deployments from Actions jobs stand, judged by the check suites their jobs belong to.

    A job's id is its check run's id and a workflow run is one check suite, whose
    conclusion follows the run's latest attempt, so a re-run needs nothing more. A
    failed suite is forgiven only by a newer passing one that ran every deployment
    job it did, which is the same deploy dispatched again. A job with no check run
    yet is still starting.
    """
    base = repository_path(repository_id)
    jobs_by_suite: dict[int, set[str]] = {}
    for run in runs:
        try:
            check = _object(_request("GET", f"{base}/check-runs/{run.job_id}", token=token, client=client), "check run")
        except GitHubNotFound:
            return DEPLOY_RUNNING
        suite = check.get("check_suite")
        suite_id = suite.get("id") if isinstance(suite, Mapping) else None
        if not isinstance(suite_id, int):
            raise GitHubError("the check run call answered no check suite")
        jobs_by_suite.setdefault(suite_id, set()).add(str(check.get("name") or ""))
    failed: set[int] = set()
    for suite_id in jobs_by_suite:
        suite = _object(_request("GET", f"{base}/check-suites/{suite_id}", token=token, client=client), "check suite")
        if suite.get("status") != "completed":
            return DEPLOY_RUNNING
        if suite.get("conclusion") not in _PASSED_CONCLUSIONS:
            failed.add(suite_id)
    for suite_id in failed:
        if not any(
            newer > suite_id and newer not in failed and jobs_by_suite[suite_id] <= jobs
            for newer, jobs in jobs_by_suite.items()
        ):
            return DEPLOY_FAILED
    return DEPLOY_SETTLED


def deploy_verdict(
    token: str, repository_id: int | str, sha: str, environment: str, *, client: httpx.Client | None = None
) -> str:
    """Whether the deploy of a commit to an environment has finished, and whether it passed.

    Counting the commit's deployments cannot answer this, because Actions opens a
    job's deployment only when the job starts: the first job's success can arrive
    while it is the only deployment there is. So the workflow run behind each
    deployment is judged whole. Anything unfinished answers running, before any
    failure, since a re-run in progress may yet pass. A deployment whose Actions job
    cannot be read counts as unfinished, since nothing shows its run has ended, and
    so does a commit with no deployment.
    """
    state = deploy_state(token, repository_id, sha, environment, client=client)
    return DEPLOY_RUNNING if state == DEPLOY_NONE else state


def deploy_state(
    token: str, repository_id: int | str, sha: str, environment: str, *, client: httpx.Client | None = None
) -> str:
    """How the deploy of a commit to an environment stands, told apart from there being none.

    Args:
        token: An installation token.
        repository_id: The repository the commit is in.
        sha: The commit.
        environment: The GitHub environment.
        client: The HTTP client to use, or `None` for one per call.

    Returns:
        `DEPLOY_NONE`, `DEPLOY_RUNNING`, `DEPLOY_FAILED` or `DEPLOY_SETTLED`.

    Raises:
        ValueError: When the sha is not a git object id.
    """
    if not _is_sha(sha):
        raise ValueError("a deploy verdict needs a commit sha")
    runs = _deployment_runs(token, repository_id, sha, environment, client=client)
    if not runs:
        return DEPLOY_NONE
    if any(run.unreadable_job for run in runs):
        return DEPLOY_RUNNING
    verdicts = {
        _external_verdict([run for run in runs if run.job_id is None]),
        _actions_verdict(token, repository_id, [run for run in runs if run.job_id is not None], client=client),
    }
    for verdict in (DEPLOY_RUNNING, DEPLOY_FAILED):
        if verdict in verdicts:
            return verdict
    return DEPLOY_SETTLED


SEED_SCANNED = 20
"""How many earlier deployments a first deployment looks back through for its range's start."""


def previous_successful_sha(
    token: str,
    repository_id: int | str,
    environment: str,
    sha: str,
    *,
    deployment_id: int | None = None,
    start_page: int = 1,
    client: httpx.Client | None = None,
) -> str | None:
    """The commit the environment last deployed successfully before this deployment, or `None`.

    This seeds the range of the first deployment Standupless sees for a
    repository and stage, so its first release carries what that deployment
    shipped rather than only its head commit. A backfill paging back through
    history passes the list page it started on as `start_page`, so the read does
    not list every newer page again.
    """
    found = successful_deployments(
        token,
        repository_id,
        environment,
        before_id=deployment_id,
        exclude_sha=sha,
        count=1,
        scan=SEED_SCANNED,
        start_page=start_page,
        client=client,
    )
    return found.deployments[0].sha if found.deployments else None


def promotion_name(pull: PullRef) -> str | None:
    """A promotion's release name from its branch, or `None` for a pull request that is no promotion.

    A promotion or release branch names its release by what follows its prefix,
    so `promote/2026-10-07-b` reads `2026-10-07-b`.
    """
    for prefix in RELEASE_BRANCH_PREFIXES:
        if pull.head_ref.startswith(prefix) and pull.head_ref[len(prefix) :].strip("/"):
            return pull.head_ref[len(prefix) :].strip("/")[:NAME_MAX]
    return None


def semver_tag(ref: str | None) -> str | None:
    """The tag a ref names when it is a semantic version, so `refs/tags/v1.2.3` reads `v1.2.3`, else `None`."""
    if not ref:
        return None
    name = ref.strip()
    if name.startswith(_TAG_REF):
        name = name[len(_TAG_REF) :]
    return name if _SEMVER.match(name) else None


def tag_for(name: str) -> str:
    """A git tag made from a release name: unsafe characters to dashes, no empty or dotted ends."""
    tag = _TAG_UNSAFE.sub("-", name.strip())
    tag = re.sub(r"\.{2,}", ".", tag)
    tag = re.sub(r"/{2,}", "/", tag)
    tag = re.sub(r"-{2,}", "-", tag)
    tag = tag[:TAG_MAX].strip("./-")
    if tag.endswith(".lock"):
        tag = tag[: -len(".lock")].strip("./-")
    return tag or "release"


def publish_release(
    token: str,
    repository_id: int | str,
    *,
    tag: str,
    sha: str,
    name: str,
    body: str,
    prerelease: bool,
    client: httpx.Client | None = None,
) -> str | None:
    """Create the GitHub Release for this tag at this commit, or update its notes, returning its link.

    A Release that already holds the tag keeps its commit and has its name, notes
    and pre-release flag brought up to date, so publishing again is idempotent.
    """
    if not _is_sha(sha):
        raise ValueError("a release needs a commit sha")
    base = f"{repository_path(repository_id)}/releases"
    fields = {"name": name, "body": body, "prerelease": prerelease}
    try:
        existing = _object(_request("GET", f"{base}/tags/{quote(tag, safe='')}", token=token, client=client), "release")
    except GitHubNotFound:
        existing = None
    if existing is not None and isinstance(existing.get("id"), int):
        answer = _request("PATCH", f"{base}/{existing['id']}", token=token, json=fields, client=client)
    else:
        answer = _request(
            "POST", base, token=token, json={"tag_name": tag, "target_commitish": sha, **fields}, client=client
        )
    url = answer.get("html_url") if isinstance(answer, Mapping) else None
    return url if isinstance(url, str) and url.startswith("https://") else None


TAG_PAGE_SIZE = 100

TAG_PAGES_MAX = 10
"""How many pages of tags, or of Releases, one read lists at most: a thousand of each."""


@dataclass(frozen=True)
class TagRef:
    """One tag of a repository and the commit it points at."""

    name: str
    sha: str


@dataclass(frozen=True)
class PublishedRelease:
    """One published GitHub Release: its tag, its page, and when it was published."""

    tag: str
    url: str | None
    published_at: datetime | None


def tag_commit(
    token: str, repository_id: int | str, tag: str, *, client: httpx.Client | None = None
) -> tuple[str, datetime | None]:
    """The commit a tag points at and when it was committed, an annotated tag read through to its commit.

    The tag is read as the full ref `refs/tags/<tag>`, which GitHub peels to the
    commit for annotated and lightweight tags alike; the bare `tags/<tag>` form
    answers 422 for an annotated tag.
    """
    if not tag or len(tag) > TAG_MAX * 2:
        raise ValueError("a tag read needs a tag name")
    path = f"{repository_path(repository_id)}/commits/refs/tags/{quote(tag, safe='')}"
    body = _object(_request("GET", path, token=token, client=client), "commit")
    sha = str(body.get("sha") or "").lower()
    if not _is_sha(sha):
        raise GitHubError("the commit call answered no sha")
    commit = body.get("commit")
    committer = commit.get("committer") if isinstance(commit, Mapping) else None
    return sha, _timestamp(committer.get("date")) if isinstance(committer, Mapping) else None


def list_tags(token: str, repository_id: int | str, *, client: httpx.Client | None = None) -> list[TagRef]:
    """Every tag of a repository with its commit, up to `TAG_PAGES_MAX` pages, in GitHub's order."""
    found: list[TagRef] = []
    base = f"{repository_path(repository_id)}/tags?per_page={TAG_PAGE_SIZE}"
    for page in range(1, TAG_PAGES_MAX + 1):
        body = _request("GET", f"{base}&page={page}", token=token, client=client)
        if not isinstance(body, list):
            raise GitHubError("the tags call answered no list")
        for entry in body:
            if not isinstance(entry, Mapping):
                continue
            commit = entry.get("commit")
            sha = str(commit.get("sha") or "").lower() if isinstance(commit, Mapping) else ""
            name = str(entry.get("name") or "")
            if name and _is_sha(sha):
                found.append(TagRef(name, sha))
        if len(body) < TAG_PAGE_SIZE:
            break
    return found


def list_releases(
    token: str, repository_id: int | str, *, client: httpx.Client | None = None
) -> list[PublishedRelease]:
    """Every published GitHub Release of a repository, drafts left out, up to `TAG_PAGES_MAX` pages."""
    found: list[PublishedRelease] = []
    base = f"{repository_path(repository_id)}/releases?per_page={TAG_PAGE_SIZE}"
    for page in range(1, TAG_PAGES_MAX + 1):
        body = _request("GET", f"{base}&page={page}", token=token, client=client)
        if not isinstance(body, list):
            raise GitHubError("the releases call answered no list")
        for entry in body:
            if not isinstance(entry, Mapping) or entry.get("draft"):
                continue
            tag = str(entry.get("tag_name") or "")
            url = entry.get("html_url")
            if tag:
                found.append(
                    PublishedRelease(
                        tag,
                        url if isinstance(url, str) and url.startswith("https://") else None,
                        _timestamp(entry.get("published_at")),
                    )
                )
        if len(body) < TAG_PAGE_SIZE:
            break
    return found
