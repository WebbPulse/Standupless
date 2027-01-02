"""The `user` and `boot` a token response embeds: the caller's own profile and workspace list, and nothing else."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient
from webbpulse.identity import SessionPayloadHooks, merge_session_payload

from app.common.composition.domains import DOMAINS
from app.common.composition.wiring import build_domain_app
from app.common.db.dynamo.users import User
from app.domains.identity.identity_hooks import StanduplessIdentityHooks
from app.domains.identity.package_glue import SESSION_BOOT_REPOSITORIES
from tests.domains.helpers import MEMBER, OUTSIDER, OWNER, add_member, make_user, make_workspace, sign_in

SHARED = "01JB00000000000000000SHARE"
PRIVATE = "01JB0000000000000000PRIVAT"
FOREIGN = "01JB0000000000000000FORGN0"


@pytest.fixture
def boot_hooks(repositories: Any) -> StanduplessIdentityHooks:
    """Hooks with the payload turned on, reading through the mocked tables."""
    return StanduplessIdentityHooks(users=repositories.users, boot_repositories=lambda: repositories)


@pytest.fixture
def workspaces_client(repositories: Any) -> Iterator[TestClient]:
    """A client for the workspaces application, bound to the mocked tables."""
    from app.common.api.dependencies.repositories import bind_repositories

    app = build_domain_app(DOMAINS["workspaces"])
    bind_repositories(app, repositories)
    with TestClient(app) as client:
        yield client


@pytest.fixture
def estate(repositories: Any) -> None:
    """The caller in two workspaces, and a stranger alone in a third."""
    make_user(repositories, OWNER, "owner@example.com", "Owner")
    make_user(repositories, MEMBER, "member@example.com", "Member")
    make_user(repositories, OUTSIDER, "outsider@example.com", "Outsider")
    make_workspace(repositories, SHARED, "shared", OWNER)
    add_member(repositories, SHARED, MEMBER, "member")
    make_workspace(repositories, PRIVATE, "private", MEMBER)
    make_workspace(repositories, FOREIGN, "foreign", OUTSIDER)


def _row(repositories: Any, user_id: str) -> dict[str, Any]:
    """The users row as the identity flow hands it to the hooks."""
    user = repositories.users.get(user_id)
    assert isinstance(user, User)
    return user.model_dump(mode="json")


def test_the_hooks_satisfy_the_payload_protocol(boot_hooks: StanduplessIdentityHooks) -> None:
    """The package only calls the hook on hooks it recognises as providing one."""
    assert isinstance(boot_hooks, SessionPayloadHooks)


@pytest.mark.usefixtures("estate")
def test_the_payload_is_the_callers_profile_and_workspace_list(
    boot_hooks: StanduplessIdentityHooks, repositories: Any, workspaces_client: TestClient
) -> None:
    """`user` equals `GET /users/me` and `boot.workspaces` equals `GET /workspaces` for the same person."""
    payload = boot_hooks.session_payload(_row(repositories, MEMBER))
    assert payload is not None
    user = payload.get("user")
    assert isinstance(user, dict)
    assert user["id"] == MEMBER
    assert user["email"] == "member@example.com"
    assert user["two_factor"] is False

    sign_in(workspaces_client, MEMBER)
    listed = workspaces_client.get("/api/workspaces")
    assert listed.status_code == 200
    assert payload.get("boot") == {"workspaces": listed.json()["workspaces"]}


@pytest.mark.usefixtures("estate")
def test_the_payload_never_carries_another_persons_workspace(
    boot_hooks: StanduplessIdentityHooks, repositories: Any
) -> None:
    """The stranger's workspace and the caller's own unrelated ones stay with their members."""
    member = boot_hooks.session_payload(_row(repositories, MEMBER))
    outsider = boot_hooks.session_payload(_row(repositories, OUTSIDER))
    assert member is not None
    assert outsider is not None
    assert _workspace_ids(member) == {SHARED, PRIVATE}
    assert _workspace_ids(outsider) == {FOREIGN}
    outsider_user = outsider.get("user")
    assert isinstance(outsider_user, dict)
    assert outsider_user["id"] == OUTSIDER


@pytest.mark.usefixtures("estate")
def test_a_suspended_membership_is_left_out(boot_hooks: StanduplessIdentityHooks, repositories: Any) -> None:
    """A workspace that suspended the caller grants nothing, so the boot list skips it as the route does."""
    membership = add_member(repositories, SHARED, MEMBER, "member")
    repositories.memberships.put(membership.model_copy(update={"suspended_at": datetime.now(timezone.utc)}))
    payload = boot_hooks.session_payload(_row(repositories, MEMBER))
    assert payload is not None
    assert _workspace_ids(payload) == {PRIVATE}


@pytest.mark.usefixtures("estate")
@pytest.mark.parametrize(
    "policy",
    [
        {"require_two_factor": True},
        {"require_two_factor": False, "require_sso": True},
        {"require_two_factor": False, "allowed_methods": ["password"]},
        {"require_two_factor": False, "allowed_methods": ["password", "google", "github", "passkey"]},
    ],
)
def test_a_session_dependent_policy_leaves_the_list_out(
    boot_hooks: StanduplessIdentityHooks, repositories: Any, policy: dict[str, Any]
) -> None:
    """A policy whose answer turns on how the session signed in drops `boot`, so the client reads the list."""
    repositories.memberships.set_auth_policy(SHARED, updated_by=OWNER, **policy)
    payload = boot_hooks.session_payload(_row(repositories, MEMBER))
    assert payload is not None
    assert "boot" not in payload
    assert isinstance(payload.get("user"), dict)


@pytest.mark.usefixtures("estate")
def test_a_policy_open_before_apple_keeps_the_list(boot_hooks: StanduplessIdentityHooks, repositories: Any) -> None:
    """A row saved before Apple could be named, listing every method of its time, still admits every session."""
    repositories.memberships._repository.put(
        {
            "workspace_id": SHARED,
            "member_key": "policy#auth",
            "require_two_factor": False,
            "allowed_methods": ["password", "google", "github", "passkey"],
        }
    )
    payload = boot_hooks.session_payload(_row(repositories, MEMBER))
    assert payload is not None
    assert SHARED in _workspace_ids(payload)


@pytest.mark.usefixtures("estate")
def test_the_payload_is_off_without_boot_repositories(repositories: Any) -> None:
    """The connected apps server builds its hooks without the bundle, so its tokens carry nothing extra."""
    hooks = StanduplessIdentityHooks(users=repositories.users)
    assert hooks.session_payload(_row(repositories, MEMBER)) is None


class _FailingRepositories:
    """A bundle whose every repository read fails, as a store outage would."""

    def __getattr__(self, name: str) -> Any:
        """Refuses every repository.

        Args:
            name: The repository asked for.

        Raises:
            RuntimeError: Always.
        """
        raise RuntimeError(f"store unavailable: {name}")


@pytest.mark.usefixtures("estate")
def test_a_store_failure_answers_no_payload_rather_than_failing_the_sign_in(
    repositories: Any, caplog: pytest.LogCaptureFixture
) -> None:
    """A read error while building the payload costs the boot shortcut, never the token response."""
    hooks = StanduplessIdentityHooks(users=repositories.users, boot_repositories=_FailingRepositories)
    assert hooks.session_payload(_row(repositories, MEMBER)) is None
    assert "session payload unavailable" in caplog.text


@pytest.mark.usefixtures("estate")
def test_a_deleted_account_gets_no_payload(boot_hooks: StanduplessIdentityHooks, repositories: Any) -> None:
    """A row marked for deletion describes nobody who may sign in, so nothing is embedded."""
    repositories.users.update(MEMBER, deletion_scheduled_at=datetime.now(timezone.utc).isoformat())
    assert boot_hooks.session_payload(_row(repositories, MEMBER)) is None


@pytest.mark.usefixtures("estate")
def test_the_token_body_keeps_every_existing_field(boot_hooks: StanduplessIdentityHooks, repositories: Any) -> None:
    """The payload only adds `user` and `boot`, so the CLI, desktop and mobile clients read the body unchanged."""
    body = {"access_token": "token", "token_type": "Bearer", "expires_in": 900}
    merged = merge_session_payload(body, boot_hooks.session_payload(_row(repositories, MEMBER)))
    assert {key: merged[key] for key in body} == body
    assert set(merged) - set(body) == {"user", "boot"}


def test_the_boot_bundle_stays_within_the_identity_read_grants() -> None:
    """The boot data reads only tables the identity function may read, so its IAM policy needs nothing new."""
    assert set(SESSION_BOOT_REPOSITORIES) <= set(DOMAINS["identity"].read_repositories)


def _workspace_ids(payload: Any) -> set[str]:
    """The workspace ids a payload's boot list names."""
    boot = payload.get("boot")
    assert isinstance(boot, dict)
    return {workspace["id"] for workspace in boot["workspaces"]}
