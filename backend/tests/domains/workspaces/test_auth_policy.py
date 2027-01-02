"""The workspace authentication policy: requiring two-factor, and limiting sign-in methods.

Turning the policy on needs the Business plan and an admin whose own session
already has a second factor; turning it off never needs either. While it is on,
every workspace route refuses a session without the `two_factor` claim with
`AUTH_POLICY_REQUIRED`, the workspace list flags the workspace instead of hiding
it, a delegated credential issued before the policy turned on is refused while one
issued since passes, and MCP consent stops offering the workspace to a person
without a second factor.

Limiting the sign-in methods works the same way off the first factor in the
session's `amr`, and the admin saving it must have signed in one of the allowed
ways. Each setting that changes is recorded as its own audit event.
"""

from __future__ import annotations

import time
from functools import partial
from types import SimpleNamespace
from typing import Any, Iterator, Literal, cast

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel
from webbpulse.audit import AuditQuery

from app.common.composition.domains import DOMAINS
from app.common.composition.wiring import build_domain_app
from tests.domains.helpers import (
    ADMIN,
    MEMBER,
    OUTSIDER,
    OWNER,
    add_member,
    make_workspace,
    sign_in,
    sign_in_through_gate,
)

WORKSPACE = "01JB00000000000000000000WS"

POLICY = f"/api/workspaces/{WORKSPACE}/auth-policy"

ALL_METHODS = ["password", "google", "github", "apple", "passkey"]

ALL_BUT_APPLE = ["password", "google", "github", "passkey"]

APPLE_AMR = ["oauth", "apple"]


@pytest.fixture
def client(repositories: Any) -> Iterator[TestClient]:
    """A client for the workspaces application, bound to the mocked tables."""
    from app.common.api.dependencies.repositories import bind_repositories

    app = build_domain_app(DOMAINS["workspaces"])
    bind_repositories(app, repositories)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def workspace(repositories: Any) -> str:
    """A Business workspace with an admin and a member beside its owner."""
    make_workspace(repositories, WORKSPACE, "acme", OWNER)
    repositories.workspaces.set_billing(WORKSPACE, plan="business")
    add_member(repositories, WORKSPACE, ADMIN, "admin")
    add_member(repositories, WORKSPACE, MEMBER, "member")
    return WORKSPACE


@pytest.fixture
def enforced(repositories: Any, workspace: str) -> str:
    """The workspace with two-factor authentication required."""
    repositories.memberships.set_auth_policy(workspace, require_two_factor=True, updated_by=OWNER)
    return workspace


def test_the_policy_starts_off_and_available_on_business(client: TestClient, workspace: str) -> None:
    sign_in(client, ADMIN)
    response = client.get(POLICY)
    assert response.status_code == 200
    body = response.json()
    assert body["require_two_factor"] is False
    assert body["available"] is True


def test_an_admin_with_two_factor_turns_it_on(client: TestClient, workspace: str, repositories: Any) -> None:
    sign_in(client, ADMIN, two_factor=True)
    response = client.put(POLICY, json={"require_two_factor": True})
    assert response.status_code == 200
    body = response.json()
    assert body["require_two_factor"] is True
    assert body["updated_by"] == ADMIN
    assert repositories.memberships.get_auth_policy(workspace).require_two_factor is True


def test_turning_it_on_without_your_own_second_factor_is_refused(client: TestClient, workspace: str) -> None:
    sign_in(client, OWNER)
    response = client.put(POLICY, json={"require_two_factor": True})
    assert response.status_code == 409
    assert response.json()["error_code"] == "TWO_FACTOR_REQUIRED"


def test_turning_it_on_needs_the_business_plan(client: TestClient, repositories: Any) -> None:
    make_workspace(repositories, WORKSPACE, "acme", OWNER)
    sign_in(client, OWNER, two_factor=True)
    assert client.get(POLICY).json()["available"] is False
    response = client.put(POLICY, json={"require_two_factor": True})
    assert response.status_code == 403
    assert response.json()["error_code"] == "PLAN_FEATURE_UNAVAILABLE"


