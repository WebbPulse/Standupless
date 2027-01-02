"""Signed-in and credentialed callers count on plan-tier limits by token, person and workspace (SUP-12).

The single stage throttle and a per-principal class were the only limits, so one busy
workspace spent the same allowance as everybody else. These tests hold that the
resolver names only verified identities, that a workspace aggregate is spent only by
its own members and credentials, and that the aggregate scales with the plan.

The limiter counts in clock-aligned minutes, so every request through the middleware
reads a `FrozenClock` pinned mid-minute: a test that ran across a real minute boundary
would see its counters reset and serve a request it expects refused (STUP-1077).
"""

from __future__ import annotations

import functools
import time
from dataclasses import dataclass
from typing import Any, Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.requests import Request
from webbpulse.ratelimit import Quota, ScopeLimits
from webbpulse.testing import make_request_context_headers

from app.common import billing, plan_limits
from app.common.api.middleware import rate_limit_tiers, rate_limiter
from app.common.core.config import settings
from app.common.db.dynamo.workspaces import Plan, Workspace
from tests.domains.helpers import GUEST, MEMBER, OUTSIDER, OWNER, add_member, make_team, make_workspace, unexpired_exp

WORKSPACE = "01JB00000000000000000000WS"

OTHER_WORKSPACE = "01JB00000000000000000000W2"

TEAM = "01JB000000000000000000PRJ1"

CALLER_IP = "198.51.100.41"

MINUTE_START = 1_800_000_000.0

PINNED_NOW = MINUTE_START + 30.0


@dataclass
class FrozenClock:
    """An epoch clock that moves only when a test moves it.

    Attributes:
        now: The epoch seconds every call answers.
    """

    now: float = PINNED_NOW

    def __call__(self) -> float:
        """The pinned epoch time.

        Returns:
            The current value of `now`.
        """
        return self.now

    def advance(self, seconds: float) -> None:
        """Move the clock forward.

        Args:
            seconds: How far to move it.
        """
        self.now += seconds


def _headers(sub: str | None = None, bearer: str | None = None) -> dict[str, str]:
    """Request context headers for a caller, signed in when `sub` is set.

    Args:
        sub: The signed-in caller's user id, or `None` for an anonymous caller.
        bearer: A bearer credential to present, if any.

    Returns:
        The headers, with unexpired authorizer claims when `sub` is set.
    """
    extra = {"authorizer": {"jwt": {"claims": {"sub": sub, "exp": unexpired_exp()}}}} if sub else None
    headers = make_request_context_headers(CALLER_IP, extra=extra)
    if bearer:
        headers["authorization"] = f"Bearer {bearer}"
    return headers


def _expired_headers(sub: str) -> dict[str, str]:
    """Request context headers carrying authorizer claims for `sub` that expired a minute ago.

    Args:
        sub: The user id the expired claims name.

    Returns:
        The headers, with an `exp` in the past.
    """
    claims = {"sub": sub, "exp": str(int(time.time()) - 60)}
    return make_request_context_headers(CALLER_IP, extra={"authorizer": {"jwt": {"claims": claims}}})


def _key(repositories: Any, tenant_id: str = WORKSPACE, user_id: str = MEMBER) -> str:
    """A key minted in `tenant_id` by `user_id`."""
    from webbpulse.identity.api_keys import mint

    from app.common.db.dynamo.api_keys import API_KEY_SCOPES

    return mint(
        user_id=user_id,
        tenant_id=tenant_id,
        scopes=API_KEY_SCOPES,
        name="A key",
        store=repositories.api_keys,
        created_by=user_id,
    ).plaintext


@pytest.fixture
def workspace(repositories: Any) -> Any:
    """A free workspace with a member and a guest, and a business one the outsider owns."""
    rate_limit_tiers.reset_caches()
    make_workspace(repositories, WORKSPACE, "acme", OWNER)
    add_member(repositories, WORKSPACE, MEMBER, "member")
    add_member(repositories, WORKSPACE, GUEST, "guest")
    make_team(repositories, WORKSPACE, TEAM, "ABC")
    repositories.workspaces.create(Workspace(id=OTHER_WORKSPACE, name="Big", slug="big", plan=Plan.BUSINESS.value))
    add_member(repositories, OTHER_WORKSPACE, OUTSIDER, "owner")
    yield repositories
    rate_limit_tiers.reset_caches()


