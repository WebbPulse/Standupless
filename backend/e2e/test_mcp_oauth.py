"""The M6 MCP authorization flow, driven end to end against the deployed stage.

Nothing else in the suite proves an MCP client can connect. The generic groups probe
`/api/mcp` anonymously and get the 401 challenge, which says the route exists and says
nothing about whether the handshake behind it works. The flow that matters is the one a
desktop MCP client performs on first connect: read the protected resource document, find
the authorization server, register itself, send the user through `/authorize`, exchange
the code at `/token` with its PKCE verifier, and only then call `/api/mcp`. Every step
has to work for the feature to exist, and every step is a different component.

The credential this produces is the one thing that reaches `/api/mcp` at all. A session
JWT carries no tenant claim and is refused on purpose, so before this flow existed there
was no way for a run to hold an MCP token, which is why the three `/api/mcp` routes sat
in the coverage allowlist. They come out with this module.

Every call goes through the shared `E2EClient`, the form encoded ones included: from
webbpulse 0.53.0 its `data=` sends `application/x-www-form-urlencoded`, which is what
`/token` and the consent post require of an RFC 6749 client. That keeps the pacing, the
gate header, the 429 retry and the access log record on these requests like every other
request the suite makes, so a failure here is traceable to a gateway entry rather than
invisible. The client never follows a redirect, which this flow depends on: the consent
post answers 303 and the authorization code is in that `Location`, pointing at a loopback
port nothing binds.

The whole sequence is one case. Splitting it would mean either repeating the registration
and consent for every assertion, which multiplies writes against a shared stage, or
passing a live token between cases through a session fixture, which hides which step
broke. One case that fails at the step that broke is the more useful failure.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import re
import secrets
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any, Final
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from seeded_workspace import WORKSPACE_SLUG, find_seeded_workspace
from test_triage import _grant_standard
from webbpulse.e2e import E2EEnvironment
from webbpulse.e2e.client import E2EClient
from webbpulse.e2e.identity import login, refresh
from webbpulse.e2e.xdist import worker_id

WRITES = pytest.mark.e2e_writes

REDIRECT_URI = "http://127.0.0.1:41999/callback"
"""The loopback callback an MCP client registers, which is never actually fetched.

Loopback with a port is what a desktop client uses and what the package's redirect
validation accepts. The flow reads the code out of the 303's `Location` rather than
following it, so nothing listens here.
"""

EXPECTED_TOOLS = frozenset(
    {
        "add_comment",
        "add_issues_to_cycle",
        "add_team_member",
        "archive_issue",
        "assign_issue",
        "backfill_releases",
        "bulk_update_issues",
        "create_channel",
        "create_cycle",
        "create_issue",
        "duplicate_issue",
        "create_issue_relation",
        "create_label",
        "create_milestone",
        "create_project",
        "convert_issue_to_project",
        "create_project_relation",
        "create_project_update",
        "create_status",
        "create_team",
        "create_view",
        "create_workspace_label",
        "create_workspace_status",
        "delete_channel",
        "delete_cycle",
        "delete_issue_relation",
        "delete_label",
        "delete_milestone",
        "convert_milestone_to_project",
        "create_project_link",
        "update_project_link",
        "delete_project_link",
        "delete_notification",
        "delete_all_notifications",
        "delete_project",
        "archive_project",
        "unarchive_project",
        "delete_project_relation",
        "delete_project_update",
        "delete_status",
        "delete_team",
        "retire_team",
        "unretire_team",
        "delete_view",
        "export_workspace",
        "delete_workspace_label",
        "delete_workspace_status",
        "get_cycle",
        "get_insights",
        "get_issue",
        "get_project",
        "get_standup",
        "get_team",
        "get_team_email_intake",
        "get_team_github_sync",
        "get_triage_summary",
        "get_workspace",
        "list_agents",
        "get_agent",
        "get_workspace_export",
        "get_workspace_import",
        "import_linear_workspace",
        "preview_issue_import",
        "import_issues_from_file",
        "list_linear_teams",
        "list_github_import_repositories",
        "import_github_issues",
        "list_shortcut_teams",
        "preview_shortcut_import",
        "import_shortcut_workspace",
        "list_asana_projects",
        "preview_asana_import",
        "import_asana_workspace",
        "list_jira_projects",
        "preview_jira_import",
        "import_jira_workspace",
        "cancel_workspace_import",
        "invite_member",
        "join_team",
        "leave_team",
        "list_channels",
        "list_comments",
        "list_github_thread_targets",
        "sync_comment_thread",
        "unsync_comment_thread",
        "resolve_comment_thread",
        "unresolve_comment_thread",
        "list_cycles",
        "list_github_transitions",
        "list_invites",
        "list_issue_activity",
        "list_issue_description_versions",
        "restore_issue_description",
        "list_issue_relations",
        "list_issue_subscribers",
        "list_issues",
        "list_labels",
        "list_my_issues",
        "list_my_reviews",
        "list_notifications",
        "list_project_relations",
        "list_project_milestones",
        "list_project_activity",
        "list_project_updates",
        "list_project_update_comments",
        "add_project_update_comment",
        "react_to_project_update",
        "list_projects",
        "list_project_labels",
        "create_project_label",
        "update_project_label",
        "delete_project_label",
        "list_project_statuses",
        "create_project_status",
        "list_statuses",
        "list_team_members",
        "list_teams",
        "list_triage_issues",
        "list_users",
        "list_views",
        "list_favorites",
        "add_favorite",
        "remove_favorite",
        "reorder_favorites",
        "create_favorite_folder",
        "rename_favorite_folder",
        "delete_favorite_folder",
        "set_comment_draft",
        "get_comment_draft",
        "list_comment_drafts",
        "delete_comment_draft",
        "set_update_draft",
        "get_update_draft",
        "delete_update_draft",
        "save_issue_draft",
        "get_issue_draft",
        "list_issue_drafts",
        "delete_issue_draft",
        "list_workspace_labels",
        "list_workspace_exports",
        "list_audit_events",
        "list_workspace_members",
        "list_workspace_statuses",
        "mark_all_notifications_read",
        "mark_notification_read",
        "mark_notification_unread",
        "merge_labels",
        "merge_workspace_labels",
        "move_issue",
        "override_team_label",
        "override_team_status",
        "remove_issues_from_cycle",
        "remove_member",
        "suspend_member",
        "reactivate_member",
        "remove_team_member",
        "reset_team_label_override",
        "reset_team_status_override",
        "revoke_invite",
        "list_approved_domains",
        "add_approved_domain",
        "remove_approved_domain",
        "search_issues",
        "set_github_transitions",
        "set_standup_note",
        "set_my_status",
        "set_issue_reminder",
        "list_issue_reminders",
        "cancel_issue_reminder",
        "set_reminder",
        "list_reminders",
        "cancel_reminder",
        "get_team_notification_subscription",
        "set_team_notification_subscription",
        "snooze_notification",
        "start_cycle_today",
        "end_cycle_today",
        "subscribe_to_issue",
        "subscribe_to_view",
        "test_channel",
        "triage_issue",
        "unarchive_issue",
        "restore_issue",
        "list_deleted_issues",
        "unsubscribe_from_issue",
        "unsubscribe_from_view",
        "update_channel",
        "update_cycle",
        "update_issue",
        "update_label",
        "update_member_role",
        "update_milestone",
        "update_project",
        "update_project_update",
        "update_standup_settings",
        "update_status",
        "update_team",
        "update_team_archive_settings",
        "update_team_auto_close_settings",
        "update_team_cycle_settings",
        "update_team_display_defaults",
        "update_team_email_intake",
        "update_team_github_sync",
        "pin_team_repository",
        "update_team_member_role",
        "update_team_parent_auto_close_settings",
        "update_team_sla_settings",
        "update_team_triage_settings",
        "update_view",
        "update_workspace",
        "update_workspace_display_defaults",
        "update_workspace_label",
        "update_workspace_status",
        "list_releases",
        "get_release",
        "create_release",
        "advance_release",
        "update_release",
        "add_issues_to_release",
        "remove_issue_from_release",
        "delete_release",
        "get_release_pipeline",
        "set_release_pipeline",
        "list_initiatives",
        "get_initiative",
        "get_initiative_progress",
        "create_initiative",
        "update_initiative",
        "delete_initiative",
        "add_project_to_initiative",
        "remove_project_from_initiative",
        "list_initiative_updates",
        "create_initiative_update",
        "update_initiative_update",
        "delete_initiative_update",
        "list_pulse",
        "mark_pulse_read",
        "follow_project",
        "unfollow_project",
        "follow_initiative",
        "unfollow_initiative",
        "list_documents",
        "get_document",
        "create_document",
        "update_document",
        "delete_document",
        "list_document_versions",
        "restore_document_version",
        "list_customers",
        "list_customer_statuses",
        "list_customer_tiers",
        "create_customer",
        "update_customer",
        "merge_customers",
        "delete_customer",
        "create_customer_request",
        "list_customer_requests",
        "update_customer_request",
        "delete_customer_request",
        "list_templates",
        "create_template",
        "update_template",
        "delete_template",
        "list_recurring_issues",
        "create_recurring_issue",
        "update_recurring_issue",
        "delete_recurring_issue",
        "list_agent_profiles",
        "list_agent_profile_versions",
        "get_agent_profile",
        "save_agent_profile",
        "delete_agent_profile",
        "list_dashboards",
        "get_dashboard",
        "create_dashboard",
        "update_dashboard",
        "delete_dashboard",
        "update_comment",
        "delete_comment",
        "add_comment_reaction",
        "remove_comment_reaction",
        "list_issue_links",
        "create_issue_link",
        "update_issue_link",
        "delete_issue_link",
        "get_attachment",
        "delete_attachment",
        "upload_attachment",
        "create_attachment_upload",
        "commit_attachment_upload",
        "list_agent_sessions",
        "get_agent_session",
        "create_agent_session",
        "append_agent_activity",
        "update_agent_session",
        "update_agent",
    }
)
"""The MCP tool set, named here so a silent addition fails.

