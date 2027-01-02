"""Fixtures the integrations tests share: a configured App, a tenant, and queues.

The GitHub credentials are set as environment variables rather than through a
mocked Secrets Manager because `_resolve_secret` reads the environment first, so
this exercises the same resolution path a deployed function takes without any
secret leaving the test.

No test here reaches GitHub. `github_api` is patched at the boundary, which is the
only place an outbound call is made, so a test that starts making one fails rather
than silently talking to the internet. Linear is held off the same way: every
Linear client a test builds answers 401 unless the test points it at the fake, and
every Asana and Jira client the same.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Iterator

import boto3
import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient
from webbpulse.events import events_path
from webbpulse.integrations.github import AppInstallation

from app.common.composition.domains import DOMAINS
from app.common.composition.wiring import build_domain_app
from app.common.db.dynamo.base import utc_now
from app.common.db.dynamo.github import Installation, Repository_, install_key, repo_key
from app.common.db.dynamo.issues import Issue
from tests.domains.helpers import (
    ADMIN,
    GUEST,
    MEMBER,
    OUTSIDER,
    OWNER,
    add_member,
    add_team_member,
    make_team,
    make_user,
    make_workspace,
)

WORKSPACE = "01JB00000000000000000000WS"

OTHER_WORKSPACE = "01JB00000000000000000WS2"

TEAM = "01JB000000000000000000PRJ1"

OTHER_TEAM = "01JB000000000000000000PRJ2"

INSTALLATION_ID = "44551122"

REPOSITORY_ID = "9001"

REPOSITORY_FULL_NAME = "WebbPulse/standupless"

WEBHOOK_SECRET = "a-test-webhook-secret"

APP_SLUG = "standupless-test"


@dataclass(frozen=True)
class DatedInstallation(AppInstallation):
    """An `AppInstallation` that also carries the two timestamps GitHub reports.

    The shared model does not carry `created_at` or `updated_at` yet, and the bind's
    freshness check reads them by name, so the fake answers with them the way a
    newer shared client would.
    """

    created_at: str | None = None
    updated_at: str | None = None


class FakeInstallationClient:
    """Stands in for `GitHubAppClient` on the installation reads the bind makes.

    `installation` is the raw record GitHub would answer, so a test edits a field
    the way GitHub would report it. `clients` counts clients opened, one per unit of
    work, and `listed` records which installation each repository list was for.
    """

    def __init__(self, installation: dict[str, Any], repositories: list[dict[str, Any]]) -> None:
        """Answer for one installation and its repositories."""
        self.installation = installation
        self.repositories = repositories
        self.status: int | None = None
        self.missing: set[str] = set()
        self.clients = 0
        self.listed: list[str] = []

    def open(self) -> FakeInstallationClient:
        """Count one client opened for a unit of work."""
        self.clients += 1
        return self

    def __enter__(self) -> FakeInstallationClient:
        """Enter the unit of work."""
        return self

    def __exit__(self, *exc: object) -> None:
        """Leave the unit of work; there is nothing to close."""

    def get_app_installation(self, installation_id: int | str) -> DatedInstallation:
        """Answer the installation, or the error the test set."""
        from app.domains.integrations import github_api

        if str(installation_id) in self.missing or self.status == 404:
            raise github_api.GitHubNotFound("gone", status_code=404)
        if self.status is not None:
            raise github_api.GitHubError("refused", status_code=self.status)
        raw = self.installation
        account = raw.get("account") or {}
        return DatedInstallation(
            id=int(raw.get("id", installation_id)),
            app_id=int(raw.get("app_id", 0)),
            account_login=str(account.get("login", "")),
            account_type=str(account.get("type", "")),
            account_avatar_url=str(account.get("avatar_url", "")),
            repository_selection=str(raw.get("repository_selection", "")),
            html_url=str(raw.get("html_url", "")),
            permissions={},
            suspended_at=raw.get("suspended_at"),
            created_at=raw.get("created_at"),
            updated_at=raw.get("updated_at"),
        )

    def list_installation_repositories(self, installation_id: int | str) -> list[dict[str, Any]]:
        """Answer the repositories the installation can see."""
        from app.domains.integrations import github_api

        self.listed.append(str(installation_id))
        if self.status is not None:
            raise github_api.GitHubError("refused", status_code=self.status)
        return self.repositories


@pytest.fixture
def github_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A fully configured GitHub App, and the two queue urls, for one test.

    The private key is a syntactically valid placeholder rather than a usable one:
    nothing in these tests signs with it, because every call that would is patched
    at `github_api`.
    """
    monkeypatch.setenv("GITHUB_APP_ID", "123456")
    monkeypatch.setenv("GITHUB_CLIENT_ID", "Iv1.testclientid")
    monkeypatch.setenv("GITHUB_CLIENT_SECRET", "a-test-client-secret")
    monkeypatch.setenv(
        "GITHUB_PRIVATE_KEY", "-----BEGIN RSA PRIVATE KEY-----\nnot-a-real-key\n-----END RSA PRIVATE KEY-----"
    )
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", WEBHOOK_SECRET)
    monkeypatch.setenv("WEBHOOK_SIGNING_KEY", "dGVzdC1zaWduaW5nLWtleS1ub3QtYS1yZWFsLW9uZQ==")

    from app.common.core.config import settings

    monkeypatch.setattr(settings, "GITHUB_APP_SLUG", APP_SLUG, raising=False)
    monkeypatch.setattr(settings, "GITHUB_EVENTS_QUEUE_URL", "https://sqs.test/github-events", raising=False)
    monkeypatch.setattr(settings, "WEBHOOK_DISPATCH_QUEUE_URL", "https://sqs.test/webhook-dispatch", raising=False)
    yield