def _resolve(repositories: Any, path: str, headers: dict[str, str]) -> Any:
    """Run the resolver over one request against an app bound to `repositories`."""
    from app.common.api.dependencies.repositories import bind_repositories

    app = FastAPI()
    bind_repositories(app, repositories)
    raw = [(name.lower().encode(), value.encode()) for name, value in headers.items()]
    request = Request({"type": "http", "method": "GET", "path": path, "headers": raw, "query_string": b"", "app": app})
    return rate_limit_tiers._resolve_subject(request)


def _aggregate(plan: Any) -> int:
    """A plan's workspace aggregate per minute."""
    assert plan.tenant is not None and plan.tenant.read is not None
    return int(plan.tenant.read.per_minute)


def test_every_plan_has_the_same_per_person_and_per_credential_allowance(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only the workspace aggregate differs by plan, and it grows with the seat ceiling."""
    from app.common.core.config import settings

    monkeypatch.setattr(settings, "BILLING_ENABLED", True)
    limits = rate_limit_tiers.plan_limits()
    assert set(limits) >= set(Plan)
    assert {plan.user for plan in limits.values()} == {rate_limit_tiers.USER_LIMITS}
    assert {plan.token for plan in limits.values()} == {rate_limit_tiers.TOKEN_LIMITS}
    aggregates = [_aggregate(limits[plan]) for plan in (Plan.FREE, Plan.STANDARD, Plan.BUSINESS)]
    assert aggregates == sorted(aggregates)
    assert len(set(aggregates)) == 3


def test_free_gets_the_standard_aggregate_while_billing_is_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """Nobody can upgrade yet, so the free plan is not held to its launch aggregate."""
    from app.common.core.config import settings

    monkeypatch.setattr(settings, "BILLING_ENABLED", False)
    tenant = rate_limit_tiers.plan_limits()[Plan.FREE].tenant
    assert tenant is not None and tenant.read is not None
    assert tenant.read.per_minute == rate_limit_tiers.PREVIEW_FREE_TENANT_PER_MINUTE


def test_a_member_counts_against_themselves_and_the_workspace(workspace: Any) -> None:
    """A session in its own workspace names the person, the workspace and its plan."""
    subject = _resolve(workspace, f"/api/workspaces/{WORKSPACE}/teams", _headers(sub=MEMBER))
    assert (subject.user, subject.tenant, subject.token, subject.plan) == (MEMBER, WORKSPACE, None, Plan.FREE)


def test_a_guest_counts_against_the_workspace_too(workspace: Any) -> None:
    """Guests hold a workspace role, so their traffic is the workspace's."""
    assert _resolve(workspace, f"/api/workspaces/{WORKSPACE}/issues", _headers(sub=GUEST)).tenant == WORKSPACE


def test_a_non_member_cannot_spend_another_workspace_aggregate(workspace: Any) -> None:
    """Naming a workspace in the path is not membership, so only the person's own day is counted."""
    subject = _resolve(workspace, f"/api/workspaces/{WORKSPACE}/teams", _headers(sub=OUTSIDER))
    assert (subject.user, subject.tenant, subject.plan) == (
        OUTSIDER,
        f"person:{OUTSIDER}",
        rate_limit_tiers.PERSONAL_LIMITS,
    )


def test_the_plan_comes_from_the_workspace(workspace: Any) -> None:
    """A business workspace's member is counted on the business plan."""
    subject = _resolve(workspace, f"/api/workspaces/{OTHER_WORKSPACE}/teams", _headers(sub=OUTSIDER))
    assert (subject.tenant, subject.plan) == (OTHER_WORKSPACE, Plan.BUSINESS)


def test_a_route_outside_any_workspace_counts_the_person_alone(workspace: Any) -> None:
    """Listing workspaces names no workspace, so it counts on the person's own day."""
    subject = _resolve(workspace, "/api/workspaces", _headers(sub=MEMBER))
    assert (subject.user, subject.tenant) == (MEMBER, f"person:{MEMBER}")


def test_an_api_key_counts_against_its_own_workspace_whatever_the_path(workspace: Any) -> None:
    """A key is bound to the workspace it was minted in, and never to its creator's allowance."""
    secret = _key(workspace)
    subject = _resolve(workspace, f"/api/workspaces/{OTHER_WORKSPACE}/teams", _headers(bearer=secret))
    assert subject.tenant == WORKSPACE
    assert subject.user is None
    assert subject.token is not None and subject.token.startswith("key:")
    assert secret not in subject.token


def test_an_unverified_key_or_token_stays_on_the_ip(workspace: Any) -> None:
    """A forged credential would otherwise be a fresh bucket per guess."""
    forged = "wpk_" + "b" * 43
    assert _resolve(workspace, f"/api/workspaces/{WORKSPACE}/teams", _headers(bearer=forged)) is None
    assert _resolve(workspace, "/api/mcp", _headers(bearer="eyJ.not.verified")) is None
    assert _resolve(workspace, f"/api/workspaces/{WORKSPACE}/teams", _headers()) is None


@pytest.fixture
def clock() -> FrozenClock:
    """A clock pinned to the middle of a minute, so no test straddles a window."""
    return FrozenClock()


@pytest.fixture
def client(workspace: Any, clock: FrozenClock, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """Every domain with the limiter on its own counters, read from `clock`.

    The person allowance is two reads and the workspace aggregate three requests a minute.
    The rate-limit table, the built middleware and the tier caches are all fresh per test.
    """
    from webbpulse.dynamodb import table_name
    from webbpulse.ratelimit import RATE_LIMIT_TABLE

    from app.common.api.dependencies.repositories import bind_repositories
    from app.common.composition.domains import DOMAINS
    from app.common.composition.wiring import build_domain_app
    from app.common.db.dynamo.client import get_client
    from app.common.db.dynamo.tables import RATE_LIMITS

    get_client().create_table(**RATE_LIMITS.create_table_request(table_name(RATE_LIMIT_TABLE)))
    monkeypatch.setattr(rate_limiter, "rate_limiting_enabled", lambda: True)
    monkeypatch.setattr(
        rate_limit_tiers, "USER_LIMITS", ScopeLimits(read=Quota(per_minute=2), write=Quota(per_minute=2))
    )
    monkeypatch.setattr(rate_limit_tiers, "PREVIEW_FREE_TENANT_PER_MINUTE", 3)
    monkeypatch.setattr(
        rate_limiter,
        "build_rate_limit_middleware",
        functools.partial(rate_limiter.build_rate_limit_middleware, clock=clock),
    )
    rate_limiter.reset_rate_limit_middleware()

    app = build_domain_app(list(DOMAINS.values()))
    bind_repositories(app, workspace)
    with TestClient(app) as test_client:
        yield test_client
    rate_limiter.reset_rate_limit_middleware()


def test_a_person_is_refused_past_their_allowance_with_the_policy_named(client: TestClient) -> None:
    """The third read in a minute is a 429 naming the person's read counter."""
    path = f"/api/workspaces/{WORKSPACE}/teams"
    first = client.get(path, headers=_headers(sub=MEMBER))
    assert first.status_code == 200, first.text
    assert '"user-read"' in first.headers["ratelimit-policy"] or '"tenant-all"' in first.headers["ratelimit-policy"]
    assert client.get(path, headers=_headers(sub=MEMBER)).status_code == 200
    refused = client.get(path, headers=_headers(sub=MEMBER))
    assert refused.status_code == 429
    assert '"user-read"' in refused.headers["ratelimit-policy"]
    assert int(refused.headers["retry-after"]) <= 60


def test_members_share_the_workspace_aggregate(client: TestClient) -> None:
    """Once the workspace's aggregate is spent, another member is refused on it."""
    path = f"/api/workspaces/{WORKSPACE}/teams"
    assert client.get(path, headers=_headers(sub=MEMBER)).status_code == 200
    assert client.get(path, headers=_headers(sub=MEMBER)).status_code == 200
    assert client.get(path, headers=_headers(sub=OWNER)).status_code == 200
    refused = client.get(path, headers=_headers(sub=GUEST))
    assert refused.status_code == 429
    assert '"tenant-all"' in refused.headers["ratelimit-policy"]


def test_an_outsider_hammering_a_workspace_leaves_its_aggregate_alone(client: TestClient) -> None:
    """Requests from a non-member count only against the non-member."""
    path = f"/api/workspaces/{WORKSPACE}/teams"
    for _ in range(3):
        client.get(path, headers=_headers(sub=OUTSIDER))
    assert client.get(path, headers=_headers(sub=MEMBER)).status_code == 200


def test_expired_claims_name_no_principal_and_count_against_the_ip(workspace: Any, client: TestClient) -> None:
    """Expired claims resolve to no subject, so they spend the IP's allowance, not the person's."""
    path = f"/api/workspaces/{WORKSPACE}/teams"
    assert _resolve(workspace, path, _expired_headers(MEMBER)) is None
    for _ in range(3):
        refused = client.get(path, headers=_expired_headers(MEMBER))
        assert refused.status_code == 401, refused.text
        assert '"get"' in refused.headers["ratelimit-policy"]
        assert '"user-read"' not in refused.headers["ratelimit-policy"]
    assert client.get(path, headers=_headers(sub=MEMBER)).status_code == 200
    assert client.get(path, headers=_headers(sub=MEMBER)).status_code == 200


def test_a_refusal_holds_to_the_last_instant_of_the_minute(client: TestClient, clock: FrozenClock) -> None:
    """A spent person allowance is still spent a moment before the minute ends."""
    path = f"/api/workspaces/{WORKSPACE}/teams"
    assert client.get(path, headers=_headers(sub=MEMBER)).status_code == 200
    assert client.get(path, headers=_headers(sub=MEMBER)).status_code == 200
    clock.now = MINUTE_START + 59.999
    refused = client.get(path, headers=_headers(sub=MEMBER))
    assert refused.status_code == 429
    assert int(refused.headers["retry-after"]) == 1


def test_the_allowance_returns_in_the_next_minute(client: TestClient, clock: FrozenClock) -> None:
    """Counters are per clock minute, so a new minute serves the person again."""
    path = f"/api/workspaces/{WORKSPACE}/teams"
    for _ in range(2):
        assert client.get(path, headers=_headers(sub=MEMBER)).status_code == 200
    assert client.get(path, headers=_headers(sub=MEMBER)).status_code == 429
    clock.advance(60.0)
    assert client.get(path, headers=_headers(sub=MEMBER)).status_code == 200


@pytest.fixture
def pro_on_sale(monkeypatch: pytest.MonkeyPatch) -> None:
    """Put Pro on sale with a Free month of two requests and an essential month of one."""
    monkeypatch.setattr(settings, "BILLING_ENABLED", True)
    monkeypatch.setattr(settings, "BILLING_PRO_ENABLED", True)
    monkeypatch.setattr(plan_limits, "PRO_ERA_FREE_MONTHLY_REQUESTS", 2)
    monkeypatch.setattr(rate_limit_tiers, "ESSENTIAL_MONTHLY_REQUESTS", 1)


def test_only_free_and_pro_have_a_month_and_only_while_pro_is_on_sale(monkeypatch: pytest.MonkeyPatch) -> None:
    """Nobody is capped before the switch, and the older paid plans never are."""

    def months() -> dict[str, int | None]:
        """The monthly quota of each plan's workspace aggregate."""
        limits = rate_limit_tiers.plan_limits()
        return {plan: limits[plan].tenant.read.per_month for plan in Plan}

    assert set(months().values()) == {None}
    monkeypatch.setattr(settings, "BILLING_ENABLED", True)
    monkeypatch.setattr(settings, "BILLING_PRO_ENABLED", True)
    assert months() == {Plan.FREE: 50_000, Plan.STANDARD: None, Plan.BUSINESS: None, Plan.PRO: 100_000}


def test_the_monthly_quota_can_be_switched_off_with_pro_still_on_sale(
    client: TestClient, clock: FrozenClock, pro_on_sale: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Off, no plan has a month, Free keeps its own limits per minute, and Pro stays on sale."""
    monkeypatch.setattr(settings, "MONTHLY_REQUEST_CAP_ENABLED", False)
    rate_limiter.reset_rate_limit_middleware()
    path = f"/api/workspaces/{WORKSPACE}/teams"
    for _ in range(4):
        assert client.get(path, headers=_headers(sub=MEMBER)).status_code == 200
        clock.advance(60)
    limits = rate_limit_tiers.plan_limits()
    assert {limits[plan].tenant.read.per_month for plan in Plan} == {None}
    free = rate_limit_tiers.allowance_of(None)
    assert (free.limits, free.capped) == (Plan.FREE, False)
    assert billing.pro_available()


def test_pro_pools_its_month_over_the_paid_seats(pro_on_sale: None) -> None:
    """Ten paid seats multiply the month by ten, and a comped Business workspace has none."""
    pro = Workspace(id=WORKSPACE, name="Pro", slug="pro", plan=Plan.PRO.value, billed_seats=10)
    allowance = rate_limit_tiers.allowance_of(pro)
    assert (allowance.limits, allowance.seats, allowance.capped) == (Plan.PRO, 10, True)
    business = Workspace(id=WORKSPACE, name="Big", slug="big", plan=Plan.BUSINESS.value)
    assert not rate_limit_tiers.allowance_of(business).capped


def test_a_spent_month_names_itself_and_says_when_it_ends(
    client: TestClient, clock: FrozenClock, pro_on_sale: None
) -> None:
    """The refusal carries its own code, and another minute does not clear it."""
    path = f"/api/workspaces/{WORKSPACE}/teams"
    for _ in range(2):
        assert client.get(path, headers=_headers(sub=MEMBER)).status_code == 200
    clock.advance(60)
    refused = client.get(path, headers=_headers(sub=OWNER))
    assert refused.status_code == 429
    body = refused.json()
    assert body["error_code"] == rate_limiter.MONTHLY_REQUEST_LIMIT_REACHED
    assert body["message"].startswith("This workspace has used its 2 API requests for this month.")
    assert body["details"]["resource"] == "requests"
    assert body["details"]["limit"] == 2
    assert body["details"]["plan"] == "free"
    assert body["details"]["resets_at"].endswith("-01T00:00:00Z")
    assert int(refused.headers["retry-after"]) > 60


def test_billing_and_exports_answer_after_the_month_is_spent(
    client: TestClient, clock: FrozenClock, pro_on_sale: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An owner can still open billing, on a small month of its own."""
    monkeypatch.setattr(rate_limit_tiers, "ESSENTIAL_MONTHLY_REQUESTS", 2)
    for _ in range(3):
        client.get(f"/api/workspaces/{WORKSPACE}/teams", headers=_headers(sub=MEMBER))
    clock.advance(60)
    assert client.get(f"/api/workspaces/{WORKSPACE}/billing", headers=_headers(sub=OWNER)).status_code != 429
    assert client.get(f"/api/workspaces/{WORKSPACE}/exports", headers=_headers(sub=OWNER)).status_code != 429
    clock.advance(60)
    refused = client.get(f"/api/workspaces/{WORKSPACE}/billing", headers=_headers(sub=OWNER))
    assert refused.status_code == 429
    body = refused.json()
    assert body["message"].startswith("The 2 requests set aside this month for billing, exports and deletion")
    assert body["details"] == {
        "resource": "essential_requests",
        "limit": 2,
        "plan": "free",
        "resets_at": body["details"]["resets_at"],
    }


def test_members_guests_and_keys_cannot_lock_the_owner_out(
    client: TestClient, workspace: Any, clock: FrozenClock, pro_on_sale: None
) -> None:
    """They spend one shared allowance between them, the owner's own key included, and the owner's is untouched."""
    path = f"/api/workspaces/{WORKSPACE}/billing"
    spenders = [
        _headers(sub=MEMBER),
        _headers(sub=GUEST),
        _headers(bearer=_key(workspace)),
        _headers(bearer=_key(workspace, user_id=OWNER)),
    ]
    assert client.get(path, headers=spenders[0]).status_code != 429
    for headers in spenders * 2:
        clock.advance(60)
        assert client.get(path, headers=headers).status_code == 429
    assert client.get(path, headers=_headers(sub=OWNER)).status_code != 429


def test_making_more_keys_does_not_raise_the_essential_total(
    client: TestClient, workspace: Any, clock: FrozenClock, pro_on_sale: None
) -> None:
    """Ten new keys serve one request between them, which is the whole shared allowance."""
    served = 0
    for _ in range(10):
        clock.advance(60)
        response = client.get(
            f"/api/workspaces/{WORKSPACE}/exports", headers=_headers(bearer=_key(workspace, user_id=OWNER))
        )
        served += response.status_code != 429
    assert served == 1


def test_each_admin_has_an_essential_allowance_until_suspended(workspace: Any, pro_on_sale: None) -> None:
    """Two admins count apart, and a suspended one joins the shared allowance."""
    path = f"/api/workspaces/{WORKSPACE}/billing"
    add_member(workspace, WORKSPACE, OUTSIDER, "admin")
    owner = _resolve(workspace, path, _headers(sub=OWNER)).tenant
    admin = _resolve(workspace, path, _headers(sub=OUTSIDER)).tenant
    shared = _resolve(workspace, path, _headers(sub=MEMBER)).tenant
    assert len({owner, admin, shared, WORKSPACE}) == 4
    workspace.memberships.set_suspended(WORKSPACE, OUTSIDER, suspended_by=OWNER)
    rate_limit_tiers.reset_caches()
    assert _resolve(workspace, path, _headers(sub=OUTSIDER)).tenant == shared


@pytest.mark.parametrize(
    ("suffix", "essential"),
    [
        ("", False),
        ("/", False),
        ("/billing", True),
        ("/billing/checkout-session", True),
        ("/exports/01JB", True),
        ("/deletion", True),
        ("/attachments/usage", True),
        ("/attachments", False),
        ("/teams", False),
        ("/billing-notes", False),
    ],
)
def test_essential_routes_are_the_way_out_of_a_spent_month(suffix: str, essential: bool) -> None:
    """Only billing, exports, deletion and the storage reading are essential."""
    assert bool(rate_limit_tiers.ESSENTIAL_ROUTES.match(f"/api/workspaces/{WORKSPACE}{suffix}")) is essential


@pytest.fixture
def personal_day(monkeypatch: pytest.MonkeyPatch) -> None:
    """A daily quota of two requests for each person."""
    monkeypatch.setattr(rate_limit_tiers, "PERSONAL_DAILY_REQUESTS", 2)


def test_a_person_has_a_daily_quota_on_every_plan_whether_or_not_pro_is_on_sale() -> None:
    """The quota is a day rather than a month, and the protected routes have neither."""
    limits = rate_limit_tiers.plan_limits()
    personal = limits[rate_limit_tiers.PERSONAL_LIMITS].tenant
    protected = limits[rate_limit_tiers.PROTECTED_LIMITS].tenant
    assert personal is not None and personal.read is not None
    assert protected is not None and protected.read is not None
    assert (personal.read.per_day, personal.read.per_month) == (20_000, None)
    assert (protected.read.per_minute, protected.read.per_day, protected.read.per_month) == (120, None, None)


def test_a_spent_day_names_itself_and_clears_the_next_day(
    personal_day: None, client: TestClient, clock: FrozenClock
) -> None:
    """Another minute does not clear it, the next UTC day does, and nobody else is refused."""
    for _ in range(2):
        assert client.get("/api/workspaces", headers=_headers(sub=MEMBER)).status_code != 429
    clock.advance(60)
    refused = client.get("/api/workspaces", headers=_headers(sub=MEMBER))
    assert refused.status_code == 429
    body = refused.json()
    assert body["error_code"] == rate_limiter.DAILY_REQUEST_LIMIT_REACHED
    assert body["message"].startswith("You have made 2 requests to your own account today")
    assert body["details"]["resource"] == "personal_requests"
    assert body["details"]["limit"] == 2
    assert body["details"]["resets_at"].endswith("T00:00:00Z")
    assert int(refused.headers["retry-after"]) > 60
    assert client.get("/api/workspaces", headers=_headers(sub=OWNER)).status_code != 429
    clock.advance(86_400)
    assert client.get("/api/workspaces", headers=_headers(sub=MEMBER)).status_code != 429


def test_a_spent_day_leaves_the_account_its_security_and_every_workspace_open(
    personal_day: None, client: TestClient, clock: FrozenClock
) -> None:
    """Only requests outside a workspace are refused, and never the ones a person needs to leave."""
    for _ in range(3):
        last = client.get("/api/workspaces", headers=_headers(sub=MEMBER))
    assert last.status_code == 429
    for path in (
        "/api/users/me",
        "/api/users/me/deletion-plan",
        "/api/users/me/connected-apps",
        "/api/auth/sessions",
        "/api/auth/passkeys",
        "/api/auth/oauth/links",
        f"/api/workspaces/{WORKSPACE}/teams",
    ):
        clock.advance(60)
        assert client.get(path, headers=_headers(sub=MEMBER)).status_code != 429, path
    for path in (
        "/api/auth/logout",
        "/api/auth/logout-all",
        "/api/auth/refresh",
        "/api/auth/password",
        "/api/auth/step-up",
        "/api/auth/totp/disable",
        "/api/users/me/deletion",
    ):
        clock.advance(60)
        assert client.post(path, headers=_headers(sub=MEMBER)).status_code != 429, path


def test_workspace_work_never_spends_the_personal_day(
    personal_day: None, client: TestClient, clock: FrozenClock
) -> None:
    """A member's requests inside their workspace are the workspace's, not the person's."""
    for _ in range(3):
        clock.advance(60)
        assert client.get(f"/api/workspaces/{WORKSPACE}/teams", headers=_headers(sub=MEMBER)).status_code == 200
    assert client.get("/api/workspaces", headers=_headers(sub=MEMBER)).status_code != 429


@pytest.mark.parametrize(
    ("path", "protected"),
    [
        ("/api/users/me", True),
        ("/api/users/me/deletion", True),
        ("/api/users/me/deletion-plan", True),
        ("/api/users/me/connected-apps/client", True),
        ("/api/auth/sessions/family", True),
        ("/api/auth/passkeys/credential", True),
        ("/api/auth/logout-all", True),
        ("/api/auth/password", True),
        ("/api/auth/totp/enrol", True),
        ("/api/auth/oauth/links", True),
        ("/api/users/me/profile", False),
        ("/api/users/me/preferences", False),
        ("/api/users/me/avatar", False),
        ("/api/users/me/agent-profiles", False),
        ("/api/users/meow", False),
        ("/api/workspaces", False),
        ("/api/authors", False),
        ("/api/invites/accept", False),
    ],
)
def test_protected_routes_are_the_account_and_its_security(path: str, protected: bool) -> None:
    """Nothing else escapes the daily quota."""
    assert bool(rate_limit_tiers.PROTECTED_ROUTES.match(path)) is protected


@pytest.mark.parametrize("path", ["/api/auth/refresh", "/api/auth/logout"])
def test_no_personal_quota_holds_up_refreshing_or_signing_out(
    client: TestClient, clock: FrozenClock, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    """With the day and the protected minute both spent, the two still answer."""
    monkeypatch.setattr(rate_limit_tiers, "PERSONAL_DAILY_REQUESTS", 1)
    monkeypatch.setattr(rate_limit_tiers, "PROTECTED_PER_MINUTE", 1)
    rate_limiter.reset_rate_limit_middleware()
    signed_in = _headers(sub=MEMBER)
    day = [client.get("/api/workspaces", headers=signed_in).status_code for _ in range(2)]
    clock.advance(60)
    minute = [client.get("/api/auth/sessions", headers=signed_in).status_code for _ in range(2)]
    assert (day[-1], minute[-1]) == (429, 429)
    assert client.post(path, headers=signed_in).status_code != 429


@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.parametrize("path", ["/api/auth/refresh", "/api/auth/logout"])
def test_refreshing_and_signing_out_count_the_person_alone(
    monkeypatch: pytest.MonkeyPatch, path: str, enabled: bool
) -> None:
    """The switch changes nothing for these two."""
    monkeypatch.setattr(rate_limit_tiers.settings, "PERSONAL_REQUEST_CAP_ENABLED", enabled)
    subject = rate_limit_tiers._personal_subject(MEMBER, path)
    assert (subject.plan, subject.tenant, subject.user) == (rate_limit_tiers.DEFAULT_PLAN, None, MEMBER)


@pytest.mark.parametrize(
    ("method", "path", "name", "limit"),
    [
        ("POST", "/api/auth/refresh", rate_limiter.DEFAULT_CLASS, 60),
        ("POST", "/api/auth/logout", rate_limiter.DEFAULT_CLASS, 60),
        ("POST", "/api/auth/logout-all", rate_limiter.AUTH_CLASS, 10),
        ("DELETE", "/api/auth/sessions/family", rate_limiter.AUTH_CLASS, 10),
        ("POST", "/api/auth/sessions/revoke-others", rate_limiter.AUTH_CLASS, 10),
    ],
)
def test_ending_and_refreshing_a_session_keep_their_limits_per_minute(
    method: str, path: str, name: str, limit: int
) -> None:
    """The daily quota leaves these routes on the classes they had before it."""
    from webbpulse.ratelimit import classify

    limit_class = classify(method, path, rate_limiter.limit_classes())
    assert (limit_class.name, limit_class.limit, limit_class.window_seconds) == (name, limit, 60)
    assert (rate_limiter.AUTH_CLASS in rate_limit_tiers.build_tiers().ip_classes) is True


@pytest.mark.parametrize("path", ["/api/auth/refresh", "/api/auth/logout"])
def test_refreshing_and_signing_out_without_a_verified_caller_count_per_address(client: TestClient, path: str) -> None:
    """Production's gateway verifies nobody on these two, so an address shares its general allowance."""
    codes = [client.post(path, headers=_headers()).status_code for _ in range(61)]
    assert 429 not in codes[:60]
    assert codes[60] == 429


def test_the_classes_counted_apart_from_the_tiers_all_exist() -> None:
    """A renamed class would quietly fall back to the tiers."""
    names = {limit_class.name for limit_class in rate_limiter.limit_classes()}
    assert set(rate_limit_tiers.build_tiers().ip_classes) <= names


def test_every_domain_serving_workspace_routes_can_tell_whose_traffic_it_is() -> None:
    """Without both tables a workspace request would count on neither the workspace nor the person's day."""
    from app.common.composition.domains import DOMAINS
    from app.common.composition.route_manifest import ROUTE_TEMPLATES

    serving = {
        name for name, paths in ROUTE_TEMPLATES.items() if any(path.startswith("/api/workspaces/") for path in paths)
    }
    assert serving
    lacking = {name for name in serving if not {"memberships", "workspaces"} <= set(DOMAINS[name].all_repositories)}
    assert lacking == set()


def test_the_daily_quota_can_be_switched_off(
    client: TestClient, personal_day: None, clock: FrozenClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Off, a person past the daily number is answered, and holds only the per-minute allowance."""
    monkeypatch.setattr(rate_limit_tiers.settings, "PERSONAL_REQUEST_CAP_ENABLED", False)
    rate_limiter.reset_rate_limit_middleware()
    for _ in range(5):
        assert client.get("/api/workspaces", headers=_headers(sub=MEMBER)).status_code != 429
        clock.advance(60)
    subject = rate_limit_tiers._personal_subject(MEMBER, "/api/users/me/preferences")
    assert (subject.plan, subject.tenant, subject.user) == (rate_limit_tiers.DEFAULT_PLAN, None, MEMBER)
