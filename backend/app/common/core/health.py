"""What `/health` answers, shared by the full application and the integrations ingress.

The body names the deployed commit, so the frontend deploy and the e2e suite can tell
which backend is live (PLAT-737, STUP-1133). The shared deploy bakes the sha into the
artifact: an image deploy passes it as the `DEPLOY_COMMIT_SHA` build argument, which the
Dockerfile turns into an environment variable, and a zip deploy writes a
`DEPLOY_COMMIT_SHA` file at the package root. The variable wins over the file. Where
neither holds a full commit sha, `commit` is null rather than reported wrong. The
module imports nothing heavy, so the ingress can answer the readiness check before the
application is built.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Final

DEPLOY_COMMIT_ENV: Final = "DEPLOY_COMMIT_SHA"
"""The environment variable an image deploy sets to the full sha of the commit it shipped."""

DEPLOY_COMMIT_FILE: Final = "DEPLOY_COMMIT_SHA"
"""The file a zip deploy writes at the package root, holding the same sha."""

TASK_ROOT_ENV: Final = "LAMBDA_TASK_ROOT"
"""The variable Lambda sets to the directory the deployment package is unpacked in."""

HEALTH_VERSION: Final = "0.1.0"
"""The application version `/health` reports, the same one the OpenAPI document publishes."""

_COMMIT_SHA: Final = re.compile(r"[0-9a-f]{40}")
"""A full, lowercase git commit sha."""


def _as_commit(value: str) -> str | None:
    """`value` as a normalized full commit sha, or None when it is not one.

    Args:
        value: A candidate sha, possibly padded or uppercase.

    Returns:
        The 40-character lowercase sha, or None.
    """
    normalized = value.strip().lower()
    return normalized if _COMMIT_SHA.fullmatch(normalized) else None


def _file_commit(environ: Mapping[str, str]) -> str | None:
    """The sha in the package root's commit file, or None when there is no readable one.

    Args:
        environ: The environment that names the package root.

    Returns:
        The full sha the file holds, or None.
    """
    root = environ.get(TASK_ROOT_ENV, "")
    if not root:
        return None
    try:
        return _as_commit((Path(root) / DEPLOY_COMMIT_FILE).read_text(encoding="utf-8"))
    except OSError:
        return None


def deployed_commit(environ: Mapping[str, str] | None = None) -> str | None:
    """The commit sha the deploy recorded, from the variable first and then the package file.

    Args:
        environ: The environment to read, the process environment when None.

    Returns:
        The full 40-character lowercase sha, or None when neither source holds one.
    """
    source = os.environ if environ is None else environ
    return _as_commit(source.get(DEPLOY_COMMIT_ENV, "")) or _file_commit(source)


def health_body(environ: Mapping[str, str] | None = None) -> dict[str, str | None]:
    """The `/health` body, whose `commit` is the deployed sha or null when it is not known.

    Args:
        environ: The environment to read, the process environment when None.

    Returns:
        The status, service, version and commit.
    """
    return {
        "status": "healthy",
        "service": "Standupless API",
        "version": HEALTH_VERSION,
        "commit": deployed_commit(environ),
    }
