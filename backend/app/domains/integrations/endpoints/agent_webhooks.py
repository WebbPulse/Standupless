"""The webhook an agent's session events are sent to, for workspace admins.

Each agent has at most one. It receives an `AgentSessionEvent` when a session is
opened for the agent and when a person prompts it, the way Linear's agent webhook
does, signed and retried by the same machinery as every outbound webhook.

Its delivery log lists the most recent deliveries with their status and
response, so a failing receiver is visible; any logged delivery can be sent again,
and a signed test ping proves a receiver before the webhook is turned back on.

The secret is shown when the webhook is set up and when it is rotated, and never
again, so these routes are for signed-in workspace admins only and refuse API
keys. The URL must be https and is run through the SSRF guard when it is saved.
An agent's webhook is not one of the workspace's webhooks: it is not listed with
them, not managed by their routes, and not counted against the plan's limit.

Setting up, changing, rotating and removing one are recorded in the audit log
with the URL and the enabled flag, and never the secret.
"""

from __future__ import annotations

from typing import Annotated, Any
from urllib.parse import urlsplit, urlunsplit

from fastapi import APIRouter, Depends, HTTPException, Path, Response, status
from webbpulse.dynamodb import ConditionFailed

from app.common import agents, audit
from app.common.api.dependencies.authz import AuthzContext, Capability, refuse_api_key_actor, require
from app.common.api.dependencies.repositories import Repositories, get_repositories
from app.common.db.dynamo.base import utc_now
from app.common.db.dynamo.github import WebhookEndpoint, webhook_key
from app.domains.integrations.outbound import delivery as outbound
from app.domains.integrations.outbound.agent_sessions import agent_webhook_id
from app.domains.integrations.outbound.payloads import ping as ping_event
from app.domains.integrations.outbound.ssrf import UnsafeDestination, check_destination
from app.domains.integrations.schemas.integrations import AgentWebhookRead, AgentWebhookWrite, WebhookDeliveryRead
from app.domains.integrations.service import (
    delivery_read,
    hash_secret,
    mint_secret,
    new_salt,
    not_found,
    secret_hint,
    unprocessable,
)

router = APIRouter()

AUTO_DISABLE_FIELDS = ("disabled_reason", "disabled_at")

AUDIT_TARGET = "agent_webhook"

WorkspaceAdmin = Annotated[AuthzContext, Depends(require(Capability.WORKSPACE_ADMIN))]

Bundle = Annotated[Repositories, Depends(get_repositories)]

AgentId = Annotated[str, Path(min_length=1)]

DeliveryId = Annotated[str, Path(min_length=1)]

DELIVERY_LOG_LIMIT = 50
"""The most deliveries the log answers, newest first, matching the workspace webhooks' log."""


def _read(endpoint: WebhookEndpoint, agent_id: str, *, secret: str | None = None) -> AgentWebhookRead:
    """The response body for an agent's webhook, carrying the secret only when minted.

    Args:
        endpoint: The stored endpoint.
        agent_id: Its agent.
        secret: The secret, when this call minted it.

    Returns:
        The response body.
    """
    return AgentWebhookRead(
        agent_id=agent_id,
        url=endpoint.url,
        enabled=endpoint.active,
        secret_hint=endpoint.secret_hint,
        created_by=endpoint.created_by,
        created_at=endpoint.created_at,
        updated_at=endpoint.updated_at,
        last_status=endpoint.last_status,
        last_delivery_at=endpoint.last_delivery_at,
        consecutive_failures=endpoint.consecutive_failures,
        disabled_reason=endpoint.disabled_reason,
        disabled_at=endpoint.disabled_at,
        secret=secret,
    )


def _safe_url(url: str) -> str:
    """Hold the SSRF rules on a URL being saved, as a 422 the settings form can show.

    Args:
        url: The URL.

    Returns:
        The URL, unchanged.

    Raises:
        HTTPException: 422 `UNSAFE_URL` for a URL that is not https or points somewhere private.
    """
    try:
        check_destination(url)
    except UnsafeDestination as exc:
        raise unprocessable(str(exc), "UNSAFE_URL") from exc
    return url