def test_turning_it_off_needs_neither_the_plan_nor_a_second_factor(
    client: TestClient, enforced: str, repositories: Any
) -> None:
    repositories.workspaces.set_billing(enforced, plan="free")
    sign_in(client, OWNER, two_factor=True)
    response = client.put(POLICY, json={"require_two_factor": False})
    assert response.status_code == 200
    assert repositories.memberships.get_auth_policy(enforced).require_two_factor is False


def test_a_member_may_not_read_or_change_the_policy(client: TestClient, workspace: str) -> None:
    sign_in(client, MEMBER, two_factor=True)
    assert client.get(POLICY).status_code == 403
    assert client.put(POLICY, json={"require_two_factor": False}).status_code == 403


@pytest.mark.parametrize("subject", [OWNER, ADMIN, MEMBER])
def test_a_session_without_two_factor_is_refused_everywhere_in_the_workspace(
    client: TestClient, enforced: str, subject: str
) -> None:
    sign_in(client, subject)
    response = client.get(f"/api/workspaces/{enforced}")
    assert response.status_code == 403
    assert response.json()["error_code"] == "AUTH_POLICY_REQUIRED"


def test_a_session_with_two_factor_is_admitted(client: TestClient, enforced: str) -> None:
    sign_in(client, MEMBER, two_factor=True)
    assert client.get(f"/api/workspaces/{enforced}").status_code == 200


def test_the_gate_shape_string_claim_counts(client: TestClient, enforced: str) -> None:
    sign_in_through_gate(client, MEMBER, two_factor="true")
    assert client.get(f"/api/workspaces/{enforced}").status_code == 200
    sign_in_through_gate(client, MEMBER, two_factor="false")
    assert client.get(f"/api/workspaces/{enforced}").status_code == 403


def test_an_outsider_still_gets_the_not_found(client: TestClient, enforced: str) -> None:
    sign_in(client, OUTSIDER)
    assert client.get(f"/api/workspaces/{enforced}").status_code == 404


def test_the_workspace_list_flags_a_blocked_workspace(client: TestClient, enforced: str) -> None:
    sign_in(client, MEMBER)
    listed = {row["id"]: row for row in client.get("/api/workspaces").json()["workspaces"]}
    assert listed[enforced]["auth_policy_blocked"] is True

    sign_in(client, MEMBER, two_factor=True)
    listed = {row["id"]: row for row in client.get("/api/workspaces").json()["workspaces"]}
    assert listed[enforced]["auth_policy_blocked"] is False


def test_a_delegated_credential_issued_under_the_policy_is_not_held_to_the_session_claim(
    repositories: Any, enforced: str
) -> None:
    from app.common.api.dependencies.authz import ISSUED_AT_CLAIM, blocked_by_auth_policy

    blocked = partial(blocked_by_auth_policy, repositories, enforced)
    fresh = int(time.time()) + 60
    assert blocked({"sub": MEMBER}) is True
    assert blocked({"sub": MEMBER, "scopes": ["issues:read"], "iat": fresh}) is False
    assert blocked({"sub": MEMBER, "actor": "api_key", ISSUED_AT_CLAIM: fresh}) is False


def test_a_delegated_credential_issued_before_the_policy_is_refused(repositories: Any, enforced: str) -> None:
    from app.common.api.dependencies.authz import ISSUED_AT_CLAIM, auth_policy_refusal

    stale = int(time.time()) - 3600
    for claims in (
        {"sub": MEMBER, "scopes": ["issues:read"], "iat": stale},
        {"sub": MEMBER, "actor": "api_key", ISSUED_AT_CLAIM: stale},
        {"sub": MEMBER, "actor": "api_key"},
    ):
        refusal = auth_policy_refusal(repositories, enforced, claims, role="member")
        assert refusal is not None
        assert refusal.detail()["error_code"] == "AUTH_POLICY_REQUIRED"


def test_the_session_claim_follows_the_totp_factor() -> None:
    from app.domains.identity.identity_hooks import StanduplessIdentityHooks

    factors = {"active": SimpleNamespace(is_active=True), "pending": SimpleNamespace(is_active=False)}
    store = SimpleNamespace(get=factors.get)
    users = cast(Any, object())
    hooks = StanduplessIdentityHooks(users=users, totp_factors=store)

    assert hooks.claims_for({"id": "active"})["two_factor"] is True
    assert hooks.claims_for({"id": "pending"})["two_factor"] is False
    assert hooks.claims_for({"id": "none"})["two_factor"] is False
    assert StanduplessIdentityHooks(users=users).claims_for({"id": "active"})["two_factor"] is False


