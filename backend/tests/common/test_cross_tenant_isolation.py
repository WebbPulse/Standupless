"""Cross-tenant isolation: every route, called as one workspace's owner on another workspace's resources, is refused.

The shared kit in `webbpulse.e2e.isolation` walks every route Root A serves, so a route added
later is covered with no change here. What is local is the seeding, which builds one of each
resource in a workspace through the API, the bridge from a workspace to the kit's org, and the
direct tests for routes whose tenant comes from a credential rather than a signed in session.

The kit sends its intruder-workspace probe, the intruder's own workspace in the path with the
owner's resource ids, only for `org_id` and `org_slug` (PLAT-806). Until Standupless can name
`workspace_id` there, a second pass seeds each workspace's resources under the other
workspace's id and keeps the probes that name a resource besides the workspace.

Routes whose exemption the kit reads from `openapi_extra` are marked here, on the built app,
because the marker helpers import pytest and so cannot load in a deployed image (PLAT-811).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Final

import boto3
import pytest
from fastapi import FastAPI
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient
from webbpulse.e2e.isolation import (
    IsolationCase,
    IsolationOrg,
    IsolationReport,
    IsolationSeed,
    IsolationSeeding,
    JsonValue,
    Requester,
    SeededResource,
    Tenant,
    assert_isolated,
    check_app_isolation,
    isolation_exempt,
    isolation_public,
)
from webbpulse.storage import reset_client_cache
from webbpulse.tenancy.core import Org, OrgId

from app.common.composition.domains import DOMAINS
from app.common.composition.wiring import build_domain_app
from app.common.db.dynamo.users import User
from app.common.db.dynamo.workspaces import Plan, Workspace
from tests.domains.helpers import add_member, sign_in

pytest_plugins = ["webbpulse.e2e.isolation"]

SIGNING_KEY: Final = "dGVzdC1zaWduaW5nLWtleS1ub3QtYS1yZWFsLW9uZQ=="

PUBLIC_ADDRESS: Final = "93.184.216.34"

BUCKET: Final = "standupless-test-isolation"

OWNERS: Final = ("01JB0000000000000000ISOWNA", "01JB0000000000000000ISOWNB")

WORKSPACES: Final = ("01JB000000000000000000XWSA", "01JB000000000000000000XWSB")

TENANT_PARAM: Final = "workspace_id"

CREDENTIAL_DENIED: Final = frozenset({401, 403, 404})
"""What a signed in session gets from a route that answers only to its own bearer credential."""

PUBLIC_PREFIXES: Final = ("/api/shared/", "/api/icons/")
"""Routes anyone holding the link may open: share links, and the icon images pages embed."""

TOKEN_IN_QUERY: Final = {
    "/api/workspaces/{workspace_id}/teams/{team_id}/cycles.ics": (
        "The feed token in the query is the credential; "
        "test_a_cycle_feed_token_opens_only_its_own_workspace aims one workspace's token at the other."
    ),
    "/api/workspaces/{workspace_id}/attachments/{attachment_id}/content": (
        "The media token in the query is the credential; tests/domains/discussion/test_attachment_content.py "
        "test_a_token_minted_for_another_workspace_opens_nothing_here aims one workspace's token at another."
    ),
}
"""Routes a browser element opens with a signed token in the query and no session at all."""

PLACEHOLDER_PARAMS: Final = (
    "alert_id",
    "client_id",
    "connection_id",
    "delivery_id",
    "group_id",
    "import_id",
    "name",
    "notification_id",
    "override_id",
    "repository_id",
    "schema_id",
    "session_id",
    "version_id",
)
"""Path parameters whose resource needs an outside system to exist, given an id no row holds.

Each workspace gets its own value, so the probe still proves the workspace boundary refuses
a foreign caller before any lookup, though not that the row lookup is scoped. `domain` is
the same kind of placeholder, shaped as a domain so it passes validation.
"""

QUERY_SCOPED: Final = {
    ("GET", "/api/workspaces/{workspace_id}/cycles/{cycle_id}"): "team_id",
    ("DELETE", "/api/workspaces/{workspace_id}/cycles/{cycle_id}"): "team_id",
    ("GET", "/api/workspaces/{workspace_id}/cycles/{cycle_id}/history"): "team_id",
    ("GET", "/api/workspaces/{workspace_id}/board/columns/{status_id}"): "team_id",
    ("GET", "/api/workspaces/{workspace_id}/comments/{comment_id}"): "issue_id",
    ("DELETE", "/api/workspaces/{workspace_id}/comments/{comment_id}"): "issue_id",
    ("GET", "/api/workspaces/{workspace_id}/attachments/{attachment_id}/download"): "issue_id",
    ("DELETE", "/api/workspaces/{workspace_id}/attachments/{attachment_id}"): "issue_id",
    ("DELETE", "/api/workspaces/{workspace_id}/projects/{project_id}/updates/{update_id}/reactions"): "emoji",
    ("DELETE", "/api/workspaces/{workspace_id}/initiatives/{initiative_id}/updates/{update_id}/reactions"): "emoji",
}
"""Routes that also need a required query parameter, named here, which the kit cannot send (PLAT-813).

