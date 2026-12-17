"""What `/health` answers, shared by the full application and the integrations ingress.

The body names the deployed commit when the deploy set `DEPLOY_COMMIT_SHA` on the
function, so the frontend deploy and the e2e suite can tell which backend is live
(PLAT-737, STUP-1133). Where the variable is unset or not a full commit sha, the
field is left out rather than reported wrong. The module imports nothing heavy,
so the ingress can answer the readiness check before the application is built.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from typing import Final

DEPLOY_COMMIT_ENV: Final = "DEPLOY_COMMIT_SHA"
"""The environment variable the deploy sets to the full sha of the commit it shipped."""

HEALTH_VERSION: Final = "0.1.0"
"""The application version `/health` reports, the same one the OpenAPI document publishes."""

_COMMIT_SHA: Final = re.compile(r"[0-9a-f]{40}")
"""A full, lowercase git commit sha."""


def deployed_commit(environ: Mapping[str, str] | None = None) -> str | None:
    """The commit sha the deploy recorded, or None when it recorded none or a malformed one.

    Args:
        environ: The environment to read, the process environment when None.

    Returns:
        The full 40-character lowercase sha, or None.
    """
    source = os.environ if environ is None else environ
    value = source.get(DEPLOY_COMMIT_ENV, "").strip().lower()
    return value if _COMMIT_SHA.fullmatch(value) else None


def health_body(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """The `/health` body, with `commit` only when the deploy recorded one.

    Args:
        environ: The environment to read, the process environment when None.

    Returns:
        The status, service and version, plus `commit` when it is known.
    """
    body = {"status": "healthy", "service": "Standupless API", "version": HEALTH_VERSION}
    commit = deployed_commit(environ)
    if commit is not None:
        body["commit"] = commit
    return body
