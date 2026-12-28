"""Unit tests for the e2e helper that traces one extra load of each budgeted page."""

from __future__ import annotations

import importlib.util
import json
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType

import pytest

E2E_DIR = Path(__file__).resolve().parents[2] / "e2e"


def _load_perf_trace() -> ModuleType:
    """Load `e2e/perf_trace.py` by path, since `e2e/` is not a package on the test path.

    Returns:
        The loaded module.
    """
    path = E2E_DIR / "perf_trace.py"
    spec = importlib.util.spec_from_file_location("perf_trace_under_test", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


perf_trace = _load_perf_trace()

SECRETS = (
    "tok-SECRET-1",
    "code-SECRET-2",
    "state-SECRET-3",
    "sig-SECRET-4",
    "cred-SECRET-5",
    "pw-SECRET-6",
    "frag-SECRET-7",
    "hdr-SECRET-8",
    "cookie-SECRET-9",
    "body-SECRET-10",
)
"""Every value the synthetic inputs hide; none may survive sanitizing."""

SYNTHETIC_TRACE: dict[str, object] = {
    "traceEvents": [
        {
            "name": "ResourceSendRequest",
            "cat": "devtools.timeline",
            "args": {
                "data": {
                    "url": "wss://realtime.example.test/socket?token=tok-SECRET-1&v=2",
                    "requestMethod": "GET",
                    "postData": "body-SECRET-10",
                    "initiator": {
                        "stack": {
                            "callFrames": [
                                {
                                    "url": "https://app.example.test/auth/callback?code=code-SECRET-2&state=state-SECRET-3"
                                }
                            ]
                        }
                    },
                }
            },
        },
        {
            "name": "ResourceReceiveResponse",
            "cat": "devtools.timeline",
            "args": {
                "data": {
                    "statusCode": 200,
                    "headers": [{"name": "Authorization", "value": "Bearer hdr-SECRET-8"}],
                    "responseHeaders": {"set-cookie": "sid=cookie-SECRET-9"},
                    "documentURL": "https://user:pw-SECRET-6@app.example.test/w/x#frag-SECRET-7",
                }
            },
        },
        {
            "name": "FrameCommittedInBrowser",
            "args": {
                "data": {
                    "frame": "F1",
                    "requestURL": (
                        "https://bucket.s3.amazonaws.com/a.png?X-Amz-Credential=cred-SECRET-5"
                        "&X-Amz-Signature=sig-SECRET-4"
                    ),
                }
            },
        },
        {"name": "ProfileChunk", "args": {"data": {"message": "fetch /api/me?token=tok-SECRET-1 failed"}}},
    ],
    "metadata": {"source": "test"},
}


@dataclass
class FakeResponse:
    """A response with a status and headers."""

    status: int = 200
    headers: dict[str, str] = field(default_factory=lambda: {"content-type": "application/json"})


@dataclass
class FakeRequest:
    """A finished request with resource timing and sizes."""

    url: str = "https://api.example.test/api/workspaces/w1/issues?team_id=secret&limit=50"
    method: str = "GET"
    resource_type: str = "fetch"
    timing: Mapping[str, float] = field(
        default_factory=lambda: {
            "startTime": 1_700_000_000_000.0,
            "domainLookupStart": -1,
            "domainLookupEnd": -1,
            "connectStart": 1.0,
            "secureConnectionStart": 2.0,
            "connectEnd": 5.0,
            "requestStart": 6.0,
            "responseStart": 106.0,
            "responseEnd": 206.0,
        }
    )
    answer: FakeResponse | None = field(default_factory=FakeResponse)

    def response(self) -> FakeResponse | None:
        """The response.

        Returns:
            The canned response.
        """
        return self.answer

    def sizes(self) -> Mapping[str, int]:
        """The sizes.

        Returns:
            Canned sizes.
        """
        return {"requestBodySize": 0, "requestHeadersSize": 300, "responseBodySize": 1234, "responseHeadersSize": 400}


def test_only_the_production_scale_budgeted_pages_are_traced() -> None:
    """The five gated pages are traced; triage and the seeded report-only cases are not."""
    for page in ("home", "issue_list", "issue_detail", "board", "project"):
        assert perf_trace.should_trace(page)
    for page in ("triage", "seeded_issue_list", "seeded_board"):
        assert not perf_trace.should_trace(page)


def test_trace_paths_name_files_after_the_page_under_the_traces_dir(tmp_path: Path) -> None:
    """Each page gets `trace-<page>.json` and `<page>.har` in `page-traces/`, which is created."""
    paths = perf_trace.trace_paths(tmp_path, "issue_list")

    assert paths.trace == tmp_path / "page-traces" / "trace-issue_list.json"
    assert paths.har == tmp_path / "page-traces" / "issue_list.har"
    assert paths.trace.parent.is_dir()


def test_trace_paths_keep_a_page_name_inside_the_traces_dir(tmp_path: Path) -> None:
    """A name with path separators cannot escape the traces directory."""
    paths = perf_trace.trace_paths(tmp_path, "../Board View")

    assert paths.har.parent == tmp_path / "page-traces"
    assert paths.har.name == "board_view.har"


def test_trace_paths_refuse_a_name_with_no_usable_character(tmp_path: Path) -> None:
    """A name that sanitizes to nothing is an error rather than a hidden file."""
    with pytest.raises(ValueError, match="empty file name"):
        perf_trace.trace_paths(tmp_path, "../")


def test_redact_url_drops_query_values_fragment_and_user_info() -> None:
    """Only the scheme, host, port, path and query names survive."""
    redacted = perf_trace.redact_url("https://user:pw@api.example.test:8443/a/b?token=abc&limit=5#frag")

    assert redacted == "https://api.example.test:8443/a/b?token=&limit="


def test_har_entry_carries_timings_and_sizes_but_no_headers_or_query_values() -> None:
    """The entry is built from resource timing; nothing a credential could hide in is copied."""
    entry = perf_trace.har_entry(FakeRequest(), "board", failed=False)

    assert entry["timings"]["wait"] == 100.0
    assert entry["timings"]["receive"] == 100.0
    assert entry["timings"]["connect"] == 4.0
    assert entry["timings"]["ssl"] == 3.0
    assert entry["timings"]["dns"] == -1.0
    assert entry["time"] == 206.0
    assert entry["request"]["url"] == "https://api.example.test/api/workspaces/w1/issues?team_id=&limit="
    assert entry["request"]["headers"] == []
    assert entry["request"]["cookies"] == []
    assert entry["response"]["headers"] == []
    assert entry["response"]["bodySize"] == 1234
    assert entry["response"]["content"] == {"size": 1234, "mimeType": "application/json"}
    assert "secret" not in json.dumps(entry)


def test_har_entry_for_a_failed_request_has_no_status_or_sizes() -> None:
    """A failed request is kept, flagged, with status 0 and unknown sizes."""
    entry = perf_trace.har_entry(FakeRequest(answer=None), "board", failed=True)

    assert entry["_failed"] is True
    assert entry["response"]["status"] == 0
    assert entry["response"]["bodySize"] == -1


@dataclass
class FakeReport:
    """A page-load report with a ready time."""

    ready_ms: float


@dataclass
class FakeContext:
    """A context that hands registered listeners the requests a load makes."""

    listeners: dict[str, list[Callable[[FakeRequest], None]]] = field(default_factory=dict)

    def on(self, event: str, f: Callable[[FakeRequest], None]) -> None:
        """Register a listener.

        Args:
            event: The event name.
            f: The listener.
        """
        self.listeners.setdefault(event, []).append(f)

    def remove_listener(self, event: str, f: Callable[[FakeRequest], None]) -> None:
        """Remove a listener.

        Args:
            event: The event name.
            f: The listener.
        """
        self.listeners[event].remove(f)

    def emit(self, event: str, request: FakeRequest) -> None:
        """Deliver an event to every listener.

        Args:
            event: The event name.
            request: The request.
        """
        for listener in list(self.listeners.get(event, [])):
            listener(request)


@dataclass
class FakeBrowser:
    """A browser that records the trace calls and writes a stub trace."""

    calls: list[str] = field(default_factory=list)
    path: str = ""

    def start_tracing(self, *, path: str, screenshots: bool, categories: Sequence[str]) -> None:
        """Start tracing.

        Args:
            path: Where the trace goes.
            screenshots: Whether screenshots are captured.
            categories: The trace categories.
        """
        assert screenshots is False
        assert list(categories) == list(perf_trace.TRACE_CATEGORIES)
        self.path = path
        self.calls.append("start")

    def stop_tracing(self) -> bytes:
        """Stop tracing and write the stub trace.

        Returns:
            The trace bytes.
        """
        self.calls.append("stop")
        Path(self.path).write_text(json.dumps(SYNTHETIC_TRACE), encoding="utf-8")
        return b""


def test_capture_writes_the_trace_and_a_har_of_the_load(tmp_path: Path) -> None:
    """The load runs inside the trace, its requests land in the HAR, and listeners are removed."""
    browser = FakeBrowser()
    context = FakeContext()
    paths = perf_trace.trace_paths(tmp_path, "issue_list")

    def load() -> FakeReport:
        assert browser.calls == ["start"]
        context.emit("requestfinished", FakeRequest())
        context.emit("requestfailed", FakeRequest(answer=None))
        return FakeReport(ready_ms=1500.0)

    perf_trace.capture_page_trace(browser, context, load, paths, "issue_list", clock=lambda: 1_700_000_000.0)

    assert browser.calls == ["start", "stop"]
    assert paths.trace.exists()
    har = json.loads(paths.har.read_text(encoding="utf-8"))
    assert har["log"]["version"] == "1.2"
    assert har["log"]["pages"][0]["pageTimings"]["onLoad"] == 1500.0
    assert [entry["_failed"] for entry in har["log"]["entries"]] == [False, True]
    assert all(not listeners for listeners in context.listeners.values())


def test_capture_stops_the_trace_and_detaches_when_the_load_fails(tmp_path: Path) -> None:
    """A failed load still stops the trace and removes the listeners, and writes no HAR."""
    browser = FakeBrowser()
    context = FakeContext()
    paths = perf_trace.trace_paths(tmp_path, "board")

    def load() -> FakeReport:
        raise TimeoutError("marker never showed")

    with pytest.raises(TimeoutError):
        perf_trace.capture_page_trace(browser, context, load, paths, "board", clock=lambda: 0.0)

    assert browser.calls == ["start", "stop"]
    assert not paths.har.exists()
    assert all(not listeners for listeners in context.listeners.values())


def test_sanitize_trace_removes_tokens_codes_signatures_headers_and_bodies() -> None:
    """No hidden value survives, while URL paths, query names and timings stay readable."""
    sanitized = json.dumps(perf_trace.sanitize_trace(SYNTHETIC_TRACE))

    for secret in SECRETS:
        assert secret not in sanitized
    assert "wss://realtime.example.test/socket?token=&v=" in sanitized
    assert "https://app.example.test/auth/callback?code=&state=" in sanitized
    assert "https://app.example.test/w/x" in sanitized
    assert "X-Amz-Signature=" in sanitized
    assert '"statusCode": 200' in sanitized
    assert '"headers"' not in sanitized
    assert '"postData"' not in sanitized


def test_capture_leaves_a_sanitized_trace_on_disk(tmp_path: Path) -> None:
    """The trace the browser wrote is rewritten before it can be uploaded."""
    browser = FakeBrowser()
    paths = perf_trace.trace_paths(tmp_path, "home")

    perf_trace.capture_page_trace(
        browser, FakeContext(), lambda: FakeReport(ready_ms=1.0), paths, "home", clock=lambda: 0.0
    )

    written = paths.trace.read_text(encoding="utf-8")
    for secret in SECRETS:
        assert secret not in written


def test_capture_keeps_an_unparseable_raw_trace_out_of_the_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A trace that cannot be sanitized fails the capture and leaves no file to upload."""
    browser = FakeBrowser()
    paths = perf_trace.trace_paths(tmp_path, "home")

    def stop_truncated() -> bytes:
        """Write a trace cut off mid-document.

        Returns:
            The trace bytes.
        """
        Path(browser.path).write_text('{"traceEvents": [{"cookie": "cookie-SECRET-9"', encoding="utf-8")
        return b""

    monkeypatch.setattr(browser, "stop_tracing", stop_truncated)

    with pytest.raises(json.JSONDecodeError):
        perf_trace.capture_page_trace(
            browser, FakeContext(), lambda: FakeReport(ready_ms=1.0), paths, "home", clock=lambda: 0.0
        )

    assert list(paths.trace.parent.iterdir()) == []


def test_har_keeps_no_token_code_state_or_signature() -> None:
    """Query values of realtime, OAuth and presigned URLs never reach the HAR."""
    recorder = perf_trace.HarRecorder("home")
    for url in (
        "wss://realtime.example.test/socket?token=tok-SECRET-1",
        "https://app.example.test/auth/callback?code=code-SECRET-2&state=state-SECRET-3#frag-SECRET-7",
        "https://user:pw-SECRET-6@bucket.s3.amazonaws.com/a.png?X-Amz-Credential=cred-SECRET-5&X-Amz-Signature=sig-SECRET-4",
    ):
        recorder.on_finished(FakeRequest(url=url))

    har = json.dumps(recorder.document(started_ms=0.0, ready_ms=1.0))

    for secret in SECRETS:
        assert secret not in har
    assert "X-Amz-Signature" in har


MADE_UP = "madeup-CREDENTIAL-1234567890"
"""The one made-up value every credential position below holds."""

CREDENTIAL_POSITIONS: dict[str, object] = {
    "header map": {"requestHeaders": {"Authorization": f"Bearer {MADE_UP}", "Cookie": f"sid={MADE_UP}"}},
    "header list": {"headers": [{"name": "Set-Cookie", "value": f"sid={MADE_UP}; HttpOnly"}]},
    "header pair": {"entry": {"name": "Authorization", "value": f"Bearer {MADE_UP}"}},
    "header field": {"Authorization": f"Bearer {MADE_UP}"},
    "header line": {"message": f"sent Cookie: sid={MADE_UP}; theme={MADE_UP}"},
    "cookie list": {"cookies": [{"name": "sid", "value": MADE_UP}]},
    "request body": {"request": {"text": json.dumps({"email": "a@example.test", "password": MADE_UP})}},
    "response body": {"content": {"text": json.dumps({"data": {"access_token": MADE_UP, "ids": [1]}})}},
    "truncated body": {"text": '{"ok": true, "refresh_token": "' + MADE_UP},
    "doubly encoded body": {"text": json.dumps(json.dumps({"client_secret": MADE_UP}))},
    "local storage": {"localStorage": [{"name": "prefs", "value": MADE_UP}]},
    "session storage": {"sessionStorage": {"prefs": MADE_UP}},
    "password input": {"type": "password", "value": MADE_UP},
    "nested credential": {"credentials": {"id": MADE_UP, "parts": [MADE_UP]}},
    "secret key": {"aws_secret_access_key": MADE_UP},
}
"""A made-up credential in each place a trace or HAR file could hold one."""

NET_CONSTANTS: dict[str, object] = {
    "metadata": {
        "net-constant-logEventTypes": {"AUTH_GENERATE_TOKEN": 251, "REQUEST_ALIVE": 0},
        "net-constant-netError": {
            "ERR_PKCS12_IMPORT_BAD_PASSWORD": -701,
            "ERR_SSL_CLIENT_AUTH_CERT_NO_PRIVATE_KEY": -135,
            "ERR_FAILED": -2,
        },
        "net-constant-quicError": {"QUIC_INVALID_NEW_TOKEN": 114},
    }
}
"""Chrome's own constant tables, whose member names the upload scan reads as credentials."""


def _live_credential_fields(node: object) -> list[str]:
    """The names of credential fields still holding a value, by the upload scan's field rule.

    Args:
        node: A decoded document.

    Returns:
        The field names.
    """
    if isinstance(node, list):
        return [name for item in node for name in _live_credential_fields(item)]
    if not isinstance(node, dict):
        return []
    found = [name for item in node.values() for name in _live_credential_fields(item)]
    for name, value in node.items():
        normalized = name.lower().replace("_", "").replace("-", "")
        if normalized.endswith(("token", "secret", "password", "privatekey", "secretaccesskey", "authorization")) and (
            isinstance(value, int | float | str) and value not in {"", "[redacted]"}
        ):
            found.append(name)
    return found


@pytest.mark.parametrize("sanitize", ["sanitize_trace", "sanitize_har"])
@pytest.mark.parametrize("position", CREDENTIAL_POSITIONS)
def test_a_credential_is_redacted_wherever_it_sits(position: str, sanitize: str) -> None:
    """A made-up credential in a header, body or storage field survives neither sanitizer."""
    document = {"traceEvents": [{"name": "Event", "args": {"data": CREDENTIAL_POSITIONS[position]}}]}

    sanitized = getattr(perf_trace, sanitize)(document)

    assert MADE_UP not in json.dumps(sanitized)
    assert _live_credential_fields(sanitized) == []


def test_chrome_constants_named_like_credentials_are_redacted() -> None:
    """The four constants that made the scan withhold every page trace no longer hold a value."""
    assert len(_live_credential_fields(NET_CONSTANTS)) == 4

    sanitized = perf_trace.sanitize_trace(NET_CONSTANTS)

    assert _live_credential_fields(sanitized) == []
    assert sanitized["metadata"]["net-constant-logEventTypes"]["REQUEST_ALIVE"] == 0
    assert sanitized["metadata"]["net-constant-netError"]["ERR_FAILED"] == -2


def test_the_har_keeps_its_required_fields_through_the_scrub() -> None:
    """Scrubbing the HAR changes nothing the recorder already left empty."""
    recorder = perf_trace.HarRecorder("home")
    recorder.on_finished(FakeRequest())
    document = recorder.document(started_ms=0.0, ready_ms=1.0)

    assert perf_trace.sanitize_har(document) == document


def test_the_written_har_is_scrubbed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A credential that did reach the recorder's document is not written out."""
    monkeypatch.setattr(
        perf_trace.HarRecorder, "document", lambda _self, **_times: {"log": {"entries": [CREDENTIAL_POSITIONS]}}
    )
    paths = perf_trace.trace_paths(tmp_path, "home")

    perf_trace.capture_page_trace(
        FakeBrowser(), FakeContext(), lambda: FakeReport(ready_ms=1.0), paths, "home", clock=lambda: 0.0
    )

    assert MADE_UP not in paths.har.read_text(encoding="utf-8")