With the caller's own workspace in the path they answer 422 before the handler runs, so the
second pass accepts that, and test_query_scoped_routes_refuse_another_workspaces_resources
sends them with the owner's query values.
"""

SWAPPED_BODIES: Final[dict[tuple[str, str], JsonValue]] = {
    ("POST", "/api/workspaces/{workspace_id}/issues/{issue_id}/comments"): {"body": "Isolation probe"},
    ("POST", "/api/workspaces/{workspace_id}/projects/{project_id}/links"): {"url": "https://example.com/probe"},
    ("POST", "/api/workspaces/{workspace_id}/agents/{agent_id}/api-keys"): {"name": "Probe", "scopes": ["issues:read"]},
    ("PUT", "/api/workspaces/{workspace_id}/projects/{project_id}/updates/{update_id}/reactions"): {
        "emoji": "\U0001f44d"
    },
    ("PUT", "/api/workspaces/{workspace_id}/initiatives/{initiative_id}/updates/{update_id}/reactions"): {
        "emoji": "\U0001f44d"
    },
    ("PUT", "/api/workspaces/{workspace_id}/drafts/new-issues/{draft_id}"): {
        "team_id": "01JB0000000000000000PROBE0",
        "title": "Probe",
    },
    ("POST", "/api/workspaces/{workspace_id}/agent-sessions/{session_id}/activities"): {
        "content": {"type": "thought", "body": "Probe"}
    },
}
"""Bodies for routes whose generated body fails validation once the caller passes the workspace check."""

DOMAIN_VERIFY: Final = "/api/workspaces/{workspace_id}/sso/domains/{domain}/verify"
"""Domain verification, where a domain is a global name rather than a row one workspace owns.

The second pass's generated body for adding a domain lists the other workspace's domain name
in the caller's own workspace, so verifying it there is the caller's own row and answers 409
when the TXT record is missing, which the test's DNS stand-in always says.
"""

ALIASED: Final[tuple[tuple[str, str, str], ...]] = (
    ("/initiatives/{initiative_id}", "update_id", "initiative_update_id"),
    ("/drafts/update-replies/initiatives/", "update_id", "initiative_update_id"),
    ("/project-labels/", "label_id", "project_label_id"),
)
"""Parameters whose name two resources share: a path fragment, the parameter, and the seeded key it means there.

The kit fills a parameter with one value per name, so without these an initiative's update
would be probed with a project update's id and a project label with an issue label's id, and
a refusal would prove only that the id does not exist.
"""

SELF_ONLY: Final = ("/api/workspaces/{workspace_id}/documents/{document_id}/subscribers/{user_id}",)
"""Routes a caller may only use on itself, probed with the caller's own user id on the owner's resource."""


class _RefusingSender:
    """Stands in for the outbound webhook sender and fails any attempt to send."""

    def __init__(self, *_args: object, **_kwargs: object) -> None:
        """Accept whatever the real sender is built with."""

    def post(self, url: str, *, body: bytes, headers: object, timeout: float) -> None:
        """Refuse to send.

        Args:
            url: The destination.
            body: The payload.
            headers: The headers.
            timeout: The timeout.

        Raises:
            AssertionError: Always, since no probe may reach a delivery.
        """
        del body, headers, timeout
        raise AssertionError(f"An isolation probe tried to deliver a webhook to {url}")


@dataclass
class _Seeded:
    """What seeding made in one workspace.

    Attributes:
        params: Path parameter values naming the workspace's resources.
        api_key: The plaintext secret of a workspace API key.
    """

    params: dict[str, str] = field(default_factory=dict)
    api_key: str = ""


class _Seeder:
    """Seeds each workspace once through its owner's client and remembers what it made."""

    def __init__(self) -> None:
        """Start with nothing seeded."""
        self.seeded: dict[str, _Seeded] = {}

    def of(self, tenant: Tenant) -> _Seeded:
        """The workspace's seeded resources, created on first use.

        Args:
            tenant: The workspace and its owner's client.

        Returns:
            What seeding made there.
        """
        if tenant.org.org_id not in self.seeded:
            self.seeded[tenant.org.org_id] = _seed_workspace(tenant)
        return self.seeded[tenant.org.org_id]

    def seed(self, tenant: Tenant) -> IsolationSeeding:
        """The kit's seeding hook: the workspace's own ids.

        Args:
            tenant: The workspace and its owner's client.

        Returns:
            The ids.
        """
        return IsolationSeeding(params=dict(self.of(tenant).params))

    def under_the_other_workspace(self, tenant: Tenant) -> IsolationSeeding:
        """The workspace's resource ids with the other workspace's id in the path (PLAT-806).

        Args:
            tenant: The workspace and its owner's client.

        Returns:
            The ids, `workspace_id` swapped.
        """
        other = next(workspace for workspace in WORKSPACES if workspace != tenant.org.org_id)
        return IsolationSeeding(params={**self.of(tenant).params, TENANT_PARAM: other})