def test_the_session_claim_counts_a_passkey_second_factor() -> None:
    from app.domains.identity.identity_hooks import StanduplessIdentityHooks

    passkeys = {"holder": [SimpleNamespace(credential_id="c1")]}
    passkey_store = SimpleNamespace(list_for_user=lambda user_id: passkeys.get(user_id, []))
    totp_store = SimpleNamespace(get=lambda user_id: None)
    users = cast(Any, object())
    hooks = StanduplessIdentityHooks(users=users, totp_factors=totp_store, passkeys=passkey_store)

    assert hooks.claims_for({"id": "holder"})["two_factor"] is True
    assert hooks.claims_for({"id": "none"})["two_factor"] is False
    assert hooks.has_two_factor("") is False
    without = StanduplessIdentityHooks(users=users, totp_factors=totp_store)
    assert without.claims_for({"id": "holder"})["two_factor"] is False


@pytest.mark.parametrize(
    ("enabled", "second_factor", "totp", "expected"),
    [
        (True, True, True, True),
        (True, False, True, False),
        (False, True, True, False),
        (True, True, False, False),
    ],
)
def test_a_passkey_counts_only_when_it_answers_the_mfa_challenge(
    enabled: bool, second_factor: bool, totp: bool, expected: bool
) -> None:
    from app.domains.identity.package_glue import passkey_second_factor

    settings = SimpleNamespace(passkeys_enabled=enabled, passkeys_second_factor=second_factor, totp_enabled=totp)
    assert passkey_second_factor(settings) is expected


@pytest.mark.parametrize(
    ("amr", "admitted"),
    [
        (["pwd", "swk", "mfa"], True),
        (["oauth", "github", "swk", "mfa"], True),
        (["pwd", "otp", "mfa"], True),
        (["oauth", "google", "recovery", "mfa"], True),
        (["oauth", "google", "mfa"], False),
        (["pwd", "mfa"], False),
        (["swk", "pin"], False),
        (["pwd"], False),
    ],
)
def test_a_second_factor_in_the_session_amr_meets_the_policy(
    client: TestClient, enforced: str, amr: list[str], admitted: bool
) -> None:
    sign_in(client, MEMBER, amr=amr)
    assert (client.get(f"/api/workspaces/{enforced}").status_code == 200) is admitted


def test_an_admin_who_answered_with_a_passkey_turns_the_policy_on(client: TestClient, workspace: str) -> None:
    sign_in(client, ADMIN, amr=["pwd", "swk", "mfa"])
    response = client.put(POLICY, json={"require_two_factor": True})
    assert response.status_code == 200
    assert response.json()["require_two_factor"] is True


def test_mfa_alone_is_not_a_second_factor() -> None:
    from app.common.api.dependencies.authz import has_two_factor

    assert has_two_factor({"sub": MEMBER, "amr": ["oauth", "google", "mfa"]}) is False
    assert has_two_factor({"sub": MEMBER, "amr": ["oauth", "google", "otp", "mfa"]}) is True
    assert has_two_factor({"sub": MEMBER, "amr": ["oauth", "google", "mfa"], "two_factor": True}) is True


@pytest.mark.parametrize(
    ("amr", "stepped_up"),
    [
        (["pwd", "otp", "mfa"], True),
        (["pwd", "recovery", "mfa"], True),
        (["pwd", "swk", "mfa"], True),
        (["oauth", "google", "mfa"], False),
        (["pwd", "mfa"], False),
        (["pwd"], False),
    ],
)
def test_a_step_up_needs_a_real_second_factor(amr: list[str], stepped_up: bool) -> None:
    import time

    from app.common.api.dependencies.authz import is_stepped_up

    assert is_stepped_up(amr, int(time.time())) is stepped_up


def test_a_hardware_key_is_a_second_factor() -> None:
    from app.common.api.dependencies.authz import has_two_factor, is_stepped_up

    now = time.time()
    assert is_stepped_up(["pwd", "hwk", "mfa"], int(now), now=now) is True
    assert has_two_factor({"sub": MEMBER, "amr": ["pwd", "hwk", "mfa"]}) is True


