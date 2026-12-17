"""The two routes GitHub itself calls, which carry no session.

Both are unauthenticated at the gateway because GitHub cannot present a JWT, so
each authenticates its caller itself: the callback trusts only a `state` this
product signed, and the webhook receiver sits behind `GitHubSignatureMiddleware`,
which `add_github_signature_gate` wraps around the integrations application on
`WEBHOOK_PATH`. The gate holds the body to `MAX_BODY_BYTES` and verifies the HMAC over
the raw bytes before routing, so the receiver never parses attacker controlled JSON:
by the time `receive_webhook` runs, the body is one GitHub signed.

The receiver never calls GitHub. The claims the delivery id, enqueues and
answers, which keeps the request short enough that GitHub's own timeout cannot
make it redeliver work that is already running.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Annotated, Any
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Depends, Header, Request, Response, status
from fastapi.responses import RedirectResponse
from webbpulse.events import EventEnvelope, enqueue

from app.common.api.dependencies.repositories import Repositories, get_repositories
from app.common.core.config import settings
from app.domains.integrations import github_oauth
from app.domains.integrations.github_event_time import is_stale
from app.domains.integrations.install_state import (
    GITHUB_BINDING,
    StateError,
    browser_binder,
    redeem_state,
    release_browser,
    workspace_hint,
)
from app.domains.integrations.installs import BindRejected, bind_installation, refresh_installation
from app.domains.integrations.pr_status import is_own_check
from app.domains.integrations.service import not_configured
from app.domains.integrations.webhook_intake import GITHUB_WEBHOOK_PATH, body_digest, claim_delivery, release_delivery

router = APIRouter(prefix="/api", tags=["integrations"])

WEBHOOK_PATH = GITHUB_WEBHOOK_PATH
"""The receiver's full path, the one `GitHubSignatureMiddleware` guards."""

_log = logging.getLogger(__name__)

DELIVERY_SCOPE = "github-delivery"

BODY_SCOPE = "github-delivery-body"
"""The claim namespace for a delivery's body digest.

`X-GitHub-Delivery` is not covered by the signature, so a replay of a captured
body under a fresh delivery id would pass a claim on the id alone. The body is
signed, so its digest is claimed too.
"""

RELEVANT_EVENTS = frozenset(
    {
        "pull_request",
        "push",
        "installation",
        "installation_repositories",
        "issues",
        "issue_comment",
        "repository",
        "deployment_status",
        "pull_request_review",
        "check_run",
        "create",
        "release",
        "label",
    }
)


def _tag_matters(event: str, payload: Any) -> bool:
    """Whether a `create` or `release` delivery could record a release: a tag created, a Release published.

    A branch created and a Release edited, deleted or saved as a draft stay off the queue.
    """
    if not isinstance(payload, dict):
        return False
    if event == "create":
        return payload.get("ref_type") == "tag"
    return payload.get("action") == "published"


def _check_run_matters(payload: Any) -> bool:
    """Whether a `check_run` delivery could move a linked pull request's check state.

    The App's own run listing linked issues is answered without queueing. A run
    naming no pull request is queued only once it completes: that is how a check
    finishing after its pull request merged and its branch went arrives, while a
    trunk commit's runs starting and progressing stay off the queue.
    """
    check_run = payload.get("check_run") if isinstance(payload, dict) else None
    if not isinstance(check_run, dict):
        return False
    if not check_run.get("pull_requests") and check_run.get("status") != "completed":
        return False
    return not is_own_check(check_run, settings.GITHUB_APP_SLUG)


def _settings_url(repositories: Repositories, workspace_id: str, outcome: str) -> str:
    """Where the callback sends the browser back to.

    The outcome rides in the query string rather than in a flash message, because
    the callback has no session to attach one to. A workspace that cannot be named
    falls back to the workspace list, which is a page every signed in person has.
    """
    query = urlencode({"github": outcome})
    workspace = repositories.workspaces.get(workspace_id) if workspace_id else None
    slug = workspace.slug if workspace is not None else ""
    if not slug:
        return f"{settings.frontend_base_url}/workspaces?{query}"
    return f"{settings.frontend_base_url}/w/{quote(slug, safe='')}/settings?{query}"


def _redirect(repositories: Repositories, workspace_id: str, outcome: str) -> RedirectResponse:
    """A 302 to the settings page carrying one outcome code."""
    return RedirectResponse(_settings_url(repositories, workspace_id, outcome), status_code=status.HTTP_302_FOUND)


