"""The public alert intake, `POST /v1/alerts`.

Unprefixed, outside `/api`, because it is a stable external contract rather than a
route of the product's own API: monitoring tools such as Watchlamp, CloudWatch and
generic webhooks post here with an alert integration key as the bearer credential.
The body is the PagerDuty Events v2 shape. A refused key answers 401 `invalid_key`,
or 403 `key_revoked` for a key that was revoked or rotated away. Rate limiting is the
shared middleware's, keyed by the presented key.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.common import alert_intake
from app.common.api.dependencies.repositories import Repositories, get_repositories
from app.common.api.schemas.alerts import AlertAccepted, AlertError, AlertEventBody
from app.common.db.dynamo.base import utc_now

router = APIRouter()

ALERTS_PATH = "/v1/alerts"

INTEGRATION_KEY = HTTPBearer(
    auto_error=False,
    scheme_name="AlertIntegrationKey",
    description="An alert integration key, minted on a team's alert integration, presented as a Bearer credential.",
)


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
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(INTEGRATION_KEY)],
) -> AlertAccepted | JSONResponse:
    """Trigger, acknowledge or resolve an alert by its dedup key.

    A trigger with a dedup key that has no open alert opens one and starts the
    escalation policy its severity routes to; with an open alert it appends the
    event. Acknowledge stops the escalation and resolve closes the alert. Repeating
    an event is safe.
    """
    try:
        sender = alert_intake.authenticate(repositories, credentials.credentials if credentials else None)
    except alert_intake.IntakeRefused as refused:
        code = status.HTTP_401_UNAUTHORIZED if refused.error == "invalid_key" else status.HTTP_403_FORBIDDEN
        headers = {"WWW-Authenticate": "Bearer"} if code == status.HTTP_401_UNAUTHORIZED else None
        return JSONResponse(status_code=code, content=AlertError(error=refused.error).model_dump(), headers=headers)
    return alert_intake.apply_event(repositories, sender, payload, utc_now())