PUBLIC_ADDRESS = "93.184.216.34"
"""The address every hostname resolves to in these tests, a public one."""


@pytest.fixture(autouse=True)
def public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    """Resolve every webhook hostname to one public address without asking real DNS.

    The SSRF guard resolves a URL's host when it is saved and on every attempt, so
    without this a test would depend on the network and on how `.test` names resolve.
    """
    monkeypatch.setattr(
        "app.domains.integrations.outbound.ssrf.resolve_host",
        lambda host, port: [PUBLIC_ADDRESS],
    )


@dataclass
class CheckRuns:
    """What the patched check run read answers, and the commits it was asked about."""

    runs: list[dict[str, Any]]
    asked: list[tuple[str, str, str]]


@pytest.fixture(autouse=True)
def check_runs(monkeypatch: pytest.MonkeyPatch) -> CheckRuns:
    """Answer every check run read back from GitHub from a list a test fills, empty by default."""
    recorded = CheckRuns(runs=[], asked=[])

    def fetch(installation_id: str, repository_id: str, head_sha: str) -> list[dict[str, Any]]:
        """Record the read and answer the seeded runs."""
        recorded.asked.append((installation_id, repository_id, head_sha))
        return list(recorded.runs)

    monkeypatch.setattr("app.domains.integrations.pr_status.fetch_check_runs", fetch)
    return recorded


@pytest.fixture
def enqueued(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, Any]]:
    """Every message the code under test enqueues, instead of an SQS call.

    Patched in both modules that enqueue, because each imports `enqueue` into its
    own namespace and patching one would leave the other reaching for a queue.
    """
    sent: list[tuple[str, Any]] = []

    def record(queue_url: str, envelope: Any, **kwargs: Any) -> str:
        """Capture one enqueue and hand back a delivery id."""
        sent.append((queue_url, envelope))
        return "test-message-id"

    import app.domains.integrations.endpoints.github as github_endpoint

    monkeypatch.setattr(github_endpoint, "enqueue", record)
    monkeypatch.setattr("webbpulse.events.enqueue", record)
    return sent


