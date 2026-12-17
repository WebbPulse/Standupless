"""The shared JSON log format on stderr, importable without the web framework.

Kept apart from `wiring` so a process can configure logging before it decides
whether to import FastAPI at all, which is what lets the integrations function
answer Slack before its application is built.
"""

from __future__ import annotations

import logging
import sys

from webbpulse import composition

from app.common.core.config import settings


def configure_logging(service: str | None = None) -> None:
    """The shared JSON log format on stderr, with the log context filter attached.

    Stderr keeps a command's stdout data clean of log lines. Calling it twice is harmless.

    Args:
        service: The service name the log lines carry. `None` uses the project name.
    """
    from webbpulse.log_context import attach_log_context

    composition.configure_logging(settings, service=service or settings.PROJECT_NAME, stream=sys.stderr)
    attach_log_context(logging.getLogger())