An extra tool on the list is a new capability handed to every connected agent, which is
worth failing a deploy over rather than discovering from a model calling it.
"""

PIXEL_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"
)
"""A one pixel PNG, the smallest real image an upload can carry."""

MAX_INLINE_IMAGE_BYTES = 3 * 1024 * 1024
"""The largest image `get_attachment` returns inline, mirrored from the backend."""

EXPECTED_SCOPES = frozenset(
    {
        "issues:read",
        "issues:write",
        "comments:write",
        "agent_sessions:read",
        "agent_sessions:write",
        "teams:read",
        "teams:write",
        "members:read",
        "members:write",
        "statuses:read",
        "statuses:write",
        "labels:read",
        "labels:write",
        "projects:read",
        "projects:write",
        "milestones:read",
        "milestones:write",
        "cycles:read",
        "cycles:write",
        "releases:read",
        "releases:write",
        "views:read",
        "views:write",
        "notifications:read",
        "notifications:write",
        "settings:read",
        "settings:write",
        "admin",
    }
)
"""The scopes `MCP_SCOPES` pins, which both discovery documents must advertise."""

_HIDDEN_INPUT = re.compile(
    r"""<input\s+type="hidden"\s+name="(?P<name>[^"]+)"\s+value="(?P<value>[^"]*)"\s*>""",
    re.IGNORECASE,
)


def _pkce_pair() -> "tuple[str, str]":
    """A fresh PKCE verifier and its S256 challenge, base64url with no padding.

    Generated per run rather than fixed, because a verifier checked into a repository is
    a verifier every other caller can replay against a code they intercepted.
    """
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii").rstrip("=")
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return verifier, base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def _hidden_fields(body: str) -> "dict[str, str]":
    """Every hidden input on the consent form, unescaped, keyed by name.

    The form carries an HMAC over these exact values, so they are replayed as rendered
    rather than rebuilt: a field this test reconstructed would be a field whose signature
    no longer matches, and the refusal would look like a server fault.
    """
    return {
        html.unescape(match.group("name")): html.unescape(match.group("value"))
        for match in _HIDDEN_INPUT.finditer(body)
    }


def _offered_tenants(body: str) -> "list[str]":
    """Every workspace id the consent screen offers, in the order it renders them.

    From webbpulse 0.64.0 the picker is a set of radio inputs; an older package rendered
    a select, which is still read so either page parses. An empty list is a meaningful
    answer rather than a parse failure: the screen offers no input when the account has
    no workspace whose membership delegates a scope.
    """
    radios = re.findall(r"""<input\s+type="radio"\s+name="tenant_id"\s+value="([^"]*)"[^>]*>""", body)
    if radios:
        return [html.unescape(value) for value in radios]
    match = re.search(r"""<select\s+name="tenant_id"[^>]*>(?P<options>.*?)</select>""", body, re.DOTALL)
    if match is None:
        return []
    return [html.unescape(value) for value in re.findall(r"""<option\s+value="([^"]*)\"""", match.group("options"))]


def _first_tenant(body: str) -> str:
    """The workspace the consent screen preselects, or an empty string when it offers none."""
    offered = _offered_tenants(body)
    return offered[0] if offered else ""


def _run_tenant(body: str, workspace: "dict[str, Any]") -> str:
    """The run-owned workspace's id, failing when the consent screen does not offer it.

    The screen preselects the caller's oldest membership, which is whatever workspace
    another module on this worker happened to create first. Binding to that made the
    flow read and write a tenant it does not own, and made its team assertions depend
    on test order, so the token is bound to the workspace this module created instead.
    """
    workspace_id = str(workspace["id"])
    offered = _offered_tenants(body)
    assert workspace_id in offered, (
        f"the consent screen offered {offered}, which leaves out workspace {workspace_id} this run "
        "created. A token can only ever be bound to a workspace whose membership delegates at least "
        "one MCP scope, so this is where that intersection broke."
    )
    return workspace_id


def _call_mcp(client: Any, token: str, method: str, request_id: int) -> Any:
    """One JSON-RPC call to `/api/mcp`, returning the raw response for the caller to judge.

    Separate from `_rpc` because the first call of the flow has to distinguish a refusal
    from a protocol error, and `_rpc` treats any non-200 as a transport failure. Sent
    through the shared client either way, so the route is recorded for coverage.
    """
    return client.with_token(token).post(
        "/api/mcp",
        json={"jsonrpc": "2.0", "id": request_id, "method": method},
        headers={"content-type": "application/json"},
    )