@pytest.fixture(autouse=True)
def slack_event_jobs(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> list[dict[str, Any]]:
    """Run every queued Slack event job through the dispatch consumer in process.

    The job goes through the same JSON round trip SQS gives it, and the consumer
    narrows to its own grant, so a handler that reaches a table the dispatch
    function is not granted fails here the way the deployed function would. Each
    job is recorded for the tests that assert what was queued.
    """
    from app.domains.integrations.consumers import dispatch
    from app.domains.integrations.slack import events

    jobs: list[dict[str, Any]] = []

    def send(job: Any) -> None:
        """Record the job and hand it to the dispatch consumer against the test's tables."""
        body = job.to_json()
        jobs.append(json.loads(body))
        dispatch.handle_record(request.getfixturevalue("repositories"), {"messageId": "m-slack", "body": body})

    monkeypatch.setattr(events, "send_to_dispatch", send)
    return jobs


@pytest.fixture(autouse=True)
def agents_consumer(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> list[dict[str, Any]]:
    """Run the workspaces agents consumer in process wherever MCP would invoke it.

    The payload goes through a JSON round trip, as it does on the wire, and the
    consumer serves from its own narrowed grant, so a test fails the way the deployed
    function's IAM policy would. Each invocation is recorded, bearer included, for the
    tests that assert the write left this function.
    """
    from app.common import agent_updates
    from app.common.composition.consumers import CONSUMERS

    invocations: list[dict[str, Any]] = []

    def invoke(payload: Any) -> Any:
        """Hand the payload to the consumer's handler against the test's tables."""
        event = json.loads(json.dumps(payload))
        invocations.append(event)
        bundle = CONSUMERS["workspaces-agents-consumer"].narrow(request.getfixturevalue("repositories"))
        return agent_updates.handle_invocation(bundle, event)

    monkeypatch.setattr(agent_updates, "invoke_consumer", invoke)
    return invocations


@pytest.fixture
def client(repositories: Any, github_env: None) -> Iterator[TestClient]:
    """A client for the integrations application, bound to the mocked tables."""
    from app.common.api.dependencies.repositories import bind_repositories

    app = build_domain_app(DOMAINS["integrations"])
    bind_repositories(app, repositories)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def workspace(repositories: Any) -> str:
    """A workspace with two teams and one member of each workspace role.

    The guest holds a membership in `TEAM` alone, so `OTHER_TEAM` is what a
    fail-closed read has to miss.
    """
    make_workspace(repositories, WORKSPACE, "acme", OWNER)
    add_member(repositories, WORKSPACE, ADMIN, "admin")
    add_member(repositories, WORKSPACE, MEMBER, "member")
    add_member(repositories, WORKSPACE, GUEST, "guest")
    make_user(repositories, OWNER, "owner@example.com", "Olive Owner")
    make_user(repositories, ADMIN, "admin@example.com", "Adam Admin")
    make_user(repositories, MEMBER, "member@example.com", "Mel Member")
    make_user(repositories, GUEST, "guest@example.com", "Gus Guest")
    make_user(repositories, OUTSIDER, "outsider@example.com", "Ozzy Outsider")
    make_team(repositories, WORKSPACE, TEAM, "ABC")
    make_team(repositories, WORKSPACE, OTHER_TEAM, "XYZ")
    add_team_member(repositories, WORKSPACE, TEAM, GUEST, "member")
    return WORKSPACE


def lose_admin(repositories: Any, change: str) -> None:
    """Take workspace admin from `ADMIN` in one way, or leave everyone as they are for `member`.

    Args:
        repositories: The repository bundle.
        change: `demoted`, `suspended`, `removed`, or `member` for no change.
    """
    if change == "demoted":
        repositories.memberships.set_role(WORKSPACE, ADMIN, "member")
    elif change == "suspended":
        row = repositories.memberships.get(WORKSPACE, ADMIN)
        repositories.memberships.put(row.model_copy(update={"suspended_at": utc_now(), "suspended_by": OWNER}))
    elif change == "removed":
        repositories.memberships.delete(WORKSPACE, ADMIN)


@pytest.fixture
def business_plan(repositories: Any, workspace: str) -> str:
    """The workspace on the Business plan, which includes Insights and dashboards."""
    repositories.workspaces.set_billing(workspace, plan="business")
    return workspace


@pytest.fixture
def installed(repositories: Any, workspace: str) -> str:
    """One recorded installation with one repository, pinned to no team."""
    from app.common.db.dynamo.base import utc_now

    repositories.github.create_installation(
        Installation(
            workspace_id=workspace,
            github_key=install_key(INSTALLATION_ID),
            installation_id=INSTALLATION_ID,
            account_login="WebbPulse",
            installed_by=OWNER,
            installed_at=utc_now(),
        )
    )
    repositories.github.put_repository(
        Repository_(
            workspace_id=workspace,
            github_key=repo_key(REPOSITORY_ID),
            repository_id=REPOSITORY_ID,
            installation_id=INSTALLATION_ID,
            full_name=REPOSITORY_FULL_NAME,
            name="standupless",
            linked_at=utc_now(),
        )
    )
    return INSTALLATION_ID


def seed_issue(
    repositories: Any,
    workspace_id: str,
    team_id: str,
    issue_id: str,
    prefix: str,
    number: int = 1,
) -> Issue:
    """Put one issue row in, so a key found in a branch has something to resolve to."""
    statuses = repositories.team_config.list_statuses(workspace_id, team_id)
    return repositories.issues.create(
        Issue(
            workspace_id=workspace_id,
            issue_id=issue_id,
            team_id=team_id,
            key=f"{prefix}-{number}",
            number=number,
            title="An issue",
            status_id=statuses[0].status_id,
            created_by=OWNER,
        )
    )


@pytest.fixture
def issue(repositories: Any, workspace: str) -> Issue:
    """One issue in the team every role can see, keyed `ABC-1`."""
    return seed_issue(repositories, workspace, TEAM, "01JB0000000000000000000IS1", "ABC", 1)


@pytest.fixture
def hidden_issue(repositories: Any, workspace: str) -> Issue:
    """One issue in the team the guest is outside of, keyed `XYZ-1`."""
    return seed_issue(repositories, workspace, OTHER_TEAM, "01JB0000000000000000000IS2", "XYZ", 1)


def sqs_record(payload: Any, *, occurred_at: str | None = None) -> dict[str, Any]:
    """One SQS record carrying an event envelope, as the consumers read it."""
    envelope: dict[str, Any] = {"name": "test", "payload": payload}
    if occurred_at is not None:
        envelope["occurred_at"] = occurred_at
    return {"messageId": "m1", "body": json.dumps(envelope)}


@dataclass(frozen=True)
class QueuedJob:
    """One job received from a moto queue, and what became of it."""

    sqs: Any
    url: str
    record: dict[str, Any]

    def consume(self, router: APIRouter) -> list[str]:
        """Hand the record to a consumer as its event source mapping does, answering the records it failed."""
        app = FastAPI()
        app.include_router(router)
        response = TestClient(app).post(events_path(), json={"Records": [self.record]})
        return [failure["itemIdentifier"] for failure in response.json()["batchItemFailures"]]

    def sent_back(self) -> int:
        """How many delayed copies are waiting on the queue."""
        name = "ApproximateNumberOfMessagesDelayed"
        answer = self.sqs.get_queue_attributes(QueueUrl=self.url, AttributeNames=[name])
        return int(answer["Attributes"][name])


def queued_job(payload: Any) -> QueuedJob:
    """Send one job to a moto queue and receive it, as the event source mapping hands it over."""
    sqs = boto3.client("sqs", region_name="us-west-2")
    url = sqs.create_queue(QueueName="standupless-test-jobs")["QueueUrl"]
    arn = sqs.get_queue_attributes(QueueUrl=url, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
    record = sqs_record(payload)
    sqs.send_message(QueueUrl=url, MessageBody=record["body"])
    [message] = sqs.receive_message(QueueUrl=url)["Messages"]
    record.update({"messageId": message["MessageId"], "receiptHandle": message["ReceiptHandle"], "eventSourceARN": arn})
    return QueuedJob(sqs=sqs, url=url, record=record)


@dataclass
class PullRequestCommits:
    """What the patched commit read answers, and every call it took."""

    messages: list[str]
    calls: list[dict[str, Any]]
    error: Exception | None = None


@pytest.fixture(autouse=True)
def pr_commits(monkeypatch: pytest.MonkeyPatch) -> PullRequestCommits:
    """Stand in for reading a merged pull request's commits from GitHub, answering none by default."""
    state = PullRequestCommits(messages=[], calls=[])

    def fetch(installation_id: str, repository_id: str, number: str, *, base_sha: str, head_sha: str) -> list[str]:
        """Record the call, then answer the configured messages or raise the configured error."""
        state.calls.append(
            {
                "installation_id": installation_id,
                "repository_id": repository_id,
                "number": number,
                "base_sha": base_sha,
                "head_sha": head_sha,
            }
        )
        if state.error is not None:
            raise state.error
        return list(state.messages)

    monkeypatch.setattr("app.domains.integrations.consumers.events.fetch_commit_messages", fetch)
    return state


@pytest.fixture(autouse=True)
def no_linear(monkeypatch: pytest.MonkeyPatch) -> None:
    """Build every Linear client on a transport that refuses every key, so no test reaches Linear."""
    import httpx

    from app.common import linear_import
    from app.common.linear_api import LinearClient

    def refused(request: httpx.Request) -> httpx.Response:
        """Answer as Linear does for a key it does not know."""
        return httpx.Response(401, json={"errors": [{"extensions": {"code": "AUTHENTICATION_ERROR"}}]})

    monkeypatch.setattr(
        linear_import,
        "client_factory",
        lambda api_key: LinearClient(api_key=api_key, transport=httpx.MockTransport(refused)),
    )


@pytest.fixture(autouse=True)
def no_shortcut(monkeypatch: pytest.MonkeyPatch) -> None:
    """Build every Shortcut client on a transport that refuses every token, so no test reaches Shortcut."""
    import httpx

    from app.domains.integrations import shortcut_import
    from app.domains.integrations.shortcut_api import ShortcutClient

    def refused(request: httpx.Request) -> httpx.Response:
        """Answer as Shortcut does for a token it does not know."""
        return httpx.Response(401, json={"message": "Unauthorized"})

    monkeypatch.setattr(
        shortcut_import,
        "client_factory",
        lambda token: ShortcutClient(token=token, transport=httpx.MockTransport(refused), sleep=lambda seconds: None),
    )


@pytest.fixture(autouse=True)
def no_asana(monkeypatch: pytest.MonkeyPatch) -> None:
    """Build every Asana client on a transport that refuses every token, so no test reaches Asana."""
    import httpx

    from app.domains.integrations import asana_import
    from app.domains.integrations.asana_api import AsanaClient

    def refused(request: httpx.Request) -> httpx.Response:
        """Answer as Asana does for a token it does not know."""
        return httpx.Response(401, json={"errors": [{"message": "Not Authorized"}]})

    monkeypatch.setattr(
        asana_import,
        "client_factory",
        lambda token: AsanaClient(token=token, transport=httpx.MockTransport(refused)),
    )


@pytest.fixture(autouse=True)
def no_jira(monkeypatch: pytest.MonkeyPatch) -> None:
    """Build every Jira client on a transport that refuses every credential, so no test reaches Jira."""
    import httpx

    from app.domains.integrations import jira_import
    from app.domains.integrations.jira_api import JiraClient

    def refused(request: httpx.Request) -> httpx.Response:
        """Answer as Jira does for credentials it does not know."""
        return httpx.Response(401, json={"errorMessages": ["Client must be authenticated to access this resource."]})

    monkeypatch.setattr(
        jira_import,
        "client_factory",
        lambda site, email, token: JiraClient(
            url=site, email=email, token=token, transport=httpx.MockTransport(refused)
        ),
    )


@pytest.fixture
def planning(repositories: Any, workspace: str) -> dict[str, str]:
    """The home workspace's planning rows, on the team every role can see."""
    from tests.domains.integrations.mcp_tool_helpers import seed_planning

    return seed_planning(repositories, workspace, TEAM, "Home")


@pytest.fixture
def foreign(repositories: Any, workspace: str) -> dict[str, str]:
    """A second workspace the owner also belongs to, with one of everything in it.

    Every row carries `SECRET_WORD` in its name, so an answer that leaked any of
    them can be caught by text alone. Both workspaces are on Business, so no plan
    refusal answers a call before its workspace boundary does.
    """
    from app.common.db.dynamo.comments import build_comment
    from tests.domains.integrations.mcp_isolation import AREA_SEEDS
    from tests.domains.integrations.mcp_tool_helpers import FOREIGN_ISSUE, FOREIGN_TEAM, SECRET_WORD, seed_planning

    repositories.workspaces.set_billing(WORKSPACE, plan="business")
    make_workspace(repositories, OTHER_WORKSPACE, "other", OWNER)
    repositories.workspaces.set_billing(OTHER_WORKSPACE, plan="business")
    add_member(repositories, OTHER_WORKSPACE, OUTSIDER, "member")
    make_team(repositories, OTHER_WORKSPACE, FOREIGN_TEAM, "OTH")
    issue = seed_issue(repositories, OTHER_WORKSPACE, FOREIGN_TEAM, FOREIGN_ISSUE, "OTH", 1)
    repositories.issues.replace(issue.model_copy(update={"title": f"{SECRET_WORD} issue"}))
    repositories.comments.create(
        build_comment(OTHER_WORKSPACE, FOREIGN_ISSUE, FOREIGN_TEAM, OWNER, f"{SECRET_WORD} comment")
    )
    rows = seed_planning(repositories, OTHER_WORKSPACE, FOREIGN_TEAM, SECRET_WORD)
    for seed in AREA_SEEDS:
        rows.update(seed(repositories, OTHER_WORKSPACE, FOREIGN_TEAM))
    return {"team_id": FOREIGN_TEAM, "issue_id": FOREIGN_ISSUE, **rows}
