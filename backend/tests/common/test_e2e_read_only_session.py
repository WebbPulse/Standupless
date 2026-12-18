"""Unit tests for the read-only browser guard the page-budget cases install on production."""

from __future__ import annotations

import importlib.util
import sys
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType

from webbpulse.e2e import E2EEnvironment
from webbpulse.e2e.browser import ReadOnlyRouteGuard, is_read_only_guarded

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
class _FakeContext:
    """A browser context that records the routes installed on it."""

    routes: list[tuple[object, object]] = field(default_factory=list)

    def route(self, url: object, handler: object) -> object:
        """Record one route.

        Args:
            url: The URL matcher.
            handler: The route handler.

        Returns:
            None, as Playwright does.
        """
        self.routes.append((url, handler))
        return None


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
        web_base_url="https://app.example.test",
        aws_region="us-west-2",
        api_id="api",
        access_log_group="/aws/api",
        user_email="viewer@example.test",
        user_password="not-a-real-password",
        run_id="1-1",
        read_only=read_only,
        read_only_signed_in=signed_in,
    )


def test_a_signed_in_read_only_run_guards_the_context() -> None:
    """The context gets a guard over the API that `sign_in` recognises."""
    context = _FakeContext()
    assert ros.guard_if_read_only(context, _env(read_only=True, signed_in=True)) is True
    assert len(context.routes) == 1
    matcher, handler = context.routes[0]
    assert isinstance(handler, ReadOnlyRouteGuard)
    assert matcher == handler.matches
    assert is_read_only_guarded(_FakePage(context))


def test_the_guard_lets_reads_and_sign_in_through_and_refuses_writes() -> None:
    """Only safe methods and the login and refresh POSTs reach the API."""
    context = _FakeContext()
    ros.guard_if_read_only(context, _env(read_only=True, signed_in=True))
    _, handler = context.routes[0]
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
        context = _FakeContext()
        assert ros.guard_if_read_only(context, env) is False
        assert context.routes == []
        assert not is_read_only_guarded(_FakePage(context))
