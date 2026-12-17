"""Build the API function's domains on the first request that needs each one.

Importing every domain and constructing its routes is most of the API function's
cold start, and FastAPI then builds each included router's route state again on the
first match of any path. The application here is built from domain shells instead:
the same middleware, repository scope, lifespan, root routes and instrumentation that
`build_domain_app` gives the full application, with no routers. An outermost
middleware reads the request path, looks it up in `ROUTE_TEMPLATES`, and includes the
domain that serves it before the request is routed. A path no domain claims, and the
OpenAPI document and its viewers, include every domain still pending, so a 404, a 405,
a trailing slash redirect and the schema answer exactly as the full application would.

Routes are kept in the full application's order after every inclusion, so matching
never depends on which domain a sandbox happened to load first.
"""

from __future__ import annotations

import dataclasses
import re
from typing import TYPE_CHECKING, Any, Callable, Dict, FrozenSet, List, Mapping, Optional, Sequence, Tuple

from starlette.routing import compile_path

from app.common.composition.route_manifest import ROUTE_TEMPLATES
from app.common.composition.wiring import build_domain_app

if TYPE_CHECKING:  # pragma: no cover
    from fastapi import APIRouter, FastAPI
    from starlette.types import ASGIApp, Receive, Scope, Send
    from webbpulse.composition import Domain

DOCS_RANK = 0
PREFIXED_RANK = 1
UNPREFIXED_RANK = 2
SHELL_RANK = 3

Rank = Tuple[int, int, int]

PathMatcher = Callable[[str], bool]

_PARAMETER = re.compile(r"\{[A-Za-z_][A-Za-z0-9_]*\}")


def _segments(template: str) -> "Optional[Tuple[Optional[str], ...]]":
    """A template's path segments, each a literal or `None` for a whole-segment parameter.

    Args:
        template: A route path template.

    Returns:
        The segments, or `None` when a segment holds a converter or mixes a parameter with
        literal text, which only Starlette's compiled pattern matches faithfully.
    """
    segments: List[Optional[str]] = []
    for part in template.split("/"):
        if "{" not in part and "}" not in part:
            segments.append(part)
        elif _PARAMETER.fullmatch(part):
            segments.append(None)
        else:
            return None
    return tuple(segments)


def path_matcher(template: str) -> PathMatcher:
    """A test for whether a request path matches a route path template, as Starlette's router decides.

    Starlette compiles each template to `^...$`, a whole-segment `{name}` becoming `[^/]+`.
    Compiling hundreds of those is a measurable part of the cold start, so a template made
    only of literal segments and whole-segment parameters is matched segment by segment
    instead, with the same answer: literals compare equal, a parameter takes any non-empty
    segment, and, as `$` also matches before one trailing newline, a path ending in one is
    tried without it too. Any other template falls back to Starlette's compiled pattern.

    Args:
        template: A route path template.

    Returns:
        A predicate over request paths.
    """
    segments = _segments(template)
    if segments is None:
        pattern = compile_path(template)[0]
        return lambda path: pattern.match(path) is not None

    def matches(path: str) -> bool:
        """Whether the path's segments line up with the template's.

        Args:
            path: A request path.

        Returns:
            True when Starlette's compiled pattern for the template would match it.
        """
        return _segments_match(path, segments) or (path.endswith("\n") and _segments_match(path[:-1], segments))

    return matches


def _segments_match(path: str, segments: "Tuple[Optional[str], ...]") -> bool:
    """Whether every segment of the path equals the template's literal or fills its parameter.

    Args:
        path: A request path.
        segments: The template's segments, `None` for a parameter.

    Returns:
        True on a whole-path match.
    """
    parts = path.split("/")
    if len(parts) != len(segments):
        return False
    return all(part != "" if segment is None else part == segment for part, segment in zip(parts, segments))


def _no_routers() -> "Tuple[APIRouter, ...]":
    """A shell domain's router loader, which loads nothing."""
    return ()


def _unpack(spec: Any, domain: "Domain") -> "Tuple[APIRouter, str, Tuple[str, ...]]":
    """One loader result as `(router, prefix, tags)`, the way `build_domain_app` reads it.

    Args:
        spec: A bare router, or a `(router, prefix suffix, tags)` triple.
        domain: The domain that loaded it.

    Returns:
        The router, the full prefix it mounts under, and its tags.
    """
    if isinstance(spec, tuple):
        router, suffix, tags = spec
        return router, f"{domain.router_prefix}{suffix}", tuple(tags) or domain.router_tags
    return spec, domain.router_prefix, domain.router_tags


def _route_path(scope: "Scope") -> str:
    """The request path the router matches, with any root path taken off.

    Args:
        scope: The ASGI connection scope.

    Returns:
        The path as the application's router sees it.
    """
    path: str = scope["path"]
    root_path: str = scope.get("root_path", "")
    if root_path and path.startswith(root_path):
        return path[len(root_path) :] or "/"
    return path


def _with_and_without_slash(path: str) -> Tuple[str, ...]:
    """The path, and the path with its trailing slash toggled, as the router's redirect tries.

    Args:
        path: The request path.

    Returns:
        Both spellings, the request's own first.
    """
    if path == "/":
        return (path,)
    if path.endswith("/"):
        return (path, path[:-1])
    return (path, f"{path}/")