def _rpc(client: Any, token: str, method: str, request_id: int, params: Any = None) -> "dict[str, Any]":
    """One JSON-RPC call to `/api/mcp` with the MCP token, failing on a transport refusal.

    Sent through the shared client so the call is recorded for route coverage. A JSON-RPC
    error is returned rather than raised, because the caller asserts on it: the endpoint
    answers 200 with an `error` member for a protocol failure, and treating that as a
    transport failure would hide what the server actually said.
    """
    payload: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params is not None:
        payload["params"] = params
    response = client.with_token(token).post(
        "/api/mcp",
        json=payload,
        headers={"content-type": "application/json"},
    )
    if response.status_code != 200:
        pytest.fail(
            f"MCP {method} answered {response.status_code} with the OAuth token this flow minted: {response.text[:400]}"
        )
    return dict(response.json())


@pytest.fixture(scope="session")
def mcp_resource(anon: Any) -> str:
    """The resource identifier, read from the discovery document rather than rebuilt.

    RFC 8707 compares `resource` as a string, so the value has to be the deployment's own
    `IDENTITY_MCP_RESOURCE_URL` character for character. Rebuilding it from the API base URL
    looks equivalent and is not: a stack configured with `localhost` refuses a request naming
    `127.0.0.1`, and the refusal reads as a broken authorization server rather than as two
    spellings of one host. A real client reads this document for the same reason.
    """
    response = anon.get("/api/auth/.well-known/oauth-protected-resource")
    if response.status_code != 200:
        pytest.fail(
            f"the protected resource document answered {response.status_code}, so the resource "
            f"identifier this flow must name is unknown: {response.text[:400]}"
        )
    return str(response.json()["resource"])


@pytest.fixture(scope="session")
def mcp_workspace(api: Any, e2e_env: Any, request: pytest.FixtureRequest, schedule_workspace_deletion: Any) -> "Any":
    """A workspace and team this run owns, so consent binds the token to a known tenant.

    Its own rather than borrowed from another module, because every module on a worker
    signs in as the same user and the consent screen preselects whichever workspace was
    created first. The team is created here for the same reason: a new workspace has
    none, and the tool calls below need one that exists whatever ran before them. The
    name carries the worker id because a slug is claimed across every tenant, and the
    teardown schedules the deletion, since there is no route that deletes at once.
    """
    worker = worker_id(request.config)
    prefix = e2e_env.resource_prefix if worker == "master" else f"{e2e_env.resource_prefix}{worker}-"
    body = {"name": f"{prefix}mcp-oauth", "slug": f"{prefix}mcp".replace("_", "-")[-40:].strip("-")}
    response = api.post("/api/workspaces", json=body)
    if response.status_code not in (200, 201):
        pytest.fail(f"creating the workspace for the MCP flow answered {response.status_code}: {response.text[:400]}")
    created = dict(response.json())
    teams = f"/api/workspaces/{created['id']}/teams"
    team = api.post(teams, json={"name": f"{prefix}mcp-team", "key_prefix": "MCP"})
    if team.status_code not in (200, 201):
        pytest.fail(f"creating the team for the MCP flow answered {team.status_code}: {team.text[:400]}")
    created["team"] = dict(team.json())
    yield created
    api.delete(f"{teams}/{created['team']['id']}")
    schedule_workspace_deletion(created["id"])


class TestMcpDiscovery:
    """The two documents an MCP client reads before it can do anything else."""

    def test_the_protected_resource_document_names_this_api_and_its_authorization_server(
        self, anon: Any, e2e_env: Any
    ) -> None:
        """RFC 9728 discovery: the resource names itself, its server and its scopes.

        Read under the issuer prefix rather than at the origin root. The package serves both
        documents under the issuer, and `terraform/apigateway.tf` also declares root level
        route keys for them which answer 404 on the deployed stage. That mismatch is recorded
        in the pull request rather than asserted here: this case is about the document a
        client actually reaches, which is the one the challenge header points at.
        """
        response = anon.get("/api/auth/.well-known/oauth-protected-resource")
        assert response.status_code == 200, (
            f"the protected resource document answered {response.status_code}. An MCP client "
            f"reads this first and cannot discover the authorization server without it: {response.text[:400]}"
        )
        document = response.json()
        assert str(document["resource"]).rstrip("/").endswith("/api/mcp"), (
            f"the document's resource is {document['resource']!r}, which is not this API's MCP endpoint. "
            "A token bound to that audience would be refused by the resource it was minted for."
        )
        servers = [str(value).rstrip("/") for value in document["authorization_servers"]]
        assert servers, "the document advertises no authorization server, so discovery stops here."
        assert all(server.endswith("/api/auth") for server in servers), (
            f"the advertised authorization servers are {servers}, which are not this stage's issuer."
        )
        assert EXPECTED_SCOPES.issubset(set(document["scopes_supported"])), (
            f"the document advertises {sorted(document['scopes_supported'])}, which is missing one of the "
            f"scopes the contract fixes: {sorted(EXPECTED_SCOPES)}."
        )

    def test_the_authorization_server_document_names_the_three_endpoints_the_flow_uses(self, anon: Any) -> None:
        """RFC 8414 discovery: registration, authorization and token, plus S256.

        The three endpoints are asserted by path suffix rather than by exact URL, so the case
        reads the same against staging and a local stack. What matters is that the document
        points at the endpoints this flow then drives, and that PKCE S256 is offered: a server
        advertising `plain` would be offering a challenge that proves nothing.
        """
        response = anon.get("/api/auth/.well-known/oauth-authorization-server")
        assert response.status_code == 200, (
            f"the authorization server document answered {response.status_code}: {response.text[:400]}"
        )
        document = response.json()
        for key, suffix in (
            ("registration_endpoint", "/register-client"),
            ("authorization_endpoint", "/authorize"),
            ("token_endpoint", "/token"),
        ):
            assert str(document[key]).endswith(suffix), (
                f"{key} is {document[key]!r}, which does not end in {suffix!r}. A client follows this "
                "document rather than guessing paths, so a wrong one strands it here."
            )
        assert "S256" in document["code_challenge_methods_supported"], (
            "the server does not advertise S256, so a client has no proof of possession method to use."
        )