def _seed_workspace(tenant: Tenant) -> _Seeded:
    """Create one of each resource in a workspace through its owner's client.

    Args:
        tenant: The workspace and its owner's client.

    Returns:
        The path parameters naming the resources, and an API key's secret.
    """
    owner = tenant.requester
    ws = f"/api/workspaces/{tenant.org.org_id}"
    letter = tenant.org.slug[-1]
    suffix = letter.upper()
    ids: dict[str, str] = {TENANT_PARAM: tenant.org.org_id, "user_id": tenant.owner_user_id}

    def create(path: str, body: JsonValue) -> dict[str, Any]:
        """Post one resource and answer its JSON.

        Args:
            path: The path under the workspace.
            body: The request body.

        Returns:
            The created resource.
        """
        response = owner.request("POST", f"{ws}{path}", json=body)
        assert 200 <= response.status_code < 300, f"Seeding {path} got {response.status_code}: {response.text}"
        answer = json.loads(response.text)
        assert isinstance(answer, dict), f"Seeding {path} answered {response.text}"
        return answer

    def put(name: str, answer: Mapping[str, Any], key: str | None = None) -> str:
        """Record one id under its path parameter name.

        Args:
            name: The path parameter.
            answer: The created resource.
            key: The field holding the id, when it is neither the parameter's own name nor `id`.

        Returns:
            The id.
        """
        value = next((answer[k] for k in (key, name, "id") if k and isinstance(answer.get(k), str)), None)
        assert isinstance(value, str), f"No {key or name} in {sorted(answer)}"
        ids[name] = value
        return value

    team_id = put("team_id", create("/teams", {"name": f"Iso {suffix}", "key_prefix": f"IS{suffix}"}), "id")
    team = f"/teams/{team_id}"
    issue = create("/issues", {"team_id": team_id, "title": f"Iso issue {suffix}"})
    issue_id = put("issue_id", issue)
    put("key", issue, "issue_key")
    put("issue_ref", issue, "issue_key")
    other_issue = create("/issues", {"team_id": team_id, "title": f"Iso other {suffix}"})
    project_id = put("project_id", create("/projects", {"name": f"Iso project {suffix}", "team_id": team_id}))
    other_project = create("/projects", {"name": f"Iso project two {suffix}", "team_id": team_id})
    initiative_id = put("initiative_id", create("/initiatives", {"name": f"Iso initiative {suffix}"}))
    put("document_id", create(f"{team}/documents", {"title": f"Iso doc {suffix}"}))
    put(
        "cycle_id",
        create("/cycles", {"team_id": team_id, "name": "Iso", "start_date": "2026-01-01", "end_date": "2026-01-14"}),
    )
    put("status_id", create("/statuses", {"name": f"Iso status {suffix}", "category": "started"}), "id")
    put("label_id", create("/labels", {"name": f"Iso label {suffix}", "color": "#112233"}), "id")
    put("project_label_id", create("/project-labels", {"name": f"Iso plabel {suffix}", "color": "#112233"}), "id")
    put("view_id", create("/views", {"name": f"Iso view {suffix}"}))
    dashboard_id = put("dashboard_id", create("/views/dashboards", {"name": f"Iso dash {suffix}"}))
    put("widget_id", create(f"/views/dashboards/{dashboard_id}/widgets", {}))
    customer_id = put("customer_id", create("/customers", {"name": f"Iso customer {suffix}"}))
    put("tier_id", create("/customers/tiers", {"name": f"Iso tier {suffix}"}))
    put("request_id", create(f"/issues/{issue_id}/customer-requests", {"customer_id": customer_id}))
    put("agent_id", create("/agents", {"name": f"iso-agent-{letter}"}))
    key = create("/api-keys", {"name": f"Iso key {suffix}", "scopes": ["issues:read"]})
    put("key_id", key)
    put(
        "webhook_id",
        create(
            "/webhooks", {"url": "https://example.com/hook", "label": f"Iso {suffix}", "resource_types": ["issues"]}
        ),
    )
    put(
        "channel_id",
        create(
            f"{team}/webhooks/channels",
            {"events": ["issue_created"], "url": f"https://hooks.slack.com/services/T000/B000/iso{letter}"},
        ),
    )
    template_id = put("template_id", create("/templates", {"name": f"Iso template {suffix}", "team_id": team_id}))
    put("milestone_id", create(f"/projects/{project_id}/milestones", {"name": f"Iso ms {suffix}"}))
    put("link_id", create(f"/projects/{project_id}/links", {"url": "https://example.com/link"}))
    put(
        "relation_id",
        create(
            f"/projects/{project_id}/relations",
            {"type": "blocks", "target_project_id": other_project.get("project_id") or other_project["id"]},
        ),
    )
    put("update_id", create(f"/projects/{project_id}/updates", {"health": "on_track", "body": f"Iso update {suffix}"}))
    put("comment_id", create(f"/issues/{issue_id}/comments", {"body": f"Iso comment {suffix}"}))
    create(f"/issues/{issue_id}/links", {"type": "relates_to", "target_issue_id": other_issue["id"]})
    schedule_id = put("schedule_id", create(f"{team}/oncall-schedules", {"name": f"Iso sched {suffix}"}))
    policy_id = put(
        "policy_id",
        create(
            f"{team}/escalation-policies",
            {"name": f"Iso pol {suffix}", "steps": [{"targets": [{"kind": "schedule", "id": schedule_id}]}]},
        ),
    )
    put(
        "integration_id",
        create(f"{team}/alert-integrations", {"name": f"Iso int {suffix}", "default_policy_id": policy_id}),
    )
    put(
        "recurring_id",
        create(f"{team}/recurring-issues", {"template_id": template_id, "frequency": "weekly", "weekdays": [0]}),
    )
    put("release_id", create(f"{team}/releases", {"name": f"Iso rel {suffix}"}))
    put("transition_id", create(f"{team}/github-transitions", {"trigger": "pr_opened"}))
    put("folder_id", create("/favorites/folders", {"name": f"Iso folder {suffix}"}))
    put("draft_id", create("/drafts/new-issues", {"team_id": team_id, "title": f"Iso draft {suffix}"}))
    put("invite_id", create("/invites", {"email": f"iso-{letter}@example.com", "role": "member"}))
    put("token_hash", create("/share-links", {"target_type": "issue", "target_id": issue_id}))
    put("export_id", create("/exports", {}))
    put("attachment_id", create("/attachments/url", {"issue_id": issue_id, "url": "https://example.com/a"}))
    initiative_update = create(
        f"/initiatives/{initiative_id}/updates", {"health": "on_track", "body": f"Iso iu {suffix}"}
    )
    put("initiative_update_id", initiative_update, key="update_id")
    for host, update in (
        (f"/projects/{ids['project_id']}", ids["update_id"]),
        (f"/initiatives/{initiative_id}", ids["initiative_update_id"]),
    ):
        reacted = owner.request("PUT", f"{ws}{host}/updates/{update}/reactions", json={"emoji": "\U0001f44d"})
        assert reacted.status_code == 200, f"React on {host}: {reacted.status_code} {reacted.text}"
    create("/favorites", {"kind": "issue", "target_id": issue_id})
    for index, name in enumerate(PLACEHOLDER_PARAMS):
        ids[name] = f"01JB0000000000000000IS{index:02d}X{suffix}"
    ids["domain"] = f"isolation-{letter}.example"
    create("/approved-domains", {"domain": ids["domain"]})
    create("/sso/domains", {"domain": ids["domain"]})
    for path, body in (
        (f"/drafts/{issue_id}", {"body": f"Iso comment draft {suffix}"}),
        (f"/drafts/documents/{ids['document_id']}", {"body": f"Iso doc draft {suffix}"}),
        (f"/drafts/updates/projects/{ids['project_id']}", {"body": f"Iso update draft {suffix}"}),
        (f"/drafts/updates/initiatives/{initiative_id}", {"body": f"Iso iu draft {suffix}"}),
        (f"/drafts/update-replies/projects/{ids['project_id']}/{ids['update_id']}", {"body": f"Iso reply {suffix}"}),
        (
            f"/drafts/update-replies/initiatives/{initiative_id}/{ids['initiative_update_id']}",
            {"body": f"Iso ir {suffix}"},
        ),
    ):
        saved = owner.request("PUT", f"{ws}{path}", json=body)
        assert saved.status_code == 200, f"PUT {path}: {saved.status_code} {saved.text}"
    return _Seeded(params=ids, api_key=str(key["secret"]))


