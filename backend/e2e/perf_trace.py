"""One diagnostic load of each budgeted page, saved as a Chrome performance trace and a HAR file.

The page-budget runs report when a page is ready but not why. After a page's measured runs,
`capture_page_trace` loads it once more in the same signed-in context, under the same
throttling, while the browser records a Chrome performance trace and a listener records
every request. The extra load is never written to `PERF_RESULTS_PATH`, so the gated
medians do not see it, and it runs in the same warm state as the measured runs that follow
the first one.

The files go under `page-traces/` in the browser artifacts directory, which the shared e2e
workflow uploads. The Chrome trace opens in the DevTools Performance panel or in Perfetto.
The HAR file is built from the browser's resource timing and carries no headers, cookies,
bodies or query values. The Chrome trace records only `TRACE_CATEGORIES`, with no
screenshots and no network log. It is recorded in a temporary directory, and only the copy
`sanitize_trace` produces is written to the artifacts directory: every
header, cookie and body field is dropped, the value of every other credential-named field
and every stored web-storage value is replaced, and every URL loses its user info, query
values and fragment. The HAR document goes through the same scrub before it is written. The
artifacts are public, so no token, OAuth code or state, or presigned signature can reach them.

Which names carry a credential is `webbpulse.e2e.trace_scrub`'s rule, which the upload scan
copies, plus the secret-key suffixes the scan adds. Chrome's own network constant tables have
members with such names, `AUTH_GENERATE_TOKEN` for one, and those are replaced too.
"""

from __future__ import annotations

import json
import re
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, Protocol, TypedDict
from urllib.parse import parse_qsl, urlsplit, urlunsplit

from webbpulse.e2e.trace_scrub import CREDENTIAL_HEADERS, SCRUB_MARKER, is_credential_header, is_credential_key

TRACED_PAGES: Final = frozenset({"home", "issue_list", "issue_detail", "board", "project"})
"""The production-scale pages that get a trace; the seeded and report-only cases do not."""

TRACES_DIR_NAME: Final = "page-traces"
"""The subdirectory of the browser artifacts directory the traces are written to."""

HAR_CREATOR: Final = {"name": "standupless-e2e-perf-trace", "version": "1"}
"""The HAR `creator` block."""

TRACE_CATEGORIES: Final = (
    "-*",
    "devtools.timeline",
    "disabled-by-default-devtools.timeline",
    "disabled-by-default-devtools.timeline.frame",
    "disabled-by-default-devtools.timeline.stack",
    "toplevel",
    "v8.execute",
    "blink.console",
    "blink.user_timing",
    "latencyInfo",
    "disabled-by-default-v8.cpu_profiler",
)
"""The Chrome trace categories: main-thread tasks, network timing, frames and the V8 CPU profile.

No screenshot, netlog or memory-dump category is listed, so the trace holds no page image
and no request or response body.
"""

DROPPED_TRACE_KEYS: Final = frozenset(
    {"headers", "requestheaders", "responseheaders", "cookie", "cookies", "setcookie", "postdata", "body"}
)
"""Trace fields removed wherever they appear, compared lower-cased without `-` or `_`."""

SECRET_KEY_SUFFIXES: Final = ("secretaccesskey", "secretkey", "privatekey")
"""Name endings the upload scan treats as credentials beside webbpulse's own, normalized."""

STORAGE_KEYS: Final = frozenset({"localstorage", "sessionstorage"})
"""Fields holding web storage, whose every value is replaced, normalized."""

_FIELD_IN_TEXT = re.compile(
    r"(?P<head>(?P<quote>\\*[\"'])(?P<name>[\w.-]{1,128})(?P=quote)\s*:\s*)"
    r"(?:(?P<open>\\*[\"'])(?:(?!(?P=open))(?:\\.|[^\\]))+(?P<close>(?P=open)|\\?$)|-?\d[\w.+-]*)",
    re.DOTALL,
)
_HEADER_IN_TEXT = re.compile(
    r"(?i)\b(?P<head>(?:(?:proxy-)?authorization|(?:set-)?cookie|x-api-key|x-origin-verify)\s*[:=]\s*)[^\r\n\"'\\]+"
)
_UNSAFE_NAME = re.compile(r"[^a-z0-9_-]+")
_URL_USER_INFO = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^\s/?#@\"'<>]*@")
_URL_FRAGMENT = re.compile(r"(?i)(\b[a-z][a-z0-9+.-]*://[^\s#\"'<>]*)#[^\s\"'<>]*")
_QUERY_VALUE = re.compile(r"([?&;][^=&;?#\s\"'<>]+)=[^&;#\s\"'<>]*")