class TestMcpOAuthFlow:
    """The whole authorization code flow, from registration to a tool list."""

    @WRITES
    def test_a_registered_client_authorizes_and_calls_the_mcp_endpoint(
        self,
        anon: Any,
        api: Any,
        mcp_resource: str,
        mcp_workspace: "dict[str, Any]",
    ) -> None:
        """Register, authorize, consent, exchange, then initialize and list tools.

        This is the connect sequence a desktop MCP client performs, in order, against the
        deployed stage. Each step asserts on the step's own failure mode, so a break reports
        which component refused rather than a tool list that never arrived.

        The authorization request and the consent post go through `api` rather than `anon`,
        because `/authorize` resolves the subject through the same path every other identity
        route uses and answers 401 to an anonymous caller by design. A browser would carry a
        session cookie here; `api` carries the bearer the run already signed in with.
        Registration and both token exchanges go through `anon`, because an RFC 6749 public
        client holds no credential at those endpoints and a bearer there would prove nothing.

        The last step spends the token, which is the assertion the rest of the flow exists
        to reach. The gateway verifies nothing on `/api/mcp` by design, so a 200 there is
        proof that the integrations function verified the bearer itself against the
        issuer's published key set.
        """
        verifier, challenge = _pkce_pair()

        registration = anon.post(
            "/api/auth/register-client",
            json={
                "client_name": "webbpulse e2e mcp client",
                "redirect_uris": [REDIRECT_URI],
                "token_endpoint_auth_method": "none",
                "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"],
            },
        )
        assert registration.status_code == 201, (
            f"dynamic client registration answered {registration.status_code}. An MCP client that "
            f"cannot register cannot connect at all: {registration.text[:400]}"
        )
        client_id = str(registration.json()["client_id"])
        assert "client_secret" not in registration.json(), (
            "the registration response carries a client_secret. This server registers public PKCE "
            "clients, and a secret shipped inside a desktop client is a published credential."
        )

        state = secrets.token_urlsafe(16)
        authorize = api.get(
            "/api/auth/authorize",
            params={
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": REDIRECT_URI,
                "resource": mcp_resource,
                "scope": " ".join(sorted(EXPECTED_SCOPES)),
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            },
        )
        assert authorize.status_code == 200, (
            f"/authorize answered {authorize.status_code} for the signed in e2e user, so the consent "
            f"screen never rendered: {authorize.text[:400]}"
        )

        fields = _hidden_fields(authorize.text)
        assert "signature" in fields, (
            "the consent form carries no signature field, so the post below could not be accepted. "
            f"fields were {sorted(fields)}."
        )
        tenant_id = _run_tenant(authorize.text, mcp_workspace)

        consent = api.post(
            "/api/auth/authorize/consent",
            data={**fields, "decision": "allow", "tenant_id": tenant_id},
        )
        assert consent.status_code == 303, (
            f"the consent post answered {consent.status_code} rather than redirecting with a code: {consent.text[:400]}"
        )
        redirected = parse_qs(urlsplit(consent.headers["location"]).query)
        assert "error" not in redirected, (
            f"consent redirected with an error rather than a code: {redirected.get('error')} "
            f"{redirected.get('error_description')}"
        )
        code = redirected["code"][0]
        assert redirected.get("state", [""])[0] == state, (
            "the redirect came back with a different state than the one sent, which is the CSRF "
            "check a client performs before it exchanges anything."
        )

        exchange = anon.post(
            "/api/auth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": REDIRECT_URI,
                "client_id": client_id,
                "code_verifier": verifier,
                "resource": mcp_resource,
            },
        )
        assert exchange.status_code == 200, (
            f"the code exchange answered {exchange.status_code}, so the PKCE verifier, the code or the "
            f"resource was refused: {exchange.text[:400]}"
        )
        token_body = exchange.json()
        assert token_body.get("token_type", "").lower() == "bearer", (
            f"the token response names token_type {token_body.get('token_type')!r} rather than Bearer."
        )
        access_token = str(token_body["access_token"])

        spent = anon.post(
            "/api/auth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": REDIRECT_URI,
                "client_id": client_id,
                "code_verifier": verifier,
                "resource": mcp_resource,
            },
        )
        assert spent.status_code == 400, (
            f"replaying the authorization code answered {spent.status_code} rather than refusing it. "
            "An authorization code is single use, and a reusable one is replayable by anyone who "
            "reads it out of a redirect."
        )

        served = _call_mcp(api, access_token, "initialize", 1)
        assert served.status_code != 401, (
            "the authorization server minted a correct MCP token and /api/mcp refused it. The gateway "
            "declares ANY /api/mcp with authorization_type NONE, deliberately, so the endpoint can "
            "answer the discovery challenge itself, which means the integrations function verifies the "
            "bearer in process against the issuer's published keys. A 401 here means that verification "
            "did not run or did not pass: check that the function carries IDENTITY_ISSUER and "
            "IDENTITY_MCP_RESOURCE_URL, and that the latter is character for character the resource "
            f"this flow named, {mcp_resource!r}. Response: {served.text[:400]}"
        )

        assert served.status_code == 200, (
            f"MCP initialize answered {served.status_code} with the OAuth token this flow minted: {served.text[:400]}"
        )
        initialized = dict(served.json())
        assert "error" not in initialized, f"MCP initialize returned an error: {initialized['error']}"
        info = initialized["result"]["serverInfo"]
        assert info["name"] == "standupless", f"the server introduced itself as {info['name']!r}."
        assert initialized["result"]["capabilities"].get("tools") is not None, (
            "the handshake advertises no tools capability, so a client would never call tools/list."
        )

        listed = _rpc(api, access_token, "tools/list", 2)
        assert "error" not in listed, f"MCP tools/list returned an error: {listed['error']}"
        names = {str(tool["name"]) for tool in listed["result"]["tools"]}
        assert names == EXPECTED_TOOLS, (
            f"the tool list is {sorted(names)}, which is not the expected tool set: "
            f"{sorted(EXPECTED_TOOLS)}. Missing: {sorted(EXPECTED_TOOLS - names)}. "
            f"Unexpected: {sorted(names - EXPECTED_TOOLS)}."
        )

        members = _rpc(api, access_token, "tools/call", 3, {"name": "list_users", "arguments": {}})
        assert "error" not in members, f"MCP list_users returned an error: {members['error']}"
        assert members["result"]["isError"] is False, f"list_users refused: {members['result']['content']}"
        listed_users = json.loads(members["result"]["content"][0]["text"])["users"]
        assert listed_users, "list_users answered no members for the workspace this flow created."

        team_id = str(mcp_workspace["team"]["id"])
        teams = _tool(api, access_token, 4, "list_teams", {})
        assert team_id in {str(team["team_id"]) for team in teams["teams"]}, (
            f"list_teams answered {teams['teams']}, which leaves out team {team_id} this run created in "
            "the workspace the token is bound to."
        )
        one = _tool(api, access_token, 5, "get_team", {"team_id": team_id})
        assert one["statuses"], "get_team answered no statuses for the run's own team."

        _exercise_every_resource(api, access_token, team_id)

    @WRITES
    def test_the_mcp_endpoint_refuses_the_session_token_and_challenges_anonymously(self, api: Any, anon: Any) -> None:
        """A browser session is refused, and an anonymous caller gets the discovery challenge.

        Both halves matter and neither is covered by the flow above. The session refusal is
        the rule that makes the OAuth flow necessary rather than optional: if a session JWT
        worked here, every browser tab would be an MCP client. The challenge is what starts
        discovery, so a 401 without it strands a client that has no token yet.

        `DELETE` is driven here too, with the session token, so the third `/api/mcp` route is
        exercised. It answers the same refusal for the same reason.
        """
        rejected = api.post("/api/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        assert rejected.status_code == 401, (
            f"/api/mcp answered {rejected.status_code} to a browser session token rather than refusing "
            "it. A session carries no tenant claim, so treating it as an MCP credential would make "
            "every signed in tab a tool caller."
        )

        ended = api.delete("/api/mcp")
        assert ended.status_code == 401, (
            f"DELETE /api/mcp answered {ended.status_code} to a session token rather than refusing it."
        )

        challenged = anon.post("/api/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        assert challenged.status_code == 401, (
            f"/api/mcp answered {challenged.status_code} to an anonymous caller rather than 401."
        )
        challenge = challenged.headers.get("www-authenticate", "")
        assert "resource_metadata=" in challenge, (
            f"the 401 carries no resource_metadata in its WWW-Authenticate header: {challenge!r}. "
            "That parameter is how a client with no token finds the authorization server."
        )

        refused_get = anon.get("/api/mcp")
        assert refused_get.status_code == 405, (
            f"GET /api/mcp answered {refused_get.status_code} rather than 405. There is no SSE stream "
            "here, and the path exists, so the method is what is wrong."
        )


def _tool(client: Any, token: str, request_id: int, name: str, arguments: "dict[str, Any]") -> "dict[str, Any]":
    """One `tools/call` that must succeed, returning the tool's JSON answer."""
    answered = _rpc(client, token, "tools/call", request_id, {"name": name, "arguments": arguments})
    assert "error" not in answered, f"MCP {name} returned a protocol error: {answered['error']}"
    assert answered["result"]["isError"] is False, f"{name} refused: {answered['result']['content']}"
    return dict(json.loads(answered["result"]["content"][0]["text"]))