class DomainLoader:
    """Includes each domain's routers into one application, once, when a path first needs them.

    Attributes:
        app: The application the routers are included into.
    """

    def __init__(
        self,
        app: "FastAPI",
        domains: "Sequence[Domain]",
        settings: Any,
        templates: "Mapping[str, Tuple[str, ...]]" = ROUTE_TEMPLATES,
    ) -> None:
        """Index the domains' path templates and rank the shell's own routes.

        Args:
            app: The shell application, built with no domain routers.
            domains: Every domain it serves, in the full application's order.
            settings: The settings an unprefixed router loader takes.
            templates: Each domain's route path templates, by domain name.
        """
        self.app = app
        self._settings = settings
        self._domains: Dict[str, "Domain"] = {domain.name: domain for domain in domains}
        self._order: Dict[str, int] = {domain.name: index for index, domain in enumerate(domains)}
        self._pending: set[str] = set(self._domains)
        self._matchers: List[Tuple[PathMatcher, str]] = [
            (path_matcher(template), name)
            for name, names_templates in templates.items()
            if name in self._domains
            for template in names_templates
        ]
        self._load_all_paths: FrozenSet[str] = frozenset(
            path for path in (app.openapi_url, app.docs_url, app.redoc_url, app.swagger_ui_oauth2_redirect_url) if path
        )
        self._shell_paths: FrozenSet[str] = frozenset(
            path for route in app.router.routes if isinstance(path := getattr(route, "path", None), str)
        )
        self._rank: Dict[int, Rank] = {
            id(route): (DOCS_RANK if getattr(route, "path", None) in self._load_all_paths else SHELL_RANK, 0, index)
            for index, route in enumerate(app.router.routes)
        }

    @property
    def pending(self) -> FrozenSet[str]:
        """The names of the domains not yet included."""
        return frozenset(self._pending)

    def domains_for(self, path: str) -> Tuple[str, ...]:
        """The pending domains a request for this path needs included first.

        Args:
            path: The request path, as the router matches it.

        Returns:
            Pending domain names in the full application's order: the ones whose
            templates match the path, none for a shell route, and all of them for the
            OpenAPI document, its viewers and any path no domain claims.
        """
        if path in self._load_all_paths:
            return self._ordered(self._pending)
        candidates = _with_and_without_slash(path)
        claimed = {name for matches, name in self._matchers if any(matches(each) for each in candidates)}
        if claimed:
            return self._ordered(claimed & self._pending)
        if path in self._shell_paths:
            return ()
        return self._ordered(self._pending)

    def load(self, names: Sequence[str]) -> None:
        """Include the named domains' routers, then restore the full application's route order.

        A domain's loaders all run before any of its routers is included, so a loader
        that raises leaves the domain pending and the route table untouched.

        Args:
            names: Domain names; ones already included are skipped.
        """
        loaded = False
        for name in self._ordered(set(names) & self._pending):
            self._include(self._domains[name])
            self._pending.discard(name)
            loaded = True
        if loaded:
            self.app.router.routes.sort(key=lambda route: self._rank[id(route)])

    def load_all(self) -> None:
        """Include every pending domain, which leaves the full application."""
        self.load(tuple(self._pending))

    def _include(self, domain: "Domain") -> None:
        """Include one domain's prefixed and unprefixed routers and rank what they add.

        Args:
            domain: The domain to include.
        """
        prefixed = [_unpack(spec, domain) for spec in domain.load_routers()]
        unprefixed: "List[APIRouter]" = (
            [] if domain.load_unprefixed_routers is None else list(domain.load_unprefixed_routers(self._settings))
        )
        position = self._order[domain.name]
        routes = self.app.router.routes
        for sequence, (router, prefix, tags) in enumerate(prefixed):
            start = len(routes)
            self.app.include_router(router, prefix=prefix, tags=list(tags))
            for route in routes[start:]:
                self._rank[id(route)] = (PREFIXED_RANK, position, sequence)
        for sequence, router in enumerate(unprefixed):
            start = len(routes)
            self.app.include_router(router)
            for route in routes[start:]:
                self._rank[id(route)] = (UNPREFIXED_RANK, position, sequence)

    def _ordered(self, names: "set[str] | FrozenSet[str]") -> Tuple[str, ...]:
        """Domain names in the full application's order.

        Args:
            names: Domain names.

        Returns:
            The same names, sorted by registration order.
        """
        return tuple(sorted(names, key=self._order.__getitem__))


class LazyDomainRoutes:
    """Outermost middleware that includes the domains a request needs before it is routed."""

    def __init__(self, app: "ASGIApp", loader: DomainLoader) -> None:
        """Wrap the application's middleware stack.

        Args:
            app: The next ASGI application.
            loader: The loader that owns the application's pending domains.
        """
        self.app = app
        self.loader = loader

    async def __call__(self, scope: "Scope", receive: "Receive", send: "Send") -> None:
        """Include what an HTTP or WebSocket request needs, then pass it on.

        Args:
            scope: The ASGI connection scope.
            receive: The ASGI receive channel.
            send: The ASGI send channel.
        """
        if scope["type"] in ("http", "websocket") and self.loader.pending:
            self.loader.load(self.loader.domains_for(_route_path(scope)))
        await self.app(scope, receive, send)


def build_lazy_app(domains: "Sequence[Domain]", settings: Any) -> "FastAPI":
    """The full application for these domains, with each domain's routers built on first use.

    The loader is on `app.state.domain_loader`, so a caller that needs the whole route
    table up front, such as a test or a schema export, calls its `load_all`.

    Args:
        domains: The domains to serve, in registration order.
        settings: The product settings the unprefixed router loaders take.

    Returns:
        The application, with no domain router included yet.
    """
    shells = [dataclasses.replace(domain, load_routers=_no_routers, load_unprefixed_routers=None) for domain in domains]
    app = build_domain_app(shells)
    loader = DomainLoader(app, domains, settings)
    app.state.domain_loader = loader
    app.add_middleware(LazyDomainRoutes, loader=loader)
    return app