def _routes(app: FastAPI) -> Iterator[tuple[Any, str, frozenset[str]]]:
    """Every route the app serves with its full path and methods.

    Args:
        app: The application.

    Yields:
        The route object, its path and its methods.
    """
    for context in iter_route_contexts(app.routes):
        yield context.original_route, context.path or "", frozenset(context.methods or ())


def _mark(route: Any, marker: dict[str, JsonValue], monkeypatch: pytest.MonkeyPatch) -> None:
    """Set the kit's marker on one route for this test only, since routers are shared module state.

    Args:
        route: The route.
        marker: The kit's `openapi_extra` marker.
        monkeypatch: Undoes the change after the test.
    """
    extra = getattr(route, "openapi_extra", None)
    current = dict(extra) if isinstance(extra, Mapping) else {}
    monkeypatch.setattr(route, "openapi_extra", {**current, **marker})


@pytest.fixture
def seeder() -> _Seeder:
    """The per-test seeder every fixture and direct test shares.

    Returns:
        The seeder.
    """
    return _Seeder()


@pytest.fixture
def isolation_app(repositories: Any, monkeypatch: pytest.MonkeyPatch) -> Iterator[FastAPI]:
    """Root A over the mocked tables, with exports, attachments and webhooks configured.

    Webhook hosts resolve to a public address without real DNS, and the outbound sender
    is replaced, so a probe that reached a delivery would still not leave the test.

    Args:
        repositories: A bundle carrying every repository.
        monkeypatch: Sets the environment the configured features read.

    Yields:
        The application.
    """
    from app.common.api.dependencies.repositories import bind_repositories
    from app.common.core.config import settings

    monkeypatch.setenv("WEBHOOK_SIGNING_KEY", SIGNING_KEY)
    monkeypatch.setattr("app.domains.integrations.outbound.ssrf.resolve_host", lambda _host, _port: [PUBLIC_ADDRESS])
    monkeypatch.setattr("app.domains.integrations.outbound.delivery.PinnedHttpsSender", _RefusingSender)
    monkeypatch.setattr("app.common.sso.domain_is_verified", lambda _domain, _token: False)
    reset_client_cache()
    boto3.client("s3", region_name="us-west-2").create_bucket(
        Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": "us-west-2"}
    )
    monkeypatch.setattr(settings, "ATTACHMENTS_BUCKET", BUCKET, raising=False)
    monkeypatch.setattr(settings, "AWS_REGION", "us-west-2", raising=False)
    monkeypatch.setattr(settings, "WORKSPACE_EXPORT_QUEUE_URL", "", raising=False)
    app = build_domain_app(list(DOMAINS.values()))
    bind_repositories(app, repositories)
    for route, path, _methods in _routes(app):
        if path.startswith(PUBLIC_PREFIXES):
            _mark(route, isolation_public(), monkeypatch)
        elif path in TOKEN_IN_QUERY:
            _mark(route, isolation_exempt(TOKEN_IN_QUERY[path]), monkeypatch)
    yield app
    reset_client_cache()