def should_trace(page: str) -> bool:
    """Whether a page's measured runs are followed by a traced load.

    Args:
        page: The page's name in the report.

    Returns:
        True for the production-scale budgeted pages.
    """
    return page in TRACED_PAGES


@dataclass(frozen=True)
class TracePaths:
    """Where one page's diagnostic files are written.

    Attributes:
        trace: The Chrome performance trace, `trace-<page>.json`.
        har: The HAR file, `<page>.har`.
    """

    trace: Path
    har: Path


def trace_paths(artifacts_dir: Path, page: str) -> TracePaths:
    """The trace and HAR paths of one page, creating the traces directory.

    Args:
        artifacts_dir: The browser artifacts directory the shared workflow uploads.
        page: The page's name in the report.

    Returns:
        The page's file paths.

    Raises:
        ValueError: When the page name has no character a file name can carry.
    """
    stem = _UNSAFE_NAME.sub("_", page.lower()).strip("_")
    if not stem:
        msg = f"page name {page!r} gives an empty file name"
        raise ValueError(msg)
    directory = artifacts_dir / TRACES_DIR_NAME
    directory.mkdir(parents=True, exist_ok=True)
    return TracePaths(trace=directory / f"trace-{stem}.json", har=directory / f"{stem}.har")


def redact_url(url: str) -> str:
    """The URL with every query value and any fragment or user info removed.

    Args:
        url: The request URL.

    Returns:
        The URL with query names kept and values emptied.
    """
    parts = urlsplit(url)
    query = "&".join(f"{name}=" for name, _ in parse_qsl(parts.query, keep_blank_values=True))
    netloc = parts.hostname or ""
    if parts.port is not None:
        netloc = f"{netloc}:{parts.port}"
    return urlunsplit((parts.scheme, netloc, parts.path, query, ""))


def is_credential_name(name: str) -> bool:
    """Whether a field of this name carries a credential by the upload scan's rule.

    Args:
        name: The field name, in any case and with any separators.

    Returns:
        True for webbpulse's credential names and headers, and for secret and private keys.
    """
    return (
        is_credential_key(name)
        or name.strip().lower() in CREDENTIAL_HEADERS
        or re.sub(r"[^a-z0-9]", "", name.lower()).endswith(SECRET_KEY_SUFFIXES)
    )


def _redact_field(match: re.Match[str]) -> str:
    """One `"name": value` pair found in text, its value replaced when the name is a credential's.

    Args:
        match: A `_FIELD_IN_TEXT` match.

    Returns:
        The pair to put in its place.
    """
    if not is_credential_name(match["name"]):
        return match[0]
    quote = match["open"] or match["quote"]
    return f"{match['head']}{quote}{SCRUB_MARKER}{quote}"


def redact_text(text: str) -> str:
    """Remove URL credentials, credential fields and credential headers inside a string.

    Query values are emptied wherever a `?name=` or `&name=` pair appears, so relative URLs
    and URLs inside stack frames or messages lose them too. A quoted credential field or a
    `Cookie:` style header line inside the text keeps its name and loses its value.

    Args:
        text: Any string from the trace.

    Returns:
        The string with every credential-bearing part removed.
    """
    text = _URL_USER_INFO.sub(r"\1", text)
    text = _URL_FRAGMENT.sub(r"\1", text)
    text = _QUERY_VALUE.sub(r"\1=", text)
    text = _FIELD_IN_TEXT.sub(_redact_field, text)
    return _HEADER_IN_TEXT.sub(rf"\g<head>{SCRUB_MARKER}", text)


def _normalized_key(key: str) -> str:
    """A trace field name lower-cased without `-` or `_`, for `DROPPED_TRACE_KEYS`.

    Args:
        key: The field name.

    Returns:
        The normalized name.
    """
    return key.lower().replace("-", "").replace("_", "")


