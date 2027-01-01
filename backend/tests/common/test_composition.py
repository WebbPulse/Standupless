"""Root A and Root B are built the same way, so they cannot drift apart.

Root A is every domain in one process. Root B is one application per deployed
function. Both go through `build_domain_app`, and these pin that the union of the
Root B applications is exactly Root A: a route reachable in development and
missing in production is the failure this catches.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.common.composition.domains import DOMAIN_NAMES, DOMAINS
from app.common.composition.wiring import build_domain_app


def _paths(app: Any) -> set[str]:
    """Every declared path of an application, ignoring the lazy router wrappers."""
    return {path for route in app.routes if (path := getattr(route, "path", None))}


def test_root_a_is_the_union_of_the_root_b_applications() -> None:
    """Every route a deployed function serves is reachable in the single process one."""
    root_a = _paths(build_domain_app(list(DOMAINS.values())))
    union: set[str] = set()
    for name in DOMAIN_NAMES:
        union |= _paths(build_domain_app(DOMAINS[name]))
    assert union == root_a


def test_each_domain_app_carries_only_its_own_repositories() -> None:
    """A deployed function's bundle matches the domain's declared data surface.

    Read through `bound_repositories`, the lookup a route's override makes, so
    this asserts what a request actually gets rather than a parallel record. The
    bundle carries what the domain writes plus what it only reads, because both
    reach a table through the same attribute access.
    """
    from app.common.api.dependencies.repositories import bound_repositories

    for name in DOMAIN_NAMES:
        app = build_domain_app(DOMAINS[name])
        bundle = bound_repositories(app)
        assert set(bundle.repository_names) == set(DOMAINS[name].all_repositories)
        assert set(bundle.tables) == set(DOMAINS[name].tables) | set(DOMAINS[name].read_tables)


def test_a_bundle_excludes_every_table_its_domain_does_not_declare() -> None:
    """The invariant design section 2 lists: no reach beyond the declared surface.

    A repository outside the declaration raises rather than reaching a table the
    function holds no IAM grant on, so the code and the policy describe the same
    surface. Asserted per domain, because the bug this catches is one domain
    quietly using another's table.
    """
    from app.common.api.dependencies.repositories import (
        RepositoryNotInBundle,
        bound_repositories,
    )
    from app.common.db.dynamo.registry import ALL_REPOSITORY_NAMES

    for name in DOMAIN_NAMES:
        app = build_domain_app(DOMAINS[name])
        bundle = bound_repositories(app)
        for repository in set(ALL_REPOSITORY_NAMES) - set(DOMAINS[name].all_repositories):
            with pytest.raises(RepositoryNotInBundle):
                getattr(bundle, repository)


def test_the_teams_domain_never_writes_a_table_it_does_not_own() -> None:
    """Teams owns team member rows in memberships but never touches workspaces or users.

    It writes `planning` because turning automatic cycles on creates the team's
    cycles before the settings route answers, and `issues` and `activity` because
    deleting a status or label moves the issues on it in the same request.

    Those two stay read grants, so a team route cannot create a workspace or
    rewrite a user; it can only add and remove members of its own teams. It
    writes the identity module's `api-keys` because a team mints, rotates and
    revokes its alert integration keys, and `alerts` because the alert intake
    keeps each alert and its dedup pointer there. It writes `audit` because
    changing a team member's role is a recorded event, and `views` because
    merging a label points the saved views filtering on it at the label kept.
    """
    teams = DOMAINS["teams"]
    assert set(teams.tables) == {
        "teams",
        "team_config",
        "alerts",
        "api-keys",
        "counters",
        "memberships",
        "planning",
        "issues",
        "activity",
        "audit",
        "views",
    }
    assert set(teams.read_tables) == {"workspaces", "users"}
    assert not set(teams.tables) & set(teams.read_tables)


def test_a_read_repository_refuses_writes_in_every_domain_application() -> None:
    """Writing through a repository a domain only reads raises before any AWS call.

    This is the in-process twin of the `read_tables` IAM grant: a route that
    writes a table its function cannot write fails the suite rather than
    returning a DynamoDB AccessDenied 500 in staging.
    """
    from app.common.api.dependencies.repositories import bound_repositories
    from app.common.db.dynamo.base import ReadOnlyTable

    checked = 0
    for name in DOMAIN_NAMES:
        domain = DOMAINS[name]
        bundle = bound_repositories(build_domain_app(domain))
        for repository in domain.read_repositories:
            if repository in domain.repositories:
                continue
            with pytest.raises(ReadOnlyTable):
                getattr(bundle, repository)._repository.put({"id": "never-written"})
            checked += 1
    assert checked > 0


def test_a_test_fixture_bound_to_a_domain_application_keeps_its_grants() -> None:
    """Binding an all-carrying bundle narrows it to the application's declared scope.

    Without this, every route test would run against every table writable and
    the moto suite could not catch a grant mismatch.
    """
    from app.common.api.dependencies.repositories import (
        ALL_REPOSITORY_NAMES,
        RepositoryNotInBundle,
        bind_repositories,
        build_bundle,
    )
    from app.common.db.dynamo.base import ReadOnlyTable

    app = build_domain_app(DOMAINS["teams"])
    bound = bind_repositories(app, build_bundle(ALL_REPOSITORY_NAMES, name="tests"))
    assert set(bound.repository_names) == set(DOMAINS["teams"].all_repositories)
    assert set(bound.read_only_names) == set(DOMAINS["teams"].read_repositories)
    with pytest.raises(ReadOnlyTable):
        bound.workspaces._repository.put({"id": "never-written"})
    with pytest.raises(RepositoryNotInBundle):
        bound.comments


def test_the_root_routes_are_served() -> None:
    """The probes the gateway and the Lambda adapter poll are always present."""
    paths = _paths(build_domain_app(DOMAINS["workspaces"]))
    assert {"/", "/health", "/ready"} <= paths


def test_a_domain_can_be_named_by_string() -> None:
    """Naming a domain by its registry key builds the same application."""
    assert _paths(build_domain_app("workspaces")) == _paths(build_domain_app(DOMAINS["workspaces"]))


def test_a_domain_that_verifies_api_keys_carries_the_repository() -> None:
    """Every domain resolving a key can reach `api_keys`, read only where it does not mint.

    `_api_key_claims` builds its store over the serving bundle, so a domain that
    authenticates a bearer without the repository would answer 401 for every valid
    key. Design section 32 makes every protected route reachable with a key, so the
    grant belongs on every domain serving one, read only everywhere but
    `workspaces`, which mints keys, `teams`, which mints alert integration keys,
    and `identity`, which deletes a deleted account's keys, all of which therefore
    write the table.
    """
    from app.common.api.dependencies.repositories import bound_repositories

    for name in ("integrations", "issues", "views", "discussion", "planning"):
        bundle = bound_repositories(build_domain_app(DOMAINS[name]))
        assert "api_keys" in bundle.repository_names, f"{name} cannot verify a presented key"
        assert "api_keys" in bundle.read_only_names, f"{name} should only read api_keys"

    for name in ("workspaces", "teams", "identity"):
        writing = bound_repositories(build_domain_app(DOMAINS[name]))
        assert "api_keys" in writing.repository_names
        assert "api_keys" not in writing.read_only_names


def test_a_read_only_key_repository_still_authenticates(dynamo_tables: None) -> None:
    """A domain that only reads `api-keys` verifies a key instead of failing on the stamp.

    `verify` stamps `last_used_at` through the store's `touch` on success, and the
    package swallows only a botocore error there, so a read-only repository's
    `ReadOnlyTable` would surface as a 500. `_api_key_claims` asks the bundle
    whether it may write and passes `touch=False` where it may not, so the key
    still resolves: the grant costs the stamp and not the request.

    Driven through a bundle rather than a hand-built store, because what is under
    test is the decision `_api_key_claims` makes from the bundle's own grants.
    """
    from app.common.api.dependencies.authz import _api_key_claims
    from app.common.api.dependencies.repositories import (
        ALL_REPOSITORY_NAMES,
        bound_repositories,
        build_bundle,
    )

    minted = mint_key_in(build_domain_app(DOMAINS["workspaces"]))

    reader = bound_repositories(build_domain_app(DOMAINS["issues"]))
    assert reader.is_read_only("api_keys")

    claims = _api_key_claims(_bearer_request(minted.plaintext), reader)

    assert claims is not None
    assert claims["sub"] == minted.record.user_id

    writer = build_bundle(ALL_REPOSITORY_NAMES, name="tests")
    assert not writer.is_read_only("api_keys")


def test_a_bundle_calls_a_repository_it_does_not_carry_read_only() -> None:
    """A repository outside the bundle cannot be written, so it answers read only.

    The honest answer for a name this bundle has no grant on at all, and what keeps
    a caller asking before it writes from having to handle a third state.
    """
    from app.common.api.dependencies.repositories import bound_repositories

    bundle = bound_repositories(build_domain_app(DOMAINS["teams"]))

    assert bundle.is_read_only("comments")


def _bearer_request(secret: str) -> Any:
    """A bare request carrying one bearer credential and no application."""
    from starlette.requests import Request

    scope = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "headers": [(b"authorization", f"Bearer {secret}".encode("ascii"))],
    }
    return Request(scope)


def mint_key_in(app: Any) -> Any:
    """Mint one key through the writing bundle of `app`, against the mocked table."""
    from webbpulse.identity.api_keys import mint

    from app.common.api.dependencies.repositories import bound_repositories

    bundle = bound_repositories(app)
    return mint(
        user_id="usr_1",
        tenant_id="ws_1",
        scopes=("issues:read",),
        name="A read-only grant's key",
        store=bundle.api_keys,
    )


def test_every_app_shares_one_repository_override() -> None:
    """Binding installs the same override callable for every application.

    FastAPI caches dependency callables strongly, so a fresh callable per bind
    would pin every bound bundle and its boto3 sessions for the process lifetime.
    """
    from app.common.api.dependencies.repositories import bound_repositories, get_repositories

    first = build_domain_app(DOMAINS["teams"])
    second = build_domain_app(DOMAINS["workspaces"])
    assert first.dependency_overrides[get_repositories] is second.dependency_overrides[get_repositories]
    assert bound_repositories(first) is not bound_repositories(second)


def test_every_lambda_app_flushes_telemetry_even_with_tracing_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """Metrics are flushed at the end of each request on Lambda, whether or not spans are traced."""
    from webbpulse.otel import TelemetryFlushMiddleware

    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "standupless-test")
    monkeypatch.setattr("webbpulse.otel.is_tracing_enabled", lambda: False)

    for name in DOMAIN_NAMES:
        app = build_domain_app(name)
        assert isinstance(app.build_middleware_stack(), TelemetryFlushMiddleware), name


def test_an_app_off_lambda_does_not_flush_per_request(monkeypatch: pytest.MonkeyPatch) -> None:
    """A long-lived server exports on its own schedule, so it is not wrapped."""
    from webbpulse.otel import TelemetryFlushMiddleware

    monkeypatch.delenv("AWS_LAMBDA_FUNCTION_NAME", raising=False)

    assert not isinstance(build_domain_app(DOMAIN_NAMES[0]).build_middleware_stack(), TelemetryFlushMiddleware)


def test_starting_an_app_builds_the_aws_clients_its_first_request_needs(monkeypatch: pytest.MonkeyPatch) -> None:
    """The lifespan builds both DynamoDB resources and the S3 model, so a request builds none."""
    import boto3
    from fastapi.testclient import TestClient
    from webbpulse.dynamodb import TableResolver

    from app.common.core.config import settings
    from app.common.db.dynamo.client import get_resource, reset_clients

    built: list[str] = []
    real_resource = boto3.resource
    real_client = boto3.client

    def counting_resource(service_name: str, *args: Any, **kwargs: Any) -> Any:
        """Record a resource being built, then build it."""
        built.append(f"resource:{service_name}")
        return real_resource(service_name, *args, **kwargs)

    def counting_client(service_name: str, *args: Any, **kwargs: Any) -> Any:
        """Record a client being built, then build it."""
        built.append(f"client:{service_name}")
        return real_client(service_name, *args, **kwargs)

    reset_clients()
    monkeypatch.setattr(boto3, "resource", counting_resource)
    monkeypatch.setattr(boto3, "client", counting_client)
    try:
        with TestClient(build_domain_app("workspaces")):
            assert built == ["resource:dynamodb", "resource:dynamodb", "client:s3"]
            get_resource()
            _ = TableResolver(endpoint_url=settings.DYNAMODB_ENDPOINT_URL or None).resource
            assert len(built) == 3
    finally:
        reset_clients()


def test_warming_the_aws_clients_calls_no_aws_service(monkeypatch: pytest.MonkeyPatch) -> None:
    """Startup warming only builds clients, so it reaches no AWS API and opens no socket.

    The credentials and session are the test's own: with none in the environment
    boto3 asks the instance metadata address for some, which is the machine's
    setup and not anything the warming does.
    """
    import socket

    import boto3
    import botocore.client

    from app.common.composition.wiring import warm_aws_clients
    from app.common.db.dynamo.client import reset_clients

    def refuse_api_call(_self: Any, operation_name: str, _params: Any) -> Any:
        """Fail the test on any AWS API call."""
        raise AssertionError(f"AWS call {operation_name} during warming")

    def refuse_connect(_self: Any, address: Any) -> Any:
        """Fail the test on any socket connection."""
        raise AssertionError(f"socket {address!r} during warming")

    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-west-2")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    monkeypatch.setattr(boto3, "DEFAULT_SESSION", None)
    reset_clients()
    monkeypatch.setattr(botocore.client.BaseClient, "_make_api_call", refuse_api_call)
    monkeypatch.setattr(socket.socket, "connect", refuse_connect)
    try:
        warm_aws_clients()
    finally:
        reset_clients()