def _refuse_unproven(code: str, installation_id: str) -> str:
    """The outcome refusing a callback whose person GitHub did not vouch for, or `""`.

    `unverified` covers a missing code and a code GitHub would not answer for, and
    `not_yours` a person GitHub says cannot reach the installation. Without this
    proof the `installation_id` in the redirect is attacker controlled.
    """
    if not code:
        _log.warning("A GitHub callback carried no code.", extra={"event": "integrations.oauth_missing"})
        return "unverified"
    try:
        reachable = github_oauth.user_can_reach(code, installation_id)
    except github_oauth.OAuthError:
        _log.warning("User authorization gave no answer.", extra={"event": "integrations.oauth_unverified"})
        return "unverified"
    if not reachable:
        _log.warning(
            "The person who installed cannot reach that installation.",
            extra={"event": "integrations.install_rejected", "reason": "not_yours"},
        )
        return "not_yours"
    return ""


@router.get("/github/callback", status_code=status.HTTP_302_FOUND, response_class=RedirectResponse)
def github_callback(
    request: Request,
    repositories: Annotated[Repositories, Depends(get_repositories)],
    state: str = "",
    installation_id: str = "",
    setup_action: str = "",
    code: str = "",
) -> Response:
    """Bind a finished GitHub install to the workspace whose admin started it.

    GitHub sends the browser here with `installation_id`, `setup_action` and the
    `state` the install url carried, either as the Setup URL or, with user
    authorization during installation on, as the Callback URL with a `code` added.
    The workspace comes from the signed state alone and never from a query
    parameter, the state is redeemed once, and the installation id is checked
    against GitHub with the App JWT before anything is written. Whenever user
    authorization is configured, a `code` is required and exchanged to ask GitHub
    whether the person who came back can reach the installation: yes binds it even
    when it predates the state, while no, no code or no answer refuses it. Only an
    environment without user authorization falls back to the freshness check, which
    reads the installation's `created_at` and never the caller's `setup_action`.
    An `update` that GitHub sends with no state, because the change started on
    GitHub, only refreshes an installation that is already bound, and an install
    with no state, as when an organization owner approves a member's request, binds
    nothing. The state is redeemed only from the browser that holds its binder
    cookie, which is cleared on the way out.
    """
    if not settings.github_configured:
        raise not_configured()
    response = _finish_callback(
        repositories, state, installation_id, setup_action, code, browser_binder(request, GITHUB_BINDING)
    )
    release_browser(response, GITHUB_BINDING)
    return response


def _finish_callback(
    repositories: Repositories, state: str, installation_id: str, setup_action: str, code: str, binder: str
) -> Response:
    """The redirect one GitHub callback answers with, after binding whatever it proves.

    Args:
        repositories: The repository bundle.
        state: The signed state GitHub handed back, or `""`.
        installation_id: The installation GitHub names.
        setup_action: What GitHub says happened.
        code: The user authorization code, when configured.
        binder: The binder cookie the browser presented.

    Returns:
        A redirect to the settings page carrying the outcome.
    """
    if installation_id and not installation_id.isdigit():
        return _redirect(repositories, "", "error")

    if not state:
        if setup_action == "update" and installation_id:
            workspace_id = refresh_installation(repositories, installation_id)
            return _redirect(repositories, workspace_id, "updated" if workspace_id else "unbound")
        _log.warning("A GitHub callback carried no state.", extra={"event": "integrations.state_missing"})
        return _redirect(repositories, "", "unbound" if installation_id else "invalid_state")

    try:
        claims = redeem_state(state, repositories.idempotency, binder=binder)
    except StateError:
        _log.warning("A GitHub callback carried an unusable state.", extra={"event": "integrations.state_rejected"})
        return _redirect(repositories, workspace_hint(state), "invalid_state")

    workspace_id = str(claims["workspace_id"])
    user_id = str(claims["user_id"])

    if setup_action == "request" or not installation_id:
        return _redirect(repositories, workspace_id, "pending")

    issued_at = datetime.fromtimestamp(int(claims["iat"]), tz=timezone.utc)
    user_verified = github_oauth.configured()
    if user_verified:
        refusal = _refuse_unproven(code, installation_id)
        if refusal:
            return _redirect(repositories, workspace_id, refusal)
    try:
        outcome = bind_installation(
            repositories,
            workspace_id,
            installation_id,
            installed_by=user_id,
            state_issued_at=issued_at,
            user_verified=user_verified,
        )
    except BindRejected as rejection:
        _log.warning(
            "A GitHub installation could not be bound.",
            extra={"event": "integrations.install_rejected", "reason": rejection.reason},
        )
        return _redirect(repositories, workspace_id, rejection.reason)
    except Exception:
        _log.exception("Recording a GitHub installation failed.", extra={"event": "integrations.install_failed"})
        return _redirect(repositories, workspace_id, "error")

    return _redirect(repositories, workspace_id, outcome)