def _redact_leaves(node: object) -> object:
    """A copy of a credential's value with every string and number in it replaced.

    Args:
        node: The value, or a container of values.

    Returns:
        The copy, with empty strings, flags and nulls kept.
    """
    if isinstance(node, Mapping):
        return {redact_text(str(key)): _redact_leaves(value) for key, value in node.items()}
    if isinstance(node, list | tuple):
        return [_redact_leaves(item) for item in node]
    return node if node is None or node == "" or isinstance(node, bool) else SCRUB_MARKER


def _redact_entry_values(node: object) -> object:
    """A copy of a cookie jar or web storage with every value replaced and entry names kept.

    Args:
        node: A list of `{name, value}` entries, or a mapping of names to values.

    Returns:
        The redacted copy.
    """
    if isinstance(node, list | tuple):
        return [
            {
                str(key): _redact_leaves(value) if key == "value" else _scrub(value, frozenset())
                for key, value in item.items()
            }
            if isinstance(item, Mapping) and "value" in item
            else _redact_leaves(item)
            for item in node
        ]
    return _redact_leaves(node)


def _scrub_string(text: str, dropped: frozenset[str]) -> str:
    """A string redacted as JSON when it holds a JSON document, and as text otherwise.

    Args:
        text: The string.
        dropped: The normalized field names to remove.

    Returns:
        The redacted string.
    """
    if text.lstrip()[:1] in {"{", "["}:
        try:
            document: object = json.loads(text)
        except json.JSONDecodeError:
            return redact_text(text)
        return json.dumps(_scrub(document, dropped), separators=(",", ":"))
    return redact_text(text)


def _scrub_member(key: str, value: object, dropped: frozenset[str]) -> object:
    """One object member's value, redacted by what its key says it holds.

    Args:
        key: The member's key.
        value: The member's value.
        dropped: The normalized field names to remove further down.

    Returns:
        The redacted value.
    """
    normalized = _normalized_key(key)
    if normalized in STORAGE_KEYS or normalized == "cookies":
        return _redact_entry_values(value)
    if is_credential_name(key):
        return _redact_leaves(value)
    if normalized.endswith("headers") and isinstance(value, Mapping):
        return {
            str(name): _redact_leaves(item) if is_credential_header(str(name)) else _scrub(item, dropped)
            for name, item in value.items()
        }
    return _scrub(value, dropped)


def _scrub(node: object, dropped: frozenset[str]) -> object:
    """A copy of a decoded document with credentials replaced and some fields removed.

    Args:
        node: The document, or any value inside it.
        dropped: The normalized field names to remove.

    Returns:
        The scrubbed copy.
    """
    if isinstance(node, str):
        return _scrub_string(node, dropped)
    if isinstance(node, Mapping):
        name = node.get("name")
        named = isinstance(name, str) and (is_credential_header(name) or is_credential_name(name))
        hides_value = named or str(node.get("type", "")).lower() == "password"
        return {
            redact_text(str(key)): _redact_leaves(value)
            if hides_value and key == "value"
            else _scrub_member(str(key), value, dropped)
            for key, value in node.items()
            if _normalized_key(str(key)) not in dropped
        }
    if isinstance(node, Sequence) and not isinstance(node, bytes | bytearray):
        return [_scrub(item, dropped) for item in node]
    return node


def sanitize_trace(node: object) -> object:
    """A copy of a decoded trace with header, cookie and body fields dropped and credentials replaced.

    Args:
        node: The decoded trace, or any value inside it.

    Returns:
        The sanitized copy.
    """
    return _scrub(node, DROPPED_TRACE_KEYS)


def sanitize_har(node: object) -> object:
    """A copy of a HAR document with every credential replaced and its required fields kept.

    Args:
        node: The HAR document, or any value inside it.

    Returns:
        The sanitized copy.
    """
    return _scrub(node, frozenset())


def sanitize_trace_file(source: Path, destination: Path) -> None:
    """Write a copy of a Chrome trace file passed through `sanitize_trace`.

    Args:
        source: The raw trace JSON file.
        destination: Where the sanitized copy goes.
    """
    document = json.loads(source.read_text(encoding="utf-8"))
    destination.write_text(json.dumps(sanitize_trace(document), separators=(",", ":")), encoding="utf-8")