@pytest.fixture
def isolation_orgs(repositories: Any) -> tuple[IsolationOrg, ...]:
    """Two Business workspaces, each owned by its own user, as the kit's orgs.

    Business, so plan gated routes such as dashboards and SCIM reach their workspace check.

    Args:
        repositories: A bundle carrying every repository.

    Returns:
        The two orgs, with each workspace's name as its marker.
    """
    orgs: list[IsolationOrg] = []
    for index, (owner, workspace_id) in enumerate(zip(OWNERS, WORKSPACES, strict=True)):
        slug = f"isolation-{'ab'[index]}"
        repositories.users.create(
            User(id=owner, email=f"owner@{slug}.example", display_name=f"Owner {slug}", email_verified=True)
        )
        workspace = repositories.workspaces.create(
            Workspace(id=workspace_id, name=f"Isolation {slug}", slug=slug, plan=Plan.BUSINESS.value)
        )
        add_member(repositories, workspace_id, owner, "owner")
        org = Org(
            org_id=OrgId(workspace.id),
            slug=workspace.slug,
            name=workspace.name,
            status="active",
            created_at=datetime.now(UTC),
        )
        orgs.append(IsolationOrg(org=org, owner_user_id=owner, markers=(workspace.name,)))
    return tuple(orgs)


@pytest.fixture
def isolation_requester(isolation_app: FastAPI) -> Iterator[Callable[[IsolationOrg], Requester]]:
    """Build a client signed in as an org's owner.

    Args:
        isolation_app: The application under test.

    Yields:
        A function from an isolation org to its owner's client.
    """
    clients: list[TestClient] = []

    def build(org: IsolationOrg) -> Requester:
        """Build the owner's client.

        Args:
            org: The org.

        Returns:
            The client.
        """
        client = TestClient(isolation_app, raise_server_exceptions=False)
        sign_in(client, org.owner_user_id)
        clients.append(client)
        return client

    yield build
    for client in clients:
        client.close()


@pytest.fixture
def isolation_seed(seeder: _Seeder) -> IsolationSeed:
    """The seeding hook.

    Args:
        seeder: The shared seeder.

    Returns:
        The hook.
    """
    return seeder.seed


def _fixed(seeder: _Seeder, kind_param: str, kind: str, id_param: str) -> Callable[[Tenant], SeededResource]:
    """A case seed naming the workspace's issue by a fixed kind, which the hook cannot answer.

    The hook's values must differ between workspaces, and a kind such as `issue` is the same
    in both, so routes keyed by one take it from the case instead.

    Args:
        seeder: The shared seeder.
        kind_param: The path parameter holding the kind.
        kind: The kind.
        id_param: The path parameter holding the issue's id.

    Returns:
        The case seed.
    """

    def seed(tenant: Tenant) -> SeededResource:
        """Name the workspace's issue.

        Args:
            tenant: The owning workspace.

        Returns:
            The kind and the issue's id.
        """
        return SeededResource(path_params={kind_param: kind, id_param: seeder.of(tenant).params["issue_id"]})

    return seed


def _aliases(path: str) -> dict[str, str]:
    """The path parameters a route names by a shared name but means another seeded resource by.

    Args:
        path: The route's templated path.

    Returns:
        Each such parameter, mapped to the seeded key holding its resource's id.
    """
    return {param: key for fragment, param, key in ALIASED if fragment in path and f"{{{param}}}" in path}