def _audit_fields(endpoint: WebhookEndpoint) -> dict[str, Any]:
    """What the audit log keeps of an agent's webhook: the URL without its query, and whether it is on.

    Args:
        endpoint: The endpoint.

    Returns:
        The recorded fields.
    """
    parts = urlsplit(endpoint.url)
    return {"url": urlunsplit((parts.scheme, parts.netloc, parts.path, "", "")), "enabled": endpoint.active}


def _record(
    repositories: Repositories,
    context: AuthzContext,
    event: str,
    agent_id: str,
    *,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
) -> None:
    """Record one change to an agent's webhook, with the agent's webhook as the target.

    Args:
        repositories: The request's repositories.
        context: The admin.
        event: The audit event name.
        agent_id: The agent.
        before: The fields before the change.
        after: The fields after it.
    """
    audit.record(
        repositories,
        context,
        event,
        target_type=AUDIT_TARGET,
        target_id=agent_id,
        target_label=agent_id,
        before=before,
        after=after,
    )


def _agent_endpoint(repositories: Repositories, context: AuthzContext, agent_id: str) -> WebhookEndpoint | None:
    """The agent's webhook, after checking the caller is a person and the agent exists.

    Args:
        repositories: The request's repositories.
        context: The admin.
        agent_id: The agent.

    Returns:
        The agent's endpoint, or `None` when it has none.

    Raises:
        HTTPException: 403 for an API key caller, 404 for an unknown agent.
    """
    refuse_api_key_actor(context)
    agents.find_agent(repositories, context.workspace_id, agent_id)
    endpoint = repositories.github.get_endpoint(context.workspace_id, agent_webhook_id(agent_id))
    if endpoint is None or endpoint.agent_id != agent_id:
        return None
    return endpoint


def _existing_endpoint(repositories: Repositories, context: AuthzContext, agent_id: str) -> WebhookEndpoint:
    """The agent's webhook, or a 404 when it has none.

    Args:
        repositories: The request's repositories.
        context: The admin.
        agent_id: The agent.

    Returns:
        The agent's endpoint.

    Raises:
        HTTPException: 403 for an API key caller, 404 for an unknown agent or one with no webhook.
    """
    endpoint = _agent_endpoint(repositories, context, agent_id)
    if endpoint is None:
        raise not_found()
    return endpoint


def _create(
    repositories: Repositories, context: AuthzContext, agent_id: str, payload: AgentWebhookWrite
) -> AgentWebhookRead:
    """Set up an agent's webhook and show its secret, the only time it is shown.

    Args:
        repositories: The request's repositories.
        context: The admin.
        agent_id: The agent.
        payload: The URL and whether it starts enabled.

    Returns:
        The webhook, with its secret.

    Raises:
        HTTPException: 422 when no URL is given or the URL is unsafe; 409 when another
            request set one up first.
    """
    if payload.url is None:
        raise unprocessable("Setting up an agent webhook needs a url.", "URL_REQUIRED")
    url = _safe_url(payload.url)
    webhook_id = agent_webhook_id(agent_id)
    salt = new_salt()
    secret = mint_secret(webhook_id, salt)
    now = utc_now()
    endpoint = WebhookEndpoint(
        workspace_id=context.workspace_id,
        github_key=webhook_key(webhook_id),
        webhook_id=webhook_id,
        agent_id=agent_id,
        url=url,
        label="Agent session events",
        resource_types=[],
        active=payload.enabled if payload.enabled is not None else True,
        secret_salt=salt,
        secret_hash=hash_secret(secret, salt),
        secret_hint=secret_hint(secret),
        created_by=context.user_id,
        created_at=now,
        updated_at=now,
    )
    try:
        repositories.github.create_endpoint(endpoint)
    except ConditionFailed as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"error_code": "CONFLICT", "message": "This agent's webhook was just set up. Reload and try again."},
        ) from exc
    _record(repositories, context, "webhook.created", agent_id, after=_audit_fields(endpoint))
    return _read(endpoint, agent_id, secret=secret)