class ResponseLike(Protocol):
    """The part of a Playwright response the recorder reads."""

    @property
    def status(self) -> int:
        """The HTTP status."""
        ...

    @property
    def headers(self) -> dict[str, str]:
        """The response headers, lower-cased."""
        ...


class RequestLike(Protocol):
    """The part of a Playwright request the recorder reads."""

    @property
    def url(self) -> str:
        """The request URL."""
        ...

    @property
    def method(self) -> str:
        """The HTTP method."""
        ...

    @property
    def resource_type(self) -> str:
        """The resource type the browser assigned, such as fetch or script."""
        ...

    @property
    def timing(self) -> Mapping[str, float]:
        """The browser's resource timing: `startTime` in epoch ms, the rest offsets from it."""
        ...

    def response(self) -> ResponseLike | None:
        """The response, or None when there was none."""
        ...

    def sizes(self) -> Mapping[str, int]:
        """The request and response header and body sizes in bytes."""
        ...


class HarTimings(TypedDict):
    """The HAR `timings` block, in milliseconds, -1 where the browser reported nothing."""

    blocked: float
    dns: float
    connect: float
    ssl: float
    send: float
    wait: float
    receive: float


class HarEntry(TypedDict):
    """One HAR entry, without headers, cookies, bodies or query values."""

    pageref: str
    startedDateTime: str
    time: float
    request: dict[str, object]
    response: dict[str, object]
    cache: dict[str, object]
    timings: HarTimings
    _resourceType: str
    _failed: bool


def _offset(timing: Mapping[str, float], key: str) -> float:
    """One resource-timing offset, or -1 when the browser did not report it.

    Args:
        timing: The request's resource timing.
        key: The timing field.

    Returns:
        The value in milliseconds, or -1.
    """
    value = timing.get(key, -1)
    return float(value) if value >= 0 else -1.0


def _span(timing: Mapping[str, float], start: str, end: str) -> float:
    """The time between two resource-timing offsets, or -1 when either is missing.

    Args:
        timing: The request's resource timing.
        start: The first field.
        end: The second field.

    Returns:
        The span in milliseconds, or -1.
    """
    first = _offset(timing, start)
    second = _offset(timing, end)
    return second - first if first >= 0 and second >= first else -1.0


def _iso(epoch_ms: float) -> str:
    """An epoch time in milliseconds as an ISO 8601 UTC timestamp.

    Args:
        epoch_ms: Milliseconds since the epoch.

    Returns:
        The timestamp.
    """
    return datetime.fromtimestamp(epoch_ms / 1000, tz=UTC).isoformat(timespec="milliseconds")


def har_entry(request: RequestLike, page: str, *, failed: bool) -> HarEntry:
    """A HAR entry for one request, built from its resource timing and sizes only.

    Args:
        request: The Playwright request.
        page: The page reference the entry belongs to.
        failed: Whether the request failed rather than finished.

    Returns:
        The entry.
    """
    timing = request.timing
    response = None if failed else request.response()
    sizes = request.sizes() if response is not None else {}
    body_size = int(sizes.get("responseBodySize", -1))
    timings = HarTimings(
        blocked=-1.0,
        dns=_span(timing, "domainLookupStart", "domainLookupEnd"),
        connect=_span(timing, "connectStart", "connectEnd"),
        ssl=_span(timing, "secureConnectionStart", "connectEnd"),
        send=0.0,
        wait=_span(timing, "requestStart", "responseStart"),
        receive=_span(timing, "responseStart", "responseEnd"),
    )
    end = _offset(timing, "responseEnd")
    url = redact_url(request.url)
    return HarEntry(
        pageref=page,
        startedDateTime=_iso(float(timing.get("startTime", 0))),
        time=end if end >= 0 else 0.0,
        request={
            "method": request.method,
            "url": url,
            "httpVersion": "",
            "headers": [],
            "queryString": [
                {"name": name, "value": ""} for name, _ in parse_qsl(urlsplit(url).query, keep_blank_values=True)
            ],
            "cookies": [],
            "headersSize": -1,
            "bodySize": int(sizes.get("requestBodySize", -1)),
        },
        response={
            "status": response.status if response is not None else 0,
            "statusText": "",
            "httpVersion": "",
            "headers": [],
            "cookies": [],
            "content": {
                "size": body_size,
                "mimeType": response.headers.get("content-type", "") if response is not None else "",
            },
            "redirectURL": "",
            "headersSize": int(sizes.get("responseHeadersSize", -1)),
            "bodySize": body_size,
        },
        cache={},
        timings=timings,
        _resourceType=request.resource_type,
        _failed=failed,
    )


