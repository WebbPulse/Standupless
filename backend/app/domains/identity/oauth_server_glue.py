"""What the identity package's OAuth 2.1 authorization server needs from this product.

The package owns every endpoint, the PKCE checks, the code exchange and the token
minting. Three things it cannot know are supplied here: where the three tables live,
which workspaces a consenting user may bind a token to, and which scopes that
workspace's membership actually allows. A fourth, the refresh guard, holds a standing
grant to the workspace's authentication policy when the policy tightened after it, and
for a person who opted in, adds the scopes offered since to a grant that took them all.

The tenant resolver reads the membership model directly rather than through the
request's repository bundle, because the package calls it as a plain callable with no
request in hand. The repositories it builds are the same ones the routes use, so a test
binding moto tables sees them too.

The package's built-in consent screen is kept, branded by `consent_theme.py`. Its form
carries an HMAC over the authorization parameters, so a renderer that edited the scopes
it shows would post a form the package then refuses; narrowing belongs where both
halves of the intersection exist at once, which is `require` in
`app/common/api/dependencies/authz.py`, on every request.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from webbpulse.identity import ConsentStore, IgnoreIdentityEvents

from app.common.db.dynamo.api_keys import API_KEY_SCOPES

if TYPE_CHECKING:  # pragma: no cover
    from webbpulse.identity import (
        AuthorizationSubject,
        ConsentRecord,
        OAuthClientStore,
        OAuthServerStores,
        TenantChoice,
    )

    from app.common.core.config import Settings

_log = logging.getLogger(__name__)

MCP_SCOPES: tuple[str, ...] = API_KEY_SCOPES
"""The scopes `/authorize` will grant, which are exactly the scopes an API key may carry.

Named here rather than left to `IDENTITY_MCP_SCOPES_SUPPORTED` so the authorization
server and the API keys cannot be given different sets by an environment edit: a token
the server would grant but no route would honour is a scope that only ever refuses.

A client that names no scope is granted all of them, `admin` included. That is safe
because every request intersects the token's scopes with the live ceiling of the
holder's role, and `admin` is live only for an owner or an admin, so a member's
default grant carries it inertly. It is included because the MCP clients people
connect with do not let them pick scopes, and an owner driving the workspace from an
agent needs it for role changes and removals.
"""


def build_oauth_server_stores(settings: "Settings") -> "OAuthServerStores":
    """The package's three Dynamo backed stores, over this product's table prefix.

    The package's own stores are instantiated rather than reimplemented: `consume` is
    one conditional delete and a hand written copy would be the place single use is
    quietly lost.
    """
    from webbpulse.dynamodb import Repository
    from webbpulse.identity import (
        AUTHORIZATION_CODES_TABLE,
        OAUTH_CLIENTS_TABLE,
        OAUTH_CONSENTS_TABLE,
        DynamoAuthorizationCodeStore,
        DynamoConsentStore,
        DynamoOAuthClientStore,
        OAuthServerStores,
    )

    def repository(logical_name: str) -> Repository:
        """A package repository for one of the authorization server's tables."""
        return Repository(
            logical_name,
            prefix=settings.dynamodb_table_prefix,
            endpoint_url=settings.DYNAMODB_ENDPOINT_URL or None,
        )

    clients = DynamoOAuthClientStore(repository(OAUTH_CLIENTS_TABLE))
    consents = DynamoConsentStore(repository(OAUTH_CONSENTS_TABLE), events=ConnectedAppAuditSink(clients))
    return OAuthServerStores(
        clients=clients,
        codes=DynamoAuthorizationCodeStore(repository(AUTHORIZATION_CODES_TABLE)),
        consents=GatedConsentStore(consents, clients),
    )


class ConnectedAppAuditSink(IgnoreIdentityEvents):
    """The consent store's event sink, recording each first grant in the workspace audit log.

    A re-authorization, a step-up that unions new scopes into the grant among them,
    replaces the stored consent under the same id, which the store reports as no first
    grant, so it is not audited as a new authorization.
    """

    def __init__(self, clients: "OAuthClientStore") -> None:
        """Bind the sink.

        Args:
            clients: The client store a grant's app name is read from.
        """
        self._clients = clients

    def on_consent_granted(self, record: "ConsentRecord", *, first_grant: bool) -> None:
        """Record `connected_app.authorized` for a first grant bound to a workspace.

        Args:
            record: The grant as it was written.
            first_grant: Whether no consent existed under this id before the write.
        """
        if not record.tenant_id or not first_grant:
            return
        client = self._clients.get(record.client_id)
        audit_connected_app(
            record.tenant_id,
            record.user_id,
            record.client_id,
            client.client_name if client is not None else record.client_id,
            list(record.scopes),
        )