def _exercise_every_resource(client: Any, token: str, team_id: str) -> None:
    """A representative write per resource the consented token can drive, cleaned up as it goes.

    Everything is created in the run-owned workspace, which teardown deletes, so a failure
    part way leaves nothing behind in a shared one.
    """
    status = _tool(
        client, token, 10, "create_status", {"team_id": team_id, "name": "E2E review", "category": "started"}
    )
    assert _tool(client, token, 11, "delete_status", {"team_id": team_id, "status": status["status_id"]})["deleted"]

    label = _tool(client, token, 12, "create_label", {"team_id": team_id, "name": "e2e-mcp", "color": "#336699"})
    renamed = _tool(
        client, token, 13, "update_label", {"team_id": team_id, "label": label["label_id"], "name": "e2e-mcp-2"}
    )
    assert renamed["name"] == "e2e-mcp-2", f"update_label kept the name {renamed['name']!r}."
    assert _tool(client, token, 14, "delete_label", {"team_id": team_id, "label": "e2e-mcp-2"})["deleted"]

    cycle = _tool(
        client,
        token,
        15,
        "create_cycle",
        {"team_id": team_id, "name": "E2E cycle", "start_date": "2030-01-01", "end_date": "2030-01-14"},
    )
    assert _tool(client, token, 16, "delete_cycle", {"team_id": team_id, "cycle_id": cycle["cycle_id"]})["deleted"]

    project = _tool(client, token, 17, "create_project", {"name": "E2E project", "team_ids": [team_id]})
    milestone = _tool(
        client, token, 18, "create_milestone", {"project_id": project["project_id"], "name": "E2E milestone"}
    )
    removed = _tool(
        client,
        token,
        19,
        "delete_milestone",
        {"project_id": project["project_id"], "milestone_id": milestone["milestone_id"]},
    )
    assert removed["deleted"]
    assert _tool(client, token, 20, "delete_project", {"project_id": project["project_id"]})["deleted"]

    view = _tool(client, token, 21, "create_view", {"name": "E2E view"})
    assert _tool(client, token, 22, "delete_view", {"view_id": view["view_id"]})["deleted"]

    assert "notifications" in _tool(client, token, 23, "list_notifications", {})
    assert _tool(client, token, 24, "get_workspace", {})["role"] == "owner", (
        "get_workspace did not name the caller's role."
    )
    assert _tool(client, token, 25, "list_workspace_members", {})["members"], "list_workspace_members answered nobody."

    issue = _tool(client, token, 26, "create_issue", {"team_id": team_id, "title": "E2E subscribe"})
    assert _tool(client, token, 27, "subscribe_to_issue", {"issue_id": issue["issue_key"]})["subscribed"] is True
    assert _tool(client, token, 28, "unsubscribe_from_issue", {"issue_id": issue["issue_key"]})["subscribed"] is False


def _register(anon: Any) -> str:
    """Register a public PKCE client for `REDIRECT_URI` and return its client id."""
    registration = anon.post(
        "/api/auth/register-client",
        json={
            "client_name": "webbpulse e2e mcp browser client",
            "redirect_uris": [REDIRECT_URI],
            "token_endpoint_auth_method": "none",
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
        },
    )
    assert registration.status_code == 201, (
        f"dynamic client registration answered {registration.status_code}: {registration.text[:400]}"
    )
    return str(registration.json()["client_id"])


def _authorize_params(client_id: str, resource: str, challenge: str, state: str) -> "dict[str, str]":
    """The authorization request an MCP client sends the browser to."""
    return {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": REDIRECT_URI,
        "resource": resource,
        "scope": " ".join(sorted(EXPECTED_SCOPES)),
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }


class TestMcpBrowserSignIn:
    """The browser half of the flow: no bearer, only what a signed in tab carries.

    A real MCP client opens `/authorize` in the user's browser, which holds the refresh
    cookie and never a bearer. These cases drive exactly that: an anonymous request is
    sent to the product login page with the authorize URL to come back to, and a request
    carrying only the refresh cookie renders consent and completes it.
    """

    @WRITES
    def test_an_anonymous_authorize_is_sent_to_the_login_page_with_a_return(self, anon: Any, mcp_resource: str) -> None:
        """No session means a redirect to `IDENTITY_MCP_LOGIN_URL` with `returnTo` set.

        The return must be the issuer's own authorize URL, rebuilt from the issuer rather
        than from the request host, so the login page can hand the browser straight back.
        """
        issuer = str(anon.get("/api/auth/.well-known/oauth-authorization-server").json()["issuer"]).rstrip("/")
        _, challenge = _pkce_pair()
        params = _authorize_params(_register(anon), mcp_resource, challenge, secrets.token_urlsafe(16))
        response = anon.get("/api/auth/authorize", params=params)
        assert response.status_code == 302, (
            f"an anonymous /authorize answered {response.status_code} rather than sending the browser to "
            f"sign in. Check IDENTITY_MCP_LOGIN_URL on the identity function: {response.text[:400]}"
        )
        location = urlsplit(response.headers["location"])
        assert location.path.rstrip("/").endswith("/login"), f"the redirect went to {location.path!r}."
        returned = parse_qs(location.query).get("returnTo", [""])[0]
        assert returned.startswith(f"{issuer}/authorize?"), (
            f"returnTo is {returned!r}, which is not this issuer's authorize URL."
        )
        assert parse_qs(urlsplit(returned).query).get("client_id") == [params["client_id"]], (
            "returnTo lost the authorization request it was meant to resume."
        )

    @WRITES
    def test_the_refresh_cookie_alone_authorizes_and_consents(
        self,
        anon: Any,
        credentials: Any,
        mcp_resource: str,
        mcp_workspace: "dict[str, Any]",
    ) -> None:
        """A fresh sign in's refresh cookie, with no bearer, reaches consent and gets a code.

        The lookup behind this is read only, so the same cookie still refreshes afterwards,
        which is asserted too: a peek that rotated or consumed the token would sign the
        user out of the tab that just granted access.
        """
        session = login(anon, credentials.email, credentials.password)
        cookie = "; ".join(f"{name}={value}" for name, value in session.refresh_cookies.items())
        assert cookie, "signing in set no refresh cookie, so there is nothing for a browser to carry."
        try:
            verifier, challenge = _pkce_pair()
            client_id = _register(anon)
            state = secrets.token_urlsafe(16)
            authorize = anon.get(
                "/api/auth/authorize",
                params=_authorize_params(client_id, mcp_resource, challenge, state),
                headers={"cookie": cookie},
            )
            assert authorize.status_code == 200, (
                f"/authorize answered {authorize.status_code} to a browser carrying only the refresh "
                f"cookie: {authorize.text[:400]}"
            )
            fields = _hidden_fields(authorize.text)
            tenant_id = _run_tenant(authorize.text, mcp_workspace)

            consent = anon.post(
                "/api/auth/authorize/consent",
                data={**fields, "decision": "allow", "tenant_id": tenant_id},
                headers={"cookie": cookie},
            )
            assert consent.status_code == 303, (
                f"the cookie consent post answered {consent.status_code}: {consent.text[:400]}"
            )
            redirected = parse_qs(urlsplit(consent.headers["location"]).query)
            assert "error" not in redirected, f"consent redirected with {redirected.get('error')}."
            assert redirected.get("state", [""])[0] == state

            exchange = anon.post(
                "/api/auth/token",
                data={
                    "grant_type": "authorization_code",
                    "code": redirected["code"][0],
                    "redirect_uri": REDIRECT_URI,
                    "client_id": client_id,
                    "code_verifier": verifier,
                    "resource": mcp_resource,
                },
            )
            assert exchange.status_code == 200, f"the code exchange answered {exchange.status_code}."

            refreshed = refresh(session)
            assert refreshed.status_code == 200, (
                f"the refresh token no longer refreshes after authorize and consent read it "
                f"({refreshed.status_code}), so the lookup was not read only."
            )
            cookie = "; ".join(f"{name}={value}" for name, value in refreshed.cookies.items()) or cookie
        finally:
            anon.post("/api/auth/logout", json={}, headers={"cookie": cookie})