@dataclass
class HarRecorder:
    """Collects a HAR entry for every request of one traced load.

    Attributes:
        page: The page reference every entry carries.
        entries: The entries recorded so far, in completion order.
    """

    page: str
    entries: list[HarEntry] = field(default_factory=list)

    def on_finished(self, request: RequestLike) -> None:
        """Record a finished request.

        Args:
            request: The Playwright request.
        """
        self.entries.append(har_entry(request, self.page, failed=False))

    def on_failed(self, request: RequestLike) -> None:
        """Record a failed request.

        Args:
            request: The Playwright request.
        """
        self.entries.append(har_entry(request, self.page, failed=True))

    def document(self, *, started_ms: float, ready_ms: float) -> dict[str, object]:
        """The HAR document, with the page's ready time as its `onLoad`.

        Args:
            started_ms: When the traced load started, in epoch ms.
            ready_ms: How long the traced load took to show its usable-content marker.

        Returns:
            The HAR 1.2 document.
        """
        return {
            "log": {
                "version": "1.2",
                "creator": dict(HAR_CREATOR),
                "pages": [
                    {
                        "startedDateTime": _iso(started_ms),
                        "id": self.page,
                        "title": self.page,
                        "pageTimings": {"onContentLoad": -1, "onLoad": ready_ms},
                    }
                ],
                "entries": sorted(self.entries, key=lambda entry: entry["startedDateTime"]),
            }
        }


class ReportLike(Protocol):
    """The part of a page-load report the HAR reads."""

    @property
    def ready_ms(self) -> float:
        """From navigation start to the page's usable-content marker."""
        ...


class ContextLike(Protocol):
    """The part of a Playwright browser context the capture drives."""

    def on(self, event: str, f: Callable[[RequestLike], None]) -> None:
        """Subscribe to a context event."""
        ...

    def remove_listener(self, event: str, f: Callable[[RequestLike], None]) -> None:
        """Unsubscribe from a context event."""
        ...


class BrowserLike(Protocol):
    """The part of a Playwright browser the capture drives."""

    def start_tracing(self, *, path: str, screenshots: bool, categories: Sequence[str]) -> None:
        """Start a Chrome performance trace of `categories` written to `path`."""
        ...

    def stop_tracing(self) -> bytes:
        """Stop the trace and write it out."""
        ...


def capture_page_trace(
    browser: BrowserLike,
    context: ContextLike,
    load: Callable[[], ReportLike],
    paths: TracePaths,
    page: str,
    *,
    clock: Callable[[], float],
) -> None:
    """Run one traced load and write its sanitized Chrome trace and its HAR file.

    The raw trace stays in a temporary directory, so a trace that cannot be parsed never
    reaches `paths`.

    Args:
        browser: The browser the context belongs to, which records the Chrome trace.
        context: The signed-in context the load runs in.
        load: Opens the page once and returns its report without recording it.
        paths: Where the trace and HAR go.
        page: The page reference for the HAR.
        clock: Wall-clock seconds, for the HAR page's start.
    """
    recorder = HarRecorder(page)
    context.on("requestfinished", recorder.on_finished)
    context.on("requestfailed", recorder.on_failed)
    started_ms = clock() * 1000
    with tempfile.TemporaryDirectory() as private_dir:
        raw_trace = Path(private_dir) / paths.trace.name
        browser.start_tracing(path=str(raw_trace), screenshots=False, categories=list(TRACE_CATEGORIES))
        try:
            report = load()
        finally:
            browser.stop_tracing()
            context.remove_listener("requestfinished", recorder.on_finished)
            context.remove_listener("requestfailed", recorder.on_failed)
            if raw_trace.exists():
                sanitize_trace_file(raw_trace, paths.trace)
    paths.har.write_text(
        json.dumps(sanitize_har(recorder.document(started_ms=started_ms, ready_ms=report.ready_ms))),
        encoding="utf-8",
    )
