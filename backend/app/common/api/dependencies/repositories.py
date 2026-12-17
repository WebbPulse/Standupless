"""The repository bundle a process serves its routes from.

Each domain declares the repositories its function carries, and the bundle is
`webbpulse.dynamodb.bundle` built over this product's catalogue. Repositories are
built lazily, so a process imports only the data layer its own routes touch, and
asking for one outside the set raises rather than reaching a table the function
has no IAM grant on.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Iterable, Optional, TypeVar

from webbpulse.dynamodb.bundle import (
    RepositoryBundle,
    RepositoryNotInBundle,
    RepositoryRegistry,
    RepositoryScope,
    declare_repository_scope,
)
from webbpulse.dynamodb.bundle import bind_repositories as _bind_shared
from webbpulse.dynamodb.bundle import bound_repositories as _bound_shared

from app.common.db.dynamo.registry import ALL_REPOSITORY_NAMES, REPOSITORY_SPECS

if TYPE_CHECKING:  # pragma: no cover
    from starlette.applications import Starlette
    from starlette.requests import HTTPConnection

    from app.common.db.dynamo.activity import ActivityRepository
    from app.common.db.dynamo.agent_profiles import AgentProfileRepository
    from app.common.db.dynamo.agent_sessions import AgentSessionRepository
    from app.common.db.dynamo.alerts import AlertRepository
    from app.common.db.dynamo.audit import AuditRepository
    from app.common.db.dynamo.comments import CommentRepository
    from app.common.db.dynamo.counters import CounterRepository
    from app.common.db.dynamo.github import GithubRepository
    from app.common.db.dynamo.idempotency import IdempotencyRepository
    from app.common.db.dynamo.identity_stores import (
        ApiKeyStoreRepository,
        OAuthLinkStoreRepository,
        ShareTokenStoreRepository,
    )
    from app.common.db.dynamo.inbox import InboxRepository
    from app.common.db.dynamo.invites import InviteRepository
    from app.common.db.dynamo.issues import IssueRepository
    from app.common.db.dynamo.memberships import MembershipRepository
    from app.common.db.dynamo.realtime_connections import RealtimeConnectionRepository
    from app.common.db.dynamo.realtime_presence import RealtimePresenceRepository
    from app.common.db.dynamo.relations import RelationRepository
    from app.common.db.dynamo.search_index import SearchIndexRepository
    from app.common.db.dynamo.team_config import TeamConfigRepository
    from app.common.db.dynamo.teams import TeamRepository
    from app.common.db.dynamo.users import UserRepository
    from app.common.db.dynamo.views import ViewRepository
    from app.common.db.dynamo.workspaces import WorkspaceRepository


NOT_IN_BUNDLE_HINT = (
    "Either the route belongs to another domain, or its domain needs the repository "
    "added to its `repositories` tuple in app/common/composition/domains.py and the "
    "matching IAM grant in Terraform."
)


class Repositories(RepositoryBundle):
    """The shared bundle, annotated with each Standupless repository's type.

    Attribute access is the whole interface: `repos.workspaces.list_for_user(...)`.
    """

    __slots__ = ()

    if TYPE_CHECKING:  # pragma: no cover
        users: "UserRepository"
        workspaces: "WorkspaceRepository"
        memberships: "MembershipRepository"
        invites: "InviteRepository"
        teams: "TeamRepository"
        team_config: "TeamConfigRepository"
        alerts: "AlertRepository"
        counters: "CounterRepository"
        issues: "IssueRepository"
        relations: "RelationRepository"
        activity: "ActivityRepository"
        comments: "CommentRepository"
        views: "ViewRepository"
        inbox: "InboxRepository"
        search_index: "SearchIndexRepository"
        idempotency: "IdempotencyRepository"
        github: "GithubRepository"
        api_keys: "ApiKeyStoreRepository"
        share_links: "ShareTokenStoreRepository"
        oauth_links: "OAuthLinkStoreRepository"
        audit: "AuditRepository"
        agent_profiles: "AgentProfileRepository"
        agent_sessions: "AgentSessionRepository"
        realtime_connections: "RealtimeConnectionRepository"
        realtime_presence: "RealtimePresenceRepository"


REPOSITORIES = RepositoryRegistry(REPOSITORY_SPECS, hint=NOT_IN_BUNDLE_HINT, bundle_type=Repositories)

BundleT = TypeVar("BundleT", bound=RepositoryBundle)


def _narrow(bundle: RepositoryBundle) -> Repositories:
    """Return `bundle` typed as this product's bundle.

    Args:
        bundle: A bundle built from `REPOSITORIES`.

    Returns:
        The same bundle.

    Raises:
        TypeError: `bundle` was not built from this product's registry.
    """
    if not isinstance(bundle, Repositories):
        raise TypeError(f"{bundle!r} is not a Standupless repository bundle")
    return bundle


def build_bundle(names: Iterable[str], *, name: str = "all", read_only: Iterable[str] = ()) -> Repositories:
    """A bundle carrying exactly `names`, building nothing yet.

    Args:
        names: The repositories to carry.
        name: The bundle's name, used in error messages.
        read_only: Carried names that refuse writes.

    Returns:
        The new bundle.
    """
    return Repositories(REPOSITORIES, names, name=name, read_only=read_only)


def get_repositories() -> Repositories:
    """The process default bundle, carrying every repository.

    This is the dependency the routes name, but a route serving a request almost
    never reaches this body: `bind_repositories` overrides it per application
    with the bundle that application's domains declared.

    Returns:
        The memoised default bundle.
    """
    return _narrow(REPOSITORIES.default_bundle())


def bind_repositories(app: Any, bundle: BundleT) -> BundleT:
    """Make `app` resolve `Depends(get_repositories)` to `bundle`.

    When `build_domain_app` recorded the application's declared scope, `bundle` is
    narrowed to it first, so a test binding the all-carrying fixture still sees
    exactly the function's grants. The composition scope is restated as the
    bundle module's own scope type, which is the only one its binding honours.

    Args:
        app: The FastAPI application.
        bundle: The bundle to serve.

    Returns:
        The bundle actually bound, a scoped view when a scope was declared.
    """
    scope: Optional[Any] = getattr(app.state, "repository_scope", None)
    if scope is not None and not isinstance(scope, RepositoryScope):
        declare_repository_scope(
            app,
            RepositoryScope(name=scope.name, names=tuple(scope.names), read_only=tuple(scope.read_only)),
        )
    return _bind_shared(app, bundle, dependency=get_repositories)


def bound_repositories(app: "Starlette") -> Repositories:
    """The bundle `app` resolves `Depends(get_repositories)` to.

    Args:
        app: The application.

    Returns:
        The bound bundle when `bind_repositories` ran, else the process default.
    """
    return _narrow(_bound_shared(app, REPOSITORIES.default_bundle()))


def repositories_for(request: "HTTPConnection") -> Repositories:
    """The bundle serving `request`, honouring the application's binding.

    Args:
        request: The HTTP or WebSocket connection being served.

    Returns:
        The same bundle `Depends(get_repositories)` resolves to.
    """
    return bound_repositories(request.app)


__all__ = [
    "ALL_REPOSITORY_NAMES",
    "REPOSITORIES",
    "Repositories",
    "RepositoryBundle",
    "RepositoryNotInBundle",
    "bind_repositories",
    "bound_repositories",
    "build_bundle",
    "get_repositories",
    "repositories_for",
]