def _mint_token(anon: Any, api: Any, resource: str, workspace_id: str) -> str:
    """An MCP access token for the run-owned workspace, through register, consent and exchange.

    The workspace this run created is chosen when the consent screen offers it, so a
    destructive tool never runs in a tenant the run does not own.
    """
    verifier, challenge = _pkce_pair()
    client_id = _register(anon)
    state = secrets.token_urlsafe(16)
    authorize = api.get("/api/auth/authorize", params=_authorize_params(client_id, resource, challenge, state))
    assert authorize.status_code == 200, f"/authorize answered {authorize.status_code}: {authorize.text[:400]}"
    tenant_id = workspace_id if workspace_id in authorize.text else _first_tenant(authorize.text)
    assert tenant_id == workspace_id, f"consent did not offer the run-owned workspace {workspace_id}."
    consent = api.post(
        "/api/auth/authorize/consent",
        data={**_hidden_fields(authorize.text), "decision": "allow", "tenant_id": tenant_id},
    )
    assert consent.status_code == 303, f"the consent post answered {consent.status_code}: {consent.text[:400]}"
    redirected = parse_qs(urlsplit(consent.headers["location"]).query)
    assert "error" not in redirected, f"consent redirected with {redirected.get('error')}."
    exchange = anon.post(
        "/api/auth/token",
        data={
            "grant_type": "authorization_code",
            "code": redirected["code"][0],
            "redirect_uri": REDIRECT_URI,
            "client_id": client_id,
            "code_verifier": verifier,
            "resource": resource,
        },
    )
    assert exchange.status_code == 200, f"the code exchange answered {exchange.status_code}: {exchange.text[:400]}"
    return str(exchange.json()["access_token"])


class TestMcpDeleteTeam:
    """The one irreversible team tool, driven against a team this run creates for it."""

    @WRITES
    def test_delete_team_removes_a_team_the_run_created(
        self,
        anon: Any,
        api: Any,
        mcp_resource: str,
        mcp_workspace: "dict[str, Any]",
    ) -> None:
        """Create a team through MCP, delete it, and see it gone from every team read.

        The team is created here rather than taken from the listing, so the delete can
        only ever remove something this case made, and the workspace teardown catches it
        if an assertion fails before the delete.
        """
        token = _mint_token(anon, api, mcp_resource, str(mcp_workspace["id"]))
        prefix = "D" + "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ") for _ in range(4))
        created = _tool(api, token, 1, "create_team", {"name": f"E2E delete {prefix}", "key_prefix": prefix})

        deleted = _tool(api, token, 2, "delete_team", {"team_id": prefix})
        assert deleted == {
            "deleted": True,
            "team_id": created["team_id"],
            "name": created["name"],
            "key_prefix": prefix,
        }, f"delete_team answered {deleted}."

        listed = _tool(api, token, 3, "list_teams", {})
        assert created["team_id"] not in {row["team_id"] for row in listed["teams"]}, (
            "list_teams still shows the team delete_team just removed."
        )
        again = _rpc(api, token, "tools/call", 4, {"name": "get_team", "arguments": {"team_id": created["team_id"]}})
        assert again["result"]["isError"] is True, "get_team still reads the deleted team."


WIDE_SEARCH: Final = "seeded issue 04810"
"""Text the walk meets once, in its first stretch, so the page is never empty and never full.

An unfilled page keeps the search reading until it has covered 10,000 issues or run out of time.
"""

WIDE_SEARCH_RUNS: Final = 5
"""How many times the wide search runs, so the service's `mcp_tool_timed` lines give a median."""


class TestMcpWorkspaceSearch:
    """A search naming no team, over the seeded power-user workspace, which is only read."""

    @WRITES
    def test_a_search_naming_no_team_finds_the_same_issue_every_time(
        self,
        anon: Any,
        e2e_env: E2EEnvironment,
        mcp_resource: str,
        record_property: Callable[[str, object], None],
    ) -> None:
        """The wide search finds the issue that holds its text, however far each run gets.

        No time is asserted: the service logs each run's duration and processor time, and
        those lines are what a change to the search is compared on. A run that stops on time
        ends at an earlier cursor, so each run's cursor is recorded as a digest, and only runs
        with the same digest covered the same issues. The one write is the token's own sign-in.
        """
        if e2e_env.is_local or not e2e_env.user_password:
            pytest.skip("the seeded workspace belongs to the deployed staging durable e2e user")
        owner = login(anon, e2e_env.user_email, e2e_env.user_password).client
        token = _mint_token(anon, owner, mcp_resource, find_seeded_workspace(owner).workspace_id)
        pages = [
            _tool(owner, token, run, "search_issues", {"query": WIDE_SEARCH, "fields": ["key", "title"]})
            for run in range(1, WIDE_SEARCH_RUNS + 1)
        ]
        for run, page in enumerate(pages, start=1):
            reached = hashlib.sha256(str(page["next_cursor"]).encode()).hexdigest()[:12]
            record_property(f"wide_search_reached_{run}", reached)
        for page in pages:
            assert [WIDE_SEARCH in row["title"].lower() for row in page["issues"]] == [True], page["issues"]
        assert len({page["issues"][0]["key"] for page in pages}) == 1, "the same search found different issues."


def _upload_image(api: Any, workspace_id: str, issue_id: str, filename: str, data: bytes) -> str:
    """Upload bytes as a PNG attachment the way the editor does, returning the attachment id."""
    base = f"/api/workspaces/{workspace_id}/attachments"
    minted = api.post(
        f"{base}/uploads",
        json={"issue_id": issue_id, "filename": filename, "content_type": "image/png", "size_bytes": len(data)},
    )
    assert minted.status_code in (200, 201), f"minting the upload answered {minted.status_code}: {minted.text[:400]}"
    ticket = minted.json()
    signed = {name: value for name, value in ticket["headers"].items() if name.lower() != "content-length"}
    put = httpx.put(ticket["url"], content=data, headers=signed, timeout=60)
    assert put.status_code in (200, 204), f"the presigned PUT answered {put.status_code}: {put.text[:400]}"
    committed = api.post(
        base, json={"issue_id": issue_id, "upload_id": ticket["upload_id"], "ticket": ticket["ticket"]}
    )
    assert committed.status_code in (200, 201), f"committing the upload answered {committed.status_code}"
    return str(committed.json()["attachment_id"])