def _alias_seed(seeder: _Seeder, path: str) -> Callable[[Tenant], SeededResource] | None:
    """A case seed naming the resources a route's aliased parameters mean.

    Args:
        seeder: The shared seeder.
        path: The route's templated path.

    Returns:
        The case seed, or None when no parameter of the route is aliased.
    """
    aliases = _aliases(path)
    if not aliases:
        return None

    def seed(tenant: Tenant) -> SeededResource:
        """Name the workspace's resources behind the aliased parameters.

        Args:
            tenant: The owning workspace.

        Returns:
            The aliased parameters' ids.
        """
        params = seeder.of(tenant).params
        return SeededResource(path_params={param: params[key] for param, key in aliases.items()})

    return seed


@pytest.fixture
def isolation_overrides(isolation_app: FastAPI, seeder: _Seeder) -> tuple[IsolationCase, ...]:
    """Cases for routes the default probe cannot drive.

    SCIM and the GitLab receiver answer only to their own bearer secret, so a signed in
    session's 401 is a refusal; their credentials are aimed across workspaces directly below
    and in `tests/domains/integrations/test_gitlab.py`. Favorites and reminders are keyed by
    a kind the hook cannot answer.

    Args:
        isolation_app: The application under test.
        seeder: The shared seeder.

    Returns:
        The cases.
    """
    cases: list[IsolationCase] = []
    for _route, path, methods in _routes(isolation_app):
        credential = path.startswith(("/api/scim/v2/", "/api/gitlab/webhooks/"))
        if not credential or "{" not in path:
            continue
        for method in sorted(methods):
            if method in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
                cases.append(IsolationCase(method=method, path=path, denied=CREDENTIAL_DENIED))
    favorite = _fixed(seeder, "kind", "issue", "target_id")
    reminder = _fixed(seeder, "entity_type", "issue", "entity_id")
    reminders = "/api/workspaces/{workspace_id}/inbox/entity-reminders/{entity_type}/{entity_id}"
    cases += [
        IsolationCase(
            method="DELETE", path="/api/workspaces/{workspace_id}/favorites/{kind}/{target_id}", seed=favorite
        ),
        IsolationCase(method="PUT", path=reminders, seed=reminder),
        IsolationCase(method="DELETE", path=reminders, seed=reminder),
    ]
    cases += [
        IsolationCase(method=method, path=path, seed=_alias_seed(seeder, path))
        for _route, path, methods in _routes(isolation_app)
        if _aliases(path)
        for method in sorted(methods & {"GET", "POST", "PUT", "PATCH", "DELETE"})
    ]
    return tuple(cases)


def test_no_route_reaches_another_workspaces_resources(isolation_report: IsolationReport) -> None:
    """Every route, as every workspace's owner on the other's resources, answers 403 or 404 and leaks nothing.

    Args:
        isolation_report: The kit's findings over the whole application.
    """
    assert_isolated(isolation_report)


def _names_a_resource(path: str) -> bool:
    """Whether a route names the workspace and something inside it.

    Args:
        path: The route's templated path.

    Returns:
        True when the path holds `workspace_id` and another parameter.
    """
    params = {part[1:-1] for part in path.split("/") if part.startswith("{") and part.endswith("}")}
    return TENANT_PARAM in params and len(params) > 1


def _swapped_cases(overrides: tuple[IsolationCase, ...], seeder: _Seeder) -> tuple[IsolationCase, ...]:
    """The cases for the second pass, where the caller passes its own workspace check.

    Args:
        overrides: The first pass's cases.
        seeder: The shared seeder.

    Returns:
        The first pass's cases, then bodies, self-only probes and the query scoped allowance.
    """

    def body_of(value: JsonValue) -> Callable[[SeededResource], JsonValue]:
        """A body builder answering a fixed body.

        Args:
            value: The body.

        Returns:
            The builder.
        """
        return lambda _resource: value

    def as_the_caller(tenant: Tenant) -> SeededResource:
        """Name the other workspace's owner, who is the caller when this workspace owns the resource.

        Args:
            tenant: The owning workspace.

        Returns:
            The caller's user id.
        """
        return SeededResource(path_params={"user_id": next(o for o in OWNERS if o != tenant.owner_user_id)})

    cases = list(overrides)
    cases += [
        IsolationCase(method=method, path=path, body=body_of(value), seed=_alias_seed(seeder, path))
        for (method, path), value in SWAPPED_BODIES.items()
    ]
    cases += [
        IsolationCase(method=method, path=path, seed=as_the_caller)
        for path in SELF_ONLY
        for method in ("PUT", "DELETE")
    ]
    cases.append(IsolationCase(method="POST", path=DOMAIN_VERIFY, denied=frozenset({403, 404, 409})))
    cases += [
        IsolationCase(method=method, path=path, denied=frozenset({403, 404, 422}), seed=_alias_seed(seeder, path))
        for method, path in QUERY_SCOPED
    ]
    return tuple(cases)