def test_a_step_up_expires_after_the_window() -> None:
    from app.common.api.dependencies.authz import STEP_UP_WINDOW_SECONDS, is_stepped_up

    now = 1_800_000_000.0
    assert is_stepped_up(["pwd", "otp"], int(now) - STEP_UP_WINDOW_SECONDS, now=now) is True
    assert is_stepped_up(["pwd", "otp"], int(now) - STEP_UP_WINDOW_SECONDS - 1, now=now) is False
    assert is_stepped_up(["pwd", "otp"], 0, now=now) is False


@pytest.mark.parametrize(
    ("claims", "auth_time"),
    [
        ({"auth_time": True}, 0),
        ({"auth_time": "1800000000"}, 1_800_000_000),
        ({"auth_time": 1_800_000_000.5}, 1_800_000_000),
        ({"auth_time": "soon"}, 0),
        ({}, 0),
        (None, 0),
    ],
)
def test_the_sign_in_time_reads_only_numbers(claims: Any, auth_time: int) -> None:
    from app.common.api.dependencies.authz import auth_time_of

    assert auth_time_of(claims) == auth_time


def test_the_step_up_helpers_stay_importable_from_authz() -> None:
    from webbpulse import identity

    from app.common.api.dependencies import authz

    assert authz.SECOND_FACTOR_METHODS is identity.SECOND_FACTOR_METHODS
    assert authz.amr_of({"amr": "[pwd otp]"}) == ("pwd", "otp")


def _subject(amr: tuple[str, ...] = ()) -> Any:
    from webbpulse.identity import AuthorizationSubject

    return AuthorizationSubject(user_id=MEMBER, amr=amr)


def test_mcp_consent_leaves_out_a_workspace_the_person_cannot_meet(repositories: Any, enforced: str) -> None:
    from app.domains.identity.oauth_server_glue import resolve_tenants

    other = "01JB00000000000000000000W2"
    make_workspace(repositories, other, "other", MEMBER)

    without = {choice.id for choice in resolve_tenants(_subject(("pwd",)), has_two_factor=lambda user_id: False)}
    assert without == {other}

    with_factor = {choice.id for choice in resolve_tenants(_subject(("pwd",)), has_two_factor=lambda user_id: True)}
    assert with_factor == {enforced, other}

    answered = {choice.id for choice in resolve_tenants(_subject(("pwd", "swk", "mfa")))}
    assert answered == {enforced, other}

    oauth_only = {choice.id for choice in resolve_tenants(_subject(("oauth", "google", "mfa")))}
    assert oauth_only == {other}


GOOGLE_AMR = ["oauth", "google"]


@pytest.fixture
def google_only(repositories: Any, workspace: str) -> str:
    """The workspace limited to signing in with Google."""
    repositories.memberships.set_auth_policy(
        workspace, require_two_factor=False, allowed_methods=["google"], updated_by=OWNER
    )
    return workspace


@pytest.mark.parametrize(
    ("amr", "method"),
    [
        (["pwd"], "password"),
        (["pwd", "otp", "mfa"], "password"),
        (["pwd", "swk", "mfa"], "password"),
        (["oauth", "google"], "google"),
        (["oauth", "github", "otp", "mfa"], "github"),
        (["oauth", "apple"], "apple"),
        (["oauth", "apple", "otp", "mfa"], "apple"),
        ('["oauth","apple"]', "apple"),
        ("[oauth apple]", "apple"),
        (["swk", "pin"], "passkey"),
        (["swk", "otp", "mfa"], "passkey"),
        ('["oauth","google"]', "google"),
        ("[swk, pin]", "passkey"),
        ("pwd otp mfa", "password"),
        (["oauth", "gitlab"], None),
        (["device"], None),
        ([], None),
        (None, None),
    ],
)
def test_the_sign_in_method_is_the_first_factor(amr: Any, method: Any) -> None:
    from app.common.api.dependencies.authz import sign_in_method_of

    assert sign_in_method_of({"sub": MEMBER, "amr": amr}) == method


