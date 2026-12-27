"""The browser guard for page-load cases that sign in on a read-only production run.

The shared plugin's `context` fixture routes a case marked `e2e_signed_in_read_only` through
`ReadOnlyRouteGuard`, and its `sign_in` refuses any page whose context lacks that guard. The
page-budget cases build their own long-lived context on the Chrome for Testing browser, so
they install the same guard here, the same way the fixture does. The guard is defence in
depth: the production e2e user is a server-side viewer, and the server refuses its writes.
"""

from __future__ import annotations

from typing import Protocol

from webbpulse.e2e import E2EEnvironment
from webbpulse.e2e.browser import GUARD_ATTRIBUTE, ReadOnlyRouteGuard


class RoutableContext(Protocol):
    """The part of a Playwright `BrowserContext` the guard is installed through."""

    def route(self, url: object, handler: object) -> object:
        """Send every request whose URL matches `url` through `handler`.

        Args:
            url: The URL matcher.
            handler: The route handler.
        """
        ...


def guard_if_read_only(context: RoutableContext, env: E2EEnvironment) -> bool:
    """Route a context's API requests through `ReadOnlyRouteGuard` when the run signs in read-only.

    Args:
        context: The browser context about to sign in.
        env: The run's environment.

    Returns:
        True when the guard was installed, which also means the context must record no trace.
    """
    if not env.signs_in_read_only:
        return False
    guard = ReadOnlyRouteGuard.for_api(env.api_base_url)
    context.route(guard.matches, guard)
    setattr(context, GUARD_ATTRIBUTE, guard)
    return True
