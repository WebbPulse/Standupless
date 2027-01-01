"""The read-only guard in a real browser: writes never leave it, and its HTTP cache still works.

Both origins are throwaway HTTP servers on this machine. The cases run on the local stack
only, because they prove the guard rather than anything about a deployed stage.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import ExitStack
from dataclasses import dataclass, field, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Final

import pytest
from read_only_session import guard_if_read_only
from webbpulse.e2e import E2EEnvironment

SCRIPT_PATH: Final = "/assets/app.js"

SEND_EACH_METHOD: Final = """async (api) => {
  const outcomes = {};
  for (const method of ["GET", "POST", "PUT", "PATCH", "DELETE"]) {
    outcomes[method] = await fetch(`${api}/api/issues`, { method }).then((r) => r.status, () => "blocked");
  }
  outcomes.login = await fetch(`${api}/api/auth/login`, { method: "POST" }).then((r) => r.status, () => "blocked");
  return outcomes;
}"""

SEND_WRITES_TO: Final = """async (urls) => {
  const outcomes = [];
  for (const url of urls) {
    for (const method of ["POST", "DELETE"]) {
      outcomes.push(await fetch(url, { method }).then((r) => r.status, () => "blocked"));
    }
  }
  return outcomes;
}"""

SEND_INDIRECT_WRITES: Final = """async (api) => {
  const source = `fetch("${api}/api/worker", { method: "POST" }).then(() => postMessage(0), () => postMessage(0))`;
  const worker = new Worker(URL.createObjectURL(new Blob([source])));
  await new Promise((resolve) => { worker.onmessage = resolve; });
  navigator.sendBeacon(`${api}/api/beacon`, "x");
  await fetch(`${api}/api/keepalive`, { method: "POST", keepalive: true }).catch(() => null);
  await fetch(`${location.origin}/redirect`, { method: "POST" }).catch(() => null);
  const form = `<form method="post" action="${api}/api/form"></form><script>document.forms[0].submit()</script>`;
  window.open("about:blank").document.write(form);
}"""


@dataclass
class RecordingServer:
    """One local origin and the requests that reached it.

    Attributes:
        redirect_to: Where `/redirect` sends a request on, keeping its method.
        requests: The method and path of each request, in arrival order.
        url: The origin, once started.
    """

    redirect_to: str = ""
    requests: list[tuple[str, str]] = field(default_factory=list)
    url: str = ""

    def __enter__(self) -> RecordingServer:
        """Start serving on a free port.

        Returns:
            The running server.
        """
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _handler_for(self))
        self.url = f"http://localhost:{self._server.server_port}"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc_info: object) -> None:
        """Stop serving.

        Args:
            exc_info: The exception leaving the block, if any.
        """
        self._server.shutdown()
        self._server.server_close()


def _handler_for(server: RecordingServer) -> type[BaseHTTPRequestHandler]:
    """Build the request handler class that records into one server.

    Args:
        server: The server to record into.

    Returns:
        The handler class.
    """

    class Handler(BaseHTTPRequestHandler):
        """Answers a page, its immutable script, a redirect, and an empty API reply."""

        def respond(self) -> None:
            """Record the request and answer it."""
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            server.requests.append((self.command, self.path))
            body, content_type, cache = b"{}", "application/json", "no-store"
            if self.path == "/":
                body, content_type = f'<script src="{SCRIPT_PATH}"></script>'.encode(), "text/html"
            elif self.path == SCRIPT_PATH:
                body, content_type = b"window.loaded = true;", "text/javascript"
                cache = "public, max-age=31536000, immutable"
            self.send_response(307 if self.path == "/redirect" else 200)
            if self.path == "/redirect":
                self.send_header("Location", server.redirect_to)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", cache)
            self.send_header("Content-Length", str(len(body)))
            for name in ("Origin", "Methods", "Headers"):
                self.send_header(f"Access-Control-Allow-{name}", "*")
            self.end_headers()
            self.wfile.write(body)

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = respond

        def log_message(self, format: str, *args: Any) -> None:
            """Keep the test output quiet.

            Args:
                format: The log format.
                args: Its arguments.
            """

    return Handler


@dataclass(frozen=True)
class GuardedBrowser:
    """A guarded context and the two origins it talks to.

    Attributes:
        context: The Playwright context with the guard installed.
        web: The origin serving the page.
        api: The origin the guard protects.
    """

    context: Any
    web: RecordingServer
    api: RecordingServer

    def writes(self) -> list[tuple[str, str]]:
        """The API requests that arrived with a method other than GET or OPTIONS.

        Returns:
            Their methods and paths.
        """
        return [request for request in self.api.requests if request[0] not in ("GET", "OPTIONS")]


@pytest.fixture
def guarded(playwright: Any, e2e_env: E2EEnvironment) -> Iterator[GuardedBrowser]:
    """A browser of its own, guarded as a signed-in read-only run guards it.

    Args:
        playwright: The Playwright driver.
        e2e_env: The run's environment.

    Yields:
        The guarded browser.
    """
    if e2e_env.environment != "local":
        pytest.skip("the guard is proven against local servers, on the local stack only")
    with ExitStack() as stack:
        api = stack.enter_context(RecordingServer())
        web = stack.enter_context(RecordingServer(redirect_to=f"{api.url}/api/redirected"))
        browser = playwright.chromium.launch(channel=e2e_env.browser_channel or None)
        stack.callback(browser.close)
        env = replace(e2e_env, api_base_url=api.url, web_base_url=web.url, read_only=True, read_only_signed_in=True)
        context = browser.new_context()
        assert guard_if_read_only(context, env) is True
        yield GuardedBrowser(context, web, api)


def test_writes_are_blocked_while_repeat_loads_hit_the_browser_cache(guarded: GuardedBrowser) -> None:
    """No mutating request reaches the API, and a second page load fetches no cached script again."""
    for _ in range(2):
        page = guarded.context.new_page()
        page.goto(f"{guarded.web.url}/")
        assert page.evaluate("window.loaded") is True
        assert page.evaluate(SEND_EACH_METHOD, guarded.api.url) == {
            "GET": 200,
            "POST": "blocked",
            "PUT": "blocked",
            "PATCH": "blocked",
            "DELETE": "blocked",
            "login": 200,
        }
        page.close()

    assert guarded.writes() == [("POST", "/api/auth/login")] * 2
    assert guarded.web.requests.count(("GET", "/")) == 2
    assert guarded.web.requests.count(("GET", SCRIPT_PATH)) == 1


def test_writes_from_workers_popups_beacons_and_redirects_are_blocked(guarded: GuardedBrowser) -> None:
    """A write that does not come from the page's own fetch is held back too."""
    page = guarded.context.new_page()
    page.goto(f"{guarded.web.url}/")
    page.evaluate(SEND_INDIRECT_WRITES, guarded.api.url)
    page.wait_for_timeout(500)

    assert ("POST", "/redirect") in guarded.web.requests
    assert guarded.writes() == []