def _survives(tenant: Tenant, params: Mapping[str, str]) -> None:
    """Assert the workspace's seeded resources are all still there.

    Args:
        tenant: The workspace and its owner's client.
        params: The ids seeding made there.
    """
    ws = f"/api/workspaces/{tenant.org.org_id}"
    owner = tenant.requester
    for path in (
        f"/teams/{params['team_id']}",
        f"/issues/{params['issue_id']}",
        f"/projects/{params['project_id']}",
        f"/drafts/new-issues/{params['draft_id']}",
    ):
        assert owner.request("GET", ws + path).status_code == 200, path
    for path, key in (
        ("/labels", "label_id"),
        ("/invites", "invite_id"),
        ("/favorites", "folder_id"),
        (f"/issues/{params['issue_id']}/comments", "comment_id"),
        (f"/projects/{params['project_id']}/links", "link_id"),
        (f"/teams/{params['team_id']}/webhooks/channels", "channel_id"),
        ("/webhooks", "webhook_id"),
        ("/api-keys", "key_id"),
    ):
        assert params[key] in owner.request("GET", ws + path).text, path


def _read_back(app: FastAPI, owner: Tenant, template: str, path: str, query: Mapping[str, str] | None = None) -> str:
    """Assert the owner still reads the resource a refused delete named, answering what it read.

    The owner GETs the same path when the API serves one, and otherwise the nearest
    collection above it, which must still list the id in the path's last parameter.

    Args:
        app: The application under test.
        owner: The workspace that owns the resource, with its owner's client.
        template: The delete route's templated path.
        path: The delete's path with the owner's own workspace id.
        query: The query parameters the delete took, sent with the read as well.

    Returns:
        The body the owner read.

    Raises:
        AssertionError: When the resource is gone, or no route reads it.
    """
    readable = {route_path for _route, route_path, methods in _routes(app) if "GET" in methods}
    template_parts, parts = template.split("/"), path.split("/")
    if template in readable:
        response = owner.requester.request("GET", path, params=query)
        assert response.status_code == 200, f"GET {path}: {response.status_code}"
        return response.text
    last = max(index for index, part in enumerate(template_parts) if part.startswith("{"))
    for end in range(len(template_parts) - 1, 0, -1):
        if "/".join(template_parts[:end]) in readable:
            listing = owner.requester.request("GET", "/".join(parts[:end]), params=query)
            assert listing.status_code == 200, f"GET {'/'.join(parts[:end])}: {listing.status_code}"
            assert parts[last] in listing.text, f"{path} is gone from {'/'.join(parts[:end])}"
            return listing.text
    raise AssertionError(f"no route reads {template} back")


def test_no_route_reaches_another_workspaces_resources_through_its_own_workspace(
    isolation_app: FastAPI,
    isolation_tenants: tuple[Tenant, ...],
    isolation_overrides: tuple[IsolationCase, ...],
    seeder: _Seeder,
) -> None:
    """With its own workspace in the path and the other's resource ids, every route is refused (PLAT-806).

    An idempotent delete answers 204 here because it looks the id up only inside the caller's
    workspace, so afterwards the owner must still read every resource such a delete named.

    Args:
        isolation_app: The application under test.
        isolation_tenants: The two workspaces with their owners' clients.
        isolation_overrides: The cases for routes the default probe cannot drive.
        seeder: The shared seeder.
    """
    cases = _swapped_cases(isolation_overrides, seeder)
    report = check_app_isolation(isolation_app, isolation_tenants, seeder.under_the_other_workspace, cases)
    kept = tuple(result for result in report.results if _names_a_resource(result.case.path))
    assert len(kept) > 500
    assert all(result.intruder_org_id in result.path for result in kept if "/workspaces/" in result.path)
    refused = tuple(
        result for result in kept if not (result.case.method == "DELETE" and result.status == 204 and not result.leaked)
    )
    assert_isolated(IsolationReport(results=refused, unseeded=report.unseeded, exemptions=report.exemptions))
    owners = {tenant.org.org_id: tenant for tenant in isolation_tenants}
    for result in kept:
        if result.case.method == "DELETE" and result.status == 204:
            own_path = result.path.replace(result.intruder_org_id, result.owner_org_id)
            _read_back(isolation_app, owners[result.owner_org_id], result.case.path, own_path)
    for tenant in isolation_tenants:
        _survives(tenant, seeder.of(tenant).params)


