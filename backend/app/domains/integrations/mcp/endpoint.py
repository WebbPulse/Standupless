"""The MCP endpoint: one path, the streamable HTTP transport, four methods.

This route carries no authorization dependency, and that is deliberate rather than
an oversight. An MCP client must be able to reach the endpoint unauthenticated to
receive the `WWW-Authenticate` challenge naming the authorization server, which is
how the discovery handshake starts. A dependency that raised before the handler ran
could not set that header, so the bearer check happens inside the handler instead.

The gateway route key carries `authorization_type = "NONE"` for the same reason, so
no authorizer ever runs on this path and both credentials it accepts are verified in
this process: an API key against its stored hash, and an OAuth access token against
the issuer's published key set. Verifying a token fetches that key set over a
blocking socket, so the bearer is resolved in a worker thread rather than on the
event loop: a stack serving the issuer and this endpoint from one process deadlocks
against itself otherwise.

The route is not public. Every request carrying a body is refused without a
verified bearer, before anything reads a table, and the challenge header is the
only thing an unauthenticated caller ever receives.

Authorization after that point is the product's ordinary path. The bearer resolves
to the same `AuthzContext` a browser session does, through the same `require`
dependency logic, so a tool cannot reach a team its credential could not reach
over HTTP.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from dataclasses import replace
from typing import Annotated, Any, Mapping, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from webbpulse.identity.api_keys import TENANT_CLAIM
from webbpulse.identity.scopes import bearer_credential

from app.common.api.dependencies.authz import (
    READ_ONLY_ROLE_DETAIL,
    AuthzContext,
    bearer_claims_of,
    insufficient_scope_detail,
    missing_scopes,
    resolve_context,
)
from app.common.api.dependencies.repositories import Repositories, get_repositories
from app.common.change_source import MCP
from app.common.core.config import settings
from app.common.workspace_features import features_for_tool, refuse_if_disabled
from app.domains.integrations.mcp.arguments import check_arguments
from app.domains.integrations.mcp.toolkit import http_error_message, resolve_team_arguments, validation_message
from app.domains.integrations.mcp.tools import FEATURE_OF_TOOL, TOOLS, TOOLS_BY_NAME, ToolCall, render
from app.domains.integrations.mcp.transport import (
    INSUFFICIENT_SCOPE,
    INTERNAL_ERROR,
    INVALID_PARAMS,
    METHOD_NOT_FOUND,
    PARSE_ERROR,
    PROTOCOL_VERSION,
    READ_ONLY_ROLE,
    ProtocolError,
    ToolContent,
    ToolError,
    challenge_header,
    content_result,
    failure,
    parse_request,
    success,
    tool_result,
)

router = APIRouter(prefix="/api/mcp", tags=["mcp"])

_log = logging.getLogger(__name__)

SERVER_NAME = "standupless"

SERVER_TITLE = "Standupless"


def _issuer() -> str:
    """Where the authorization server lives, for the challenge header."""
    return str(getattr(settings, "IDENTITY_ISSUER", "") or "").rstrip("/")


def _unauthenticated() -> Response:
    """The 401 every unverified request gets, carrying the discovery challenge."""
    return JSONResponse(
        status_code=401,
        content={"error_code": "NOT_AUTHENTICATED", "message": "This endpoint needs an OAuth bearer token."},
        headers={"WWW-Authenticate": challenge_header(_issuer())},
    )


def _resolve_context(request: Request, repositories: Repositories) -> Optional[AuthzContext]:
    """The authorization context this bearer resolves to, or `None` to challenge.

    Two credentials arrive here and both are verified in this process, because the
    gateway route carries no authorizer. An API key verifies against its stored hash;
    an OAuth access token verifies against the issuer's published key set, checking
    the signature, the issuer, the RFC 8707 resource it is bound to as its audience,
    and its expiry. Neither check is written here: both are the identity package's.

    The workspace comes from the credential's own tenant claim rather than from a
    path, because there is no path to put it in: consent bound the token to exactly
    one workspace, and that binding is what this reads. A session token carries no
    tenant claim and is refused, which is deliberate: a browser session has no
    business calling tools.

    Everything after that is `resolve_context` in the authorization module, the
    same code `require` runs, so membership is read live and scopes are intersected
    against it on every request. A token whose subject has left the workspace
    resolves to nothing, exactly as an API key on an HTTP route would.

    The claims are resolved once and handed on, so a token's signature is checked a
    single time per request rather than once to read the tenant and again to authorize
    against it.

    Every change made here is attributed to MCP whichever credential arrived, because
    the request reached this endpoint and not the HTTP API.
    """
    claims = bearer_claims_of(request, repositories)
    if claims is None:
        return None
    workspace_id = str(claims.get(TENANT_CLAIM, "") or "").strip()
    if not workspace_id:
        return None
    context = resolve_context(request, repositories, workspace_id, claims)
    if context is None:
        return None
    return replace(context, source=MCP)


@router.get("", status_code=405)
def reject_get() -> Response:
    """Refuse a `GET`, carrying the challenge so discovery still starts from it.

    405 rather than 404, because the path exists and the method does not. There is
    no SSE stream to open here, which is what a client issuing a `GET` is asking
    for.
    """
    return JSONResponse(
        status_code=405,
        content={"error_code": "METHOD_NOT_ALLOWED", "message": "This endpoint takes POST."},
        headers={"WWW-Authenticate": challenge_header(_issuer())},
    )


@router.delete("")
def end_session(
    request: Request,
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> Response:
    """End a session. Stateless here, so this only confirms the bearer.

    Answered rather than refused because the specification has clients call it on
    shutdown, and a 404 would make a clean disconnect look like a failure. There is
    no server-side session to discard: every request carries its own bearer.
    """
    if _resolve_context(request, repositories) is None:
        return _unauthenticated()
    return Response(status_code=204)


@router.post("")
async def handle(
    request: Request,
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> Response:
    """One JSON-RPC request or notification, answered in the response body.

    The bearer is verified before the body is parsed, so an unauthenticated caller
    never reaches the dispatch table and nothing it sends is acted on.

    Resolving the bearer runs in a worker thread because verifying an OAuth token
    fetches the issuer's key set over a blocking socket. On the event loop that call
    stalls every other request on the worker, and where one process serves both the
    issuer and this endpoint it stalls the very response it is waiting for, so the
    fetch times out and a valid token reads as unverifiable.
    """
    context = await run_in_threadpool(_resolve_context, request, repositories)
    if context is None:
        return _unauthenticated()

    try:
        payload = json.loads(await request.body())
    except ValueError:
        return JSONResponse(status_code=200, content=failure(None, PARSE_ERROR, "Invalid JSON"))

    try:
        request_id, method, params, is_notification = parse_request(payload)
    except ProtocolError as exc:
        return JSONResponse(status_code=200, content=failure(None, exc.code, exc.message))

    if is_notification:
        return Response(status_code=202)

    try:
        result = _dispatch(method, params, context, repositories, bearer=bearer_credential(request))
    except ProtocolError as exc:
        return JSONResponse(
            status_code=200,
            content=failure(request_id, exc.code, exc.message, data=exc.data),
        )
    except Exception:
        _log.exception("mcp method failed", extra={"method": method})
        return JSONResponse(
            status_code=200,
            content=failure(request_id, INTERNAL_ERROR, "That request could not be completed"),
        )

    return JSONResponse(status_code=200, content=success(request_id, result))


def _dispatch(
    method: str,
    params: Mapping[str, Any],
    context: AuthzContext,
    repositories: Repositories,
    *,
    bearer: str = "",
) -> dict[str, Any]:
    """Route one method to its handler, or raise `METHOD_NOT_FOUND`.

    Four methods only. No `resources/*`, no `prompts/*` and no `sampling/*`: each
    would be a second surface onto the same data with its own visibility rules, and
    the tools already cover what an agent needs.
    """
    if method == "initialize":
        return _initialize()
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [tool.descriptor() for tool in TOOLS]}
    if method == "tools/call":
        return _call_tool(params, context, repositories, bearer=bearer)
    raise ProtocolError(METHOD_NOT_FOUND, f"Unknown method: {method}")


def _initialize() -> dict[str, Any]:
    """The handshake response, advertising tools and nothing else."""
    return {
        "protocolVersion": PROTOCOL_VERSION,
        "capabilities": {"tools": {"listChanged": False}},
        "serverInfo": {"name": SERVER_NAME, "title": SERVER_TITLE, "version": "1"},
    }


RETIRED_TEAM_TOOLS: frozenset[str] = frozenset(
    {"retire_team", "unretire_team", "delete_team", "leave_team", "remove_team_member"}
)
"""The write tools a retired team still takes: retiring, un-retiring, deleting and leaving it."""


def _call_tool(
    params: Mapping[str, Any],
    context: AuthzContext,
    repositories: Repositories,
    *,
    bearer: str = "",
) -> dict[str, Any]:
    """Run one tool, after checking the bearer carries the scopes it needs.

    A missing scope is a protocol error rather than an error result, because no
    retry of the same call can succeed: the credential itself is too narrow, and
    the model should stop rather than rephrase. A tool that ran and refused answers
    an error result instead, which the model can read and act on. That includes the
    routes' own `HTTPException`s and payload validation errors, which the shared
    write paths raise and which reach the model as the message a person would read.

    The arguments are checked against the tool's schema before its handler runs, so
    an unknown or missing argument is refused here, once, for every tool. A write
    tool called by a viewer is refused before anything else is read, with the
    `READ_ONLY_ROLE` code and the REST route's 403 body. A write
    tool naming a retired team in `team_id` is refused here too, and so is a write
    tool in an area of the product the workspace has turned off, answered with the
    same FEATURE_DISABLED message a REST write gets.
    """
    name = params.get("name")
    if not isinstance(name, str) or not name:
        raise ProtocolError(INVALID_PARAMS, "A tool call must name a tool")

    tool = TOOLS_BY_NAME.get(name)
    if tool is None:
        raise ProtocolError(METHOD_NOT_FOUND, f"Unknown tool: {name}")

    if context.is_read_only and not tool.read_only:
        raise _read_only_role()

    missing = _missing_scopes(context, tool.scopes)
    if missing:
        raise _insufficient_scope(context, repositories, tool.scopes, missing)

    arguments = params.get("arguments") or {}
    if not isinstance(arguments, Mapping):
        raise ProtocolError(INVALID_PARAMS, "arguments must be an object")

    try:
        checked = check_arguments(tool.name, tool.schema, arguments)
        call = ToolCall(context=context, repositories=repositories, arguments=checked, bearer=bearer)
        writes = not tool.read_only and tool.name not in RETIRED_TEAM_TOOLS
        if not tool.read_only:
            refuse_if_disabled(
                repositories, context.workspace_id, *features_for_tool(FEATURE_OF_TOOL.get(tool.name), checked)
            )
        resolved = resolve_team_arguments(call, administer=tool.administers_team, writes=writes)
        answered = _timed(tool.name, lambda: tool.handler(resolved))
        if isinstance(answered, ToolContent):
            return content_result(render(answered.summary), answered.blocks)
        return tool_result(render(answered))
    except ToolError as exc:
        return tool_result(exc.message, is_error=True)
    except HTTPException as exc:
        return tool_result(http_error_message(exc), is_error=True)
    except ValidationError as exc:
        return tool_result(validation_message(exc), is_error=True)


def _timed(tool_name: str, run: Callable[[], Any]) -> Any:
    """Run one tool's handler and log how long it took and how much of that was processor time.

    The processor time is this thread's own. The issue search runs on it from start to end,
    so the gap between the two is its waiting, mostly on DynamoDB. A tool that reads on pool
    threads does work there that this figure leaves out and the gap includes.
    The line holds the tool's name and the two figures, never an argument or a result.

    Args:
        tool_name: The tool's name.
        run: The handler, bound to its call.

    Returns:
        What the handler answered.
    """
    started = time.perf_counter()
    started_cpu = time.thread_time()
    try:
        return run()
    finally:
        _log.info(
            "mcp_tool_timed",
            extra={
                "event": "integrations.mcp.tool_timed",
                "tool": tool_name,
                "duration_ms": round((time.perf_counter() - started) * 1000),
                "cpu_ms": round((time.thread_time() - started_cpu) * 1000),
            },
        )


def _read_only_role() -> ProtocolError:
    """The refusal for a write tool called by a viewer, with the REST route's 403 body as its data."""
    detail = dict(READ_ONLY_ROLE_DETAIL)
    message = str(detail.pop("message"))
    return ProtocolError(READ_ONLY_ROLE, message, data={**detail, "status": 403})


