"""Delivering an agent session event to the agent's own webhook.

The request that opened or prompted a session described the event and queued it
(see `app.common.agent_session_events`). Here the dispatch consumer finds the
agent's endpoint and, when it is configured and enabled, logs a delivery and
queues its first attempt, so the event is signed, retried and circuit broken
exactly like every other outbound webhook.

A delivery is a POST of the event as compact JSON with sorted keys, carrying:

- `X-Webhook-Event: AgentSessionEvent`.
- `X-Webhook-Delivery`, the delivery id, the same on every retry of one event.
- `X-Webhook-Timestamp`, milliseconds since the epoch when the attempt was signed.
- `X-Webhook-Signature: sha256=<hex>`, the HMAC-SHA256 of
  `<X-Webhook-Timestamp>.<raw body>` keyed with the secret shown when the webhook
  was set up or last rotated, `whsec_` prefix included.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping

from app.common.agent_session_events import EVENT_TYPE
from app.common.api.dependencies.repositories import Repositories
from app.domains.integrations.outbound.delivery import schedule

_log = logging.getLogger(__name__)

AGENT_WEBHOOK_PREFIX = "agent-"
"""What starts an agent endpoint's webhook id, which sorts after every ULID one."""


def agent_webhook_id(agent_id: str) -> str:
    """The webhook id of an agent's one endpoint.

    Args:
        agent_id: The agent.

    Returns:
        The id its endpoint and deliveries are stored under.
    """
    return f"{AGENT_WEBHOOK_PREFIX}{agent_id}"


def _event_time(value: Any) -> datetime | None:
    """When an event happened, which pins its delivery id so a redelivered job names the same delivery.

    Args:
        value: The event's `createdAt`.

    Returns:
        The time, or `None` when it is missing or unreadable.
    """
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


@dataclass(frozen=True)
class AgentSessionDelivery:
    """One queued agent session event, as a delivery carries it."""

    event: Mapping[str, Any]
    action: str
    event_type: str = EVENT_TYPE

    def body(self, *, webhook_id: str, delivery_id: str, timestamp_ms: int) -> dict[str, Any]:
        """The event with the delivery's own fields added.

        Args:
            webhook_id: The agent's endpoint.
            delivery_id: The delivery.
            timestamp_ms: When the delivery was logged, in milliseconds since the epoch.

        Returns:
            The JSON body.
        """
        return {
            **self.event,
            "webhookId": webhook_id,
            "webhookDeliveryId": delivery_id,
            "webhookTimestamp": timestamp_ms,
        }


def deliver_event(repositories: Repositories, job: Mapping[str, Any]) -> bool:
    """Log and queue one agent session event for the agent's webhook, when it has an enabled one.

    Args:
        repositories: The consumer's repositories.
        job: The queued job: `workspace_id`, `agent_id`, `seed` and `event`.

    Returns:
        Whether a delivery was queued; an agent with no webhook, or a disabled one, gets none.
    """
    workspace_id = str(job.get("workspace_id", ""))
    agent_id = str(job.get("agent_id", ""))
    seed = str(job.get("seed", ""))
    event = job.get("event")
    if not workspace_id or not agent_id or not seed or not isinstance(event, Mapping):
        _log.warning(
            "Dropped a malformed agent session event job.",
            extra={"event": "integrations.agent_session_event.malformed", "workspace_id": workspace_id},
        )
        return False
    endpoint = repositories.github.get_endpoint(workspace_id, agent_webhook_id(agent_id))
    if endpoint is None or not endpoint.active or endpoint.agent_id != agent_id:
        return False
    fields: Mapping[str, Any] = event
    delivery = AgentSessionDelivery(event=dict(fields), action=str(fields.get("action", "")))
    return schedule(repositories, endpoint, delivery, seed=seed, at=_event_time(fields.get("createdAt")))
