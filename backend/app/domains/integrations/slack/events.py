"""Slack Events API callbacks, acknowledged on receipt and acted on from the dispatch queue.

Slack wants an answer within three seconds and retries a request it did not get
one for, so the receiver only verifies, filters and claims an event, then queues
it as a `slack.event` job and answers. The dispatch consumer runs the job here
against its own grant. An environment with no dispatch queue runs the event in
the request instead, which is how local development and the route tests behave.

The receiver's claim on the event id is what makes Slack's retries a no-op. A job
the consumer fails on is redelivered by SQS rather than by Slack, and the claims
the thread and intake handlers take on each message and reaction keep that
redelivery from crossing twice.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Mapping

from app.common.api.dependencies.repositories import Repositories
from app.common.core.config import settings
from app.common.db.dynamo.slack import SlackInstallation
from app.domains.integrations.slack import install, reactions, threads, unfurls

if TYPE_CHECKING:  # pragma: no cover
    from webbpulse.events import EventEnvelope

_log = logging.getLogger(__name__)

SLACK_EVENT_JOB = "slack.event"
"""The dispatch job kind that carries one Events API envelope."""


def _installation(repositories: Repositories, slack_team_id: str) -> SlackInstallation | None:
    """The installation a Slack team resolves to, or `None`.

    Args:
        repositories: The repositories to read the installation from.
        slack_team_id: Slack's id for the team the event came from.

    Returns:
        The installation bound to that team, or `None` when there is none.
    """
    return repositories.github.slack.installation_for_team(slack_team_id) if slack_team_id else None


def handle_event(repositories: Repositories, envelope: Mapping[str, Any]) -> None:
    """Act on one `event_callback`: an unfurl, a thread reply, an intake reaction or message, or the App leaving.

    Args:
        repositories: The repositories the handlers read and write.
        envelope: The Events API envelope Slack posted, already verified.
    """
    event = envelope.get("event") or {}
    if not isinstance(event, Mapping):
        return
    slack_team_id = str(envelope.get("team_id", ""))
    kind = event.get("type")
    if kind == "app_uninstalled":
        install.forget_team(repositories, slack_team_id)
        return
    if kind == "tokens_revoked":
        tokens = event.get("tokens") or {}
        if isinstance(tokens, Mapping) and tokens.get("bot"):
            install.forget_team(repositories, slack_team_id)
        return
    if kind == "link_shared":
        installation = _installation(repositories, slack_team_id)
        if installation is not None:
            unfurls.unfurl(repositories, installation, event)
        return
    if kind == "message":
        installation = _installation(repositories, slack_team_id)
        if installation is not None:
            threads.receive(repositories, installation, event)
            reactions.receive_message(repositories, installation, event)
        return
    if kind == "reaction_added":
        installation = _installation(repositories, slack_team_id)
        if installation is not None:
            reactions.receive(repositories, installation, event)


def send_to_dispatch(job: EventEnvelope) -> None:
    """Send one job envelope to the dispatch queue.

    Args:
        job: The envelope to send, whose payload names its job kind.
    """
    from webbpulse.events import enqueue

    enqueue(settings.WEBHOOK_DISPATCH_QUEUE_URL, job)


def queue_event(envelope: Mapping[str, Any]) -> bool:
    """Put one envelope on the dispatch queue as a `slack.event` job, when this environment has one.

    Args:
        envelope: The verified Events API envelope to run later.

    Returns:
        True once the job is queued, False when there is no dispatch queue to put it on.
    """
    from webbpulse.events import EventEnvelope

    if not settings.WEBHOOK_DISPATCH_QUEUE_URL:
        return False
    slack_team_id = str(envelope.get("team_id", ""))
    send_to_dispatch(
        EventEnvelope(
            name=SLACK_EVENT_JOB,
            payload={"kind": SLACK_EVENT_JOB, "envelope": dict(envelope)},
            scope=slack_team_id or None,
        )
    )
    return True


def run_job(repositories: Repositories, job: Mapping[str, Any]) -> None:
    """Run one queued `slack.event` job, dropping one that carries no envelope.

    Args:
        repositories: The dispatch consumer's repositories.
        job: The job payload, whose `envelope` is the Events API body.
    """
    envelope = job.get("envelope")
    if not isinstance(envelope, Mapping):
        _log.warning(
            "Dropped a Slack event job with no envelope.",
            extra={"event": "integrations.slack.event_malformed"},
        )
        return
    handle_event(repositories, envelope)
