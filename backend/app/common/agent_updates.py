"""Changing an agent from MCP, through the workspaces image's agents consumer.

The integrations function, where MCP runs, reads the `users` table and never writes
it. `update_agent` is the one MCP tool that changes a `users` row, so it does not
write: it invokes the `workspaces-agents-consumer` function, which is built from the
workspaces image, has no gateway route and no function URL, and holds the only grant
that tool needs.

The invocation carries the caller's own bearer and nothing else about who they are.
The consumer verifies that bearer in its own process, as an API key against its
stored hash or as an MCP access token against the issuer's key set, and resolves
the same `AuthzContext` the MCP endpoint does. It never reads an authorizer context
or an identity field from the payload, so a caller able to invoke it gains nothing a
valid credential would not already grant. It then rechecks the tool's scopes and
the admin capability, and writes through `agents.update_agent`, whose `users` write
only lands on an agent's row.

Neither side logs the bearer or the payload.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Any, Optional, Protocol

from fastapi import HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError
from starlette.requests import Request

from app.common import agents
from app.common.api.dependencies.authz import (
    AuthzContext,
    Capability,
    bearer_claims_of,
    bound_workspace_of,
    check_capability,
    missing_scopes,
    resolve_context,
)
from app.common.api.dependencies.repositories import Repositories
from app.common.api.schemas.agents import AgentRead, AgentUpdate
from app.common.change_source import MCP
from app.common.core.config import settings

_log = logging.getLogger(__name__)

CONSUMER_SUFFIX = "-workspaces-agents-consumer"
"""What follows the resource prefix in the consumer's function name."""

REQUIRED_SCOPES: tuple[str, ...] = ("members:write", "admin")
"""The scopes `update_agent` needs, checked again by the consumer."""

UNAUTHENTICATED = {"error_code": "NOT_AUTHENTICATED", "message": "Sign in first."}
INVALID_INVOCATION = {"error_code": "INVALID_REQUEST", "message": "That agent change could not be read."}
INSUFFICIENT_SCOPE = {"error_code": "INSUFFICIENT_SCOPE", "message": "This credential cannot change agents."}
UNAVAILABLE = {"error_code": "UNAVAILABLE", "message": "That agent change could not be completed."}


class AgentUpdateInvocation(BaseModel):
    """What the integrations function sends the agents consumer, and all it sends.

    Attributes:
        bearer: The caller's own credential, exactly as it reached the MCP endpoint.
        agent_id: The agent to change.
        update: The fields to change; only the ones set are sent.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    bearer: SecretStr
    agent_id: str = Field(min_length=1)
    update: AgentUpdate


class AgentUpdateReply(BaseModel):
    """The consumer's answer: the agent after the change, or the status and detail of a refusal.

    Attributes:
        status: The HTTP status the agents route would have answered.
        agent: The agent after the change, on success.
        detail: The refusal's error detail, otherwise.
    """

    model_config = ConfigDict(extra="forbid")

    status: int
    agent: Optional[AgentRead] = None
    detail: Any = None


class LambdaClient(Protocol):
    """The one call this module makes on a boto3 Lambda client."""

    def invoke(self, *, FunctionName: str, InvocationType: str, Payload: bytes) -> Mapping[str, Any]:  # noqa: N803
        """Invoke a function synchronously.

        Args:
            FunctionName: The function's name.
            InvocationType: `RequestResponse`.
            Payload: The JSON event.

        Returns:
            The invoke response, whose `Payload` streams the function's result.
        """
        ...


def consumer_function_name() -> str:
    """The agents consumer's function name, which shares this function's resource prefix."""
    return f"{settings.dynamodb_table_prefix}{CONSUMER_SUFFIX}"


def _client() -> LambdaClient:
    """A Lambda client in this function's region."""
    import boto3

    client: LambdaClient = boto3.client("lambda", region_name=settings.AWS_REGION or None)
    return client


def invoke_lambda(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    """Invoke the agents consumer synchronously and answer its decoded result.

    Args:
        payload: The invocation, already serialisable.

    Returns:
        The consumer's reply object.

    Raises:
        HTTPException: 503 when the consumer failed or answered something unreadable.
    """
    response = _client().invoke(
        FunctionName=consumer_function_name(),
        InvocationType="RequestResponse",
        Payload=json.dumps(payload).encode(),
    )
    if response.get("FunctionError"):
        _log.error("agents consumer failed", extra={"event": "agents.consumer_failed"})
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=UNAVAILABLE)
    try:
        decoded = json.loads(response["Payload"].read())
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=UNAVAILABLE) from exc
    if not isinstance(decoded, Mapping):
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=UNAVAILABLE)
    return decoded