def test_the_policy_allows_every_method_by_default(client: TestClient, workspace: str) -> None:
    sign_in(client, ADMIN, amr=["pwd"])
    body = client.get(POLICY).json()
    assert body["allowed_methods"] == ALL_METHODS
    assert body["current_method"] == "password"


def test_an_admin_limits_the_methods_keeping_their_own(client: TestClient, workspace: str, repositories: Any) -> None:
    sign_in(client, ADMIN, amr=GOOGLE_AMR)
    response = client.put(POLICY, json={"allowed_methods": ["passkey", "google"]})
    assert response.status_code == 200
    assert response.json()["allowed_methods"] == ["google", "passkey"]
    assert response.json()["current_method"] == "google"
    assert response.json()["require_two_factor"] is False
    assert repositories.memberships.get_auth_policy(workspace).allowed_methods == ["google", "passkey"]


def test_excluding_your_own_method_is_refused(client: TestClient, workspace: str) -> None:
    sign_in(client, ADMIN, amr=["pwd", "otp", "mfa"], two_factor=True)
    response = client.put(POLICY, json={"allowed_methods": ["google", "github"]})
    assert response.status_code == 409
    assert response.json()["error_code"] == "SIGN_IN_METHOD_REQUIRED"


def test_an_empty_or_unknown_method_list_is_rejected(client: TestClient, workspace: str) -> None:
    sign_in(client, ADMIN, amr=["pwd"])
    assert client.put(POLICY, json={"allowed_methods": []}).status_code == 422
    assert client.put(POLICY, json={"allowed_methods": ["sms"]}).status_code == 422


def test_limiting_the_methods_needs_the_business_plan(client: TestClient, repositories: Any) -> None:
    make_workspace(repositories, WORKSPACE, "acme", OWNER)
    sign_in(client, OWNER, amr=GOOGLE_AMR)
    response = client.put(POLICY, json={"allowed_methods": ["google"]})
    assert response.status_code == 403
    assert response.json()["error_code"] == "PLAN_FEATURE_UNAVAILABLE"


def test_allowing_every_method_again_needs_no_plan(client: TestClient, google_only: str, repositories: Any) -> None:
    repositories.workspaces.set_billing(google_only, plan="free")
    sign_in(client, OWNER, amr=GOOGLE_AMR)
    response = client.put(POLICY, json={"require_two_factor": False, "allowed_methods": ALL_METHODS})
    assert response.status_code == 200
    assert response.json()["allowed_methods"] == ALL_METHODS


def test_saving_two_factor_alone_keeps_the_methods(client: TestClient, google_only: str, repositories: Any) -> None:
    sign_in(client, ADMIN, amr=["oauth", "google", "otp", "mfa"], two_factor=True)
    response = client.put(POLICY, json={"require_two_factor": True})
    assert response.status_code == 200
    assert response.json()["allowed_methods"] == ["google"]
    assert repositories.memberships.get_auth_policy(google_only).require_two_factor is True


@pytest.mark.parametrize("amr", [["pwd"], ["pwd", "otp", "mfa"], ["swk", "pin"], ["oauth", "github"], []])
def test_a_session_signed_in_another_way_is_refused(client: TestClient, google_only: str, amr: Any) -> None:
    sign_in(client, MEMBER, amr=amr, two_factor=True)
    response = client.get(f"/api/workspaces/{google_only}")
    assert response.status_code == 403
    body = response.json()
    assert body["error_code"] == "AUTH_POLICY_REQUIRED"


def test_a_session_signed_in_an_allowed_way_is_admitted(client: TestClient, google_only: str) -> None:
    sign_in(client, MEMBER, amr=GOOGLE_AMR)
    assert client.get(f"/api/workspaces/{google_only}").status_code == 200
    sign_in_through_gate(client, MEMBER, amr=GOOGLE_AMR)
    assert client.get(f"/api/workspaces/{google_only}").status_code == 200


def test_the_method_refusal_names_the_allowed_methods(repositories: Any, google_only: str) -> None:
    from app.common.api.dependencies.authz import auth_policy_refusal

    refusal = auth_policy_refusal(repositories, google_only, {"sub": MEMBER, "amr": ["pwd"]})
    assert refusal is not None
    detail = refusal.detail()
    assert detail["reason"] == "sign_in_method"
    assert detail["allowed_methods"] == ["google"]
    assert "Google" in detail["message"]