def test_same_origin_writes_are_blocked(guarded: GuardedBrowser) -> None:
    """No mutating request reaches the API routes the web origin serves under `/api`."""
    page = guarded.context.new_page()
    page.goto(f"{guarded.web.url}/")
    outcomes = page.evaluate(SEND_EACH_METHOD, guarded.web.url)

    assert outcomes["GET"] == 200
    assert {outcomes[method] for method in ("POST", "PUT", "PATCH", "DELETE")} == {"blocked"}
    assert [request for request in guarded.web.requests if request[1] == "/api/issues"] == [("GET", "/api/issues")]


def test_writes_to_other_spellings_of_the_same_origin_api_are_blocked(guarded: GuardedBrowser) -> None:
    """An encoded, double-slash or `www` spelling of `/api` is refused, and its reads still arrive."""
    web = guarded.web.url
    www = web.replace("://", "://www.")
    urls = [f"{web}/%61pi/issues", f"{web}//api/issues", f"{web}/api%2Fissues", f"{www}/api/issues"]
    page = guarded.context.new_page()
    page.goto(f"{web}/")
    outcomes = page.evaluate(SEND_WRITES_TO, urls)
    reads = page.evaluate("(urls) => Promise.all(urls.map((url) => fetch(url).then((r) => r.status)))", urls)

    assert outcomes == ["blocked"] * (2 * len(urls))
    assert reads == [200] * len(urls)
    assert {method for method, _ in guarded.web.requests} <= {"GET", "OPTIONS"}