def _update(
    repositories: Repositories,
    context: AuthzContext,
    agent_id: str,
    endpoint: WebhookEndpoint,
    payload: AgentWebhookWrite,
) -> AgentWebhookRead:
    """Change an agent's webhook; turning it back on also clears its failure run and notice.

    Args:
        repositories: The request's repositories.
        context: The admin.
        agent_id: The agent.
        endpoint: The stored endpoint.
        payload: The fields to change.

    Returns:
        The webhook, without its secret.

    Raises:
        HTTPException: 404 when the webhook went away meanwhile; 422 for an unsafe URL.
    """
    workspace_id, webhook_id = context.workspace_id, endpoint.webhook_id
    attributes: dict[str, Any] = {}
    clear: list[str] = []
    if payload.url is not None:
        attributes["url"] = _safe_url(payload.url)
    if payload.enabled is not None:
        attributes["active"] = payload.enabled
        if payload.enabled and (not endpoint.active or endpoint.consecutive_failures):
            attributes["consecutive_failures"] = 0
        if payload.enabled and not endpoint.active:
            clear.extend(AUTO_DISABLE_FIELDS)
    updated: WebhookEndpoint | None = endpoint
    if attributes:
        updated = repositories.github.update_endpoint(workspace_id, webhook_id, **attributes)
    if updated is not None and clear:
        updated = repositories.github.clear_endpoint_fields(workspace_id, webhook_id, *clear)
    if updated is None:
        raise not_found()
    before, after = _audit_fields(endpoint), _audit_fields(updated)
    changed = sorted(name for name in after if before[name] != after[name])
    if changed:
        _record(
            repositories,
            context,
            "webhook.updated",
            agent_id,
            before={name: before[name] for name in changed},
            after={name: after[name] for name in changed},
        )
    return _read(updated, agent_id)


@router.get("/{workspace_id}/agents/{agent_id}/webhook", response_model=AgentWebhookRead)
def get_agent_webhook(context: WorkspaceAdmin, repositories: Bundle, agent_id: AgentId) -> AgentWebhookRead:
    """The webhook an agent's session events are sent to, without its secret.

    Args:
        context: The authorized workspace admin, signed in rather than holding a key.
        repositories: The request's repositories.
        agent_id: The agent's user id.

    Returns:
        The agent's webhook.

    Raises:
        HTTPException: 403 for an API key caller; 404 for an unknown agent or one with no webhook.
    """
    endpoint = _agent_endpoint(repositories, context, agent_id)
    if endpoint is None:
        raise not_found()
    return _read(endpoint, agent_id)


@router.put("/{workspace_id}/agents/{agent_id}/webhook", response_model=AgentWebhookRead)
def put_agent_webhook(
    payload: AgentWebhookWrite, context: WorkspaceAdmin, repositories: Bundle, agent_id: AgentId
) -> AgentWebhookRead:
    """Set up an agent's webhook, or change its URL or whether it is enabled.

    Setting one up returns its secret, which is never shown again; a change
    returns the webhook without it.

    Args:
        payload: The URL, required when setting one up, and the enabled flag.
        context: The authorized workspace admin, signed in rather than holding a key.
        repositories: The request's repositories.
        agent_id: The agent's user id.

    Returns:
        The agent's webhook, with its secret only when this call set it up.

    Raises:
        HTTPException: 403 for an API key caller; 404 for an unknown agent; 409 when another
            request set it up first; 422 for a missing, non-https or unsafe URL.
    """
    endpoint = _agent_endpoint(repositories, context, agent_id)
    if endpoint is None:
        return _create(repositories, context, agent_id, payload)
    return _update(repositories, context, agent_id, endpoint, payload)


@router.post("/{workspace_id}/agents/{agent_id}/webhook/rotate", response_model=AgentWebhookRead)
def rotate_agent_webhook_secret(context: WorkspaceAdmin, repositories: Bundle, agent_id: AgentId) -> AgentWebhookRead:
    """Mint a new secret for an agent's webhook, invalidating the old one at once.

    Args:
        context: The authorized workspace admin, signed in rather than holding a key.
        repositories: The request's repositories.
        agent_id: The agent's user id.

    Returns:
        The agent's webhook with its new secret, shown this once.

    Raises:
        HTTPException: 403 for an API key caller; 404 for an unknown agent or one with no webhook.
    """
    endpoint = _agent_endpoint(repositories, context, agent_id)
    if endpoint is None:
        raise not_found()
    salt = new_salt()
    secret = mint_secret(endpoint.webhook_id, salt)
    updated = repositories.github.update_endpoint(
        context.workspace_id,
        endpoint.webhook_id,
        secret_salt=salt,
        secret_hash=hash_secret(secret, salt),
        secret_hint=secret_hint(secret),
    )
    if updated is None:
        raise not_found()
    _record(repositories, context, "webhook.secret_rotated", agent_id)
    return _read(updated, agent_id, secret=secret)


