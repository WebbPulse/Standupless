"""The public alert intake, `POST /v1/alerts`.

Unprefixed, outside `/api`, because it is a stable external contract rather than a
route of the product's own API: monitoring tools such as Watchlamp, CloudWatch and
generic webhooks post here with an alert integration key as the bearer credential.
The body is the PagerDuty Events v2 shape. A refused key answers 401 `invalid_key`,
or 403 `key_revoked` for a key that was revoked or rotated away. The key is checked
before the body is read, so a caller without a working key never reaches body
parsing or validation. Rate limiting is the shared middleware's, keyed by the
presented key.

The key is read from the `Authorization` header inside the handler rather than through
a FastAPI security scheme, so the OpenAPI operation declares no `security`
requirement. A declared requirement is what the shared e2e suite reads as "the
gateway's identity authorizer guards this route", and this route deliberately has
none: the gateway serves it with `authorization_type` NONE and the key is verified
here, the same shape as the SCIM, MCP and webhook entry points.
"""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from fastapi.security.utils import get_authorization_scheme_param

from app.common import alert_intake
from app.common.api.dependencies.repositories import Repositories, get_repositories, repositories_for
from app.common.api.schemas.alerts import AlertAccepted, AlertError, AlertEventBody
from app.common.db.dynamo.base import utc_now

ALERTS_PATH = "/v1/alerts"


def presented_key(request: Request) -> str | None:
    """The alert integration key a sender presented as its Bearer credential.

    Args:
        request: The inbound intake request.

    Returns:
        The credential after `Bearer`, or None when the header is missing, names
        another scheme or carries no credential.
    """
    scheme, credentials = get_authorization_scheme_param(request.headers.get("Authorization"))
    if scheme.lower() != "bearer" or not credentials:
        return None
    return credentials


SENDER_STATE = "alert_sender"
"""The `request.state` attribute the authenticated sender is carried on into the handler."""


def _refusal(refused: alert_intake.IntakeRefused) -> JSONResponse:
    """Render a refused key as the contract's 401 `invalid_key` or 403 `key_revoked`.

    Args:
        refused: Why the presented credential was refused.

    Returns:
        The error response, challenging for a Bearer credential when it is a 401.
    """
    code = status.HTTP_401_UNAUTHORIZED if refused.error == "invalid_key" else status.HTTP_403_FORBIDDEN
    headers = {"WWW-Authenticate": "Bearer"} if code == status.HTTP_401_UNAUTHORIZED else None
    return JSONResponse(status_code=code, content=AlertError(error=refused.error).model_dump(), headers=headers)


class AuthenticateFirstRoute(APIRoute):
    """A route that checks the alert integration key before FastAPI reads the body.

    FastAPI reads, decodes and validates a declared body before the handler runs,
    so a key checked in the handler would answer an unauthenticated `{}` with 422
    and its field errors. This route authenticates on the raw request first and
    refuses without touching the body; the declared body keeps its OpenAPI schema
    and its usual 422 for a caller whose key works.
    """

    def get_route_handler(self) -> Callable[[Request], Coroutine[object, object, Response]]:
        """Wrap FastAPI's handler so the key is authenticated before it runs.

        Returns:
            A handler that answers a refused key itself and otherwise hands the
            request, carrying its sender on `request.state`, to FastAPI's handler.
        """
        handler = super().get_route_handler()

        async def authenticate_first(request: Request) -> Response:
            """Refuse a bad key before the body is read, or record the sender and continue.

            Args:
                request: The incoming request.

            Returns:
                The refusal for a bad key, else FastAPI's response.
            """
            presented = presented_key(request)
            try:
                sender = await run_in_threadpool(alert_intake.authenticate, repositories_for(request), presented)
            except alert_intake.IntakeRefused as refused:
                return _refusal(refused)
            setattr(request.state, SENDER_STATE, sender)
            return await handler(request)

        return authenticate_first


def authenticated_sender(request: Request) -> alert_intake.Sender:
    """The sender `AuthenticateFirstRoute` authenticated for this request.

    Args:
        request: The request the route authenticated.

    Returns:
        The integration the request's key sends alerts for.

    Raises:
        RuntimeError: The route was mounted without `AuthenticateFirstRoute`.
    """
    sender: object = getattr(request.state, SENDER_STATE, None)
    if not isinstance(sender, alert_intake.Sender):
        raise RuntimeError("the alert intake must be served by AuthenticateFirstRoute")
    return sender


router = APIRouter(route_class=AuthenticateFirstRoute)


@router.post(
    ALERTS_PATH,
    response_model=AlertAccepted,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["alerts"],
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": AlertError, "description": "The key is not an alert integration key."},
        status.HTTP_403_FORBIDDEN: {"model": AlertError, "description": "The key was revoked or rotated away."},
    },
)
def post_alert(
    payload: AlertEventBody,
    repositories: Annotated[Repositories, Depends(get_repositories)],
    sender: Annotated[alert_intake.Sender, Depends(authenticated_sender)],
) -> AlertAccepted:
    """Trigger, acknowledge or resolve an alert by its dedup key.

    The sender authenticates with a team's alert integration key presented as
    `Authorization: Bearer <key>`.

    A trigger with a dedup key that has no open alert opens one and starts the
    escalation policy its severity routes to; with an open alert it appends the
    event. Acknowledge stops the escalation and resolve closes the alert. Repeating
    an event is safe.
    """
    return alert_intake.apply_event(repositories, sender, payload, utc_now())