class TestMcpGetAttachment:
    """`get_attachment` on images a member really uploaded, through an OAuth minted token."""

    @WRITES
    def test_an_uploaded_image_comes_back_as_image_content(
        self,
        anon: Any,
        api: Any,
        mcp_resource: str,
        mcp_workspace: "dict[str, Any]",
    ) -> None:
        """A small PNG answers inline, as_url answers a link, and an oversize one names as_url.

        The bytes go through the real upload path to the attachments bucket, so the
        inline read proves the integrations function can read that bucket, which no
        unit test can. The oversize image is one byte over the inline cap.
        """
        workspace_id = str(mcp_workspace["id"])
        token = _mint_token(anon, api, mcp_resource, workspace_id)
        issue = _tool(
            api, token, 1, "create_issue", {"team_id": str(mcp_workspace["team"]["id"]), "title": "E2E attachment"}
        )
        issue_id = str(issue["issue_id"])
        base = f"/api/workspaces/{workspace_id}/attachments"
        uploaded: list[str] = []
        try:
            small = _upload_image(api, workspace_id, issue_id, "e2e-pixel.png", PIXEL_PNG)
            uploaded.append(small)

            answered = _rpc(
                api,
                token,
                "tools/call",
                2,
                {"name": "get_attachment", "arguments": {"issue_id": issue["issue_key"], "attachment_id": small}},
            )
            assert "error" not in answered, f"get_attachment returned a protocol error: {answered['error']}"
            result = answered["result"]
            assert result["isError"] is False, f"get_attachment refused: {result['content']}"
            text, image = result["content"]
            summary = json.loads(text["text"])
            assert summary["attachment_id"] == small and summary["content_type"] == "image/png", (
                f"get_attachment summarised {summary}."
            )
            assert image["type"] == "image" and image["mimeType"] == "image/png", f"the block was {image}."
            assert base64.b64decode(image["data"]) == PIXEL_PNG, "the image block is not the bytes uploaded."

            linked = _tool(
                api, token, 3, "get_attachment", {"issue_id": issue_id, "attachment_id": small, "as_url": True}
            )
            fetched = httpx.get(linked["download_url"], timeout=30)
            assert fetched.status_code == 200 and fetched.content == PIXEL_PNG, (
                f"the as_url download answered {fetched.status_code} or other bytes."
            )

            oversize = PIXEL_PNG + bytes(MAX_INLINE_IMAGE_BYTES + 1 - len(PIXEL_PNG))
            large = _upload_image(api, workspace_id, issue_id, "e2e-oversize.png", oversize)
            uploaded.append(large)
            refused = _rpc(
                api,
                token,
                "tools/call",
                4,
                {"name": "get_attachment", "arguments": {"issue_id": issue_id, "attachment_id": large}},
            )
            assert "error" not in refused, f"get_attachment returned a protocol error: {refused['error']}"
            assert refused["result"]["isError"] is True, "an image over the inline cap came back inline."
            message = refused["result"]["content"][0]["text"]
            assert "as_url" in message and str(MAX_INLINE_IMAGE_BYTES) in message, (
                f"the oversize refusal does not name as_url and the cap: {message!r}"
            )
        finally:
            for attachment_id in uploaded:
                api.delete(f"{base}/{attachment_id}", params={"issue_id": issue_id})


class TestMcpUploadAttachment:
    """The upload tools end to end: upload, embed and read back, through an OAuth minted token."""

    @WRITES
    def test_an_uploaded_image_embeds_renders_and_reads_back(
        self,
        anon: Any,
        api: Any,
        mcp_resource: str,
        mcp_workspace: "dict[str, Any]",
    ) -> None:
        """Both tool paths store a file a web reader can open and `get_attachment` returns.

        The inline upload proves the integrations function can write to the attachments
        bucket, which no unit test can, and the presigned pair proves its signature is
        one S3 accepts. The media route and the anonymous content path are what the
        page uses to render the embed.
        """
        workspace_id = str(mcp_workspace["id"])
        token = _mint_token(anon, api, mcp_resource, workspace_id)
        issue = _tool(
            api, token, 1, "create_issue", {"team_id": str(mcp_workspace["team"]["id"]), "title": "E2E MCP upload"}
        )
        issue_id = str(issue["issue_id"])
        base = f"/api/workspaces/{workspace_id}/attachments"
        uploaded: list[str] = []
        try:
            inline = _tool(
                api,
                token,
                2,
                "upload_attachment",
                {
                    "issue_id": issue["issue_key"],
                    "filename": "e2e-inline.png",
                    "content_type": "image/png",
                    "content_base64": base64.b64encode(PIXEL_PNG).decode("ascii"),
                },
            )
            uploaded.append(str(inline["attachment_id"]))

            started = _tool(
                api,
                token,
                3,
                "create_attachment_upload",
                {
                    "issue_id": issue_id,
                    "filename": "e2e-presigned.png",
                    "content_type": "image/png",
                    "size_bytes": len(PIXEL_PNG),
                },
            )
            signed = {name: value for name, value in started["headers"].items() if name.lower() != "content-length"}
            put = httpx.put(started["url"], content=PIXEL_PNG, headers=signed, timeout=60)
            assert put.status_code in (200, 204), f"the presigned PUT answered {put.status_code}: {put.text[:400]}"
            presigned = _tool(
                api,
                token,
                4,
                "commit_attachment_upload",
                {"issue_id": issue_id, "upload_id": started["upload_id"], "ticket": started["ticket"]},
            )
            uploaded.append(str(presigned["attachment_id"]))

            _tool(
                api,
                token,
                5,
                "add_comment",
                {"issue_id": issue_id, "body": f"{inline['markdown']} and {presigned['markdown']}"},
            )
            comments = _tool(api, token, 6, "list_comments", {"issue_id": issue_id})
            embedded = [row["attachment_id"] for row in comments["comments"][0]["attachments"]]
            assert embedded == uploaded, f"the comment embeds {embedded}, not the uploads {uploaded}."

            media = api.get(f"{base}/media", params={"issue_id": issue_id})
            assert media.status_code == 200, media.text[:400]
            for request_id, attachment_id in enumerate(uploaded, start=7):
                answered = _rpc(
                    api,
                    token,
                    "tools/call",
                    request_id,
                    {"name": "get_attachment", "arguments": {"issue_id": issue_id, "attachment_id": attachment_id}},
                )
                assert "error" not in answered, f"get_attachment returned a protocol error: {answered['error']}"
                image = answered["result"]["content"][1]
                assert base64.b64decode(image["data"]) == PIXEL_PNG, "the image block is not the bytes uploaded."

                media_token = media.json()["tokens"].get(attachment_id)
                assert media_token, "the media route minted no token for the upload."
                content = f"{base}/{attachment_id}/content"
                opened = anon.get(content, params={"issue_id": issue_id, "token": media_token})
                assert opened.status_code == 302, opened.text[:400]
                fetched = httpx.get(opened.headers["location"], timeout=30)
                assert fetched.status_code == 200 and fetched.content == PIXEL_PNG, (
                    f"the embed opened {fetched.status_code} or other bytes."
                )

            activity = _tool(api, token, 9, "list_issue_activity", {"issue_id": issue_id, "source": "mcp"})
            added = [row for row in activity["activity"] if row["kind"] == "attachment_added"]
            assert len(added) == 2, f"the feed shows {added} for two MCP uploads."
        finally:
            for attachment_id in uploaded:
                api.delete(f"{base}/{attachment_id}", params={"issue_id": issue_id})


REQUIRED_FIELDS_TEAM_KEY: Final = "L135"
"""The seeded workspace's last long-tail team, which no other case opens or writes to."""

REQUIRED_FIELDS: Final = ("project", "labels", "estimate", "priority")
"""The fields the refusal case holds its team to, in the order a refusal names them."""