def test_the_method_is_checked_before_the_second_factor(repositories: Any, workspace: str) -> None:
    from app.common.api.dependencies.authz import auth_policy_refusal

    repositories.memberships.set_auth_policy(
        workspace, require_two_factor=True, allowed_methods=["google"], updated_by=OWNER
    )
    by_password = auth_policy_refusal(repositories, workspace, {"sub": MEMBER, "amr": ["pwd"]})
    assert by_password is not None and by_password.reason == "sign_in_method"
    by_google = auth_policy_refusal(repositories, workspace, {"sub": MEMBER, "amr": GOOGLE_AMR})
    assert by_google is not None and by_google.reason == "two_factor"
    assert auth_policy_refusal(repositories, workspace, {"sub": MEMBER, "amr": GOOGLE_AMR, "two_factor": True}) is None


def test_the_workspace_list_says_why_a_workspace_is_blocked(client: TestClient, google_only: str) -> None:
    sign_in(client, MEMBER, amr=["pwd"])
    listed = {row["id"]: row for row in client.get("/api/workspaces").json()["workspaces"]}
    assert listed[google_only]["auth_policy_blocked"] is True
    assert listed[google_only]["auth_policy_reason"] == "sign_in_method"
    assert listed[google_only]["auth_policy_allowed_methods"] == ["google"]

    sign_in(client, MEMBER, amr=GOOGLE_AMR)
    listed = {row["id"]: row for row in client.get("/api/workspaces").json()["workspaces"]}
    assert listed[google_only]["auth_policy_blocked"] is False
    assert listed[google_only]["auth_policy_reason"] is None


def test_a_delegated_credential_is_held_to_the_methods_only_when_issued_before(
    repositories: Any, google_only: str
) -> None:
    from app.common.api.dependencies.authz import ISSUED_AT_CLAIM, blocked_by_auth_policy

    blocked = partial(blocked_by_auth_policy, repositories, google_only)
    fresh, stale = int(time.time()) + 60, int(time.time()) - 3600
    assert blocked({"sub": MEMBER, "amr": ["pwd"]}) is True
    assert blocked({"sub": MEMBER, "scopes": ["issues:read"], "iat": fresh}) is False
    assert blocked({"sub": MEMBER, "actor": "api_key", ISSUED_AT_CLAIM: fresh}) is False
    assert blocked({"sub": MEMBER, "scopes": ["issues:read"], "iat": stale}) is True


