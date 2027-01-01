"""The browser guard for page-load cases that sign in on a read-only production run.

The shared plugin's `context` fixture routes a case marked `e2e_signed_in_read_only` through
`ReadOnlyRouteGuard`, and its `sign_in` refuses any page whose context lacks that guard. The
page-budget cases build their own long-lived context on the Chrome for Testing browser, so
they install the same rules here, enforced through the Chrome DevTools Protocol instead of
Playwright routing. Playwright turns off the HTTP cache of every context that has a route,
whatever the route matches, which made each measured load download every asset again. A
DevTools `Fetch` pattern limited to the API, on its own host and under the web origin's `/api`,
leaves the cache on. The guard is defence in
depth: the production e2e user is a server-side viewer, and the server refuses its writes.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Final, Protocol

from webbpulse.e2e import E2EEnvironment
from webbpulse.e2e.browser import GUARD_ATTRIBUTE, ReadOnlyRouteGuard

EXPIRED_REQUEST: Final = "Invalid InterceptionId"
"""What the browser answers when a paused request went away with its page before the verdict."""


class CdpSession(Protocol):
    """The part of a Playwright `CDPSession` the guard uses."""

    def on(self, event: Any, f: Any) -> None:
        """Subscribe to a protocol event.

        Args:
            event: The event name.
            f: The event handler.
        """
        ...

    def send(self, method: str, params: dict[str, Any] | None = None) -> object:
        """Send one protocol command.

        Args:
            method: The command name.
            params: The command parameters.
        """
        ...


class CdpBrowser(Protocol):
    """The part of a Playwright Chromium `Browser` the guard uses."""

    def new_browser_cdp_session(self) -> CdpSession:
        """Open a protocol session on the whole browser."""
        ...


class GuardableContext(Protocol):
    """The part of a Playwright `BrowserContext` the guard is installed through."""

    @property
    def browser(self) -> CdpBrowser | None:
        """The browser that owns the context."""
        ...


def guard_if_read_only(context: GuardableContext, env: E2EEnvironment) -> bool:
    """Hold a context's API requests to `ReadOnlyRouteGuard` when the run signs in read-only.

    The interception is installed on the whole browser before the context opens a page, so
    it also covers workers and popups from their first request. It stays until the browser
    closes, and an API request the guard never answers stays paused rather than being sent.

    Args:
        context: The browser context about to sign in.
        env: The run's environment.

    Returns:
        True when the guard was installed, which also means the context must record no trace.

    Raises:
        RuntimeError: The context has no browser to install the guard on.
    """
    if not env.signs_in_read_only:
        return False
    browser = context.browser
    if browser is None:
        msg = "the read-only guard needs a context that belongs to a launched browser"
        raise RuntimeError(msg)
    guard = ReadOnlyRouteGuard.for_api(env.api_base_url, env.web_base_url)
    session = browser.new_browser_cdp_session()
    session.on("Fetch.requestPaused", paused_request_handler(session, guard))
    session.send("Fetch.enable", {"patterns": [{"urlPattern": api_url_pattern(base)} for base in guard.base_urls]})
    setattr(context, GUARD_ATTRIBUTE, guard)
    return True


def api_url_pattern(api_base_url: str) -> str:
    """The DevTools URL pattern that pauses every request to the API.

    Args:
        api_base_url: One base URL API routes sit under, with any path prefix.

    Returns:
        A prefix pattern with the base URL's own wildcard characters escaped.
    """
    escaped = api_base_url.replace("\\", "\\\\").replace("*", "\\*").replace("?", "\\?")
    return f"{escaped}*"


def paused_request_handler(session: CdpSession, guard: ReadOnlyRouteGuard) -> Callable[[Mapping[str, Any]], None]:
    """Build the handler that answers each paused request with the guard's verdict.

    Args:
        session: The session that paused the request.
        guard: The read-only rules.

    Returns:
        A `Fetch.requestPaused` handler.
    """

    def handle(event: Mapping[str, Any]) -> None:
        """Continue or fail one paused request.

        Args:
            event: The `Fetch.requestPaused` parameters.
        """
        method, url = event["request"]["method"], event["request"]["url"]
        command, params = "Fetch.continueRequest", {"requestId": event["requestId"]}
        if guard.matches(url) and not guard.allows(method, url):
            command, params = "Fetch.failRequest", {**params, "errorReason": "BlockedByClient"}
        try:
            session.send(command, params)
        except Exception as error:
            if EXPIRED_REQUEST not in str(error):
                raise

    return handle
