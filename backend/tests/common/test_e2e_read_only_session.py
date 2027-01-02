"""Unit tests for the read-only browser guard the page-budget cases install on production."""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from webbpulse.e2e import E2EEnvironment
from webbpulse.e2e.browser import GUARD_ATTRIBUTE, ReadOnlyRouteGuard, is_read_only_guarded

WEB = "https://app.example.test"
WWW = "https://www.app.example.test"
API = "https://api.example.test"


def _load_read_only_session() -> ModuleType:
    """Load `e2e/read_only_session.py` by path, since `e2e/` is not a package on the test path.

    Returns:
        The loaded module.
    """
    path = Path(__file__).resolve().parents[2] / "e2e" / "read_only_session.py"
    spec = importlib.util.spec_from_file_location("read_only_session_under_test", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


ros = _load_read_only_session()


@dataclass
class _FakeSession:
    """A DevTools session that records its commands and the paused-request handler."""

    commands: list[tuple[str, dict[str, Any] | None]] = field(default_factory=list)
    handlers: dict[str, Callable[[dict[str, Any]], None]] = field(default_factory=dict)
    error: Exception | None = None

    def on(self, event: str, f: Callable[[dict[str, Any]], None]) -> None:
        """Record one event handler.

        Args:
            event: The event name.
            f: The handler.
        """
        self.handlers[event] = f

    def send(self, method: str, params: dict[str, Any] | None = None) -> object:
        """Record one command, or raise the session's error.

        Args:
            method: The command name.
            params: The command parameters.

        Returns:
            None.

        Raises:
            Exception: The session was given an error to raise.
        """
        if self.error is not None:
            raise self.error
        self.commands.append((method, params))
        return None

    def pause(self, method: str, url: str) -> tuple[str, dict[str, Any] | None]:
        """Pause one request and read the command that answered it.

        Args:
            method: The request's HTTP method.
            url: The request URL.

        Returns:
            The answering command and its parameters.
        """
        self.handlers["Fetch.requestPaused"]({"requestId": "r1", "request": {"method": method, "url": url}})
        return self.commands[-1]


@dataclass
class _FakeBrowser:
    """A browser that hands out one DevTools session."""

    session: _FakeSession = field(default_factory=_FakeSession)

    def new_browser_cdp_session(self) -> _FakeSession:
        """Open the session.

        Returns:
            The recording session.
        """
        return self.session


@dataclass
class _FakeContext:
    """A browser context that belongs to one browser, or to none."""

    browser: _FakeBrowser | None = field(default_factory=_FakeBrowser)


@dataclass
class _FakePage:
    """A page that belongs to one context."""

    context: _FakeContext


def _env(*, read_only: bool, signed_in: bool) -> E2EEnvironment:
    """An environment for a deployed run.

    Args:
        read_only: Whether the run is read-only.
        signed_in: Whether it opted in to signing in.

    Returns:
        The environment.
    """
    return E2EEnvironment(
        environment="production",
        api_base_url=API,
        web_base_url=WEB,
        aws_region="us-west-2",
        api_id="api",
        access_log_group="/aws/api",
        user_email="viewer@example.test",
        user_password="not-a-real-password",
        run_id="1-1",
        read_only=read_only,
        read_only_signed_in=signed_in,
    )


def _guarded_session() -> _FakeSession:
    """Install the guard on a fake context.

    Returns:
        The session the guard listens on.
    """
    session = _FakeSession()
    assert ros.guard_if_read_only(_FakeContext(_FakeBrowser(session)), _env(read_only=True, signed_in=True)) is True
    return session


def test_a_signed_in_read_only_run_guards_the_context() -> None:
    """Only API requests are paused, on both hosts that serve them, and `sign_in` recognises the guard."""
    browser = _FakeBrowser()
    context = _FakeContext(browser)
    assert ros.guard_if_read_only(context, _env(read_only=True, signed_in=True)) is True
    assert browser.session.commands == [
        (
            "Fetch.enable",
            {
                "patterns": [
                    {"urlPattern": pattern}
                    for pattern in (f"{API}*", f"{WEB}/api*", f"{WEB}/*%*", f"{WEB}//*", f"{WWW}/*")
                ]
            },
        )
    ]
    assert is_read_only_guarded(_FakePage(context))


def test_paused_reads_continue_and_paused_writes_fail() -> None:
    """Each paused request is answered by the guard's verdict."""
    session = _guarded_session()
    blocked = ("Fetch.failRequest", {"requestId": "r1", "errorReason": "BlockedByClient"})
    continued = ("Fetch.continueRequest", {"requestId": "r1"})
    assert session.pause("GET", f"{API}/api/workspaces") == continued
    assert session.pause("POST", f"{API}/api/auth/login") == continued
    assert session.pause("POST", f"{API}.elsewhere.test/api") == continued
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        assert session.pause(method, f"{API}/api/workspaces/w1/issues") == blocked


def test_paused_same_origin_writes_fail() -> None:
    """A write sent through the web origin's `/api` is refused like one sent to the API host."""
    session = _guarded_session()
    blocked = ("Fetch.failRequest", {"requestId": "r1", "errorReason": "BlockedByClient"})
    continued = ("Fetch.continueRequest", {"requestId": "r1"})
    assert session.pause("GET", f"{WEB}/api/workspaces") == continued
    assert session.pause("POST", f"{WEB}/api/auth/login") == continued
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        assert session.pause(method, f"{WEB}/api/workspaces/w1/issues") == blocked


@pytest.mark.parametrize("origin", [WEB, WWW])
@pytest.mark.parametrize("path", ["/api/issues", "/%61pi/issues", "//api/issues", "/api%2Fissues", "/%2Fapi/issues"])
def test_every_spelling_of_the_same_origin_api_is_paused_and_held_to_reads(origin: str, path: str) -> None:
    """A spelling the CDN resolves to the API is intercepted, and only its reads go on."""
    session = _guarded_session()
    enabled = session.commands[0][1]
    assert enabled is not None
    assert any(fnmatchcase(f"{origin}{path}", pattern["urlPattern"]) for pattern in enabled["patterns"])
    assert session.pause("GET", f"{origin}{path}")[0] == "Fetch.continueRequest"
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        assert session.pause(method, f"{origin}{path}")[0] == "Fetch.failRequest"


@pytest.mark.parametrize("path", ["/", "/w/acme/issues", "/assets/index-abc123.js"])
def test_page_and_asset_requests_are_not_paused(path: str) -> None:
    """The measured page loads keep their timings, since no pattern covers their requests."""
    enabled = _guarded_session().commands[0][1]
    assert enabled is not None
    assert not any(fnmatchcase(f"{WEB}{path}", pattern["urlPattern"]) for pattern in enabled["patterns"])


def test_an_environment_without_a_web_app_has_no_web_origins_or_patterns() -> None:
    """An empty web base URL adds nothing to intercept."""
    assert ros.web_origins("") == ()
    assert ros.web_url_patterns("") == ()


def test_a_request_that_expired_with_its_page_is_ignored_and_other_errors_surface() -> None:
    """Only the browser's answer for a request that no longer exists is swallowed."""
    session = _guarded_session()
    session.error = RuntimeError("Protocol error (Fetch.continueRequest): Invalid InterceptionId.")
    session.pause("GET", f"{API}/api/workspaces")
    session.error = RuntimeError("Protocol error (Fetch.continueRequest): Fetch domain is not enabled")
    with pytest.raises(RuntimeError, match="not enabled"):
        session.pause("GET", f"{API}/api/workspaces")


def test_the_url_pattern_escapes_wildcards() -> None:
    """A wildcard character in the base URL is matched literally."""
    assert ros.api_url_pattern("https://api.example.test/a*b?c") == r"https://api.example.test/a\*b\?c*"


def test_a_context_without_a_browser_is_refused() -> None:
    """The guard fails closed when it has nothing to install itself on."""
    context = _FakeContext(browser=None)
    with pytest.raises(RuntimeError, match="launched browser"):
        ros.guard_if_read_only(context, _env(read_only=True, signed_in=True))
    assert not is_read_only_guarded(_FakePage(context))


def test_the_guard_lets_reads_and_sign_in_through_and_refuses_writes() -> None:
    """Only safe methods and the login and refresh POSTs reach the API."""
    context = _FakeContext()
    ros.guard_if_read_only(context, _env(read_only=True, signed_in=True))
    handler = getattr(context, GUARD_ATTRIBUTE)
    assert isinstance(handler, ReadOnlyRouteGuard)
    assert handler.allows("GET", f"{API}/api/workspaces")
    assert handler.allows("POST", f"{API}/api/auth/login")
    assert handler.allows("POST", f"{API}/api/auth/refresh")
    assert not handler.allows("POST", f"{API}/api/workspaces/w1/issues")
    assert not handler.allows("PATCH", f"{API}/api/workspaces/w1/teams/t1/triage-settings")
    assert not handler.allows("DELETE", f"{API}/api/workspaces/w1")


def test_staging_and_anonymous_runs_install_no_guard() -> None:
    """A full run and an anonymous read-only run leave the context untouched."""
    for env in (_env(read_only=False, signed_in=False), _env(read_only=True, signed_in=False)):
        browser = _FakeBrowser()
        context = _FakeContext(browser)
        assert ros.guard_if_read_only(context, env) is False
        assert browser.session.commands == []
        assert not is_read_only_guarded(_FakePage(context))