class GatedConsentStore(ConsentStore):
    """A consent store that holds an app the workspace must approve before the grant is written.

    The gate has to refuse before the write, which an event sink, told only after it,
    cannot do, so it wraps the package's store rather than subclassing it.
    """

    def __init__(self, inner: ConsentStore, clients: "OAuthClientStore") -> None:
        """Wrap a consent store.

        Args:
            inner: The store every read and write goes to.
            clients: The client store the gate reads an app from.
        """
        self._inner = inner
        self._clients = clients

    def get(self, consent_id: str) -> "ConsentRecord | None":
        """The consent, or `None`.

        Args:
            consent_id: The grant's id.

        Returns:
            The stored grant, or `None` when there is none.
        """
        return self._inner.get(consent_id)

    def put(self, record: "ConsentRecord") -> None:
        """Hold an app the workspace must approve, then write the grant.

        Args:
            record: The grant to write.

        Raises:
            HTTPException: A 303 to the approval request page when the app is held.
        """
        from app.domains.identity.app_approval_gate import gate_consent

        gate_consent(self._clients, self, record)
        self._inner.put(record)

    def replace_scopes(self, record: "ConsentRecord") -> None:
        """Write a widened grant past the gate; the stored grant keeps it from auditing as new.

        Args:
            record: The grant with its new scopes, under the existing id.
        """
        self._inner.put(record)

    def list_for_user(self, user_id: str) -> "list[ConsentRecord]":
        """Every consent this user has granted.

        Args:
            user_id: The person whose grants to list.

        Returns:
            Their grants, possibly stale.
        """
        return self._inner.list_for_user(user_id)

    def delete(self, consent_id: str) -> None:
        """Revoke a consent, idempotently.

        Args:
            consent_id: The grant's id.
        """
        self._inner.delete(consent_id)

    def mark_used(self, consent_id: str, last_used_at: str) -> bool:
        """Stamp a consent as used through the wrapped store's own conditional update.

        Args:
            consent_id: The grant's id.
            last_used_at: The ISO timestamp to stamp.

        Returns:
            Whether the consent still existed.
        """
        return self._inner.mark_used(consent_id, last_used_at)


def audit_connected_app(workspace_id: str, user_id: str, client_id: str, client_name: str, scopes: list[str]) -> None:
    """Record that a member authorized a connected app in one workspace.

    The package calls the consent store with no request in hand, so the entry
    carries the person and the client but no address.
    """
    from app.common import audit
    from app.common.api.dependencies.repositories import build_bundle

    audit.record_system(
        build_bundle(("audit",), name="identity-consents"),
        workspace_id,
        "connected_app.authorized",
        actor_id=user_id,
        actor_kind="user",
        source="mcp",
        target_type="connected_app",
        target_id=client_id,
        target_label=client_name,
        after={"scopes": scopes},
    )


def allowed_scopes(user_id: str, workspace_id: str) -> tuple[str, ...]:
    """The scopes this user's membership in this workspace permits, in fixed order.

    The membership leg of the intersection the contract fixes. A caller who is not a
    member gets nothing, which is what makes a workspace with no delegable scope no
    workspace to consent in.
    """
    from app.common.api.dependencies.authz import live_scopes_for
    from app.common.db.dynamo.memberships import MembershipRepository

    membership = MembershipRepository().get(workspace_id, user_id)
    if membership is None:
        return ()
    live = set(live_scopes_for(membership.role, user_id))
    return tuple(scope for scope in MCP_SCOPES if scope in live)


