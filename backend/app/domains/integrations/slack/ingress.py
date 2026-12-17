"""The Events API acknowledgement, shared by the FastAPI route and the lightweight ingress.

Slack wants an answer within three seconds. Given a body whose signature already
verified, `acknowledge` parses it, answers a URL verification challenge, drops
events no handler wants, claims the event id so Slack's retries are a no-op, and
hands the envelope to the caller's queue. It imports neither the web framework
nor any repository, so the integrations function can answer Slack before the
application is built.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Mapping, Protocol

from app.domains.integrations.slack.filters import event_wanted

if TYPE_CHECKING:  # pragma: no cover
    from webbpulse.events import EventEnvelope

SLACK_EVENT_JOB = "slack.event"
"""The dispatch job kind that carries one Events API envelope."""

PLATFORM_SCOPE = "_platform"
"""The workspace slot of an event claim, since a Slack event id names no workspace."""

EVENT_SCOPE = "slack-event"
"""The claim scope Slack event ids are claimed under."""

EVENT_TTL_SECONDS = 86400.0
"""How long an event claim outlives Slack's retries."""

RETRY_HEADER = "x-slack-retry-num"
"""The header Slack sets on a retried delivery."""

EVENTS_PATH = "/api/slack/events"
"""The path Slack posts Events API requests to."""


class EventClaims(Protocol):
    """The idempotency claims the receiver takes on each event id."""

    def claim(self, workspace_id: str, scope: str, key: str, *, ttl_seconds: float = ...) -> bool:
        """Claim one key, answering whether this caller won it.

        Args:
            workspace_id: The workspace slot of the key.
            scope: What is being claimed.
            key: The key itself.
            ttl_seconds: How long the claim lives.

        Returns:
            True when nobody held the claim.
        """
        ...

    def release(self, workspace_id: str, scope: str, key: str) -> None:
        """Drop a claim so a failed caller can be retried.

        Args:
            workspace_id: The workspace slot of the key.
            scope: What was claimed.
            key: The key itself.
        """
        ...


@dataclass(frozen=True)
class Answer:
    """What the receiver sends back to Slack.

    Attributes:
        status: The HTTP status code.
        body: The JSON body.
    """

    status: int
    body: dict[str, Any] = field(default_factory=lambda: {"ok": True})


INVALID_SIGNATURE = Answer(401, {"error_code": "INVALID_SIGNATURE", "message": "The signature does not verify."})
"""The answer to a request whose signature did not verify."""

INVALID_BODY = Answer(400, {"error_code": "INVALID_BODY"})
"""The answer to a signed body that is not a JSON object."""

DUPLICATE = Answer(200, {"ok": True, "duplicate": True})
"""The answer to a delivery this receiver has already taken."""

OK = Answer(200, {"ok": True})
"""The answer to a delivery that is taken or deliberately ignored."""


def event_job(envelope: Mapping[str, Any]) -> EventEnvelope:
    """The `slack.event` dispatch job carrying one Events API envelope.

    Args:
        envelope: The verified envelope.

    Returns:
        The job, scoped to the Slack team the event came from.
    """
    from webbpulse.events import EventEnvelope

    slack_team_id = str(envelope.get("team_id", ""))
    return EventEnvelope(
        name=SLACK_EVENT_JOB,
        payload={"kind": SLACK_EVENT_JOB, "envelope": dict(envelope)},
        scope=slack_team_id or None,
    )


def acknowledge(
    body: bytes,
    *,
    retried: bool,
    claims: EventClaims,
    enqueue: Callable[[Mapping[str, Any]], bool],
    run_inline: Callable[[Mapping[str, Any]], None],
) -> Answer:
    """Answer one signed Events API request, queuing the work rather than doing it.

    Args:
        body: The raw body, whose signature has already verified.
        retried: Whether Slack marked the delivery as a retry.
        claims: The idempotency claims on event ids.
        enqueue: Queues the envelope, returning False when there is no queue.
        run_inline: Runs the envelope in the request when there is no queue.

    Returns:
        The answer to send Slack.

    Raises:
        Exception: Whatever `enqueue` raised, after the claim is released, or whatever
            `run_inline` raised.
    """
    try:
        envelope = json.loads(body)
    except ValueError:
        return INVALID_BODY
    if not isinstance(envelope, dict):
        return INVALID_BODY
    if envelope.get("type") == "url_verification":
        return Answer(200, {"challenge": str(envelope.get("challenge", ""))})
    if envelope.get("type") != "event_callback":
        return OK
    if not event_wanted(envelope.get("event") or {}):
        return OK
    event_id = str(envelope.get("event_id", ""))
    if not event_id and retried:
        return DUPLICATE
    if event_id and not claims.claim(PLATFORM_SCOPE, EVENT_SCOPE, event_id, ttl_seconds=EVENT_TTL_SECONDS):
        return DUPLICATE
    try:
        queued = enqueue(envelope)
    except Exception:
        if event_id:
            claims.release(PLATFORM_SCOPE, EVENT_SCOPE, event_id)
        raise
    if not queued:
        run_inline(envelope)
    return OK