def _insufficient_scope(
    context: AuthzContext,
    repositories: Repositories,
    required: tuple[str, ...],
    missing: list[str],
) -> ProtocolError:
    """The refusal for a tool whose scopes the credential lacks, saying how to get them.

    A scope the caller's role cannot hold is named as that, because no grant would
    help. Otherwise the refusal names both ways to get it, because by now every
    credential is attributed to MCP and an OAuth token cannot be told from an API key:
    an OAuth client is told to authorize again for the scope, which adds it to the
    existing grant and keeps what the grant already held, and an API key is pointed
    at the API keys page, since a key's scopes are fixed when it is created. The body
    is the one a REST route refuses with.
    """
    detail = insufficient_scope_detail(context, missing, repositories)
    message = str(detail.pop("message"))
    data: dict[str, Any] = {"error_code": detail.pop("error_code"), "required": list(required), **detail}
    return ProtocolError(INSUFFICIENT_SCOPE, message, data=data)


def _missing_scopes(context: AuthzContext, required: tuple[str, ...]) -> list[str]:
    """Which of a tool's scopes this credential does not carry.

    A user context reaching this endpoint still has to carry scopes, unlike an HTTP
    route where a session is unrestricted. A browser session has no business
    calling tools, and treating it as unrestricted here would make the endpoint a
    way around the scope system rather than a part of it. That is why this calls
    the shared comparison directly rather than through `require_scopes_present`,
    which exempts a session.
    """
    return missing_scopes(context.scopes, required)
