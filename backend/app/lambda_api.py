"""The single API function's entrypoint, run by `run.sh` as `python -m app.lambda_api`.

One FastAPI application serving every domain, run by uvicorn under the Lambda Web
Adapter, for the `lambda-api` zip module's API function. It is built through the same
`build_domain_app` as the per-domain entrypoints, so the one function answers every route
the per-domain functions answer between them, but each domain's routers are built on the
first request that needs them (`app.common.composition.lazy_domains`), which keeps
importing and routing every domain out of the cold start.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from webbpulse import composition

from app.common.composition.wiring import Domain, configure_logging
from app.common.core.config import settings

if TYPE_CHECKING:  # pragma: no cover
    from fastapi import FastAPI

API = Domain(name="api", title="Standupless API")
"""The API function's descriptor: its service name for logs and traces, and no routers.

Not a registry entry. The routers come from every registry entry at build time, and the
lifespan checks each served domain's secrets, so this descriptor declares none of its own.
"""


def _build(_served: composition.Domain) -> "FastAPI":
    """Every registry domain on one application, each built on its first request."""
    from app.common.composition.domains import DOMAINS
    from app.common.composition.lazy_domains import build_lazy_app

    return build_lazy_app(list(DOMAINS.values()), settings)


build_app, main = composition.domain_entrypoint(
    API,
    build=_build,
    settings=settings,
    configure_logging=configure_logging,
)


if __name__ == "__main__":
    main()
