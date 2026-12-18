"""The Slack events function's entrypoint, run as `python -m app.domains.integrations.slack_events_entrypoint`.

Same image as the integrations routes, a different command. API Gateway sends it
`POST /api/slack/events` alone, and it serves `SlackIngress`, which verifies,
claims and queues each event from a light import set, so a cold start answers
Slack inside its three second deadline while the integrations function builds its
whole application during init. Importing this module imports neither FastAPI nor
any router.
"""

from __future__ import annotations

from app.common.composition.consumers import CONSUMERS, ConsumerScope

DOMAIN: ConsumerScope = CONSUMERS["integrations-slack-events"]
"""This function's grant, which `terraform/lambda_domains.tf` must match."""


def main() -> None:
    """Configure logging, then serve the Slack ingress on the adapter's port."""
    from app.domains.integrations.ingress_app import serve

    serve()


if __name__ == "__main__":
    main()
