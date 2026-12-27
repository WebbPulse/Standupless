"""The browser guard for page-load cases that sign in on a read-only production run.

The shared plugin's `context` fixture routes a case marked `e2e_signed_in_read_only` through
`ReadOnlyRouteGuard`, and its `sign_in` refuses any page whose context lacks that guard. The
page-budget cases build their own long-lived context on the Chrome for Testing browser, so
they install the same guard here, the same way the fixture does. The guard is defence in
depth: the production e2e user is a server-side viewer, and the server refuses its writes.
"""

from __future__ import annotations

from collections.abc import Callable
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
    matcher, handler = route_callables(guard)
    context.route(matcher, handler)
    setattr(context, GUARD_ATTRIBUTE, guard)
    return True


def route_callables(guard: ReadOnlyRouteGuard) -> tuple[Callable[[str], bool], Callable[[object], None]]:
    """Wrap a guard's matcher and handler in plain functions that Playwright can annotate.

    Playwright's sync API caches its wrapper for each callable by setting an attribute on it,
    or on a bound method's owner. `ReadOnlyRouteGuard` is a frozen dataclass, so handing it, or
    its bound `matches`, to `route` raises `FrozenInstanceError`. Closures take that attribute
    and leave the guard's configuration immutable.

    Args:
        guard: The read-only guard to route through.

    Returns:
        The URL matcher and the route handler, each delegating to `guard`.
    """

    def matches(url: str) -> bool:
        """Whether `url` is on the guarded API.

        Args:
            url: The request URL.

        Returns:
            The guard's verdict.
        """
        return guard.matches(url)

    def handle(route: object) -> None:
        """Continue or abort one intercepted request through the guard.

        Args:
            route: The Playwright `Route` being intercepted.
        """
        guard(route)

    return matches, handle