def test_query_scoped_routes_refuse_another_workspaces_resources(
    isolation_app: FastAPI, isolation_tenants: tuple[Tenant, ...], seeder: _Seeder
) -> None:
    """Routes that need a query parameter refuse the other workspace's ids under either path (PLAT-813).

    Args:
        isolation_app: The application under test.
        isolation_tenants: The two workspaces with their owners' clients.
        seeder: The shared seeder.
    """
    owner, intruder = isolation_tenants
    ids = seeder.of(owner).params
    seeder.of(intruder)
    for (method, template), query in QUERY_SCOPED.items():
        values = {**ids, **{param: ids[key] for param, key in _aliases(template).items()}}
        params = {query: values.get(query, "\U0001f44d")}
        own_path = template
        for name, value in values.items():
            own_path = own_path.replace(f"{{{name}}}", value)
        before = _read_back(isolation_app, owner, template, own_path, params) if method == "DELETE" else ""
        for workspace in (owner.org.org_id, intruder.org.org_id):
            path = own_path.replace(owner.org.org_id, workspace)
            response = intruder.requester.request(method, path, params=params)
            assert response.status_code in {403, 404}, f"{method} {path}: {response.status_code} {response.text}"
            assert owner.org.name not in response.text
        if method == "DELETE":
            assert _read_back(isolation_app, owner, template, own_path, params) == before, own_path
    _survives(owner, ids)


def _bearer(isolation_app: FastAPI, secret: str) -> TestClient:
    """A client that carries no session, only a bearer credential.

    Args:
        isolation_app: The application under test.
        secret: The credential.

    Returns:
        The client.
    """
    client = TestClient(isolation_app, raise_server_exceptions=False)
    client.headers["Authorization"] = f"Bearer {secret}"
    return client


def test_an_api_key_reaches_only_its_own_workspace(
    isolation_app: FastAPI, isolation_tenants: tuple[Tenant, ...], seeder: _Seeder
) -> None:
    """Workspace B's API key opens B's issue and none of A's, under either workspace's path.

    Args:
        isolation_app: The application under test.
        isolation_tenants: The two workspaces with their owners' clients.
        seeder: The shared seeder.
    """
    owner, intruder = (seeder.of(tenant) for tenant in isolation_tenants)
    with _bearer(isolation_app, intruder.api_key) as client:
        own = f"/api/workspaces/{intruder.params[TENANT_PARAM]}/issues/{intruder.params['issue_id']}"
        assert client.get(own).status_code == 200
        for workspace in (owner.params[TENANT_PARAM], intruder.params[TENANT_PARAM]):
            response = client.get(f"/api/workspaces/{workspace}/issues/{owner.params['issue_id']}")
            assert response.status_code in CREDENTIAL_DENIED
            assert owner.params["issue_id"] not in response.text
        listing = client.get(f"/api/workspaces/{owner.params[TENANT_PARAM]}/issues")
        assert listing.status_code in CREDENTIAL_DENIED


def test_a_scim_token_reaches_only_its_own_workspace(
    isolation_app: FastAPI, isolation_tenants: tuple[Tenant, ...]
) -> None:
    """Workspace B's SCIM token lists B's directory, and A's owner is neither listed, readable nor removable.

    Args:
        isolation_app: The application under test.
        isolation_tenants: The two workspaces with their owners' clients.
    """
    owner, intruder = isolation_tenants
    minted = intruder.requester.request(
        "POST", f"/api/workspaces/{intruder.org.org_id}/sso/scim/tokens", json={"name": "Okta"}
    )
    assert minted.status_code == 201, minted.text
    secret = json.loads(minted.text)["secret"]
    with _bearer(isolation_app, secret) as client:
        listing = client.get("/api/scim/v2/Users")
        assert listing.status_code == 200
        assert owner.owner_user_id not in listing.text
        assert owner.org.org_id not in listing.text
        assert client.get(f"/api/scim/v2/Users/{owner.owner_user_id}").status_code == 404
        assert client.delete(f"/api/scim/v2/Users/{owner.owner_user_id}").status_code == 404
    still = owner.requester.request("GET", f"/api/workspaces/{owner.org.org_id}/members")
    assert owner.owner_user_id in still.text


def test_a_cycle_feed_token_opens_only_its_own_workspace(
    isolation_app: FastAPI, isolation_tenants: tuple[Tenant, ...], seeder: _Seeder
) -> None:
    """Workspace B's calendar feed token opens B's feed and is refused on A's team, under either path.

    Args:
        isolation_app: The application under test.
        isolation_tenants: The two workspaces with their owners' clients.
        seeder: The shared seeder.
    """
    owner, intruder = isolation_tenants
    owner_team = seeder.of(owner).params["team_id"]
    intruder_team = seeder.of(intruder).params["team_id"]
    minted = intruder.requester.request(
        "POST", f"/api/workspaces/{intruder.org.org_id}/cycles/calendar-feed", json={"team_id": intruder_team}
    )
    assert minted.status_code == 200, minted.text
    token = json.loads(minted.text)["url"].split("token=", 1)[1]
    with TestClient(isolation_app, raise_server_exceptions=False) as client:
        own = f"/api/workspaces/{intruder.org.org_id}/teams/{intruder_team}/cycles.ics"
        assert client.get(own, params={"token": token}).status_code == 200
        for workspace in (owner.org.org_id, intruder.org.org_id):
            foreign = client.get(f"/api/workspaces/{workspace}/teams/{owner_team}/cycles.ics", params={"token": token})
            assert foreign.status_code == 404
            assert owner.org.name not in foreign.text