def resolve_tenants(
    subject: AuthorizationSubject, has_two_factor: Callable[[str], bool] | None = None
) -> list[TenantChoice]:
    """The workspaces this session may bind an MCP token to, in membership order.

    Consent names exactly one of these and the token carries it as its tenant claim, so
    this list is the whole of what an authorization can ever reach. The package checks
    the consented tenant against this same list, which is what stops a form edited in
    the browser binding a token to somebody else's workspace.

    A workspace whose membership delegates no scope at all is left out rather than
    offered: consenting there could only ever produce a token that refuses everything.
    A user with no membership gets an empty list, which the consent screen renders as
    nothing to grant rather than as a free choice.

    A workspace whose authentication policy refuses this session is left out too, read
    from the session's `amr` exactly as a workspace route reads it, because the token
    would otherwise reach a workspace the session itself cannot. A workspace limiting
    its sign-in methods refuses a session whose `amr` is unknown. The `two_factor`
    claim is asked of `has_two_factor` only when a workspace requires it; with nothing
    to ask, the user is taken to have no enrolled factor. A single sign-on session's
    connection is read from the marker its stored `amr` carries, so a workspace that
    requires single sign-on is offered only to a session through its own connection.
    """
    from webbpulse.identity import TenantChoice
    from webbpulse.identity.sso import sso_connection_from_amr, strip_sso_markers

    from app.common.api.dependencies.authz import SSO_CONNECTION_CLAIM, TWO_FACTOR_CLAIM, policy_refusal
    from app.common.db.dynamo.memberships import MembershipRepository
    from app.common.db.dynamo.workspaces import WorkspaceRepository

    user_id = subject.user_id
    memberships = MembershipRepository().list_workspaces_for_user(user_id)
    if not memberships:
        return []

    repository = MembershipRepository()
    workspaces = WorkspaceRepository().get_many([membership.workspace_id for membership in memberships])
    claims: dict[str, Any] = {"sub": user_id, "amr": list(strip_sso_markers(subject.amr))}
    connection = sso_connection_from_amr(subject.amr)
    if connection:
        claims[SSO_CONNECTION_CLAIM] = connection
    choices: list[TenantChoice] = []
    for membership in memberships:
        if membership.is_suspended or not allowed_scopes(user_id, membership.workspace_id):
            continue
        policy = repository.get_auth_policy(membership.workspace_id)
        if policy.require_two_factor and TWO_FACTOR_CLAIM not in claims:
            claims[TWO_FACTOR_CLAIM] = has_two_factor is not None and has_two_factor(user_id)
        if policy_refusal(policy, claims, workspace_id=membership.workspace_id, role=membership.role) is not None:
            continue
        workspace = workspaces.get(membership.workspace_id)
        choices.append(TenantChoice(id=membership.workspace_id, name=workspace.name if workspace is not None else ""))
    return choices


def refresh_allowed(consent: ConsentRecord) -> bool:
    """Whether the workspace's authentication policy still lets this grant refresh.

    A grant last authorized before the policy tightened came from a session the policy
    may not admit now, so it is held to the policy as a sign-in with nothing to show,
    exactly as an access token issued before it is on every workspace route. An owner
    keeps the single sign-on way past. Authorizing again from a session the policy
    admits moves the grant past the change. A grant with no workspace, or a user no
    longer a member, is left to the checks that already refuse it.
    """
    from app.common.api.dependencies.authz import delegated_policy_refusal, epoch_of
    from app.common.db.dynamo.memberships import MembershipRepository

    if not consent.tenant_id:
        return True
    repository = MembershipRepository()
    membership = repository.get(consent.tenant_id, consent.user_id)
    if membership is None:
        return True
    policy = repository.get_auth_policy(consent.tenant_id)
    issued_at = epoch_of(consent.updated_at or consent.granted_at)
    return delegated_policy_refusal(policy, issued_at, workspace_id=consent.tenant_id, role=membership.role) is None


def build_refresh_guard(stores: "OAuthServerStores") -> Callable[["ConsentRecord"], bool]:
    """The guard the package asks before each MCP refresh, over the server's own stores.

    It refuses what `refresh_allowed` refuses, and a grant to an app the workspace's
    admins denied while approvals are on. A grant it lets through is then widened
    by `auto_grant_new_scopes` when its holder opted in, before the package reads the
    consent again to mint the token, so this refresh already carries the new scopes. A
    failed widening is logged and the refresh goes ahead on the grant as it stood.
    """

    def guard(consent: "ConsentRecord") -> bool:
        """Hold the policy, then widen an opted-in grant that took every scope."""
        if not refresh_allowed(consent):
            return False
        from app.domains.identity.app_approval_gate import refresh_refused_for

        if refresh_refused_for(stores, consent):
            return False
        from app.domains.identity.connected_apps import auto_grant_new_scopes

        try:
            auto_grant_new_scopes(stores, consent)
        except Exception:
            _log.exception("connected_app_auto_grant_failed client_id=%s", consent.client_id)
        return True

    return guard