@router.delete("/{workspace_id}/agents/{agent_id}/webhook", status_code=status.HTTP_204_NO_CONTENT)
def delete_agent_webhook(context: WorkspaceAdmin, repositories: Bundle, agent_id: AgentId) -> Response:
    """Stop sending an agent its session events, forgetting its webhook and delivery log.

    Args:
        context: The authorized workspace admin, signed in rather than holding a key.
        repositories: The request's repositories.
        agent_id: The agent's user id.

    Returns:
        An empty 204.

    Raises:
        HTTPException: 403 for an API key caller; 404 for an unknown agent or one with no webhook.
    """
    endpoint = _agent_endpoint(repositories, context, agent_id)
    if endpoint is None or not repositories.github.delete_endpoint(context.workspace_id, endpoint.webhook_id):
        raise not_found()
    _record(repositories, context, "webhook.deleted", agent_id, before=_audit_fields(endpoint))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{workspace_id}/agents/{agent_id}/webhook/deliveries", response_model=list[WebhookDeliveryRead])
def list_agent_webhook_deliveries(
    context: WorkspaceAdmin, repositories: Bundle, agent_id: AgentId
) -> list[WebhookDeliveryRead]:
    """The agent webhook's most recent deliveries, newest first, with each one's state and response.

    Args:
        context: The authorized workspace admin, signed in rather than holding a key.
        repositories: The request's repositories.
        agent_id: The agent's user id.

    Returns:
        Up to `DELIVERY_LOG_LIMIT` deliveries.

    Raises:
        HTTPException: 403 for an API key caller; 404 for an unknown agent or one with no webhook.
    """
    endpoint = _existing_endpoint(repositories, context, agent_id)
    rows = repositories.github.list_deliveries(context.workspace_id, endpoint.webhook_id, limit=DELIVERY_LOG_LIMIT)
    return [delivery_read(row) for row in rows]


@router.post("/{workspace_id}/agents/{agent_id}/webhook/ping", response_model=WebhookDeliveryRead)
def ping_agent_webhook(context: WorkspaceAdmin, repositories: Bundle, agent_id: AgentId) -> WebhookDeliveryRead:
    """Send a signed test ping to the agent's webhook now and log it, even while it is disabled.

    Args:
        context: The authorized workspace admin, signed in rather than holding a key.
        repositories: The request's repositories.
        agent_id: The agent's user id.

    Returns:
        The logged test delivery.

    Raises:
        HTTPException: 403 for an API key caller; 404 for an unknown agent or one with no webhook.
    """
    endpoint = _existing_endpoint(repositories, context, agent_id)
    event = ping_event(context.workspace_id, endpoint.webhook_id, endpoint.label, None)
    delivery = outbound.open_delivery(endpoint, event, delivery_id=outbound.new_delivery_id(), is_test=True)
    return delivery_read(outbound.send_now(repositories, endpoint, delivery))


@router.post(
    "/{workspace_id}/agents/{agent_id}/webhook/deliveries/{delivery_id}/redeliver",
    response_model=WebhookDeliveryRead,
)
def redeliver_agent_webhook_delivery(
    context: WorkspaceAdmin, repositories: Bundle, agent_id: AgentId, delivery_id: DeliveryId
) -> WebhookDeliveryRead:
    """Send one logged delivery of the agent's webhook again now, as a new entry pointing back at it.

    Args:
        context: The authorized workspace admin, signed in rather than holding a key.
        repositories: The request's repositories.
        agent_id: The agent's user id.
        delivery_id: The logged delivery to send again.

    Returns:
        The new delivery.

    Raises:
        HTTPException: 403 for an API key caller; 404 for an unknown agent, a missing webhook or delivery.
    """
    endpoint = _existing_endpoint(repositories, context, agent_id)
    original = repositories.github.get_delivery(context.workspace_id, endpoint.webhook_id, delivery_id)
    if original is None:
        raise not_found()
    return delivery_read(outbound.send_now(repositories, endpoint, outbound.redelivery(endpoint, original)))