@dataclass(frozen=True)
class RequiredFieldsTeam:
    """A team with triage on and required fields set, and the client that may write in it.

    Attributes:
        client: The client signed in as the workspace's owner.
        workspace_id: The workspace the team is in.
        team_id: The team's id.
        backlog_id: A status outside triage.
        cancelled_id: The status an issue the case filed is cancelled into.
    """

    client: E2EClient
    workspace_id: str
    team_id: str
    backlog_id: str
    cancelled_id: str


def _listed(client: E2EClient, path: str, key: str) -> list[dict[str, Any]]:
    """The rows one listing route answers, whether bare or under `key`.

    Args:
        client: The signed-in client.
        path: The route to read.
        key: The member the rows sit under when the body is an object.

    Returns:
        The rows.
    """
    response = client.get(path)
    assert response.status_code == 200, f"GET {path} answered {response.status_code}: {response.text[:400]}"
    body = response.json()
    return list(body if isinstance(body, list) else body[key])


def _configured_team(client: E2EClient, workspace_id: str, team_id: str) -> RequiredFieldsTeam:
    """Turn a team's triage, estimates and required fields on through the API.

    Args:
        client: The client signed in as the workspace's owner.
        workspace_id: The team's workspace, on a plan that includes triage.
        team_id: The team.

    Returns:
        The configured team.
    """
    path = f"/api/workspaces/{workspace_id}/teams/{team_id}"
    team = client.patch(path, json={"estimate_scale": "fibonacci", "required_fields": list(REQUIRED_FIELDS)})
    assert team.status_code == 200, f"setting required_fields answered {team.status_code}: {team.text[:400]}"
    assert team.json()["required_fields"] == list(REQUIRED_FIELDS)
    triage = client.patch(f"{path}/triage-settings", json={"enabled": True})
    assert triage.status_code == 200, f"turning triage on answered {triage.status_code}: {triage.text[:400]}"
    by_category = {str(row["category"]): str(row["id"]) for row in _listed(client, f"{path}/statuses", "statuses")}
    return RequiredFieldsTeam(
        client=client,
        workspace_id=workspace_id,
        team_id=team_id,
        backlog_id=by_category["backlog"],
        cancelled_id=by_category["cancelled"],
    )


@pytest.fixture
def required_fields_team(
    anon: E2EClient, api: E2EClient, e2e_env: E2EEnvironment, schedule_workspace_deletion: Any
) -> Iterator[RequiredFieldsTeam]:
    """A team that requires every field agents leave out, in a workspace whose plan includes triage.

    A deployed run cannot put its own workspace on a paid plan, so it uses the seeded
    workspace, which `seed.job` holds on Business and the durable e2e user owns. The
    settings stay on that team afterwards: every run writes the same ones, and turning
    them off would race another run's case. A local run grants a workspace of its own.

    Args:
        anon: The anonymous client, which the durable user's login signs in.
        api: The run's signed-in client.
        e2e_env: The run's environment.
        schedule_workspace_deletion: Schedules the local workspace's deletion at teardown.

    Yields:
        The configured team.
    """
    if e2e_env.is_local:
        suffix = secrets.token_hex(4)
        slug = f"{e2e_env.resource_prefix}required-{suffix}".replace("_", "-")[-40:].strip("-")
        created = api.post("/api/workspaces", json={"name": f"{e2e_env.resource_prefix}required", "slug": slug})
        assert created.status_code in (200, 201), f"creating the workspace answered {created.status_code}"
        workspace_id = str(created.json()["id"])
        try:
            _grant_standard(slug)
            team = api.post(
                f"/api/workspaces/{workspace_id}/teams", json={"name": "Required fields e2e", "key_prefix": "REQ"}
            )
            assert team.status_code in (200, 201), team.text[:400]
            yield _configured_team(api, workspace_id, str(team.json()["id"]))
        finally:
            schedule_workspace_deletion(workspace_id)
        return

    owner = login(anon, e2e_env.user_email, e2e_env.user_password).client
    workspaces = {row["slug"]: str(row["id"]) for row in _listed(owner, "/api/workspaces", "workspaces")}
    assert WORKSPACE_SLUG in workspaces, f"the durable e2e user has no workspace {WORKSPACE_SLUG!r}; run the seed first"
    workspace_id = workspaces[WORKSPACE_SLUG]
    teams = {
        row["key_prefix"]: str(row["id"]) for row in _listed(owner, f"/api/workspaces/{workspace_id}/teams", "teams")
    }
    assert REQUIRED_FIELDS_TEAM_KEY in teams, f"{WORKSPACE_SLUG!r} has no team {REQUIRED_FIELDS_TEAM_KEY}"
    yield _configured_team(owner, workspace_id, teams[REQUIRED_FIELDS_TEAM_KEY])


class TestMcpRequiredFields:
    """`create_issue` against a team's required fields, through an OAuth minted token."""

    @WRITES
    @pytest.mark.xdist_group("prod-scale")
    def test_a_create_outside_triage_names_every_missing_argument(
        self, anon: E2EClient, mcp_resource: str, required_fields_team: RequiredFieldsTeam
    ) -> None:
        """A create outside triage is refused naming what it lacks, and one into triage goes through.

        The refusal names each missing argument, and only the missing ones, because an
        agent fixes its call from that text alone. The case shares the page-load cases'
        worker group, so its writes never land in the seeded workspace mid-measurement.
        Whatever it files is cancelled afterwards, an issue a broken refusal let through
        included.

        Args:
            anon: The anonymous client, for the token exchange.
            mcp_resource: The resource identifier the token is minted for.
            required_fields_team: The team that requires the fields.
        """
        team = required_fields_team
        token = _mint_token(anon, team.client, mcp_resource, team.workspace_id)
        filed: list[str] = []

        def create(request_id: int, **fields: Any) -> dict[str, Any]:
            """Call `create_issue` on the team, remembering any issue it files.

            Args:
                request_id: The JSON-RPC request id.
                **fields: The arguments past the team and title.

            Returns:
                The tool result.
            """
            arguments = {"team_id": team.team_id, "title": "E2E required fields", **fields}
            answered = _rpc(
                team.client, token, "tools/call", request_id, {"name": "create_issue", "arguments": arguments}
            )
            assert "error" not in answered, f"create_issue returned a protocol error: {answered['error']}"
            result = dict(answered["result"])
            if result["isError"] is False:
                filed.append(str(json.loads(result["content"][0]["text"])["issue_id"]))
            return result

        try:
            bare = create(1, status_id=team.backlog_id)
            partial = create(2, status_id=team.backlog_id, estimate="3", priority="low")
            waiting = create(3, status_id="triage")

            assert bare["isError"] is True, "an issue with no required field was filed outside triage."
            message = str(bare["content"][0]["text"])
            assert "needs project_id, label_ids, estimate, priority." in message, message
            assert message.endswith("(REQUIRED_FIELDS_MISSING)"), message

            assert partial["isError"] is True, "an issue with no project or label was filed outside triage."
            message = str(partial["content"][0]["text"])
            assert "needs project_id, label_ids." in message, message

            assert waiting["isError"] is False, f"filing into triage was refused: {waiting['content']}"
            issue = json.loads(waiting["content"][0]["text"])
            assert issue["in_triage"] is True, f"the issue skipped triage: {issue}"
        finally:
            for request_id, issue_id in enumerate(filed, start=4):
                _tool(
                    team.client,
                    token,
                    request_id,
                    "update_issue",
                    {"issue_id": issue_id, "status_id": team.cancelled_id},
                )
