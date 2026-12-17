"""The integrations domain's entrypoint, run as `python -m app.domains.integrations.entrypoint`.

Serves the workspace-scoped GitHub, webhook and transition routes, plus the two
routes GitHub itself calls under `/api/github`. It needs `SECRET_KEY` because the
install flow's `state` is a signed token, and the GitHub App credentials because
the callback mints an installation token to read the repository list.

Unlike the other domains, `main` does not build the application before serving.
It serves `SlackIngress`, which answers the health check and Slack's Events API
from a light import set and builds this application on the first other request,
so a cold start acknowledges Slack inside its three second deadline. Importing
this module imports neither FastAPI nor any router.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from fastapi import FastAPI


def build_app() -> FastAPI:
    """This domain's routers and the root routes, and nothing else.

    Returns:
        The integrations application.
    """
    from app.common.composition.domains import DOMAINS
    from app.common.composition.wiring import build_domain_app

    domain = DOMAINS["integrations"]
    return build_domain_app(domain, title=domain.title)


def main() -> None:
    """Configure logging, then serve the Slack ingress in front of the lazily built application."""
    from app.domains.integrations.ingress_app import serve

    serve()


if __name__ == "__main__":
    main()