def test_changing_the_methods_is_audited_apart_from_two_factor(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    sign_in(client, ADMIN, amr=["oauth", "google", "otp", "mfa"], two_factor=True)
    response = client.put(POLICY, json={"require_two_factor": True, "allowed_methods": ["passkey", "google"]})
    assert response.status_code == 200

    rows = repositories.audit.list_events(workspace, AuditQuery(action="auth_policy.updated")).events
    changes = {row.target.label: (row.before, row.after) for row in rows}
    assert changes == {
        "Require two-factor authentication": ({"require_two_factor": False}, {"require_two_factor": True}),
        "Allowed sign-in methods": (
            {"allowed_methods": ALL_METHODS},
            {"allowed_methods": ["google", "passkey"]},
        ),
    }
    assert all(row.actor.id == ADMIN for row in rows)


def test_saving_the_same_methods_records_nothing(client: TestClient, google_only: str, repositories: Any) -> None:
    sign_in(client, ADMIN, amr=GOOGLE_AMR)
    assert client.put(POLICY, json={"allowed_methods": ["google"]}).status_code == 200
    rows = repositories.audit.list_events(google_only, AuditQuery(action="auth_policy.updated")).events
    assert rows == []


def test_mcp_consent_leaves_out_a_workspace_limiting_the_sign_in_method(repositories: Any, google_only: str) -> None:
    from app.domains.identity.oauth_server_glue import resolve_tenants

    assert google_only not in {choice.id for choice in resolve_tenants(_subject(("pwd",)))}
    assert google_only not in {choice.id for choice in resolve_tenants(_subject())}
    assert google_only in {choice.id for choice in resolve_tenants(_subject(("oauth", "google")))}


def _store_legacy_policy(repositories: Any, workspace: str, allowed_methods: list[str]) -> None:
    """Put a policy row exactly as the version before Apple wrote it."""
    repositories.memberships._repository.put(
        {
            "workspace_id": workspace,
            "member_key": "policy#auth",
            "require_two_factor": False,
            "allowed_methods": allowed_methods,
            "require_sso": False,
            "updated_at": "2026-10-01T00:00:00Z",
            "updated_by": OWNER,
            "enforced_since": None,
        }
    )


def _stored_policy(repositories: Any, workspace: str) -> dict[str, Any]:
    """The policy row as it sits in the table."""
    item = repositories.memberships._repository.get({"workspace_id": workspace, "member_key": "policy#auth"})
    assert item is not None
    return dict(item)


def _read_by_the_previous_version(item: dict[str, Any]) -> list[str]:
    """The methods a function still running the version before Apple reads from a row."""

    class PreviousAuthPolicy(BaseModel):
        """The stored policy as that version declared it."""

        allowed_methods: list[Literal["password", "google", "github", "passkey"]]

    return list(PreviousAuthPolicy.model_validate(item).allowed_methods)


def _status(client: TestClient, workspace: str, amr: list[str]) -> int:
    """What a member signed in this way gets from the workspace."""
    sign_in(client, MEMBER, amr=amr)
    return client.get(f"/api/workspaces/{workspace}").status_code


def test_an_apple_sign_in_is_recorded_as_apple(monkeypatch: pytest.MonkeyPatch) -> None:
    """The identity package's own OAuth login, not a claim written by hand, reads back as Apple."""
    from webbpulse.identity.flows import IdentityFlows

    from app.common.api.dependencies.authz import sign_in_method_of

    issued: dict[str, Any] = {}
    flows = IdentityFlows.__new__(IdentityFlows)
    monkeypatch.setattr(flows, "_hooks", SimpleNamespace(may_authenticate=lambda user: None), raising=False)
    monkeypatch.setattr(flows, "_challenge_for", lambda user, amr: None)
    monkeypatch.setattr(flows, "_issue", lambda user, **kwargs: issued.update(kwargs))
    flows.issue_for_oauth({"id": MEMBER}, provider="apple")
    assert sign_in_method_of({"sub": MEMBER, "amr": issued["amr"]}) == "apple"


def test_a_workspace_limited_to_apple_admits_only_apple(client: TestClient, workspace: str, repositories: Any) -> None:
    sign_in(client, ADMIN, amr=APPLE_AMR)
    response = client.put(POLICY, json={"allowed_methods": ["apple"]})
    assert response.status_code == 200
    assert response.json()["allowed_methods"] == ["apple"]
    assert response.json()["current_method"] == "apple"
    assert _status(client, workspace, APPLE_AMR) == 200
    for amr in (["pwd"], GOOGLE_AMR, ["swk", "pin"], []):
        assert _status(client, workspace, amr) == 403
    assert _read_by_the_previous_version(_stored_policy(repositories, workspace)) == []


def test_a_restricted_workspace_allows_apple_only_when_listed(client: TestClient, google_only: str) -> None:
    assert _status(client, google_only, APPLE_AMR) == 403
    sign_in(client, ADMIN, amr=GOOGLE_AMR)
    assert client.put(POLICY, json={"allowed_methods": ["google", "apple"]}).status_code == 200
    assert _status(client, google_only, APPLE_AMR) == 200
    assert _status(client, google_only, ["pwd"]) == 403


@pytest.mark.parametrize("amr", [["pwd"], GOOGLE_AMR, ["oauth", "github"], ["swk", "pin"], APPLE_AMR, ["device"], []])
def test_a_legacy_policy_naming_every_former_method_still_admits_everyone(
    client: TestClient, workspace: str, repositories: Any, amr: list[str]
) -> None:
    _store_legacy_policy(repositories, workspace, ALL_BUT_APPLE)
    assert _status(client, workspace, amr) == 200


def test_a_legacy_limited_policy_keeps_refusing_apple(client: TestClient, workspace: str, repositories: Any) -> None:
    _store_legacy_policy(repositories, workspace, ["google", "passkey"])
    assert _status(client, workspace, GOOGLE_AMR) == 200
    for amr in (APPLE_AMR, ["pwd"], []):
        assert _status(client, workspace, amr) == 403


def test_deliberately_leaving_out_only_apple_refuses_apple(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    _store_legacy_policy(repositories, workspace, ALL_BUT_APPLE)
    sign_in(client, ADMIN, amr=GOOGLE_AMR)
    assert client.get(POLICY).json()["allowed_methods"] == ALL_METHODS
    response = client.put(POLICY, json={"allowed_methods": ALL_BUT_APPLE})
    assert response.status_code == 200
    assert response.json()["allowed_methods"] == ALL_BUT_APPLE
    assert client.get(POLICY).json()["allowed_methods"] == ALL_BUT_APPLE

    for amr in (["pwd"], GOOGLE_AMR, ["oauth", "github"], ["swk", "pin"]):
        assert _status(client, workspace, amr) == 200
    for amr in (APPLE_AMR, ["device"], []):
        assert _status(client, workspace, amr) == 403
    assert repositories.memberships.get_auth_policy(workspace).enforced_since is not None


def test_changing_another_setting_keeps_what_the_policy_says_about_apple(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    sign_in(client, ADMIN, amr=["oauth", "google", "otp", "mfa"], two_factor=True)
    _store_legacy_policy(repositories, workspace, ALL_BUT_APPLE)
    assert client.put(POLICY, json={"require_two_factor": True}).json()["allowed_methods"] == ALL_METHODS
    assert client.put(POLICY, json={"allowed_methods": ALL_BUT_APPLE}).status_code == 200
    assert client.put(POLICY, json={"require_two_factor": False}).json()["allowed_methods"] == ALL_BUT_APPLE


def test_resaving_a_legacy_open_policy_is_not_a_tightening(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    _store_legacy_policy(repositories, workspace, ALL_BUT_APPLE)
    before = repositories.memberships.get_auth_policy(workspace).delegated_cutoff()
    sign_in(client, ADMIN, amr=["pwd"])
    assert client.put(POLICY, json={"allowed_methods": ALL_METHODS}).status_code == 200
    assert repositories.memberships.get_auth_policy(workspace).enforced_since == before
    rows = repositories.audit.list_events(workspace, AuditQuery(action="auth_policy.updated")).events
    assert rows == []


def test_leaving_apple_out_needs_another_sign_in_and_the_business_plan(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    sign_in(client, ADMIN, amr=APPLE_AMR)
    assert client.put(POLICY, json={"allowed_methods": ALL_BUT_APPLE}).status_code == 409
    repositories.workspaces.set_billing(workspace, plan="free")
    sign_in(client, ADMIN, amr=GOOGLE_AMR)
    assert client.put(POLICY, json={"allowed_methods": ALL_BUT_APPLE}).status_code == 403


@pytest.mark.parametrize(
    ("allowed_methods", "previously_read"),
    [(ALL_METHODS, ALL_BUT_APPLE), (ALL_BUT_APPLE, ALL_BUT_APPLE), (["google", "apple"], ["google"])],
)
def test_the_previous_version_can_still_read_a_new_policy(
    client: TestClient, workspace: str, repositories: Any, allowed_methods: list[str], previously_read: list[str]
) -> None:
    """Functions deploy one at a time, so the version before Apple must not fail on a new row."""
    sign_in(client, ADMIN, amr=GOOGLE_AMR)
    assert client.put(POLICY, json={"allowed_methods": allowed_methods}).status_code == 200
    assert _read_by_the_previous_version(_stored_policy(repositories, workspace)) == previously_read


def test_the_refusal_names_apple(repositories: Any, workspace: str) -> None:
    from app.common.api.dependencies.authz import auth_policy_refusal

    repositories.memberships.set_auth_policy(
        workspace, require_two_factor=False, allowed_methods=["google", "apple"], updated_by=OWNER
    )
    refusal = auth_policy_refusal(repositories, workspace, {"sub": MEMBER, "amr": ["pwd"]})
    assert refusal is not None
    assert "Google or Apple" in refusal.detail()["message"]