invoke_consumer: Callable[[Mapping[str, Any]], Mapping[str, Any]] = invoke_lambda
"""How the integrations side reaches the consumer; tests point it at `handle_invocation`."""


def update_agent_through_members(bearer: str, agent_id: str, update: AgentUpdate) -> AgentRead:
    """Change an agent by invoking the agents consumer with the caller's own bearer.

    Args:
        bearer: The credential the MCP request carried.
        agent_id: The agent to change.
        update: The fields to change.

    Returns:
        The agent after the change.

    Raises:
        HTTPException: The consumer's refusal, with the status and detail the agents route answers.
    """
    if not bearer:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=UNAUTHENTICATED)
    payload = {
        "bearer": bearer,
        "agent_id": agent_id,
        "update": update.model_dump(mode="json", exclude_unset=True),
    }
    try:
        reply = AgentUpdateReply.model_validate(invoke_consumer(payload))
    except ValidationError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=UNAVAILABLE) from exc
    if reply.status == status.HTTP_200_OK and reply.agent is not None:
        return reply.agent
    raise HTTPException(status_code=reply.status, detail=reply.detail)


def resolve_bearer_context(bearer: str, repositories: Repositories) -> Optional[AuthzContext]:
    """The MCP caller's context, from the bearer alone.

    The request built here carries the bearer and no other header, so no authorizer
    context exists to be trusted: the credential is verified in this process or not at
    all. The workspace comes from the credential's own tenant claim, as on the MCP
    endpoint, and the change is attributed to MCP.

    Args:
        bearer: The presented credential.
        repositories: This function's bundle.

    Returns:
        The caller's context, or `None` for any credential that does not verify.
    """
    if not bearer:
        return None
    request = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/",
            "query_string": b"",
            "headers": [(b"authorization", f"Bearer {bearer}".encode())],
        }
    )
    claims = bearer_claims_of(request, repositories)
    if claims is None:
        return None
    workspace_id = bound_workspace_of(claims)
    if not workspace_id:
        return None
    context = resolve_context(request, repositories, workspace_id, claims)
    if context is None:
        return None
    return replace(context, source=MCP)


def _reply(status_code: int, *, agent: Optional[AgentRead] = None, detail: Any = None) -> dict[str, Any]:
    """One reply, serialised."""
    return AgentUpdateReply(status=status_code, agent=agent, detail=detail).model_dump(mode="json")


def handle_invocation(repositories: Repositories, event: Any) -> dict[str, Any]:
    """Run one agent change for the consumer, failing closed at every step.

    Args:
        repositories: The consumer's bundle.
        event: The invocation as the adapter delivered it.

    Returns:
        The serialised `AgentUpdateReply`.
    """
    try:
        invocation = AgentUpdateInvocation.model_validate(event)
    except ValidationError:
        _log.warning("agents consumer refused an unreadable invocation", extra={"event": "agents.invalid"})
        return _reply(status.HTTP_400_BAD_REQUEST, detail=INVALID_INVOCATION)

    context = resolve_bearer_context(invocation.bearer.get_secret_value(), repositories)
    if context is None:
        _log.warning("agents consumer refused an unverified bearer", extra={"event": "agents.unauthenticated"})
        return _reply(status.HTTP_401_UNAUTHORIZED, detail=UNAUTHENTICATED)
    if missing_scopes(context.scopes, REQUIRED_SCOPES):
        return _reply(status.HTTP_403_FORBIDDEN, detail=INSUFFICIENT_SCOPE)

    try:
        check_capability(repositories, context, Capability.WORKSPACE_ADMIN)
        updated = agents.update_agent(repositories, context, invocation.agent_id, invocation.update)
    except HTTPException as exc:
        return _reply(exc.status_code, detail=exc.detail)
    _log.info("agent updated through the agents consumer", extra={"event": "agents.updated"})
    return _reply(status.HTTP_200_OK, agent=updated)