@router.post(WEBHOOK_PATH.removeprefix(router.prefix))
async def receive_webhook(
    request: Request,
    repositories: Annotated[Repositories, Depends(get_repositories)],
    x_github_event: Annotated[str | None, Header()] = None,
    x_github_delivery: Annotated[str | None, Header()] = None,
) -> Response:
    """Claim and enqueue one signed GitHub delivery, then answer at once.

    `GitHubSignatureMiddleware` has already refused an oversized body with 413, an
    unconfigured secret with 503 and a bad signature with 401, so the body read here
    is one GitHub signed and `json.loads` never sees a forged delivery. The
    delivery id and the body digest are then claimed in `idempotency`, which makes
    GitHub's redelivery of a request whose response it never saw, or a replay of a
    captured body under any id, a no-op rather than a second set of transitions.
    Those claims last only as long as GitHub's redelivery window, so a delivery
    whose signed event time is older than that window is refused as stale. A
    failed enqueue releases the claims, so GitHub's redelivery of the error it was
    answered does the work rather than being dropped as a replay.

    Args:
        request: The incoming request, whose verified body the gate replays.
        repositories: The repositories, for the delivery claims.
        x_github_event: The event name GitHub delivered.
        x_github_delivery: GitHub's id for the delivery.

    Returns:
        200 for a delivery acknowledged but not queued, a stale one included, or
        202 once it is queued.
    """
    body = await request.body()

    event = x_github_event or ""
    if event not in RELEVANT_EVENTS:
        return Response(
            content=json.dumps({"accepted": False, "reason": "ignored"}),
            media_type="application/json",
            status_code=status.HTTP_200_OK,
        )

    delivery = x_github_delivery or ""
    digest = body_digest(body)
    if not claim_delivery(
        repositories, delivery_scope=DELIVERY_SCOPE, body_scope=BODY_SCOPE, delivery=delivery, digest=digest
    ):
        _log.info(
            "Dropped a replayed GitHub delivery.",
            extra={"event": "integrations.delivery_replayed", "github_event": event},
        )
        return Response(
            content=json.dumps({"accepted": False, "reason": "duplicate"}),
            media_type="application/json",
            status_code=status.HTTP_200_OK,
        )

    try:
        payload: Any = json.loads(body)
    except ValueError:
        return Response(
            content=json.dumps({"accepted": False, "reason": "unparseable"}),
            media_type="application/json",
            status_code=status.HTTP_200_OK,
        )

    if is_stale(event, payload):
        _log.warning(
            "Dropped a GitHub delivery older than the redelivery window.",
            extra={"event": "integrations.delivery_stale", "github_event": event},
        )
        return Response(
            content=json.dumps({"accepted": False, "reason": "stale"}),
            media_type="application/json",
            status_code=status.HTTP_200_OK,
        )

    if event in ("create", "release") and not _tag_matters(event, payload):
        return Response(
            content=json.dumps({"accepted": False, "reason": "ignored"}),
            media_type="application/json",
            status_code=status.HTTP_200_OK,
        )

    if event == "check_run" and not _check_run_matters(payload):
        return Response(
            content=json.dumps({"accepted": False, "reason": "ignored"}),
            media_type="application/json",
            status_code=status.HTTP_200_OK,
        )

    installation = payload.get("installation") if isinstance(payload, dict) else None
    installation_id = str((installation or {}).get("id", "")) if isinstance(installation, dict) else ""

    try:
        enqueue(
            settings.GITHUB_EVENTS_QUEUE_URL,
            EventEnvelope(
                name=f"github.{event}",
                payload={"event": event, "delivery": delivery, "body": payload},
                scope=installation_id or None,
            ),
        )
    except Exception:
        release_delivery(
            repositories, delivery_scope=DELIVERY_SCOPE, body_scope=BODY_SCOPE, delivery=delivery, digest=digest
        )
        raise
    return Response(
        content=json.dumps({"accepted": True}),
        media_type="application/json",
        status_code=status.HTTP_202_ACCEPTED,
    )
